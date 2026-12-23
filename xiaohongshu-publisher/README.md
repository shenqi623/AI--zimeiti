# xhs-publisher

> **已停用。** 当前 `python -m xhs_publisher` 会直接退出，提示 `Xiaohongshu is disabled. Historical records are read-only.` 统一入口 `python main.py run` 也不再接受小红书。下文仅保留历史说明，请勿重新启用或接入 Folio。

本目录曾是小红书**图文笔记**定时发布工具：读取内容包 → 校验 → 排期预览 → 人工确认 → Playwright 有头浏览器批量提交 → 笔记管理页核对并截图。

不使用小红书开放平台 API，也不保存账号密码。历史登录态与状态文件若仍留在本机，只作归档，不要再跑发布或评论。

## 环境

- Python 3.10+
- Windows / macOS / Linux

```bash
pip install -r requirements.txt
playwright install chromium
```

## 快速开始

以下命令仅作历史归档。当前入口已停用，执行会立即失败。

```bash
# 首次登录（有头窗口，扫码）——固定 browser_data/<账号>，勿频繁清登录态、勿多开同号
python -m xhs_publisher login --account deve

# 检查登录态
python -m xhs_publisher check --account deve

# 预览当天内容包与排期（不提交）
python -m xhs_publisher preview --date 2026-12-12

# 发布：终端输入「确认」后批量定时提交
python -m xhs_publisher publish --date 2026-12-12

# 或使用 preview 输出的 token 非交互确认
python -m xhs_publisher publish --date 2026-12-12 --confirm-token <token>

# 只核对笔记管理页
python -m xhs_publisher verify --date 2026-12-12

# 手动评论（默认已关闭自动自评；仅在你明确需要时运行）
python -m xhs_publisher comment --date 2026-12-12
```

## 降风险用法（默认已按此配置）

平台提示「疑似脚本」后，工具默认改为**少发、拉开、少自动化**：

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `auto_comment.enabled` | `false` | 停止自动自评与 OS 定时评论任务；自评改偶尔手写、换说法 |
| `schedule_interval_minutes` | `180` | 相邻篇排期约 3 小时，不再 88 分钟密发 |
| `inter_post_delay_min/max` | `3600`–`7200` | 篇与篇操作间隔 1～2 小时 |
| `max_posts_per_run` | `3` | 单次 publish 最多 3 篇 |
| `post_publish_cooldown_seconds` | `180` | 每篇提交+核对后再冷却一会儿 |
| `allow_cdp_publish_click` | `false` | 不走 CDP 强点；点不到时人手点「定时发布」 |
| `warmup_browse_enabled` | `true` | 打开后先在前台逛 45～90s，再进发布页 |
| 浏览器目录 | `browser_data/<账号>` | 固定一台常用环境，勿多开、勿频繁清登录态 |

取消历史评论任务：

```bash
python -m xhs_publisher unschedule-comments --date 2026-12-13
python -m xhs_publisher unschedule-comments --date 2026-12-14
```

以上只是降风险习惯，**不能保证**不被平台风控。

## 内容包目录

```
content/<YYYY-MM-DD>/p1/
  title.txt
  body.txt          # 最后一行为 #话题（空格分隔）
  01.png …          # 封面为第一张；contact.png 永不上传
  manifest.json
```

示例已放在 `content/2026-12-12/p1/`。完整一天若有多篇，请按 `max_posts_per_run` 分次发。

发布时默认勾选 **「笔记含AI合成内容」** 与 **「原创声明」**（含须知弹窗自动确认）。manifest 里对应 `ai_declaration` / `original_declaration`，均须为 `enabled: true`。

### 评论（默认关闭）

`config.yaml` 的 `auto_comment.enabled` 默认为 `false`。需要时再手动 `comment`，并换说法、拉开间隔；勿批量脚本自评。

## 排期规则

- 相邻篇默认间隔 **180 分钟**（`schedule_interval_minutes`）
- 定时须 ≥ 当前时间 + 60 分钟 + 安全余量（默认 5 分钟），且 ≤ 14 天
- `--use-default-slots`：在条件允许时使用 9:00 / 12:00 / 15:00 / 18:00 / 21:00

## 配置

见 `config.yaml`（账号别名、路径、停顿间隔、超时等）。登录态保存在 `browser_data/<account_alias>/`，勿提交到版本库。

默认 **强制不走系统代理**（`use_system_proxy: false`）：启动 Chromium 时加 `--no-proxy-server`，并剥离 `HTTP_PROXY` / `HTTPS_PROXY` 等环境变量。需要代理时在配置里改为 `true`。

## 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 全部成功 |
| 1 | 校验失败 |
| 2 | 登录失效 |
| 3 | 提交或核对失败 |
| 4 | 用户取消确认 |

## 测试

```bash
pytest -q
```

## 注意

- **不要再执行 login / publish / comment。** 入口已关闭。
- 历史 `content/`、`state/`、`browser_data/` 仅本机保留，不同步到 GitHub。
- 选择器与降风险配置仅供查阅，不代表当前可用能力。
