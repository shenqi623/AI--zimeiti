# AI 自媒体发布工具集

本仓库汇总多平台自媒体**自动化发布**工具：抖音 / 小红书 / 今日头条（含百家号）/ 微信公众号。多数基于本机浏览器（Playwright）操作创作者后台；公众号与百家号走官方 API。

> 远程仓库：[github.com/shenqi623/AI--zimeiti](https://github.com/shenqi623/AI--zimeiti)

## 仓库结构

| 目录 | 平台 | 方式 | 说明 |
|------|------|------|------|
| [`douyin-publisher/`](./douyin-publisher/) | 抖音 | Playwright + 本机 Chrome | 图文定时发布、核对、延时自评 |
| [`xiaohongshu-publisher/`](./xiaohongshu-publisher/) | 小红书 | Playwright | 图文笔记定时发布、核对、延时自评 |
| [`toutiao-publisher/`](./toutiao-publisher/) | 今日头条 + 百家号 | Chrome 后台 + 百家号 API | 长文 / 微头条；满 72h 可发百家号 |
| [`gongzhonghao-piblisher/`](./gongzhonghao-piblisher/) | 微信公众号 | 官方 API | 图文 / 贴图草稿写入（强制直连） |
| [`自动化测试/`](./自动化测试/) | 辅助脚本 | Playwright | 例如 Outlook 注册辅助等 |

各子项目有独立 `README.md`，安装与命令以子目录文档为准。

## 环境要求

- Python **3.10+**
- Windows / macOS / Linux（部分「计划任务 / 有头浏览器」能力在 Windows 上最完整）
- 抖音 / 头条：建议已安装本机 **Google Chrome**
- 小红书等：按子项目说明安装 Playwright 浏览器

## 快速入口

进入对应目录后安装依赖，再按该目录 README 操作。示意：

```powershell
# 抖音
cd douyin-publisher
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt

# 小红书
cd ..\xiaohongshu-publisher
pip install -r requirements.txt
playwright install chromium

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
python -m douyin_publisher login|check|preview|publish|verify|comment

# 小红书
python -m xhs_publisher login|check|preview|publish|verify|comment

# 头条
toutiao …（见 toutiao-publisher/README.md）

# 公众号
wechat-mp doctor|inspect|draft
```

## 内容与排期（抖音 / 小红书）

按日期组织内容包，默认一天多篇（如 `p1`…`p5`）。**`content/` 仅本机使用，已加入 `.gitignore`，不同步到 GitHub。**

```text
content/YYYY-MM-DD/p1/
  title.txt
  body.txt          # 末行常为 #话题
  01.png …
  manifest.json
```

典型流程：**登录 → 预览排期 → 确认后发布 → 作品页核对 →（可选）上线后自动评论**。

头条、公众号的素材目录约定不同，见各自 README。

## 安全与本地数据（请勿提交）

以下内容包含登录态、Cookie 或密钥，已在根目录与各子项目 `.gitignore` 中忽略：

- `.env`、含真实密钥的本地配置
- `browser_data/`、`.toutiao-data/`、`.wechat-mp-data/`
- `state/`、`logs/`、`screenshots/`、`reports/`、`.venv/`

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
