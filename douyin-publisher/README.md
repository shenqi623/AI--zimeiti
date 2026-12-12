# douyin-publisher

本机运行的抖音图文定时发布命令行工具：读取内容包 → 校验 → 排期预览 → 用户确认后批量提交 → 作品管理页核对并截图。

基于 Playwright 有头浏览器自动化创作者中心网页（不使用开放平台 API）。

## 环境

- Python 3.10+
- Windows / macOS / Linux

```bash
cd douyin-publisher
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt
# 默认使用本机 Google Chrome（config.yaml: browser_channel=chrome），无需再装 Playwright Chromium
# 默认不走系统代理（config.yaml: no_proxy=true）：启动时清代理环境变量，Chrome 加 --no-proxy-server
```

## 快速开始

```bash
# 1. 扫码登录（登录态保存在 browser_data/<账号>/，会打开本机 Chrome）
python -m douyin_publisher login --account deve

# 2. 检查登录
python -m douyin_publisher check --account deve

# 3. 预览当天内容包与排期（示例仅有 p1）
python -m douyin_publisher preview --date 2026-12-12 --posts p1

# 4. 发布：终端输入「确认」后提交；或用 preview 给出的 token
python -m douyin_publisher publish --date 2026-12-12 --posts p1
python -m douyin_publisher publish --date 2026-12-12 --posts p1 --confirm-token <token>

# 调试选择器：只填写不点发布
python -m douyin_publisher publish --date 2026-12-12 --posts p1 --dry-run

# 5. 仅核对作品管理页
python -m douyin_publisher verify --date 2026-12-12 --posts p1

# 6. 作品定时上线后自动评论（publish 成功后会注册 Windows 计划任务；也可手动）
python -m douyin_publisher comment --date 2026-12-12 --posts p1
python -m douyin_publisher comment --date 2026-12-12 --posts p1 --wait
python -m douyin_publisher comment --date 2026-12-12 --posts p1 --force
```

发布成功后默认会：在 `scheduled_at + 10 分钟` 发一条固定引流评论，并尝试注册 Windows 一次性任务 `douyin-comment-<日期>-<篇目>`。评论文案在 `config.yaml` → `auto_comment.text`。

默认按日期目录下 `p1`…`p5` 五篇处理；缺篇会报错。可用 `--posts p1,p2` 指定子集。

## 内容包格式

```
content/YYYY-MM-DD/p1/
  title.txt
  body.txt          # 最后一行为 #话题（空格分隔）
  01.png …          # 按 manifest.images 顺序上传；跳过 contact.png
  manifest.json
```

详见 `抖音图文自动发布-需求文档.md`。仓库已附带示例：`content/2026-12-12/p1/`。

## 排期规则

- 定时须在 **当前时间 + 2 小时 + 安全余量（默认 5 分钟）** 至 **14 天内**
- 无 `scheduled_at` 时：第一篇取「就绪时间」与「最早可定时」的较晚者，之后每隔 **88 分钟**
- `--use-default-slots`：在条件允许时使用 9:00 / 10:28 / 11:56 / 13:24 / 14:52

## 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 成功 |
| 1 | 校验失败 |
| 2 | 登录失效 |
| 3 | 提交/核对失败 |
| 4 | 用户取消确认 |

## 测试

```bash
pytest -q
```

## 注意

- 有头模式运行，首次需手动扫码；遇到滑块/验证码请在浏览器内完成
- 不保存密码；不自动删除重复作品
- 选择器集中在 `douyin_publisher/selectors.py`，页面改版时优先改这里
