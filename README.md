# Linye Vision AI玩法站

面向粉丝公开分享的 AI 实战案例与玩法配方站（Curated by [X @isxylawander](https://x.com/isxylawander) · [小红书 3.6万赞藏](https://xhslink.com/o/5iGSrRdwjjI) · [Instagram @xylaaaa233](https://www.instagram.com/xylaaaa233/reels/?hl=en)），采用 **GitHub（每周自动更新数据）+ Cloudflare Pages（全球高速免费托管）** 零成本架构。

---

## 核心功能

1. **双语 + 地区智能切换（中文 Global + 中国精选 ↔ EN Global）**：
   - 首次访问自动根据浏览器语言匹配，顶部随时一键 `中 / EN` 无刷新切换；
   - **中文模式**：展示 **Global 前沿工具 + 中国好玩 AI 社区**（WaytoAGI、DeepSeek、即梦 AI、可灵 AI、Muse 中文实战库）；
   - **English (Global) 模式**：全站切换为原生英文 UI / 配方模板 / SOP，仅展示 Global 资源。
2. **每 6 小时自动巡检新模型 + 重磅发布置顶**：
   - `.github/workflows/auto-sync.yml` 每 6 小时巡检一次 OpenAI News、Google AI Blog、Hugging Face Blog 与 GitHub 仓库（覆盖 Claude、ChatGPT/OpenAI、Gemini、Meta Muse、Antigravity、Grok），检测到新模型/重大发布自动打上 **`重磅 / NEW`** 标签并置顶展示；
   - 仅在发现实质新内容时才提交更新并触发 Cloudflare Pages 自动重新上线（也可在 GitHub Actions 里点 `Run workflow` 随时手动秒更）。
3. **迷你浏览器网页预览窗 + 互动式「AI 玩法配方生成器」**：
   - 每张卡片自带真实网页封面/快照预览与放大弹窗；
   - 粉丝 10 秒定制专属 AI 玩法配方，默认 **3 次免费额度**，分享 **+5 次**，任意关注 **X / 小红书 / Instagram** 拿粉丝暗号 **`AI2027`** 永久解锁 Pro 无限次 + 精选热门 AI Skills 宝库。

> 随时想更换暗号、站点名称或补充小红书链接，只需编辑 `index.html` 顶部的 `SITE_CONFIG` 对象即可。

---

## 3 分钟 0 成本上线指南（GitHub + Cloudflare Pages）

### 第 1 步：把项目推送到 GitHub
在本地终端执行（先在 GitHub 新建一个名为 `linye-vision-ai` 的仓库）：
```bash
git init
git add .
git commit -m "feat: launch Linye Vision AI hub"
git branch -M main
git remote add origin https://github.com/<你的GitHub用户名>/linye-vision-ai.git
git push -u origin main
```

### 第 2 步：在 Cloudflare Pages 关联这个仓库
1. 登录 [Cloudflare Dashboard](https://dash.cloudflare.com/) → 左侧进入 **Workers & Pages** → 点击 **Create** → 选择 **Pages** → **Connect to Git**。
2. 授权并选中刚刚推上去的 `linye-vision-ai` 仓库。
3. 构建设置保持全空（纯静态 HTML 站点，无需构建）：
   - **Framework preset**：`None`
   - **Build command**：留空
   - **Build output directory**：`/`（或 `.`）
4. 点击 **Save and Deploy**，约 30 秒即可获得公开网址 `https://linye-vision-ai.pages.dev`（以后也可以免费绑定自己的自定义域名）。

### 第 3 步：每 6 小时新模型自动巡检生效
- 仓库内置的 `.github/workflows/auto-sync.yml` 会**每 6 小时（每天 4 次）**自动运行 `scripts/sync_workbench.py` 检查新模型与重磅发布；
- 只有抓取到新内容时才会自动提交到 `main` 分支并触发 Cloudflare Pages 秒级重新发布（平时零噪音）；遇到突发大事也可随时在 GitHub Actions 页面点击 **Run workflow** 立即刷新。

---

## 本地手动刷新数据
```bash
python3 scripts/sync_workbench.py
```
