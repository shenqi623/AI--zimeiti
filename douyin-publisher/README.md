# douyin-publisher

本机运行的抖音图文定时发布工具：读取内容包 → 校验 → 排期预览 → 确认后批量提交 → 作品管理页核对；并可每日采集创作者数据到本地 JSON，发给 Grok 复盘。

基于 Playwright 有头浏览器自动化创作者中心（不使用开放平台 API）。登录态、发布与采集共用同一账号目录。

## 环境

- Python 3.10+
- Windows（计划任务 / 自动评论依赖 Windows；macOS/Linux 可手动跑命令）

```bash
cd douyin-publisher
python -m venv .venv
# Windows:
.venv\Scripts\activate

pip install -r requirements.txt
# 默认使用本机 Google Chrome（browser_channel=chrome）
# 默认不走代理（no_proxy=true）：清环境变量 + Chrome --no-proxy-server
```

## 快速开始

```bash
# 1. 扫码登录（登录态：browser_data/<账号>/）
python -m douyin_publisher login --account deve

# 2. 检查登录
python -m douyin_publisher check --account deve

# 3. 预览当天内容包与排期
python -m douyin_publisher preview --date 2026-12-21 --posts p1

# 4. 发布：终端输入「确认」；或用 preview 给出的 token
python -m douyin_publisher publish --date 2026-12-21 --posts p1
python -m douyin_publisher publish --date 2026-12-21 --posts p1 --confirm-token <token>

# 调试：只填写不点发布
python -m douyin_publisher publish --date 2026-12-21 --posts p1 --dry-run

# 5. 核对作品管理页
python -m douyin_publisher verify --date 2026-12-21 --posts p1

# 6. 自动评论（当前 config 默认关闭；可手动）
python -m douyin_publisher comment --date 2026-12-21 --posts p1
python -m douyin_publisher comment --date 2026-12-21 --posts p1 --wait
python -m douyin_publisher comment --date 2026-12-21 --posts p1 --force

# 7. 采集创作者数据 → stats/（发给 Grok；勿与 publish 并行）
python -m douyin_publisher stats --date today
python -m douyin_publisher stats --date 2026-12-21

# 8. 每日 12:10 自动采集（Windows 计划任务；需本机保持登录）
python -m douyin_publisher stats-schedule install
python -m douyin_publisher stats-schedule status
python -m douyin_publisher stats-schedule remove
```

默认按日期目录下 `p1`…`p5` 五篇处理；缺篇会报错。可用 `--posts p1,p2` 指定子集。

## 目录说明

| 目录 / 文件 | 用途 |
| --- | --- |
| `content/YYYY-MM-DD/pN/` | 内容包（标题、正文、图片、manifest） |
| `browser_data/<账号>/` | Chrome 持久登录态（publish / stats / comment 共用） |
| `state/YYYY-MM-DD.json` | **发布批次状态**（是否已提交、作品 ID、评论计划等，用于幂等） |
| `stats/douyin-stats-YYYY-MM-DD.json` | **数据中心采集结果**（发给 Grok 复盘） |
| `stats/schema.example.json` | 采集 JSON 字段样例（非真实数据） |
| `logs/` | 运行日志；每日采集日志 `stats-daily.log` |
| `reports/` | 预览 / 结果报告 |
| `screenshots/` | 核对与出错截图 |
| `config.yaml` | 账号、排期、代理、评论、采集计划等 |

`state/` 与 `stats/` 不是一回事：前者是发布进度，后者是账号运营数据快照。

## 数据采集体验（方式 B）

1. 需已 `login`；与发布共用登录态，**不要**与 `publish` 同时跑。
2. 同样遵守 `no_proxy`（含每日计划任务脚本内清代理）。
3. 默认每天 **12:10** 自动采集（创作者后台约 12:00 更新数据）。
4. 产出：`stats/douyin-stats-YYYY-MM-DD.json`，发到 Grok 聊天即可复盘。
5. 详见 `stats/README.md`。

```bash
python -m douyin_publisher stats-schedule install   # 注册/刷新计划任务
```

## 自动评论

`config.yaml` → `auto_comment.enabled` 当前为 **false**（关闭）。

若开启：发布成功后会在 `scheduled_at + delay_minutes_after_publish` 发引流评论，并可注册 Windows 一次性任务。评论文案见 `auto_comment.text`。

## 内容包格式

```
content/YYYY-MM-DD/p1/
  title.txt
  body.txt          # 最后一行为 #话题（空格分隔）
  01.png …          # 按 manifest.images 顺序上传；跳过 contact.png
  manifest.json
```

详见 `抖音图文自动发布-需求文档.md`。`content/` 仅本机使用，不同步到 GitHub。发布结果会写入仓库根目录 `publisher_store` 任务账本，可供 `python main.py status` 与 Folio 工作台查询。

## 排期规则

- 定时须在 **当前时间 + 2 小时 + 安全余量（默认 5 分钟）** 至 **14 天内**
- 无 `scheduled_at` 时：第一篇取「就绪时间」与「最早可定时」的较晚者，之后每隔 **88 分钟**
- `--use-default-slots`：在条件允许时使用 9:00 / 10:28 / 11:56 / 13:24 / 14:52
- 看到排期后请尽快输入「确认」。提交前只复核平台「2 小时后」下限；若已不足，程序会停止并要求重新 `publish`（按当前时间重算）

## 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 成功 |
| 1 | 校验失败 |
| 2 | 登录失效 |
| 3 | 提交 / 核对 / 采集失败 |
| 4 | 用户取消确认 |

## 测试

```bash
pytest -q
```

## 注意

- 有头模式；首次需扫码；遇到滑块/验证码请在浏览器内完成
- 不保存密码；不自动删除重复作品
- 发布与采集共用 `browser_data`，请串行，勿并行
- 选择器集中在 `douyin_publisher/selectors.py`，页面改版时优先改这里
