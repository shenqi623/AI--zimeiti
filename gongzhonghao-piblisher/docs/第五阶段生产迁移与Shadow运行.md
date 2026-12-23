# 公众号生产迁移与七日 Shadow 启动记录

北京时间 2026-12-20 14:35:43 联合验证通过。正式账户 wxea32786210638e43，库 C:/Users/Dream/.publisher/publisher.db，生产表 1PyhDGjrGgdfupD90cJUzy6PYxl4DTYHfFsiP-1JIpGI。服务账号可编辑，后台 82 条发表记录的 ID、日期、标题和时分秒与审核时一致。执行前任务 Ready，未发现并发采集。原任务今日采集和同步退出码均 0，校验因读取额度返回 1，本次迁移后独立回读通过。

## 迁移结果

批次 fc2a941ecc427fb0affe70e70f2de03bcebd092f44cc489df8ed89be42303495。隔离预演完成后通过 release 入口独占执行。337 项数据库修改，435 行表格修改，包含新增两条隔离说明。未替换数据库或整表导入。

|项目|迁移前|迁移后|
|---|---:|---:|
|库作品|79|82|
|库快照|37|46|
|库渠道|226|301|
|库画像|903|1037|
|生产状态|0|82|
|01 作品|81|84|
|02 快照|92|94|
|03 渠道|554|602|
|04 画像|2136|2141|

业务表和数据库均匹配审核目标指纹，SQLite 完整性通过，无外键错误。四张业务页主键无重复，07 和 12 全页公式与基准一致，#REF! 合计 0。五条争议快照按原计划清理四条重复及迁移一条。11 月 29 日两篇分别为 3 人和 2 人。wx_20261207_02、wx_20261213_04 的零阅读保留。错号 wx_20261207_03 和 wx_20261209_05 已更新 ISOLATED_DUP 备注，分别指向 wx_20261204_02 与 wx_20261208_03，仅保留审计。两条错号不进入调度及分析，四条原历史隔离继续暂停。最终可调度 78 篇。

## 证据与备份

项目 .wechat-mp-data/phase5/ 下的 acceptance.json 保存前后指纹和验收数据，sheets.csv 为 435 行变更，db-plan.json 为数据库逐项计划。批次同名子目录保存 journal.jsonl、before-f971db8457fb4c7eb4c32a6501804f05.db 和同名 .json（受影响数据与分析页公式）。库旁另有 C:/Users/Dream/.publisher/publisher.db.20261220143537070888.bak。任务脚本原件 daily_scrape_sync.before.ps1 保存在 phase5 下。

## 执行与验收

原 Windows 任务 wechat-mp-daily-scrape-sync 保留每天北京时间 09:00，交互登录运行，时限两小时，已有实例运行时忽略重复触发。scripts/daily_scrape_sync.ps1 在原采集前调用 freeze，原有七日采集、同步、校验后调用 check 和 observe。原命令与退出码保留。只在启用账本存在、未暂停且未结束时运行。Shadow 使用独立 ledger.json，不写正式调度状态或业务表。需保持电脑开机、用户登录、微信会话有效、Google 网络代理可用。

2026-12-21 为首个候选日。12-20 的 28 个原始文件清单缺少平台身份，且没有事前冻结，未追溯计入。2026-12-21 的本地预估为 78 篇、16 个增量候选，真正冻结以当天事前计划为准。近期文件按账户、平台 ID 和日期时刻复用，未拿到的数据不重复下载，额外历史全量按原间隔与重试限制单独核对。全量成本与七天实际成本分列，抽检不外推。等待出数单独记账，不阻断当日合格；第一次观察到明细只建档，次日再对比；渠道截止日期较早但总览五项指标可对比时，按可核验处理。真正缺失指标、身份冲突、限流和校验失败仍会使窗口顺延。无充分变化样本不能通过比例门槛。

日报位于 .wechat-mp-data/shadow5/YYYY-MM-DD/日报.md，同目录有冻结计划、逐篇观察和 report.json。连续七个有效日后生成 .wechat-mp-data/shadow5/最终验收.md 及 final.json。关键任务须全部成功，新增关注遗漏必须为零，七日阅读增量遗漏不超过 1%，变化作品遗漏不超过 5%，平均全量计划节省至少 50%。任何结果都不自动切换生产模式。

## 操作命令

在 PowerShell 设置工作目录和变量。

```powershell
Set-Location D:/Project/python/gongzhonghao-piblisher
$s = "wechat_mp_publisher.core.analytics.shadow_run"
$m = "wechat_mp_publisher.core.analytics.release"
$p = ".wechat-mp-data/phase5"
$batch = "fc2a941ecc427fb0affe70e70f2de03bcebd092f44cc489df8ed89be42303495"
python -m $s status
```

暂停仅影响 Shadow。恢复时确认生产仍为迁移后的版本。

```powershell
python -m $s pause
# 需要恢复时单独执行
python -m $s resume
```

需要撤销时，先暂停并等待任务空闲。使用原生产 Google 网络环境，必要时为当次终端启用可用的本机代理。先执行只读检查。

```powershell
python -m $s pause
python -m $m dry-run --production --folder $p
```

仅当摘要与批次相符且两侧均为 after、确认需要撤销时运行。先回退表格，再回退数据库。出现后续业务变化时入口会拒绝覆盖，保留新数据并另制补偿计划，禁止直接替换生产库或整表恢复。

```powershell
python -m $m rollback --production --folder $p --approve $batch
```

回滚中断先核对 journal.jsonl 和只读检查，确认逆向阶段再继续 rollback。不要重复 apply。生产采集保护时段为 08:00 至 10:59。


## 14 增量采集验收

[打开验收页](https://docs.google.com/spreadsheets/d/1PyhDGjrGgdfupD90cJUzy6PYxl4DTYHfFsiP-1JIpGI/edit#gid=140014)。原任务完成 observe 后恢复 Google 网络连接并单独上传。验收日报按北京时间日期匹配，只更新不同的记录，保留历史日期。失败状态记录于 .wechat-mp-data/shadow5/sheet-sync.json，后续同步从本地 report.json 补齐，不重跑采集。发现表头不符、重复日期或公式时停止写入。第七日生成最终报告后仍允许补传。

对全量节省按计划与理论全量比较，对七天节省按预计成功下载与原程序实际下载比较。互动统计点赞、收藏、分享正增量，新增关注另列。分母为零或数据不完整时遗漏率留空。每日合格与否遵循日报，七日最终结论以本地最终验收.md 为准。

使用项目服务账号和可用的 Google 网络环境独立补传。

```powershell
Set-Location D:/Project/python/gongzhonghao-piblisher
python -m wechat_mp_publisher.core.analytics.shadow_run sync
```
