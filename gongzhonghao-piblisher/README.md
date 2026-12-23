# wechat-mp-publisher

用**微信公众号官方 API** 把图文写入草稿箱。HTTP 请求**强制直连**，不走系统代理 / Clash，避免 IP 白名单对不上。

## 能力

- 获取 `access_token`（`stable_token`）
- **文章版** → 图文草稿 `news`（封面 + 正文图 + HTML）
- **贴图版** → 图片消息草稿 `newspic`（多图 + 纯文本）
- **已发表列表 / 每日作品数据**（需**认证**账号）→ 本地 `publisher.db`
- **个人主体**：扫码登录公众平台，真实点击「下载数据明细」抓数并入库
- HTTP **强制直连**，不走系统代理 / Clash

**不做：** API 无法声明原创；原创需在公众平台后台手动开启。

## 准备

1. 公众平台 → 开发 → 基本配置：拿到 AppID / AppSecret  
2. 把本机**直连公网 IP**加入 IP 白名单（开代理时出口会变）  
3. 复制环境变量：

```bash
copy .env.example .env
```

编辑 `.env`：

```env
WECHAT_APP_ID=wx...
WECHAT_APP_SECRET=...
```

## 安装

```bash
cd D:\Project\python\gongzhonghao-piblisher
python -m pip install -e .
# 个人号后台抓数（可选）
python -m pip install -e ".[browser]"
playwright install chromium
```

## 使用

```bash
# 检查直连 IP + token + 草稿权限
wechat-mp doctor

# 解析素材包（文章+贴图）——路径可带引号，也可不带
wechat-mp inspect "C:\path\to\素材包"
wechat-mp inspect C:\path\to\含空格的素材包

# 仅前置校验（图注/标题/图片等；加 --api 再查白名单与 token）
wechat-mp validate "C:\path\to\素材包"
wechat-mp validate "C:\path\to\素材包" --api

# 默认：先校验再创建草稿（文章版 + 贴图版）
wechat-mp draft "C:\path\to\素材包"
wechat-mp draft C:\path\to\含空格的素材包

# 只要其中一个
wechat-mp draft "C:\path\to\素材包" --mode article
wechat-mp draft "C:\path\to\素材包" --mode tietu

# 已发表列表（article_id；需认证）
wechat-mp published
wechat-mp published -n 50 --json

# 每日作品详细数据（默认昨天；建议每天 8 点后；需认证）
wechat-mp stats-pull
wechat-mp stats-pull --date 2025-12-16
wechat-mp stats-pull --date yesterday --scan-days 30

# —— 个人主体：后台点击下载 ——
wechat-mp login
wechat-mp stats-scrape --days 30
wechat-mp stats-scrape --mode account
wechat-mp stats-scrape --mode articles --days 30
wechat-mp stats-scrape --mode fans
wechat-mp import "D:\path\to\数据明细.xls" "D:\path\to\tendency.xls" "D:\path\to\user_analysis.xls"

# —— 发表记录元数据（send_time / 平台身份）——
wechat-mp publish-meta --days 50

# —— Google Sheets 同步（任务书 01–05、10）——
wechat-mp doctor --sheets
wechat-mp capability
wechat-mp sheets-repair-types
wechat-mp sheets-repair-formulas --rows 200
wechat-mp sync --dry-run
wechat-mp sync
wechat-mp verify
wechat-mp backfill path1.xls path2.xls
wechat-mp retry
```

### 个人号抓数说明

个人主体无法调用官方图文统计 API（`48001`）。改用浏览器：

1. `wechat-mp login`：有头窗口扫码，登录态保存在 `.wechat-mp-data/browser/`
2. `wechat-mp stats-scrape`：**微信采集强制直连**（不走 Clash）
   - 账号流量：内容分析 → **下载数据明细**
   - 文章详情：从 **发表记录** 翻页收集「已发表」条目（真实点击，禁 URL 拼接），打开单篇分析页下载明细（`--days` 控制回溯；同日已下过的标题会跳过）
   - 用户分析：点击 **下载表格**（粉丝日报）
3. `wechat-mp publish-meta`：采集 `send_time` 与平台身份
4. 文件落在 `.wechat-mp-data/downloads/`，并由 `import` / `sync` 写入 `mp_*` 与 Google Sheets

建议计划任务（北京时间）：

| 时间 | 命令 |
|------|------|
| 09:00 | `scripts/daily_scrape_sync.ps1`：先直连采集，再开本地代理 `sync` |
| 14:00 | `wechat-mp retry`（失败与缺失日） |
| 22:00 | 可选 `stats-scrape --mode articles --days 2` |

登录过期时重新 `login`。无法获取的指标见 [docs/CAPABILITY.md](docs/CAPABILITY.md)，**禁止用虚构数据填充**。

### 作品内容

日常采集只核作品身份、阅读和互动指标。历史库和 01 表里已有的 `format` 保留原值，导入、同步和采集备注都不再判定或催补体裁。

### Google Sheets

`.env`：

```env
SPREADSHEET_ID=your_spreadsheet_id
GOOGLE_SERVICE_ACCOUNT_JSON=D:\path\to\service-account.json
```

