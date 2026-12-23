# 日常维护及故障恢复 PowerShell 命令

```powershell
Set-Location D:\Project\python\gongzhonghao-piblisher
$env:PYTHONUTF8 = "1"
$env:PUBLISHER_DB = "C:\Users\Dream\.publisher\publisher.db"
```

Google 访问使用当前系统代理。不要在微信采集命令里残留 `NO_PROXY=*`。

## 只读核验

```powershell
python -c "from pathlib import Path; p=Path(r'C:\Users\Dream\.publisher\publisher.db'); print(p.stat().st_size)"
python -m wechat_mp_publisher.cli phase7-migrate --verify --production
python -m wechat_mp_publisher.cli revenue-verify
python -m wechat_mp_publisher.cli classification-verify
python -m wechat_mp_publisher.cli google-probe
Get-ScheduledTask -TaskName "wechat-mp-daily-scrape-sync","wechat-mp-revenue-daily"
Get-ScheduledTaskInfo -TaskName "wechat-mp-revenue-daily"
```

`--verify --production` 当前实现仍要求生产开关。只读查看库文件不必打开开关。

## 手工补采

```powershell
$env:WECHAT_PHASE6_ALLOW_PRODUCTION = "1"
python -m wechat_mp_publisher.cli revenue-job --kind retry_pending --apply
python -m wechat_mp_publisher.cli revenue-sync --production
```

## 任务维护

```powershell
# 预览
powershell -File scripts\register_revenue_task.ps1 -Preview

# 暂停 / 恢复
Disable-ScheduledTask -TaskName "wechat-mp-revenue-daily"
Enable-ScheduledTask -TaskName "wechat-mp-revenue-daily"

# 卸载收入任务，不影响 09:00
$env:WECHAT_PHASE6_ALLOW_PRODUCTION = "1"
powershell -File scripts\unregister_revenue_task.ps1 -Apply
```

不要停用或改时 `wechat-mp-daily-scrape-sync`。

## 故障恢复

1. 查看 `.wechat-mp-data\logs\revenue_*.log` 和 `.wechat-mp-data\phase7\revenue-job-last.json`。
2. 若迁移中断，先 `phase7-migrate --resume --production`，不要直接覆盖数据库。
3. 若生产表 15 至 20 同步失败，修复后重新 `revenue-sync --production`。重复同步按唯一键更新，不新增重复行。
4. 回滚前核验当前库指纹。上线后指纹已不是迁移前的 `90bb3ba0...e1a7`。若 09:00 已写入新业务数据，禁止用旧备份覆盖。

正式采集模式保持 Shadow。禁止自动切换 incremental。
