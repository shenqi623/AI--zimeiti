# xhs-publisher

本机运行的小红书**图文笔记**定时发布工具：读取内容包 → 校验 → 排期预览 → 人工确认 → Playwright 有头浏览器批量提交 → 笔记管理页核对并截图。

不使用小红书开放平台 API（发布能力尚未对个人账号开放），也不保存账号密码。

## 环境

- Python 3.10+
- Windows / macOS / Linux

```bash
pip install -r requirements.txt
playwright install chromium
```

## 快速开始

```bash
# 首次登录（有头窗口，扫码）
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

# 笔记公开后，对自己的笔记发引导评论（文案见 config.yaml auto_comment）
python -m xhs_publisher comment --date 2026-12-12

# 按公开时间注册/取消本机评论定时任务（publish 成功后也会自动注册）
python -m xhs_publisher schedule-comments --date 2026-12-12
python -m xhs_publisher unschedule-comments --date 2026-12-12
```

## 内容包目录

```
content/<YYYY-MM-DD>/p1/
  title.txt
  body.txt          # 最后一行为 #话题（空格分隔）
  01.png …          # 封面为第一张；contact.png 永不上传
  manifest.json
```

示例已放在 `content/2026-12-12/p1/`（来自需求文档样例）。完整一天需 `p1`–`p5`。

发布时默认勾选 **「笔记含AI合成内容」** 与 **「原创声明」**（含须知弹窗自动确认）。manifest 里对应 `ai_declaration` / `original_declaration`，均须为 `enabled: true`。

### 自动自评 + 定时任务

`config.yaml` 的 `auto_comment` 默认开启。

- 笔记已是「已发布」：提交后立刻评论
- 笔记是「定时发布」：自动注册 **Windows 任务计划**，在「公开时间 + `delay_minutes_after_go_live`（默认 5 分钟）」执行评论
- 任务名形如 `xhs-comment-2026-12-13-p1`；也可手动：`schedule-comments` / `unschedule-comments`
- **到点时电脑需已开机且已登录桌面**（有头浏览器需要交互会话）
- 首次评论前，建议同一浏览器再打开一次 [www.xiaohongshu.com](https://www.xiaohongshu.com) 确保前台已登录
- 改文案：编辑 `auto_comment.text`

## 排期规则

- 相邻篇默认间隔 **88 分钟**
- 定时须 ≥ 当前时间 + 60 分钟 + 安全余量（默认 5 分钟），且 ≤ 14 天
- `--use-default-slots`：在条件允许时使用 9:00 / 10:28 / 11:56 / 13:24 / 14:52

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

- 同一账号不要在其他网页端同时登录，否则会被踢出
- 遇到滑块/验证码时在浏览器窗口手动完成
- 选择器集中在 `xhs_publisher/selectors.py`，页面改版时优先改这里