把服务账号邮箱共享为表格**编辑者**。只写入 01–06 / 10–11 输入页（06/11 无可靠数据时不同步）；禁止写 00/07/08/09/12。

- **采集直连 / 同步走代理**：国内访问 Google 通常需要本地代理（如 Clash `7897`）；`daily_scrape_sync.ps1` 已分离两阶段环境变量。  
- **数值**：Sheets 以 RAW number 写入；历史字符串可用 `sheets-repair-types` 纠正。  
- **分析页公式**：07/12 使用 `INDEX+ROW` 对齐源表，避免删行产生 `#REF!`；损坏时运行 `sheets-repair-formulas`。源表清理优先清空单元格，勿物理删行。  
- **快照↔渠道校验**：按 `work_id`、仅 `channel=全部`、`stat_date≤快照截止日期`；跨日 UV 差异只作线索，禁止按合计差自动覆盖快照。
### 作品数据与 ID 对照

| ID | 来源 | 用途 |
|----|------|------|
| 草稿 `media_id` | `draft/add` | 草稿箱 |
| 发表 `article_id` | `freepublish/batchget` | 已发表列表 |
| 统计 `msgid` | 发布返回的 `msg_data_id` + 序号，或统计接口回填 | 阅读/分享/详细数据 |

- 新图文统计数据自 **2025-11-01** 起；请于每天 **08:00 后**拉 **昨天（T-1）**。
- `stats-pull` 会写本地库表：`wechat_published_articles`、`wechat_article_daily_stats`、`wechat_article_detail_snapshots`、`wechat_biz_daily_summary`（库路径见环境变量 `PUBLISHER_DB`，默认仓库 `data/publisher.db`）。
- 未认证账号调用发布/统计接口会 **48001**；`wechat-mp doctor` 会探测是否可用。

Windows 计划任务示例（每天 8:30 拉昨天数据）：

```powershell
# 操作: 启动程序
# 程序: python
# 参数: -m wechat_mp_publisher stats-pull --date yesterday
# 起始于: D:\Project\python\gongzhonghao-piblisher
```

文章版封面同时兼容两套结构：

- 旧：`文章版/横版封面.jpg`（图片与稿同级）
- 新：`文章版/封面与配图/封面横版.jpg`

### 文章目录约定（你的素材包）

外层解压目录或内层素材目录都可以传，工具会自动找到 `文章版`：

```text
P007-19 xxx-20261208T.../          ← 外层（解压包）也可
└── P007-19 xxx/                   ← 内层素材包也可
    ├── 文章版/                    ← 图文 news
    │   ├── 文章稿.md
    │   ├── 横版封面.jpg           ← 优先
    │   ├── 方版封面.jpg
    │   ├── 正文图01.jpg ...
    │   └── 文章复制页.html        ← 忽略
    ├── 贴图版/                    ← 图片消息 newspic
    │   ├── 贴图稿.md
    │   ├── 贴图原图/贴图01.jpg ...
    │   └── 贴图复制页.html        ← 忽略
    ├── 资料来源.md
    └── 配图需求单.md
```

## 说明

- 草稿创建成功后，到 [公众平台草稿箱](https://mp.weixin.qq.com) 核对封面与正文  
- 需要原创时：在后台打开该草稿 → 声明原创 → 再发布  
- `.env`、`.wechat-mp-data/` 已在 `.gitignore`，勿提交密钥

## 公众号增量采集

新增可选命令 `wechat-mp stats-daily --mode incremental --dry-run --trend <报表路径>`。原定时任务默认不变。参见[增量采集、影子验收和回滚说明](docs/增量采集.md)及[配置示例](collection.example.json)。

## 流量主收入

作品采集与收入采集分开。收入任务失败不影响 09:00 作品采集。默认写隔离库；写生产库需要显式授权。

```bash
wechat-mp revenue-discover
wechat-mp revenue-daily --days 1
wechat-mp revenue-daily --days 1 --apply
wechat-mp revenue-backfill --start 2026-12-03
wechat-mp revenue-sync
wechat-mp revenue-verify
wechat-mp revenue-job
wechat-mp finance-probe
```

时间与阈值见 `wechat.revenue.toml`。注册/卸载 Windows 任务：

```powershell
scripts\register_revenue_task.ps1 -Preview
scripts\revenue_daily.ps1 -Preview
scripts\unregister_revenue_task.ps1
```

详见 [收入独立定时任务运行手册](docs/收入独立定时任务运行手册.md)、[流量主收入采集运行手册](docs/流量主收入采集运行手册.md)。`finance-probe` 只读探测结算页，禁止提现或改财务资料。

## 作品分类

```bash
wechat-mp classification-audit
wechat-mp classification-export
wechat-mp classification-import path\to\分类.csv
wechat-mp classification-sync
wechat-mp classification-verify
wechat-mp longtail-analysis
```

分类以人工确认为准，禁止用空值覆盖已填写结果。说明见 [分类同步规则](docs/分类同步规则.md)。

## 其他命令

完整列表以 `wechat-mp --help` 为准。还包括 `work-set`、`google-probe`、`shadow-audit`、`shadow-miss`、`phase6-migrate`、`phase7-migrate`、`phase8-replay`、`config-init`。迁移类命令默认只操作隔离副本。
