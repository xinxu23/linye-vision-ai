#!/usr/bin/env python3
"""
Linye Vision AI玩法站 — 高频增量抓取、重大发布识别、预览图提取与多地区数据生成脚本

功能：
1. 零第三方依赖（Python 3.9+ 标准库直跑）
2. 每 6 小时自动运行：监听 Google AI / HuggingFace 官方 RSS 与 GitHub 仓库
3. 自动识别「重大发布 / 新模型」条目并标记 breaking=True，置顶展示
4. 支持 region (global / cn) 与中英双语字段，供前端按地区即时切换
5. 智能内容 Diff：数据无实质变化时不触发无意义的 Git Commit 与重复部署
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import html
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config" / "sources.json"
DATA_DIR = ROOT_DIR / "data"
SEEN_PATH = DATA_DIR / "seen.json"
WORKBENCH_JSON_PATH = DATA_DIR / "workbench_data.json"
WORKBENCH_JS_PATH = DATA_DIR / "workbench_data.js"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

TOOL_DISPLAY_MAP = {
    "muse": "Meta Muse",
    "claude": "Claude",
    "openai": "ChatGPT",
    "gemini": "Gemini",
    "antigravity": "Antigravity",
    "grok": "Grok",
    "cn_pick": "中国好玩",
}


class MetaHTMLParser(HTMLParser):
    """Extract <title>, meta description, and og:image / twitter:image from HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.in_title = False
        self.title_parts: List[str] = []
        self.description: str = ""
        self.image: str = ""

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_lower = tag.lower()
        if tag_lower == "title":
            self.in_title = True
        elif tag_lower == "meta":
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            name = attr_map.get("name", "").lower()
            prop = attr_map.get("property", "").lower()
            content = attr_map.get("content", "").strip()
            if not content:
                return
            if (name == "description" or prop == "og:description") and not self.description:
                self.description = content
            if prop in ("og:image", "og:image:secure_url") or name in ("twitter:image", "twitter:image:src"):
                if not self.image:
                    self.image = content

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)

    @property
    def title(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.title_parts)).strip()


def normalize_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url.strip())
    query_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in {"ref", "source"}
    ]
    clean_query = urllib.parse.urlencode(query_pairs)
    clean_path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit(
        (parsed.scheme.lower(), parsed.netloc.lower(), clean_path, clean_query, "")
    )


