# AI 自媒体发布工具集

本仓库汇总多平台自媒体**自动化发布**工具：抖音 / 今日头条（含百家号）/ 微信公众号，以及夸克网盘上传工具 `quark-uploader` 和已停用的小红书归档。多数基于本机浏览器（Playwright）操作创作者后台；公众号与百家号走官方 API。

> 远程仓库：[github.com/shenqi623/AI--zimeiti](https://github.com/shenqi623/AI--zimeiti)

> [第三阶段 Cursor 需求单](docs/PHASE-3-CURSOR.md) · 小红书已停用，历史记录仅供查询。下文提及的小红书安装和操作示例仅作归档。

## Folio 本地发布工作台

英文 Web 工作台，读取同一套 `publisher_store` 任务账本。界面文案为英文，中文稿件原样保留。默认 `FOLIO_SAFE_MODE=1`，开发/联调不会向真实平台发布或评论。

```powershell
scripts\start-folio.bat
# 浏览器打开 http://127.0.0.1:8787/
scripts\stop-folio.bat
```

详情见 [`dashboard/README.md`](dashboard/README.md)。相关测试：

```powershell
python -m pytest dashboard/api/tests -q
```

## 统一任务管理

在仓库根目录运行。抖音、头条、公众号仍可在子目录单独启动，请保留根目录的 `publisher_store`。小红书已停用。统一入口优先使用各子目录的 `.venv`，没有时使用当前 Python。传给 `run` 的相对路径从工具子目录解析。首次使用请按下方步骤安装各工具依赖。

```powershell
python main.py doctor
python main.py sync
python main.py status
python main.py status --comments
python main.py status --platform douyin --status needs_manual_check --json
python main.py history 12
python main.py run douyin preview --date 2026-12-14
python main.py run toutiao --help
python main.py run wechat --help
```

- `doctor` 只检查数据库和命令入口，不登录、不联网检查平台。`sync` 将抖音默认 state 目录中的日期 JSON 导入索引，可重复执行。统一入口 `run` 仅接受 `douyin` / `toutiao` / `wechat`。
- `data/publisher.db` 存放任务、状态历史和草稿 ID，已加入 Git 忽略。可设置绝对路径环境变量 `PUBLISHER_DB`，请让各命令和计划任务使用同一文件。独立安装的 wheel 默认使用用户目录下的 `.publisher/publisher.db`。备份时暂停任务，同时保留数据库、原状态文件和素材。
- `status` 的平台名包括 `douyin`、`toutiao`、`weitoutiao`、`baijiahao`、`wechat_article`、`wechat_tietu`。历史 `xhs` 记录仍可查询，但不可再发布或核对写入。状态反映本地记录，`submitted` 只表示已受理或已提交。公众号的 `submitted` 表示已创建草稿。
- 抖音继续保留按账号、日期隔离的 JSON。原日期文件按其中记录的账号读取。文件缺失时可从数据库恢复篇目。
- 抖音当前默认关闭自动评论。抖音 `publish --dry-run` 可打开浏览器、填写页面并生成本地报告，不执行正式提交。平台仍可能自动保存编辑内容。
- 抖音另提供 `stats` / `stats-schedule` 采集创作者数据；公众号另提供草稿之外的抓数、Sheets 与收入命令。详见各子项目 README。

### 提交异常后的核对

1. 遇到 `needs_manual_check` 时先查平台后台。抖音还可以用 `python main.py verify 12` 核对单篇。这里的 12 为示例，请换成实际任务 ID。
2. 确认已提交，运行 `python main.py resolve 12 submitted --confirmed`。公众号还需加 `--remote-id 实际草稿media_id`。仅在确认平台没有收到内容后，才运行 `python main.py resolve 12 failed --confirmed`。
3. 抖音用 `python main.py retry 12` 重试已确认失败的单篇，保留原发布确认步骤。使用自定义素材路径时加 `--content-root`。其他平台重新运行原命令，公众号会按账号和内容复用创建成功的草稿。两种草稿只完成一种且另一种报错时，命令返回非零退出码。
4. 头条提交后，待文章实际公开，再运行 `python main.py run toutiao mark "文章包绝对路径" --published-at "2026-12-14T10:00:00+08:00"`。替换为实际时间，省略时间则从确认时刻起算。旧版自动提交时间同样需要确认。百家号的 `--force` 只跳过等待时间，已有提交记录仍会拦截。

### 本地测试

安装四个项目依赖和 pytest 后，在根目录执行 `python -m pytest -q`。测试使用临时数据库和模拟平台调用。

## 仓库结构

| 目录 | 平台 | 方式 | 说明 |
|------|------|------|------|
| [`dashboard/`](./dashboard/) | Folio 工作台 | FastAPI + React | 英文 Web 界面；默认安全模式 |
| [`publisher_store/`](./publisher_store/) | 共用账本 | SQLite | 任务、事件、防重复提交 |
| [`douyin-publisher/`](./douyin-publisher/) | 抖音 | Playwright + 本机 Chrome | 图文定时发布、核对、创作者数据采集 |
| [`xiaohongshu-publisher/`](./xiaohongshu-publisher/) | 小红书（已停用） | — | 命令入口直接拒绝；历史只读 |
| [`toutiao-publisher/`](./toutiao-publisher/) | 今日头条 + 百家号 | Chrome 后台 + 百家号 API | 长文 / 微头条；满 72h 可发百家号 |
| [`gongzhonghao-piblisher/`](./gongzhonghao-piblisher/) | 微信公众号 | 官方 API + 后台抓数 | 草稿、作品数据、Sheets、流量主收入 |
| [`quark-uploader/`](./quark-uploader/) | 夸克网盘 | Chrome 登录 + 网盘接口 | 批量上传素材、生成分享链接、同步表格 |
| [`自动化测试/`](./自动化测试/) | 辅助脚本 | Playwright | 例如 Outlook 注册辅助等 |

各子项目有独立 `README.md`，安装与命令以子目录文档为准。

## 环境要求

- Python **3.10+**
- Windows / macOS / Linux（部分「计划任务 / 有头浏览器」能力在 Windows 上最完整）
- 抖音 / 头条：建议已安装本机 **Google Chrome**
- 公众号个人号抓数：按子项目说明安装 Playwright 浏览器

## 快速入口

进入对应目录后安装依赖，再按该目录 README 操作。示意：

```powershell
# 抖音
cd douyin-publisher
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt

# 今日头条 / 百家号
cd ..\toutiao-publisher
pip install -e .
playwright install chrome

# 微信公众号草稿
cd ..\gongzhonghao-piblisher
pip install -e .
copy .env.example .env   # 填写 AppID / AppSecret
```

### 常用命令（摘要）

```text
# 抖音
python -m douyin_publisher login|check|preview|publish|verify|comment|stats|stats-schedule

# 头条
toutiao …（见 toutiao-publisher/README.md）

# 公众号
wechat-mp doctor|inspect|validate|draft|login|stats-scrape|sync

# 夸克网盘
python quark-uploader/batch.py --login
python quark-uploader/batch.py "D:\素材\壁纸批次" --apply --type wallpaper
```

小红书命令已停用，运行 `python -m xhs_publisher` 会直接退出。

## 内容与排期（抖音）

按日期组织内容包，默认一天多篇（如 `p1`…`p5`）。**`content/` 仅本机使用，已加入 `.gitignore`，不同步到 GitHub。**

```text
content/YYYY-MM-DD/p1/
  title.txt
  body.txt          # 末行常为 #话题
  01.png …
  manifest.json
```

典型流程：**登录 → 预览排期 → 确认后发布 → 作品页核对**。抖音自动评论当前默认关闭。

头条、公众号的素材目录约定不同，见各自 README。

## 安全与本地数据（请勿提交）

以下内容包含登录态、Cookie 或密钥，已在根目录与各子项目 `.gitignore` 中忽略：

- `.env`、含真实密钥的本地配置、Google 服务账号 JSON
- `browser_data/`、`.toutiao-data/`、`.wechat-mp-data/`
- `quark-uploader/.local/`（夸克登录态、分享链接、提取码）
- `state/`、`logs/`、`screenshots/`、`reports/`、`.venv/`
- `data/publisher.db`、`douyin-publisher/stats/douyin-stats-*.json`

公众号：密钥放在 `gongzhonghao-piblisher/.env`，勿写入 `wechat.config.toml`。  
百家号：`app_id` / `app_token` 填在本地配置中，提交前确认凭证为空或未跟踪敏感文件。

## 相关独立仓库（可选）

部分子项目也曾单独托管，可与本 monorepo 对照：

- 头条：https://github.com/shenqi623/GPT--jinritoutiao
- 公众号：https://github.com/shenqi623/gpt-vxapi-draft

## 许可与声明

- 各子目录可能自带 `LICENSE`；未单独声明时请按仓库用途自行约定。
- 自动化发布需遵守各平台用户协议与运营规范；扫码登录态仅保存在本机。
- 本工具集面向个人/团队运营提效，请合理控制频率，避免违规操作。
