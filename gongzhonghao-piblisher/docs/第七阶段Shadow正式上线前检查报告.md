# 第七阶段Shadow正式上线前检查报告

检查时间：2026-12-24 14:03（UTC+8）。  
本轮未修改 Windows 任务注册，未切换 incremental，未新增 Google Sheets 工作表，未改公众号创作 SOP 和内容权重，未改历史验收结果。

## 1. 收入任务是否实际恢复成功

已恢复成功。

2026-12-24 14:00:01，任务 `wechat-mp-revenue-daily` 实际运行：

- Windows `LastTaskResult=0`
- 日志：`.wechat-mp-data/logs/revenue_20261224_140002.log`
- stdout 记录任务成功和同步结果
- stderr 只有 CLI 启动信息 `[wechat] database=...`，没有被当成失败
- 正式库 `mp_revenue_daily` 写入 2026-12-23 共 4 行，合计 78 分

| 广告位 | 收入 | 状态 |
|---|---:|---|
| 留言区广告 | 9 | 预估 |
| 贴图底部推荐流广告 | 44 | 预估 |
| 公众号文中广告 | 21 | 预估 |
| 文章底部广告 | 4 | 预估 |

平台原始汇总字段仍是 77 分，保存在 `.wechat-mp-data/phase7/revenue-job-2026-12-23-retry_pending.json`。分项合计 78 分与汇总 77 分继续分开保留，没有抹平。

生产表 `15 流量主收入日报` 回读到上述 4 行，收入分别为 9、44、4、21。同步日志为新增 4、更新 0、未变 22。没有新建工作表。同一次同步还更新了既有 `18 结算及提现记录` 1 行，并重写既有 `17 收入与内容分析`。

重复执行：生产库现在 `already_confirmed=true`。跳过条件只看正式库是否已有该日收入，不看状态文件。隔离库此前已验证第二次执行跳过且仍为 4 行。本轮没有再对生产库手工 `--apply`。

09:30 失败记录仍保留：`LastTaskResult` 当时为 1，`revenue_20261224_093002.log` 仍为 0 字节。20:00 尚未到期。

## 2. 隔离状态是否污染生产状态

曾经污染过，现已处理。

12:42 隔离收入测试写的是隔离库，但状态文件写到了生产任务目录：

- `.wechat-mp-data/phase7/revenue-job-last.json`
- `.wechat-mp-data/phase7/revenue-job-2026-12-23-retry_pending.json`

当时生产库 12 月 23 日收入仍是 0 行。14:00 任务实际执行了采集，没有因为状态文件显示成功而跳过。跳过逻辑读取的是 `mp_revenue_daily`，不是 `revenue-job-last.json`。

处理结果：

- 污染证据保存在 `.wechat-mp-data/phase6e/revenue_state_pollution/`
- 生产 `revenue-job-last.json` 先恢复为 12 月 22 日生产成功状态
- 14:00 正式任务随后把它更新为本次真实成功
- 收入状态目录改为可被 `WECHAT_REVENUE_STATE_DIR` 隔离；未设置时仍写生产 phase7
- 隔离状态写入复测没有改动公众号业务表指纹

## 3. 原生产版本与候选版本是否独立

钉住副本已经独立，正式任务还没有切过去。

| 角色 | 版本 | 导入路径 |
|---|---|---|
| PREVIOUS_PIN | `prod_original_20261224` | `.wechat-mp-data/releases/prod_original_20261224/src/wechat_mp_publisher/__init__.py` |
| CURRENT_PIN | `phase6d_candidate_20261224` | `.wechat-mp-data/releases/phase6d_candidate_20261224/src/wechat_mp_publisher/__init__.py` |
| 当前正式任务实际导入 | 工作区 editable | `D:\Project\python\gongzhonghao-piblisher\src\wechat_mp_publisher\__init__.py` |