def make_dedup_key(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()[:16]


def make_mshot_preview(url: str) -> str:
    return f"https://s0.wp.com/mshots/v1/{urllib.parse.quote(url, safe='')}?w=800&h=450"


def resolve_preview_url(raw_img: str, page_url: str) -> str:
    if not raw_img:
        return ""
    resolved = urllib.parse.urljoin(page_url, raw_img.strip())
    return resolved if resolved.startswith(("http://", "https://")) else ""


def is_breaking_text(text: str, breaking_keywords: List[str]) -> bool:
    low = (text or "").lower()
    return any(kw.lower() in low for kw in breaking_keywords)


def http_request(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
    retries: int = 2,
) -> Tuple[int, bytes]:
    req_headers = {"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8"}
    if headers:
        req_headers.update(headers)

    ctx = ssl.create_default_context()
    last_err: Optional[Exception] = None

    for attempt in range(retries):
        req = urllib.request.Request(url, headers=req_headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2**attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(2**attempt)
                continue
            raise

    assert last_err is not None
    raise last_err


def fetch_github_repo_items(
    repo: str, tool: str, region: str, kind: str, max_links: int, breaking_keywords: List[str]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    items: List[Dict[str, Any]] = []
    news: List[Dict[str, Any]] = []
    today = dt.date.today().isoformat()

    gh_headers = {"Accept": "application/vnd.github+json"}
    gh_token = os.environ.get("GITHUB_TOKEN")
    if gh_token:
        gh_headers["Authorization"] = f"Bearer {gh_token}"

    try:
        _, raw = http_request(
            f"https://api.github.com/repos/{repo}/releases?per_page=3",
            headers=gh_headers,
            timeout=12,
            retries=1,
        )
        releases = json.loads(raw.decode("utf-8"))
        if isinstance(releases, list):
            for rel in releases[:3]:
                rel_url = rel.get("html_url")
                rel_name = (rel.get("name") or rel.get("tag_name") or "").strip()
                published = (rel.get("published_at") or today)[:10]
                if rel_url and rel_name:
                    news.append(
                        {
                            "tool": tool,
                            "region": region,
                            "title": TOOL_DISPLAY_MAP.get(tool, tool),
                            "text": f"[{repo}] 发布 {rel_name}",
                            "text_en": f"[{repo}] Released {rel_name}",
                            "url": rel_url,
                            "date": published,
                            "breaking": True,
                        }
                    )
    except Exception as exc:
        print(f"[warn] GitHub releases skipped for {repo}: {exc}")

    try:
        _, raw = http_request(
            f"https://api.github.com/repos/{repo}/readme",
            headers=gh_headers,
            timeout=12,
            retries=1,
        )
        payload = json.loads(raw.decode("utf-8"))
        content_b64 = payload.get("content", "")
        if content_b64:
            readme_text = base64.b64decode(content_b64).decode("utf-8", errors="replace")
            pattern = re.compile(
                r"^\s*[-*]\s+\[([^\]]{3,100})\]\((https?://[^)\s]+)\)\s*(?:[-–—:|]\s*(.+))?$",
                re.MULTILINE,
            )
            found = 0
            for match in pattern.finditer(readme_text):
                title = match.group(1).strip()
                link = match.group(2).strip()
                desc = (match.group(3) or "").strip()
                if any(skip in link.lower() for skip in ("shields.io", "badge", ".png", ".jpg", ".svg")):
                    continue
                clean_desc = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", desc)[:160]
                items.append(
                    {
                        "id": make_dedup_key(link),
                        "tool": tool,
                        "region": region,
                        "kind": kind,
                        "name": title,
                        "name_en": title,
                        "desc": clean_desc or f"来自 {repo} README 的精选案例链接。",
                        "desc_en": clean_desc or f"Curated workflow link from {repo}.",
                        "url": link,
                        "preview_image": make_mshot_preview(link),
                        "date": today,
                        "breaking": is_breaking_text(f"{title} {clean_desc}", breaking_keywords),
                        "source": f"github:{repo}",
                    }
                )
                found += 1
                if found >= max_links:
                    break
    except Exception as exc:
        print(f"[warn] GitHub README skipped for {repo}: {exc}")

    return items, news


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def extract_rss_image(node: ET.Element, description_raw: str) -> str:
    for child in node:
        tag = child.tag.lower()
        if tag.endswith("content") or tag.endswith("thumbnail") or tag == "enclosure":
            img_url = child.attrib.get("url", "")
            media_type = child.attrib.get("type", "")
            if img_url and (not media_type or "image" in media_type or tag.endswith("thumbnail")):
                return img_url
    img_match = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', description_raw or "", re.IGNORECASE)
    if img_match:
        return img_match.group(1)
    return ""


def fetch_rss_feed(
    feed_cfg: Dict[str, Any], breaking_keywords: List[str]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    url = feed_cfg["url"]
    tool = feed_cfg["tool"]
    region = feed_cfg.get("region", "global")
    kind = feed_cfg.get("kind", "资讯")
    keywords = [k.lower() for k in feed_cfg.get("keywords", [])]
    max_items = int(feed_cfg.get("max_items", 5))
    today = dt.date.today().isoformat()

    items: List[Dict[str, Any]] = []
    news: List[Dict[str, Any]] = []

    try:
        _, raw = http_request(url, timeout=15, retries=2)
        root = ET.fromstring(raw)
    except Exception as exc:
        print(f"[warn] RSS fetch failed for {url}: {exc}")
        return items, news

    entries = root.findall(".//item")
    is_atom = False
    if not entries:
        entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
        is_atom = True

    count = 0
    for node in entries:
        if is_atom:
            ns = "{http://www.w3.org/2005/Atom}"
            title = strip_html(node.findtext(f"{ns}title", ""))
            link_el = node.find(f"{ns}link")
            link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
            raw_summary = node.findtext(f"{ns}summary", "") or node.findtext(f"{ns}content", "")
            pub_raw = node.findtext(f"{ns}updated", "") or node.findtext(f"{ns}published", "")
        else:
            title = strip_html(node.findtext("title", ""))
            link = (node.findtext("link", "") or "").strip()
            raw_summary = node.findtext("description", "")
            pub_raw = node.findtext("pubDate", "")

        summary = strip_html(raw_summary)
        if not title or not link:
            continue

        haystack = f"{title} {summary}".lower()
        if keywords and not any(kw in haystack for kw in keywords):
            continue

        date_str = today
        if pub_raw:
            iso_match = re.search(r"(\d{4}-\d{2}-\d{2})", pub_raw)
            if iso_match:
                date_str = iso_match.group(1)

        rss_img = resolve_preview_url(extract_rss_image(node, raw_summary), link)
        short_desc = summary[:150] + ("..." if len(summary) > 150 else "")
        breaking = is_breaking_text(f"{title} {summary}", breaking_keywords)

        # Infer smarter tool match if title explicitly mentions a flagship brand
        inferred_tool = tool
        low_title = title.lower()
        if "claude" in low_title or "anthropic" in low_title:
            inferred_tool = "claude"
        elif "openai" in low_title or "chatgpt" in low_title or "gpt-" in low_title or "codex" in low_title or "sora" in low_title:
            inferred_tool = "openai"
        elif "antigravity" in low_title:
            inferred_tool = "antigravity"
        elif "grok" in low_title:
            inferred_tool = "grok"
        elif "muse" in low_title:
            inferred_tool = "muse"
        elif "gemini" in low_title or "gemma" in low_title or "flow" in low_title:
            inferred_tool = "gemini"

        items.append(
            {
                "id": make_dedup_key(link),
                "tool": inferred_tool,
                "region": region,
                "kind": kind,
                "name": title,
                "name_en": title,
                "desc": short_desc or f"来自 {feed_cfg.get('name', 'RSS')} 的官方动态更新。",
                "desc_en": short_desc or f"Official update from {feed_cfg.get('name', 'RSS')}.",
                "url": link,
                "preview_image": rss_img or make_mshot_preview(link),
                "date": date_str,
                "breaking": breaking,
                "source": f"rss:{feed_cfg.get('name', url)}",
            }
        )
        news.append(
            {
                "tool": inferred_tool,
                "region": region,
                "title": TOOL_DISPLAY_MAP.get(inferred_tool, inferred_tool),
                "text": title,
                "text_en": title,
                "url": link,
                "date": date_str,
                "breaking": breaking,
            }
        )
        count += 1
        if count >= max_items:
            break

    return items, news


def enrich_webpage_metadata(entry: Dict[str, Any]) -> Dict[str, Any]:
    enriched = dict(entry)
    if enriched.get("preview_image") == "fallback":
        return enriched
    gh_match = re.match(r"^https?://github\.com/([^/]+)/([^/?#]+)", entry["url"])
    if gh_match:
        owner, repo = gh_match.group(1), gh_match.group(2)
        enriched["preview_image"] = f"https://opengraph.githubassets.com/1/{owner}/{repo}"
        return enriched

    try:
        _, raw = http_request(entry["url"], timeout=10, retries=1)
        snippet = raw[:140_000].decode("utf-8", errors="ignore")
        parser = MetaHTMLParser()
        parser.feed(snippet)
        if not enriched.get("desc") and parser.description:
            enriched["desc"] = parser.description[:160]
        og_img = resolve_preview_url(parser.image, entry["url"])
        bad_logo_hints = ("favicon", "logo.svg", "nocode-logo.png", "240-240")
        if og_img and not any(h in og_img.lower() for h in bad_logo_hints):
            enriched["preview_image"] = og_img
    except Exception as exc:
        print(f"[info] Metadata fallback for {entry['url']}: {exc}")

    if not enriched.get("preview_image"):
        if "medium.com" in entry["url"].lower():
            enriched["preview_image"] = "fallback"
        else:
            enriched["preview_image"] = make_mshot_preview(entry["url"])
    return enriched


def collect_all_entries(
    config: Dict[str, Any], offline: bool = False
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    today = dt.date.today().isoformat()
    breaking_keywords = config.get("breaking_keywords", [])
    collected: List[Dict[str, Any]] = []
    collected_news: List[Dict[str, Any]] = []

    for src in config.get("curated_sources", []):
        base_item = {
            "id": make_dedup_key(src["url"]),
            "tool": src["tool"],
            "region": src.get("region", "global"),
            "kind": src.get("kind", "案例库"),
            "name": src["name"],
            "name_en": src.get("name_en", src["name"]),
            "desc": src.get("desc", ""),
            "desc_en": src.get("desc_en", src.get("desc", "")),
            "url": src["url"],
            "preview_image": src.get("preview_image", ""),
            "date": today,
            "breaking": False,
            "source": "curated",
        }
        mode = src.get("scrape_mode", "static")
        if not offline:
            base_item = enrich_webpage_metadata(base_item)
        elif not base_item["preview_image"]:
            base_item["preview_image"] = make_mshot_preview(src["url"])
        collected.append(base_item)

        if not offline and mode == "github_repo" and src.get("repo"):
            gh_items, gh_news = fetch_github_repo_items(
                repo=src["repo"],
                tool=src["tool"],
                region=src.get("region", "global"),
                kind=src.get("kind", "案例库"),
                max_links=int(src.get("max_links", 8)),
                breaking_keywords=breaking_keywords,
            )
            collected.extend(gh_items)
            collected_news.extend(gh_news)

    if not offline:
        for feed in config.get("rss_feeds", []):
            rss_items, rss_news = fetch_rss_feed(feed, breaking_keywords)
            collected.extend(rss_items)
            collected_news.extend(rss_news)

    deduped: List[Dict[str, Any]] = []
    seen_keys: Set[str] = set()
    for it in collected:
        uid = it["id"]
        if uid in seen_keys:
            continue
        seen_keys.add(uid)
        deduped.append(it)

    # Sort breaking news first inside news list
    collected_news.sort(key=lambda x: (0 if x.get("breaking") else 1, x.get("date", "")), reverse=False)
    return deduped, collected_news[:15]


def load_seen_cache() -> Dict[str, Any]:
    if not SEEN_PATH.exists():
        return {}
    try:
        return json.loads(SEEN_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def content_signature(items: List[Dict[str, Any]], news: List[Dict[str, Any]]) -> str:
    """Stable hash of meaningful content so unchanged runs skip noisy commits."""
    minimal = {
        "items": [
            (i["id"], i["tool"], i.get("region"), i["name"], i.get("name_en"), i.get("preview_image"), i.get("breaking"))
            for i in items
        ],
        "news": [(n.get("url"), n.get("text"), n.get("breaking")) for n in news],
    }
    return hashlib.sha256(json.dumps(minimal, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def save_outputs(
    items: List[Dict[str, Any]], news: List[Dict[str, Any]], seen: Dict[str, Any], force: bool = False
) -> bool:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    new_sig = content_signature(items, news)

    if not force and WORKBENCH_JSON_PATH.exists():
        try:
            old = json.loads(WORKBENCH_JSON_PATH.read_text(encoding="utf-8"))
            if old.get("content_signature") == new_sig:
                print("[ok] Content unchanged since last sync; skipped file rewrite.")
                return False
        except Exception:
            pass

    updated_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    breaking_count = sum(1 for n in news if n.get("breaking"))

    payload = {
        "updated_at": updated_at,
        "content_signature": new_sig,
        "total": len(items),
        "breaking_count": breaking_count,
        "items": items,
        "news": news,
    }

    WORKBENCH_JSON_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    WORKBENCH_JS_PATH.write_text(
        "// Auto-generated by scripts/sync_workbench.py — do not edit manually\n"
        f"window.__WORKBENCH_DATA__ = {json.dumps(payload, ensure_ascii=False, indent=2)};\n",
        encoding="utf-8",
    )
    SEEN_PATH.write_text(
        json.dumps(seen, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Linye Vision AI玩法站 — 每 6 小时自动抓取、重磅新模型识别与双语地区数据生成"
    )
    parser.add_argument("--offline", action="store_true", help="离线模式")
    parser.add_argument("--force", action="store_true", help="忽略内容签名强制刷新输出文件")
    args = parser.parse_args()

    if not CONFIG_PATH.exists():
        print(f"[error] Config file not found: {CONFIG_PATH}", file=sys.stderr)
        return 1

    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    seen = load_seen_cache()

    print(f"[info] Checking AI sources & breaking releases (offline={args.offline})...")
    items, news = collect_all_entries(config, offline=args.offline)

    new_items = [it for it in items if it["id"] not in seen]
    today = dt.date.today().isoformat()
    for it in items:
        if it["id"] not in seen:
            seen[it["id"]] = {
                "url": it["url"],
                "title": it["name"],
                "first_seen": today,
            }

    breaking_items = [n for n in news if n.get("breaking")]
    changed = save_outputs(items, news, seen, force=args.force)
    print(
        f"[ok] Checked {len(items)} items ({len(new_items)} new, {len(breaking_items)} breaking releases). "
        f"Files updated={changed}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
