# twitter-cli

[![CI](https://github.com/jackwener/twitter-cli/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/jackwener/twitter-cli/actions/workflows/ci.yml)
[![PyPI version](https://badge.fury.io/py/twitter-cli.svg)](https://pypi.org/project/twitter-cli/)
[![Python](https://img.shields.io/badge/python-%3E%3D3.10-blue.svg)](https://pypi.org/project/twitter-cli/)

A terminal-first Twitter/X CLI for humans and AI agents (Claude Code, Cursor, MCP): read timelines, bookmarks, search, articles, and post without API keys — structured YAML/JSON output with browser cookie auth and TLS fingerprint impersonation. Install: `uv tool install twitter-cli`.

<table>
  <tr>
    <td width="252" valign="middle">
      <a href="https://www.swiftproxy.net/?ref=twittercli"><img src="assets/swiftproxy-banner.png" width="240" height="100" alt="Swiftproxy"></a>
    </td>
    <td valign="middle"><b>Sponsored by <a href="https://www.swiftproxy.net/?ref=twittercli">Swiftproxy</a></b> — residential rotating proxies for web scraping, automation and AI agents.</td>
  </tr>
  <tr>
    <td width="252" valign="middle">
      <a href="https://niuproxy.com/?utm_source=OpenCLI&amp;utm_medium=OpenCLI&amp;ref=OpenCLI"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/niuproxy-logo-dark.png"><source media="(prefers-color-scheme: light)" srcset="assets/niuproxy-logo-light.png"><img src="assets/niuproxy-logo-light.png" width="240" height="80" alt="NiuProxy"></picture></a>
    </td>
    <td valign="middle"><b>Sponsored by <a href="https://niuproxy.com/?utm_source=OpenCLI&amp;utm_medium=OpenCLI&amp;ref=OpenCLI">NiuProxy</a></b> — NiuProxy Plus: 100TB $0.20/GB, 10TB $0.25/GB. PAY2: 10% off recharges. Promo: Nov 19–Dec 19, 2026.</td>
  </tr>
</table>

## More Tools

- [xiaohongshu-cli](https://github.com/jackwener/xiaohongshu-cli) — Xiaohongshu (小红书) CLI for notes and account workflows
- [bilibili-cli](https://github.com/jackwener/bilibili-cli) — Bilibili CLI for videos, users, search, and feeds
- [discord-cli](https://github.com/jackwener/discord-cli) — Discord CLI for local-first sync, search, and export
- [tg-cli](https://github.com/jackwener/tg-cli) — Telegram CLI for local-first sync, search, and export

[English](#english) | [中文](#中文)

## English

### Features

**Read:**
- Timeline: fetch `for-you` and `following` feeds
- Bookmarks: list saved tweets (with `--cursor` pagination and bookmark folders)
- Explore News: fetch personalized stories from Explore > News (`twitter news`)
- Search: find tweets by keyword with Top/Latest/Photos/Videos tabs and advanced filters
- Tweet detail: view a tweet and its replies (with `--cursor` pagination); use `show <N>` to open tweet #N from the last list output
- Article: fetch a Twitter Article with rich Draft.js formatting (Markdown blocks, links, inline styles, embedded tweets) and export as Markdown
- List timeline: fetch tweets from a Twitter List
- User lookup: fetch user profile (by `@handle` or numeric user ID), tweets, likes, followers, and following
- Display controls: `--full-text` for untruncated tables, `--time relative|absolute|iso` for timestamps, `completion bash|zsh|fish`, and `doctor [--refresh]`
- Structured output: export any data as YAML or JSON for scripting and AI agent integration
- Optional scoring filter: rank tweets by engagement weights
- Python library API: import `TwitterClient`, `get_cookies`, models, and serializers directly from `twitter_cli`
- Structured output contract: [SCHEMA.md](./SCHEMA.md)

> **AI Agent Tip:** Prefer `--yaml` for structured output unless a strict JSON parser is required. Non-TTY stdout defaults to YAML automatically. Use `--max` to limit results.

**Write:**
- Post: create new tweets and replies, with optional images (up to 4) or video (`--video` / `-V`, MP4/MOV/WebM up to 512 MB)
- Long-form posts: tweets over 280 weighted characters automatically route to `CreateNoteTweet` (X Premium)
- Article publish: publish X Articles (or drafts) directly from Markdown (`twitter article-publish`)
- Quote: quote-tweet with optional images or video
- Delete: remove your own tweets
- Like / Unlike: manage tweet likes
- Retweet / Unretweet: manage retweets
- Bookmark: bookmark/unbookmark (`favorite/unfavorite` kept as compatibility aliases)
- Write commands also support explicit `--json` / `--yaml` output now

**Auth & Anti-Detection:**
- Cookie auth: browser cookies (Arc, Chrome, Edge, Firefox, Brave, Vivaldi, Zen, custom Chromium dir) or env vars (`TWITTER_COOKIE_STRING` or `TWITTER_AUTH_TOKEN` + `TWITTER_CT0`)
- Full cookie forwarding: extracts ALL browser cookies for richer browser context
- TLS fingerprint impersonation: `curl_cffi` with dynamic Chrome version matching
- `x-client-transaction-id` header generation with fail-closed protection on unsigned `POST` mutations
- Self-healing GraphQL `queryId` resolution with 24h local cache and `TWITTER_QID_<OP>` overrides
- Request timing jitter and write delays (1.5–4s random) to mitigate rate limits
- Proxy support via `TWITTER_PROXY` environment variable

### Installation

```bash
# Recommended: uv tool (fast, isolated)
uv tool install twitter-cli

# Alternative: pipx
pipx install twitter-cli
```

Upgrade to the latest version:

```bash
uv tool upgrade twitter-cli
# Or: pipx upgrade twitter-cli
```

> **Tip:** Upgrade regularly to avoid unexpected errors from outdated API handling.

Install from source:

```bash
git clone git@github.com:jackwener/twitter-cli.git
cd twitter-cli
uv sync
```

### Quick Start

```bash
# Optional interactive web login
twitter login --browser
twitter status --json

# Fetch home timeline (For You)
twitter feed

# Fetch Following timeline
twitter feed -t following

# Enable ranking filter explicitly
twitter feed --filter
```

### Usage

```bash
# Feed
twitter feed --max 50
twitter feed --cursor "<next-cursor-from-previous-response>"
twitter feed --full-text
twitter feed --output tweets.json
twitter feed --input tweets.json
twitter feed --json                    # Structured stdout for scripts/agents

# Bookmarks
twitter bookmarks
twitter bookmarks --cursor "<next-cursor-from-previous-response>"
twitter bookmarks --full-text
twitter bookmarks --max 30 --yaml

# Explore News
twitter news --max 20
twitter news --json

# Search
twitter search "Claude Code"
twitter search "AI agent" -t Latest --max 50
twitter search "AI agent" --full-text
twitter search "机器学习" --yaml
twitter search "python" --from elonmusk --lang en --since 2026-01-01
twitter search --from bbc --exclude retweets --has links
twitter search "topic" -o results.json         # Save to file
twitter search "trending" --filter              # Apply ranking filter

# Tweet detail (view tweet + replies)
twitter tweet 1234567890
twitter tweet 1234567890 --cursor "<next-cursor>"
twitter tweet 1234567890 --full-text
twitter tweet https://x.com/user/status/1234567890

# Open tweet by index from last list output
twitter show 2                         # Open tweet #2 from last feed/search
twitter show 2 --full-text             # Full text in reply table
twitter show 2 --json                  # Structured output

# Twitter Article (read & publish)
twitter article 1234567890
twitter article https://x.com/user/article/1234567890 --json
twitter article 1234567890 --markdown
twitter article 1234567890 --output article.md
twitter article-publish post.md --title "My Article"          # Publish X Article
twitter article-publish post.md --title "My Draft" --draft    # Save as draft

# List timeline
twitter list 1539453138322673664
twitter list 1539453138322673664 --cursor "<next-cursor-from-previous-response>"
twitter list 1539453138322673664 --full-text

# User (accepts @handle or numeric user ID)
twitter user elonmusk
twitter user 44196397
twitter user-posts elonmusk --max 20
twitter user-posts elonmusk --full-text
twitter user-posts elonmusk -o tweets.json
twitter likes elonmusk --max 30          # ⚠️ own likes only (private since Jun 2024)
twitter likes elonmusk --full-text
twitter likes elonmusk -o likes.json
twitter followers elonmusk --max 50
twitter following elonmusk --max 50

# Write operations
twitter post "Hello from twitter-cli!"
twitter post "Hello!" --image photo.jpg            # Post with image
twitter post "Gallery" -i a.png -i b.jpg -i c.webp  # Up to 4 images
twitter post "Demo clip" --video clip.mp4          # Post with video (up to 512 MB)
twitter post "reply text" --reply-to 1234567890
twitter reply 1234567890 "Nice!" -i screenshot.png  # Reply with image
twitter quote 1234567890 "Look" -i chart.png        # Quote with image
twitter post "Hello from twitter-cli!" --json
twitter delete 1234567890
twitter like 1234567890
twitter like 1234567890 --yaml
twitter unlike 1234567890
twitter retweet 1234567890
twitter unretweet 1234567890
twitter bookmark 1234567890
twitter unbookmark 1234567890
twitter follow elonmusk --json

# Display, completion & diagnostics
twitter --time relative feed           # relative | absolute | iso
twitter completion zsh                 # bash | zsh | fish
twitter doctor                         # Check deps, config, auth presence, caches
twitter doctor --refresh               # Refresh cached GraphQL query IDs
```

### Python Library Usage

```python
from twitter_cli import TwitterClient, get_cookies

cookies = get_cookies()
client = TwitterClient(
    cookies["auth_token"],
    cookies["ct0"],
    cookie_string=cookies.get("cookie_string"),
)
tweets = client.fetch_home_timeline(count=20)
for tweet in tweets:
    print(f"@{tweet.author.screen_name}: {tweet.text[:80]}")
```

### Authentication

Run `twitter login --browser`, sign in on X and confirm in the terminal. The CLI verifies the available browser account and prints its handle. If several accounts are signed in, check the result with `twitter whoami`. This CLI uses the sign-in options offered by X. There is no terminal QR mode.

`twitter login` verifies the web credentials already available to the CLI. If none work in an interactive terminal, it offers browser login. An explicit environment login takes precedence. Clear it before using `--browser`. A failed login leaves your previous mode in place.

#### Optional read-only X API

Register a public Native App with [OAuth 2.0 PKCE](https://docs.x.com/fundamentals/authentication/oauth-2-0/user-access-token) and the exact callback `http://127.0.0.1:8765/callback`. Run the CLI and browser on the same machine. [X API charges](https://docs.x.com/x-api/getting-started/pricing) may apply.

```bash
twitter login --oauth --client-id YOUR_PUBLIC_CLIENT_ID
twitter status --json
twitter feed -t following -n 10
twitter logout
```

You can set `TWITTER_CLIENT_ID` instead. Use `--port` only with a matching registered callback. The authorization wait defaults to 180 seconds (`--timeout 1` through `--timeout 900`). No client secret is needed. The CLI requests `tweet.read` and `users.read`. It supports `status`, `whoami`, `user`, `user-posts` and `feed -t following` in this mode. Timeline pages accept 1–100 posts. X can return a minimum of five posts for `user-posts`, even when fewer are displayed.

The CLI stores its mode in `~/.twitter-cli/login.json` with owner-only file permissions on POSIX. OAuth mode stores a short-lived access token there in plaintext. Reauthorize after expiry. Unsupported operations and expired grants never switch to a web account. Use `twitter login --browser` to explicitly return to web mode.

`twitter logout` drops the local grant and disables automatic sign-in until login succeeds. It leaves the browser, environment variables and app permissions on X unchanged. To revoke the grant on X, use X's connected-app settings.

#### Web credential priority

1. **Full cookie string**: `TWITTER_COOKIE_STRING` (full `Cookie:` header; auto-extracts `auth_token` + `ct0` while keeping all session cookies — great for remote servers, SigCLI, or Windows Chrome >=127)
2. **Environment variables**: `TWITTER_AUTH_TOKEN` + `TWITTER_CT0`
3. **Browser cookies** (recommended locally): auto-extract from Arc, Chrome, Edge, Firefox, Brave, Vivaldi, or Zen

Browser extraction is recommended locally — it forwards ALL Twitter cookies (not just `auth_token` + `ct0`) and aligns request headers with your local runtime, which is closer to normal browser traffic than minimal cookie auth.

**Chrome multi-profile**: All Chrome profiles are scanned automatically. To specify a profile:

```bash
TWITTER_CHROME_PROFILE="Profile 2" twitter feed
```

**Custom Chromium directory:** For Chromium, Opera, Brave/Chrome custom data dirs, or portable builds:

```bash
TWITTER_CHROMIUM_USER_DATA_DIR="/path/to/User Data" twitter feed
```

**Browser priority:** If you have multiple browsers, set `TWITTER_BROWSER` to try a specific browser first:

```bash
TWITTER_BROWSER=chrome twitter feed    # Supported: arc, chrome, edge, firefox, brave, vivaldi, zen
```

After loading cookies, the CLI performs lightweight verification. Commands that require account access fail fast on clear auth errors (`401/403`).

**Advanced GraphQL & Transaction env vars:**
- `TWITTER_QID_<OPERATION>=<queryId>` — override a specific GraphQL queryId (e.g. `TWITTER_QID_HomeTimeline=...`)
- `TWITTER_ALLOW_UNSIGNED=1` — opt-in bypass if `x-client-transaction-id` cannot be generated on write (`POST`) requests (fails closed by default to prevent 226 anti-bot flags)

### Proxy Support

Set `TWITTER_PROXY` to route all requests through a proxy:

```bash
# HTTP proxy
export TWITTER_PROXY=http://127.0.0.1:7890

# SOCKS5 proxy
export TWITTER_PROXY=socks5://127.0.0.1:1080
```

Using a proxy can help reduce IP-based rate limiting risks.

### Configuration

Create `config.yaml` in your working directory or `~/.twitter-cli/config.yaml` (search order: explicit path → `./config.yaml` → `~/.twitter-cli/config.yaml` → built-in defaults):

```yaml
fetch:
  count: 50

display:
  time: "relative"      # "relative" | "absolute" | "iso"

filter:
  mode: "topN"          # "topN" | "score" | "all"
  topN: 20
  minScore: 50
  lang: []
  excludeRetweets: false
  weights:
    likes: 1.0
    retweets: 3.0
    replies: 2.0
    bookmarks: 5.0
    views_log: 0.5

rateLimit:
  requestDelay: 2.5     # base delay between requests (randomized ×0.7–1.5)
  maxRetries: 3          # retry count on rate limit (429)
  retryBaseDelay: 5.0    # base delay for exponential backoff
  maxCount: 200          # default pagination cap (explicit --max can exceed up to 10,000)
```

Fetch behavior:

- `fetch.count` is the default item count for read commands when `--max` is omitted
- Rich table output truncates long tweet text by default; use `--full-text` to show full body text in list views

Filter behavior:

- Default behavior: no ranking filter unless `--filter` is passed
- With `--filter`: tweets are scored/sorted using `config.filter`

Scoring formula:

```text
score = likes_w * likes
      + retweets_w * retweets
      + replies_w * replies
      + bookmarks_w * bookmarks
      + views_log_w * log10(max(views, 1))
```

Mode behavior:

- `mode: "topN"` keeps the highest `topN` tweets by score
- `mode: "score"` keeps tweets where `score >= minScore`
- `mode: "all"` returns all tweets after sorting by score

### Best Practices (Avoiding Bans)

- **Use a proxy** — set `TWITTER_PROXY` to avoid direct IP exposure
- **Keep request volumes low** — use `--max 20` instead of `--max 500`
- **Don't run too frequently** — each startup fetches x.com to initialize anti-detection headers
- **Use browser cookie extraction** — provides full cookie fingerprint
- **Avoid datacenter IPs** — residential proxies are much safer

### Output Modes

- Use the default rich table for interactive reading
- Use `--full-text` when reading long posts in terminal tables
- Use `--yaml` or `--json` for scripts and agent pipelines
- Use `-c` / `--compact` when token efficiency matters more than completeness

### Troubleshooting

- `No Twitter cookies found`
  - Ensure you are logged in to `x.com` in a supported browser (Arc/Chrome/Edge/Firefox/Brave/Vivaldi/Zen) or point to a custom directory with `TWITTER_CHROMIUM_USER_DATA_DIR`.
  - Or set `TWITTER_COOKIE_STRING` (recommended for headless/Windows Chrome >=127) or `TWITTER_AUTH_TOKEN` + `TWITTER_CT0` manually.
  - Run with `-v` or `twitter doctor` to see diagnostics.

- `Cookie expired or invalid (HTTP 401/403)`
  - Re-login to `x.com` and retry.

- `Unable to get key for cookie decryption` (macOS Keychain)
  - **SSH sessions**: Keychain is locked by default over SSH. Run:
    ```bash
    security unlock-keychain ~/Library/Keychains/login.keychain-db
    ```
  - **Local terminal**: Open **Keychain Access** → search for **"\<Browser\> Safe Storage"** → **Access Control** → add your Terminal app → **Save Changes**.
  - Or click **"Always Allow"** when the Keychain authorization popup appears.

- `Twitter API error 404`
  - This can happen when upstream GraphQL query IDs rotate.
  - Retry the command; the client attempts a live queryId fallback.

- `Invalid tweet JSON file`
  - Regenerate input using `twitter feed --json > tweets.json`.

- **Windows: no output captured by pipe/subprocess** (AI agent integration)
  - This is a **ConPTY** issue, not a twitter-cli bug. Windows Terminal's ConPTY pseudo-terminal can intercept pipe output from commands with network latency.
  - **Fix**: Use **Git Bash** as your terminal shell and set `"windowsEnableConpty": false` in your terminal settings.
  - If disabling ConPTY with PowerShell, emoji output may fail with `UnicodeEncodeError: 'gbk'`. Git Bash handles UTF-8 natively.
  - Standard `subprocess.run(capture_output=True)` and file redirection (`> file 2>&1`) work correctly regardless of ConPTY.



Structured error codes commonly include `not_authenticated`, `not_found`, `invalid_input`, `rate_limited`, `network_error`, `query_id_error`, `media_upload_error`, and `api_error`.

### Development

```bash
# Install dev dependencies
uv sync --extra dev

# Lint + tests
uv run ruff check .
uv run pytest -q
```

Current CI validates the project on Python 3.10, 3.11, 3.12, and 3.13.

### Project Structure

```text
twitter_cli/
├── __init__.py      # Public Python library exports
├── article.py       # Markdown -> Draft.js content_state builder for X Articles
├── auth.py          # Browser cookie extraction & env auth
├── cache.py         # Owner-only local cache helpers
├── cli.py           # Click CLI commands
├── client.py        # HTTP/GraphQL/media client & ClientTransaction bootstrap
├── config.py        # YAML configuration loader
├── constants.py
├── exceptions.py
├── filter.py
├── formatter.py
├── graphql.py       # GraphQL query IDs, disk cache, live JS bundle scanning
├── models.py
├── output.py
├── parser.py        # Tweet, User, Media, Article Draft.js parsing
├── search.py        # Advanced search query builder
├── serialization.py
├── text.py          # twitter-text v3 weighted character length
└── timeutil.py
```

### Use as AI Agent Skill

twitter-cli ships with a [`SKILL.md`](./SKILL.md) so AI agents can execute common X/Twitter workflows.

#### [Skills CLI](https://github.com/vercel-labs/skills) (Recommended)

```bash
npx skills add jackwener/twitter-cli
```

| Flag | Description |
| --- | --- |
| `-g` | Install globally (user-level, shared across projects) |
| `-a claude-code` | Target a specific agent |
| `-y` | Non-interactive mode |

#### Manual Install

```bash
mkdir -p .agents/skills
git clone git@github.com:jackwener/twitter-cli.git .agents/skills/twitter-cli
```

#### ~~OpenClaw / ClawHub~~ (Deprecated)

> ⚠️ ClawHub install method is deprecated and no longer supported. Use [Skills CLI](#skills-cli-recommended) or Manual Install above.

## 中文

### 功能概览

**读取:**
- 时间线读取：支持 `for-you` 和 `following`
- 收藏读取：查看账号书签推文（支持 `--cursor` 翻页及书签文件夹）
- Explore 新闻：`twitter news` 获取个性化新闻摘要
- 搜索：按关键词搜索推文，支持 Top/Latest/Photos/Videos 与高级过滤
- 推文详情：查看推文及其回复（支持 `--cursor` 翻页）；用 `show <N>` 可直接打开上次列表里的第 N 条推文
- 文章读取：获取 Twitter 长文（完整保留 Draft.js Markdown/链接/行内样式/嵌入推文），并导出为 Markdown
- 列表时间线：获取 Twitter List 的推文
- 用户查询：支持 `@handle` 或纯数字 user ID 查询资料、推文、点赞、粉丝和关注
- 展示与工具：`--full-text` 关闭正文截断、`--time relative|absolute|iso` 控制时间格式、`completion bash|zsh|fish`、`doctor [--refresh]`
- 结构化输出：支持 YAML 和 JSON，便于脚本处理和 AI agent 集成
- Python 库 API：可直接 `from twitter_cli import TwitterClient, get_cookies` 调用

> **AI Agent 提示：** 需要结构化输出时优先使用 `--yaml`，除非下游必须是 JSON。stdout 不是 TTY 时默认输出 YAML。用 `--max` 控制返回数量。

**写入:**
- 发推：发布新推文和回复，支持附带图片（最多 4 张）或视频（`--video` / `-V`，MP4/MOV/WebM，最大 512 MB）
- 长推文自动适配：超过 280 加权字符时自动切换 `CreateNoteTweet`（需 X Premium）
- 长文发布：`twitter article-publish` 直接从 Markdown 发布 X Article 或保存草稿
- 引用推文：带评论的转发，支持附带图片或视频
- 删除：删除自己的推文
- 点赞 / 取消点赞
- 转推 / 取消转推
- 书签 / 取消书签：bookmark/unbookmark（保留 `favorite/unfavorite` 兼容别名）
- 写操作现在也显式支持 `--json` / `--yaml`

**认证与反风控:**
- Cookie 认证：支持环境变量（`TWITTER_COOKIE_STRING` 或 `TWITTER_AUTH_TOKEN` + `TWITTER_CT0`）和浏览器自动提取（Arc/Chrome/Edge/Firefox/Brave/Vivaldi/Zen 及自定义 Chromium 目录）
- 完整 Cookie 转发：提取浏览器中所有 Twitter Cookie，保留更多浏览器上下文
- TLS 指纹伪装：`curl_cffi` 动态匹配 Chrome 版本
- `x-client-transaction-id` 请求头生成，写操作缺失签名时默认 fail-closed 拦截以防 226 风控
- GraphQL `queryId` 24 小时本地缓存、实时 bundle 刷新与 `TWITTER_QID_<OP>` 覆盖
- 请求时序随机化（jitter）与写操作随机延迟（1.5–4 秒），降低频率风控
- 代理支持：`TWITTER_PROXY` 环境变量

### 安装

```bash
# 推荐：uv tool
uv tool install twitter-cli
```

升级到最新版本：

```bash
uv tool upgrade twitter-cli
# 或：pipx upgrade twitter-cli
```

> **提示：** 建议定期升级，避免因版本过旧导致的 API 调用异常。

### 使用指南

```bash
# 可选的交互式网页登录
twitter login --browser
twitter status --json

# 时间线
twitter feed
twitter feed -t following
twitter feed --filter
twitter feed --full-text
twitter feed --cursor "<上一页返回的 nextCursor>"

# 收藏
twitter bookmarks
twitter bookmarks --cursor "<上一页返回的 nextCursor>"
twitter bookmarks --full-text

# Explore 新闻
twitter news --max 20

# 搜索
twitter search "Claude Code"
twitter search "AI agent" -t Latest --max 50
twitter search "AI agent" --full-text
twitter search "topic" -o results.json         # 保存到文件
twitter search "trending" --filter              # 启用排序筛选

# 推文详情
twitter tweet 1234567890
twitter tweet 1234567890 --cursor "<nextCursor>"
twitter tweet 1234567890 --full-text

# 通过序号打开上次列表里的推文
twitter show 2                         # 打开上次 feed/search 的第 2 条
twitter show 2 --full-text             # 在回复表格里显示完整正文
twitter show 2 --json                  # 结构化输出

# Twitter 长文（读取与发布）
twitter article 1234567890
twitter article https://x.com/user/article/1234567890 --json
twitter article 1234567890 --markdown
twitter article 1234567890 --output article.md
twitter article-publish post.md --title "我的长文"
twitter article-publish post.md --title "草稿标题" --draft

# 列表时间线
twitter list 1539453138322673664
twitter list 1539453138322673664 --cursor "<上一页返回的 nextCursor>"
twitter list 1539453138322673664 --full-text

# 用户（支持 @handle 或纯数字 ID）
twitter user elonmusk
twitter user 44196397
twitter user-posts elonmusk --max 20
twitter user-posts elonmusk --full-text
twitter user-posts elonmusk -o tweets.json
twitter likes elonmusk --max 30           # ⚠️ 仅可查看自己的点赞（2024年6月起平台已私密化）
twitter likes elonmusk --full-text
twitter likes elonmusk -o likes.json
twitter followers elonmusk
twitter following elonmusk

# 写操作
twitter post "你好，世界！"
twitter post "发图" --image photo.jpg              # 带图发推
twitter post "多图" -i a.png -i b.jpg -i c.webp    # 最多 4 张图片
twitter post "发视频" --video clip.mp4             # 带视频发推（最大 512 MB）
twitter post "回复内容" --reply-to 1234567890
twitter reply 1234567890 "回复" -i screenshot.png   # 带图回复
twitter quote 1234567890 "评论" -i chart.png        # 带图引用
twitter post "你好，世界！" --json
twitter delete 1234567890
twitter like 1234567890
twitter like 1234567890 --yaml
twitter unlike 1234567890
twitter retweet 1234567890
twitter unretweet 1234567890
twitter bookmark 1234567890
twitter unbookmark 1234567890
twitter follow elonmusk --json

# 展示、补全与诊断
twitter --time relative feed           # relative | absolute | iso
twitter completion zsh                 # bash | zsh | fish
twitter doctor                         # 检查依赖、配置、认证状态与缓存
twitter doctor --refresh               # 检查环境并刷新 GraphQL queryId 缓存
```

### Python 库调用

```python
from twitter_cli import TwitterClient, get_cookies

cookies = get_cookies()
client = TwitterClient(
    cookies["auth_token"],
    cookies["ct0"],
    cookie_string=cookies.get("cookie_string"),
)
tweets = client.fetch_home_timeline(count=20)
for tweet in tweets:
    print(f"@{tweet.author.screen_name}: {tweet.text[:80]}")
```

### 认证说明

运行 `twitter login --browser`，在 X 官方页面完成登录，再回到终端确认。CLI 会验证可用的浏览器账号并显示用户名，多账号时可用 `twitter whoami` 核对。登录方式以 X 页面为准，CLI 不生成登录二维码。

`twitter login` 先验证已有的网页登录。未配置有效登录时，交互终端可打开浏览器。显式设置的环境变量优先，使用 `--browser` 前请先取消相关设置。验证失败保留原有登录模式。

#### 可选的 X 官方只读授权

在 X 创建公共 Native App，启用 [OAuth 2.0 PKCE](https://docs.x.com/fundamentals/authentication/oauth-2-0/user-access-token)，回调地址填 `http://127.0.0.1:8765/callback`。浏览器和 CLI 需运行在同一台机器上。[X API 可能按量收费](https://docs.x.com/x-api/getting-started/pricing)。

```bash
twitter login --oauth --client-id YOUR_PUBLIC_CLIENT_ID
twitter status --json
twitter feed -t following -n 10
twitter logout
```

也可用 `TWITTER_CLIENT_ID` 设置公开的 Client ID，无需客户端密钥。`--port` 必须和已注册的回调地址一致。默认等待 180 秒，`--timeout` 可设为 1–900 秒。只申请 `tweet.read` 和 `users.read`，支持 `status`、`whoami`、`user`、`user-posts` 和 `feed -t following`。每页可显示 1–100 条，查询用户推文时接口至少请求 5 条。

`~/.twitter-cli/login.json` 记录登录模式，OAuth 模式还会明文保存短期令牌，在 POSIX 系统上仅当前用户可读写。授权到期后需重新授权。遇到授权过期或不支持的命令会直接提示，可主动用 `twitter login --browser` 切回网页登录。

`twitter logout` 清除本地授权并暂停自动登录，不影响浏览器、环境变量及 X 端应用授权。如需在 X 端撤销授权，请在已关联应用设置里操作。

#### 网页登录优先级

1. **完整 Cookie 字符串**：`TWITTER_COOKIE_STRING`（完整 `Cookie:` 请求头，自动解析 `auth_token` + `ct0` 并保留全部会话 Cookie，适合云端/Windows Chrome >=127）
2. **环境变量**：`TWITTER_AUTH_TOKEN` + `TWITTER_CT0`
3. **浏览器提取**（本地推荐）：Arc/Chrome/Edge/Firefox/Brave/Vivaldi/Zen 全量 Cookie 提取

推荐使用浏览器提取方式，会转发所有 Twitter Cookie，并按本机运行环境生成语言和平台请求头；它比仅发送 `auth_token` + `ct0` 更接近普通浏览器流量，但不等于完整浏览器自动化。

**Chrome 多 Profile 支持**：会自动遍历所有 Chrome profile。也可以通过环境变量指定：

```bash
TWITTER_CHROME_PROFILE="Profile 2" twitter feed
```

**自定义 Chromium 目录**：适用于 Chromium、Opera 或自定义数据目录：

```bash
TWITTER_CHROMIUM_USER_DATA_DIR="/path/to/User Data" twitter feed
```

**浏览器优先级**：如果有多个浏览器，可通过 `TWITTER_BROWSER` 指定优先尝试的浏览器：

```bash
TWITTER_BROWSER=chrome twitter feed    # 支持: arc, chrome, edge, firefox, brave, vivaldi, zen
```

**高级 GraphQL 与签名环境变量**：
- `TWITTER_QID_<OPERATION>=<queryId>` — 运行时覆盖指定 GraphQL operation 的 queryId（例如 `TWITTER_QID_HomeTimeline=...`）
- `TWITTER_ALLOW_UNSIGNED=1` — 当写操作（`POST`）无法生成 `x-client-transaction-id` 时默认 fail-closed 拦截以防 226 风控，仅调试时可显式设此变量绕过

**配置文件**：查找顺序为显式路径 → `./config.yaml` → `~/.twitter-cli/config.yaml` → 内置默认配置。可在 `display.time` 设置默认时间格式（`relative` / `absolute` / `iso`），显式 `--max` 可突破默认 `rateLimit.maxCount`（200）直到 10,000 安全上限。结构化输出规范见 [SCHEMA.md](./SCHEMA.md)。

### 代理支持

设置 `TWITTER_PROXY` 环境变量即可：

```bash
export TWITTER_PROXY=http://127.0.0.1:7890
# 或 SOCKS5
export TWITTER_PROXY=socks5://127.0.0.1:1080
```

使用代理可以降低 IP 维度的风控风险。

### 筛选算法

未传 `--max` 时，所有读取命令默认使用 `config.yaml` 里的 `fetch.count`。

rich table 输出默认会截断较长正文；如果需要在列表视图中查看完整正文，可加 `--full-text`。

只有在传入 `--filter` 时才会启用筛选评分；默认不筛选。

评分公式：

```text
score = likes_w * likes
      + retweets_w * retweets
      + replies_w * replies
      + bookmarks_w * bookmarks
      + views_log_w * log10(max(views, 1))
```

模式说明：

- `mode: "topN"`：按分数排序后保留前 `topN` 条
- `mode: "score"`：仅保留 `score >= minScore` 的推文
- `mode: "all"`：按分数排序后全部保留

### 常见问题

- 报错 `No Twitter cookies found`：请先登录 `x.com`，并确认浏览器为 Arc/Chrome/Edge/Firefox/Brave/Vivaldi/Zen 之一（或通过 `TWITTER_CHROMIUM_USER_DATA_DIR` 指定目录），或手动设置 `TWITTER_COOKIE_STRING` / `TWITTER_AUTH_TOKEN` + `TWITTER_CT0`。
- 如需查看浏览器提取细节或环境状态，可加 `-v` 或运行 `twitter doctor`。
- 报错 `Cookie expired or invalid`：Cookie 过期，重新登录后重试。
- 报错 `Unable to get key for cookie decryption`（macOS Keychain 问题）：
  - **SSH 远程登录**：Keychain 默认锁定，需手动解锁：
    ```bash
    security unlock-keychain ~/Library/Keychains/login.keychain-db
    ```
  - **本地终端**：打开 **钥匙串访问** → 搜索 **"\<浏览器\> Safe Storage"** → **访问控制** → 添加你的终端 app → **保存更改**。
  - 或在弹出 Keychain 授权时点击 **"始终允许"**。
- 报错 `Twitter API error 404`：通常是 queryId 轮换，重试即可。

- **Windows 下 pipe/subprocess 无法捕获输出**（AI agent 集成场景）
  - 这是 **ConPTY** 伪终端的问题，不是 twitter-cli 的 bug。Windows Terminal 的 ConPTY 可能拦截有网络延迟的命令的管道输出。
  - **解决方案**：使用 **Git Bash** 并在终端设置中设置 `"windowsEnableConpty": false`。
  - ConPTY 关闭后如用 PowerShell，emoji 可能会报 `UnicodeEncodeError: 'gbk'`。Git Bash 原生支持 UTF-8。
  - 标准 `subprocess.run(capture_output=True)` 和文件重定向 (`> file 2>&1`) 不受此问题影响。



- 结构化错误码通常会区分 `not_authenticated`、`not_found`、`invalid_input`、`rate_limited`、`network_error`、`query_id_error`、`media_upload_error`、`api_error`。

### 使用建议（防封号）

- **使用代理** — 设置 `TWITTER_PROXY`，避免裸 IP 直连
- **控制请求量** — 用 `--max 20` 而不是 `--max 500`
- **避免频繁启动** — 每次启动都会访问 x.com 初始化反检测请求头
- **使用浏览器 Cookie 提取** — 提供完整 Cookie 指纹
- **避免数据中心 IP** — 住宅代理更安全
- Cookie 仅在本地使用，不会被本工具上传

### 输出模式建议

- 默认 rich table 适合终端交互式浏览
- 需要在表格里看完整正文时，使用 `--full-text`
- 需要脚本消费时，优先使用 `--yaml` 或 `--json`
- 需要节省 token 时，使用 `-c` / `--compact`

### 作为 AI Agent Skill 使用

twitter-cli 提供了 [`SKILL.md`](./SKILL.md)，可让 AI Agent 更稳定地调用本工具。

#### [Skills CLI](https://github.com/vercel-labs/skills)（推荐）

```bash
npx skills add jackwener/twitter-cli
```

| 参数 | 说明 |
| --- | --- |
| `-g` | 全局安装（用户级别，跨项目共享） |
| `-a claude-code` | 指定目标 Agent |
| `-y` | 非交互模式 |

#### 手动安装

```bash
mkdir -p .agents/skills
git clone git@github.com:jackwener/twitter-cli.git .agents/skills/twitter-cli
```

#### ~~OpenClaw / ClawHub~~（已过时）

> ⚠️ ClawHub 安装方式已过时，不再支持。请使用上方的 Skills CLI 或手动安装。

### 更多工具

- [bilibili-cli](https://github.com/jackwener/bilibili-cli) — Bilibili 视频、用户、搜索与动态 CLI
- [discord-cli](https://github.com/jackwener/discord-cli) — Discord 本地优先同步、检索与导出 CLI
- [tg-cli](https://github.com/jackwener/tg-cli) — Telegram 本地优先同步、检索与导出 CLI
- [xiaohongshu-cli](https://github.com/jackwener/xiaohongshu-cli) — 小红书笔记与账号工作流 CLI
