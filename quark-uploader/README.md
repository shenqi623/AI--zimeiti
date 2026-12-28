# quark-uploader

Windows 本机夸克网盘批量上传工具。选定本地素材父目录后，按日期把子文件夹上传到夸克指定目录，生成永久分享链接，并可同步到 Google Sheets。

登录态保存在 `.local/quark.dpapi`（Windows DPAPI），不要提交该目录。分享账本 `links-*.json` 也只留在本机。

需求说明见仓库 [`docs/QUARK-UPLOADER.md`](../docs/QUARK-UPLOADER.md)。

## 准备

- Windows + 本机 Google Chrome
- Python 3.10+
- 依赖：`playwright`、`pywin32`，以及 `.local/vendor` 中的夸克客户端与二维码相关包（本机安装后使用，不入库）

首次登录：

```powershell
cd quark-uploader
python batch.py --login
```

在打开的 Chrome 窗口完成夸克登录，等文件列表出现后再回终端确认。

## 常用命令

```powershell
# 预览：只扫描本地目录并对照远端，不上传
python batch.py "D:\素材\壁纸批次"

# 实际上传、建日期目录、生成分享链接，并同步表格
python batch.py "D:\素材\壁纸批次" --apply --type wallpaper --date 2026-12-28

# 表情包
python batch.py "D:\素材\表情包批次" --apply --type emoji --date 2026-12-28

# 仅预览 / 仅同步表格
python batch.py --sync-preview
python batch.py --sync-only
```

未指定 `--date` 时使用北京时间当天。未指定 `--type` 时按壁纸处理。

## 行为

- 目标路径形如 `/来自：分享/<壁纸|表情包>/<YYYY-MM-DD>/`
- 同名远端目录已存在且本地未改动：复用，不重复上传
- 本地内容变化、中断、远端清单不一致：标记待复核，不覆盖
- 拒绝符号链接、重解析点、隐藏文件和常见密钥文件
- 表格同步读取 `GOOGLE_SERVICE_ACCOUNT_JSON`；失败时退出码 `3`，上传结果仍保留在本地账本

## 测试

```powershell
pytest -q
```

## 安全

勿提交：

- `.local/`（登录态、分享链接、提取码、供应商包）
- `.env`、Google 服务账号 JSON
