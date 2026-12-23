# 生产上线及回滚 PowerShell 命令

以下生产写入命令当前不要执行。先完成审核并得到明确授权。

```powershell
Set-Location D:\Project\python\gongzhonghao-piblisher
$env:PYTHONUTF8 = "1"
$env:PLAYWRIGHT_BROWSERS_PATH = "$env:LOCALAPPDATA\ms-playwright"
```

## 只读核验

```powershell
python -c "from pathlib import Path; p=Path(r'C:\Users\Dream\.publisher\publisher.db'); print(p.stat().st_size)"
# dry-run 不会覆盖已有隔离库
python -m wechat_mp_publisher.cli phase7-migrate
python -m wechat_mp_publisher.cli revenue-daily --dry-run
python -m wechat_mp_publisher.cli finance-probe --headed
python -m wechat_mp_publisher.cli classification-export
```

## 隔离演练

```powershell
python -m wechat_mp_publisher.cli phase7-migrate --apply
python -m wechat_mp_publisher.cli phase7-migrate --verify
$env:PUBLISHER_DB = "D:\Project\python\gongzhonghao-piblisher\.wechat-mp-data\phase7\isolated\publisher.db"
python -m wechat_mp_publisher.cli revenue-backfill --start 2026-12-03 --apply
$env:HTTP_PROXY = "http://127.0.0.1:7897"
$env:HTTPS_PROXY = "http://127.0.0.1:7897"
python -m wechat_mp_publisher.cli revenue-sync --test --create
python -m wechat_mp_publisher.cli phase7-migrate --rollback
```

## 生产上线（授权后）

```powershell
# 1. 备份生产库
Copy-Item C:\Users\Dream\.publisher\publisher.db C:\Users\Dream\.publisher\publisher.db.phase7.bak

# 2. 仅在明确授权后设置开关并迁移
$env:WECHAT_PHASE6_ALLOW_PRODUCTION = "1"
# python -m wechat_mp_publisher.cli phase7-migrate --apply --production

# 3. 回填历史收入到生产库
# $env:PUBLISHER_DB = "C:\Users\Dream\.publisher\publisher.db"
# python -m wechat_mp_publisher.cli revenue-backfill --start 2026-12-03 --apply

# 4. 生产表 15-20 与 08/09 更新需单独授权，当前命令会拒绝
# python -m wechat_mp_publisher.cli revenue-sync --production --create

# 5. 注册收入任务
# powershell -File scripts\register_revenue_task.ps1 -Apply
```

## 回滚

```powershell
# 数据库：用备份覆盖前先确认没有新的生产写入
# Copy-Item C:\Users\Dream\.publisher\publisher.db.phase7.bak C:\Users\Dream\.publisher\publisher.db -Force

# 收入任务
# powershell -File scripts\unregister_revenue_task.ps1 -Apply
```

生产表回滚只删除本次新增的 15 至 20，并恢复 08/09 备份。不得改 00 至 14 的工作表 ID、公式和原链接。

禁止自动切换 incremental 模式。
