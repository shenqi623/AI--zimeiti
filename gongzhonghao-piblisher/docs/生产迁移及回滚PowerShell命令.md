# 生产迁移及回滚 PowerShell 命令

以下生产写入命令当前不要执行。先完成审核并得到明确授权。

```powershell
Set-Location D:\Project\python\gongzhonghao-piblisher
$env:PYTHONUTF8 = "1"
$env:PLAYWRIGHT_BROWSERS_PATH = "$env:LOCALAPPDATA\ms-playwright"
```

Google 访问使用当前 Windows 系统代理，不要写死端口，也不要在采集脚本里残留 `NO_PROXY=*`。

## 只读核验

```powershell
python -c "from pathlib import Path; p=Path(r'C:\Users\Dream\.publisher\publisher.db'); print(p.stat().st_size)"
python -m wechat_mp_publisher.cli phase7-migrate
python -m wechat_mp_publisher.cli google-probe
python -m wechat_mp_publisher.cli revenue-job --kind first
python -m wechat_mp_publisher.cli finance-probe --headed
python -m wechat_mp_publisher.cli classification-export
powershell -File scripts\register_revenue_task.ps1 -Preview
```

当前批次指纹见 `docs/生产迁移批次指纹.json`。生产库大小应为 2912256，指纹 `90bb3ba04ab2c18b13a2af3f6eade38ca308e276a4e5469f8dfe6c936a21e1a7`。

## 隔离演练

```powershell
python -m wechat_mp_publisher.cli phase7-migrate --apply
python -m wechat_mp_publisher.cli phase7-migrate --verify
$env:PUBLISHER_DB = "D:\Project\python\gongzhonghao-piblisher\.wechat-mp-data\phase7\isolated\publisher.db"
python -m wechat_mp_publisher.cli revenue-sync --test
python -m wechat_mp_publisher.cli phase8-replay --day 2026-12-22
```

隔离库新增表已有业务数据时，回滚会拒绝直接删表。需要先确认没有后续业务写入。

## 生产上线（授权后）

```powershell
# 1. 备份
Copy-Item C:\Users\Dream\.publisher\publisher.db C:\Users\Dream\.publisher\publisher.db.phase8.bak
# 生产表备份已导出到 .wechat-mp-data\phase8\backup\prod-sheets.xlsx

# 2. 仅在明确授权后迁移生产库
# $env:WECHAT_PHASE6_ALLOW_PRODUCTION = "1"
# python -m wechat_mp_publisher.cli phase7-migrate --apply --production

# 3. 回填历史收入到生产库
# $env:PUBLISHER_DB = "C:\Users\Dream\.publisher\publisher.db"
# python -m wechat_mp_publisher.cli revenue-backfill --start 2026-12-03 --apply

# 4. 生产表 15-20 与 08/09 更新需单独授权
# python -m wechat_mp_publisher.cli revenue-sync --production --create

# 5. 注册收入任务
# powershell -File scripts\register_revenue_task.ps1 -Apply
```

## 回滚

```powershell
# 数据库：覆盖备份前先确认迁移后没有新的生产写入
# Copy-Item C:\Users\Dream\.publisher\publisher.db.phase8.bak C:\Users\Dream\.publisher\publisher.db -Force

# 收入任务
# powershell -File scripts\unregister_revenue_task.ps1 -Apply
```

生产表回滚只处理本次新增的 15 至 20，并恢复 08/09 备份。00 至 14 的工作表 ID、公式和原链接保持不变。若迁移后已经写入新的真实业务数据，禁止用旧备份直接覆盖。

正式采集模式保持 Shadow。禁止自动切换 incremental。
