# Google Sheets 新增工作表设计

保留生产表 00 至 14 及全部公式。本阶段只允许在隔离测试表创建 15 至 20。

测试表 ID：`1r9nE3ThqD4XHYodv_CfbDL9ZOicDwLrRLgKEaiSjA9I`

生产表 ID：`1PyhDGjrGgdfupD90cJUzy6PYxl4DTYHfFsiP-1JIpGI`

生产表现状：仍为 00 至 14，没有 15 至 20。07 与 12 公式可读，错误值为 0。

测试表现状：已创建 15 至 20。15 表 23 行，19 表 89 行，20 表 89 行。重复同步不再新增或改写相同记录。

## 15 流量主收入日报

英文字段 + 中文说明：`stat_date` 统计日期、`account_id` 账户、`ad_slot_id` 广告位ID、`ad_slot_name` 广告位名称、`ad_requests` 拉取量、`ad_impressions` 曝光量、`ad_clicks` 点击量、`ad_ctr` 点击率、`ad_fill_rate` 曝光率、`ecpm_fen` eCPM（分）、`estimated_income_fen` 预估收入（分）、`income_status` 收入状态、`captured_at` 采集时间、`source` 来源、`note` 备注。

唯一键：统计日期 + 账户 + 广告位。

## 16 单篇广告收益

字段按任务书保留。后台文章收入页当前区间暂无数据，官方单篇接口不支持。表中只记录不可用原因，不按阅读比例分摊账号收入。

## 17 收入与内容分析

先落账户级指标：累计预估收入、已结算收入、单篇收入不可用说明。主题、细分、切口分析要等分类确认后再计算。未完成分类的作品可进入账号整体分析，不进入分类权重。

## 18 结算记录

字段：`settlement_id`、`period_start`、`period_end`、`estimated_income_fen`、`confirmed_income_fen`、`deduction_fen`、`actual_received_fen`、`settlement_status`、`payment_date`、`captured_at`、`note`。

预估收入单独保存。当前无结算单，已结算收入为 0。

## 19 历史作品长尾分析

记录首次阅读、首次放量、距离发表天数、历史最高单日阅读、最近增长日、昨日增量、二次放量，以及 D+1/D+2/D+3/D+7/D+14/D+30 的 calendar 观察值。缺少当日快照时留空。

## 20 分类完整性检查

字段：`work_id`、标题、缺失字段、分类来源、待确认原因、处理状态。

## 格式

中文表头说明、冻结首行、筛选器。日期、金额分、百分比按列类型写入。08 字段字典和 09 接入说明的生产页本次不改，说明先写入本文档，待确认后再补生产字典。

## 08 / 09 拟补充条目

08：

- 15 至 20 各列含义、单位和空值规则
- 收入状态：真实零值、尚未出数、无权限、不支持、采集失败、预估、已结算
- eCPM 用总收入除以总曝光再乘 1000，不平均每日 eCPM

09：

- 收入采集失败不影响原作品和粉丝采集
- 15 至 20 先在测试表验证
- 生产表结构变更需要单独确认