两个钉住版本的 CheckOnly 都解析到各自目录，数据目录都回到项目 `.wechat-mp-data`，生产库路径仍是 `C:\Users\Dream\.publisher\publisher.db`。

原生产备份还包括：

- 代码与脚本：`.wechat-mp-data/releases/backup_20261224_pre_launch/`
- 任务 XML：`wechat-mp-daily-scrape-sync.xml`、`wechat-mp-revenue-daily.xml`
- 数据库只读备份：`publisher.db`

作品采集脚本和收入脚本目前都由工作区正式任务直接调用，使用的是工作区代码，不是钉住副本。候选入口 `scripts/prod_pinned_daily.ps1` 未注册。

因此：版本副本已经独立，生产运行仍直接依赖开发工作区 editable 代码。

## 4. 是否已经完成真实回滚预演

已完成指针级真实预演，没有改任务注册。

1. 回滚前 `CURRENT_PIN=phase6d_candidate_20261224`
2. 执行 `scripts/prod_rollback_pin.ps1` 后，CURRENT 变为 `prod_original_20261224`
3. CheckOnly 导入路径回到原生产钉住目录
4. 再次执行回滚脚本，CURRENT 回到候选版本，PREVIOUS 回到原生产版本

回滚脚本只改 `CURRENT_PIN.txt` 和 `PREVIOUS_PIN.txt`。正式 09:00 任务动作保持不变。

## 5. 等待出数补采如何运行

原程序会把“发表后第二日上午才可查看数据”记为等待出数，但没有独立的只重试这些作品的入口。现已补上最小能力：

- 命令：`wechat-mp stats-waiting-retry --check-only`
- 脚本：`scripts/waiting_retry.ps1`，默认 CheckOnly
- `--apply` 时只下载上午队列中的 msgid，不下载账号报表和粉丝报表，不改冻结计划
- 上午 `publish_meta.json` 不覆盖
- 台账：`.wechat-mp-data/waiting/2026-12-24/ledger.json`

今日 CheckOnly 读到上午 09:46 记录中的 4 篇等待作品：

- `2247485427_1` 雪豹拿来当围巾，兔狲却拿它当暖脚宝
- `2247485422_1` 同样生活在冰天雪地里，动物是怎么给自己保暖的？
- `2247485412_1` 赛里木湖的冰，竟然被风一片片推上岸
- `2247485410_1` 去赛里木湖看冰推，为什么不能等到最冷时？

这 4 篇上午状态继续保留为等待出数。中午隔离下载证明它们后来可以采集，但不能据此倒推 09:46 已经可采。本轮没有对生产库执行等待出数补采。

建议任务，仅方案，未注册：

- 09:00 主采集，保持现有任务
- 13:00 `scripts/waiting_retry.ps1 -Apply`
- 20:00 `scripts/waiting_retry.ps1 -Apply -Final`

13:00 仍未出数记为暂时等待。20:00 仍未成功才记为最终漏采。已成功下载的作品按当日已下载跳过，不重复下载。

## 6. 下一次 09:00 计划具体执行哪个版本

下一次是 2026-12-25 09:00。

任务仍执行：

`powershell.exe -NoProfile -ExecutionPolicy Bypass -File "d:\Project\python\gongzhonghao-piblisher\scripts\daily_scrape_sync.ps1"`

该脚本默认 `CollectionMode=legacy`，调用 editable 安装的 `wechat-mp.exe`，导入工作区 `src`。  
它执行的是当前开发工作区代码，不是 `phase6d_candidate_20261224`，也不是 `prod_original_20261224`。

收入任务下一次是 2026-12-24 20:00，仍执行工作区 `scripts/revenue_daily.ps1 -Apply`。

## 7. 修改生产任务的精确差异

当前未改。若以后确认切换，差异如下。

作品采集任务 `wechat-mp-daily-scrape-sync`：

