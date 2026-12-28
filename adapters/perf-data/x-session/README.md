# Adapter: x-session（X / Twitter 单帖数据与回复抓取）

被 `/cheat-retro` 在 `state.data_collection=adapter` + `platform=twitter` 时调用。

> **零 Python 第三方依赖**：基于 **`agent-browser` CLI** + Python 3 标准库实现，不需要安装 Python Playwright。

---

## 这个 adapter 是干嘛的

X（Twitter）对未登录访问严格限流，作者后台分析（`/analytics`）更是仅作者本人可见。

`x-session` 使用 **`agent-browser` + 持久化 Chromium Profile（`.auth-x/`）**：

- 首次登录 X（`auth_token` 等会话状态保存在**你的内容项目根目录** `.auth-x/`）
- 后续抓取复用 `.auth-x/`，无需重复登录
- 抓取单帖正文、作者/handle、发布时间、公开互动指标（回复 / 转帖 / 点赞 / 书签 / 浏览）
- 滚动抓取热门回复（默认最多 50 条，去重并按点赞降序排序）
- 尝试访问 `<post_url>/analytics` 获取作者私密分析指标（展示 / 互动 / 详情展开 / 新增关注 / 主页访问 / 链接点击）；若查看的是他人帖子或页面不可用，自动优雅回退到公开指标
- 调试 dump 写入 `.cheat-cache/x-session-debug/post_<id>.json`（不会散落在 skill 仓库目录）

## 前置依赖（一次性）

1. Python 3.10+（仅用标准库，无需 `pip install`）
2. 安装 `agent-browser` CLI 与浏览器：

```bash
npm i -g agent-browser && agent-browser install
```

3. 首次登录 X：

```bash
cd ~/my-channel
ADAPTER=/path/to/cheat-on-content/adapters/perf-data/x-session
python3 "$ADAPTER/review.py" login
# → 弹出浏览器窗口，完成 X 登录
# → 登录态自动持久化到 当前目录/.auth-x/
```

## 用法

`/cheat-retro` 统一调用 `run.sh`：

```bash
bash run.sh <tweet_url_or_id> <video_folder> [<script_path>]
```

支持的输入格式：

- `https://x.com/<user>/status/<id>`（可带 `/analytics`、query string）
- `https://twitter.com/<user>/status/<id>`
- 裸数字 tweet ID（如 `1890123456789012345`，自动拼为 `https://x.com/i/web/status/<id>`）

也可以直接调用 `review.py`：

```bash
# 登录（持久化到 .auth-x/）
python3 "$ADAPTER/review.py" login

# 抓取单帖
python3 "$ADAPTER/review.py" post https://x.com/user/status/1890123456789012345 \
  --out ./videos/my-post \
  --script ./scripts/my-post.md \
  --max-replies 50
# （也支持 `video` 子命令别名与位置参数 `script_path`）
```

## 退出码契约

| Exit code | 含义 |
| --- | --- |
| `0` | 成功，`report.md` 已写入 `<video_folder>/report.md` |
| `1` | 参数错误、无效链接/ID，或未安装 `agent-browser` / Python |
| `2` | 未登录或登录态已过期（缺少 `.auth-x/` 或被重定向到登录页） |
| `3` | 抓取或解析失败（网络超时、帖子不存在、未生成 `report.md`） |

## `report.md` 输出结构

- 标题与元信息（帖子 ID、作者/handle、发布时间、链接、抓取时间、数据来源）
- `## 数据快照`：表格形式展示浏览量 / 点赞 / 回复 / 转帖 / 书签，以及可用的作者后台指标（总互动、详情展开、新增关注、主页访问、链接点击），附带派生比率（点赞率、回复率、转帖率、书签率、互动率）
- `## 帖子正文`
- `## 原始稿子`（如提供 `<script_path>`）
- `## 热门回复（按点赞降序，共 N 条）`

## 双语支持（EN / ZH）

`extract.py` 同时支持英文和中文（简/繁）X 界面标签与缩写单位：

- 数字缩写：`1.2K` / `3.4M` / `2B` / `5.6千` / `1.2万` / `1.2亿`
- 公开指标 `aria-label`：Reply/回复、Repost/转帖/转推、Like/喜欢/点赞、Bookmark/书签/收藏、View/查看/浏览/观看
- 作者后台分析 `/analytics`：Impressions/展示次数、Engagements/互动次数、Detail expands/详情展开次数、New follows/新增关注、Profile visits/主页访问次数、Link clicks/链接点击次数

## 故障排查

| 症状 | 原因 | 处理 |
| --- | --- | --- |
| `agent-browser CLI is not installed`（exit 1） | 未安装 `agent-browser` 或不在 `PATH` | 执行 `npm i -g agent-browser && agent-browser install` |
| `Not logged in to X`（exit 2） | `.auth-x/` 不存在或 `auth_token` 已失效 | 重新运行 `python3 "$ADAPTER/review.py" login` |
| 只有公开指标、没有作者后台分析 | 该帖非本人发布，或 X 调整了 `/analytics` DOM | 查看 `.cheat-cache/x-session-debug/post_<id>.json` 中的 `analytics_raw_text`，必要时补充 `extract.py` 的 `ANALYTICS_METRICS` |
| 抓取超时（exit 3） | 网络波动、限流或页面改版 | 加 `--headed` 手动观察页面加载情况，或稍后重试 |

## 安全与 Git 忽略

- **不要提交 `.auth-x/`**：它包含你的 X 登录态和 `auth_token` cookie，泄露等同于账号会话泄露。
- **不要提交 `.cheat-cache/x-session-debug/`**：包含原始 DOM 文本与抓包调试信息。
- 仓库根目录 `.gitignore` 和 `templates/gitignore.template` 应忽略 `.auth-x/` 与 `.cheat-cache/`。

## 文件清单

```
adapters/perf-data/x-session/
├── .gitattributes        # *.sh / *.py eol=lf
├── README.md             # 本文件
├── requirements.txt      # 零第三方 Python 依赖说明
├── paths.py              # CHEAT_PROJECT_ROOT / .auth-x / debug 路径解析
├── extract.py            # 纯函数 URL/ID 解析、双语指标与回复清洗
├── crawler.py            # agent-browser CLI 抓取实现（登录 / 帖子 / 回复 / analytics）
├── renderer.py           # report.md Markdown 渲染
├── review.py             # CLI 入口（login / post / video）
├── run.sh                # perf-data 标准 wrapper
├── test_extract.py       # 单元测试（合成样本）
└── test_run_contract.sh  # run.sh 退出码与报告生成契约测试
```