- 现在：`powershell.exe -NoProfile -ExecutionPolicy Bypass -File "d:\Project\python\gongzhonghao-piblisher\scripts\daily_scrape_sync.ps1"`
- 候选：先设置钉住目录，再运行候选脚本。可选做法是把任务动作改为  
  `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "D:\Project\python\gongzhonghao-piblisher\scripts\prod_pinned_daily.ps1" -CheckOnly`  
  但这条候选入口目前只做导入检查，不会启动采集。真正切换采集前，需要另确认一条会调用钉住脚本且设置 `WECHAT_PINNED_SRC` 的生产入口。
- 工作目录、09:00 时刻、生产库路径保持不变
- `CollectionMode` 继续保持 `legacy`，不改为 incremental

收入任务 `wechat-mp-revenue-daily`：

- 现在：`powershell.exe -NoProfile -ExecutionPolicy Bypass -File "D:\Project\python\gongzhonghao-piblisher\scripts\revenue_daily.ps1" -Apply`
- 若收入也改为钉住版本，需要让该任务设置 `WECHAT_PINNED_SRC` 为 CURRENT_PIN 的 `src`，或改调用钉住目录中的 `revenue_daily.ps1`
- 09:30、14:00、20:00 三个时刻保持不变

等待出数任务：新增 13:00 和 20:00，当前不注册。

## 8. 新版 Shadow 启动及回滚命令

以下命令只用于确认后的人工操作。本轮没有执行切换。

查看当前钉住版本：

```powershell
Get-Content D:\Project\python\gongzhonghao-piblisher\.wechat-mp-data\releases\CURRENT_PIN.txt
Get-Content D:\Project\python\gongzhonghao-piblisher\.wechat-mp-data\releases\PREVIOUS_PIN.txt
```

CheckOnly 核验候选版本：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\Project\python\gongzhonghao-piblisher\scripts\prod_pinned_daily.ps1 -CheckOnly -Which current
```

回滚到上一钉住版本：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\Project\python\gongzhonghao-piblisher\scripts\prod_rollback_pin.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File D:\Project\python\gongzhonghao-piblisher\scripts\prod_pinned_daily.ps1 -CheckOnly -Which current
```

正式任务回滚仍以已备份 XML 为准，不覆盖生产库。

新版 Shadow 若开始连续 7 个有效日，按 phase6d 口径每日记录：

- 上午冻结候选、等待出数、当日补采成功、当日最终未采
- 昨日真实活跃、自然日阅读覆盖率
- 互动变化及关注变化覆盖率
- 历史作品重新活跃、趋势目录自身遗漏
- D+3、D+7 补充发现效果
- 风险及周期补采命中率、补采预算积压变化
- 实际下载量、文件复用量、实际请求次数、实际执行耗时

继续沿用原七日门槛：连续 7 个有效日、关键任务成功率 100%、关注遗漏 0、阅读增量遗漏率不超过 1%、变化作品遗漏率不超过 5%、平均预计节省至少 50%。暂时等待出数不直接记为最终遗漏。未知指标留空。账号阅读与单篇 UV 合计一致，不能单独证明每篇作品都已覆盖。

12 月 24 日上午冻结计划不能用下午才开放的 4 篇数据改写成上午已覆盖。

## 9. 是否具备正式启用新版 Shadow 的条件

尚不具备正式启用条件。

已经具备的部分：

- 收入任务 14:00 实际恢复成功
- 隔离状态污染已识别并隔离
- 原生产版本和候选版本可以分别导入
- 回滚指针预演成功
- 等待出数队列可以 CheckOnly 列出

尚未具备的部分：

- 正式 09:00 仍执行工作区 editable 代码
- 新版 Shadow 还没有切到钉住候选版本
- 等待出数的 13:00 / 20:00 任务尚未确认注册
- 今日 4 篇上午等待作品还没有在生产库完成补采
- 正式模式仍是 legacy，incremental 继续禁止自动切换

在任务注册得到确认之前，下一次 09:00 仍按现有生产入口运行。
