# 抖音数据快照（方式 B：本地存储后发聊天）

本目录存放每日采集结果，文件名：

```text
douyin-stats-YYYY-MM-DD.json
```

## 采集

```bash
# 需已 login，且不要与 publish 同时跑
python -m douyin_publisher stats --date today
python -m douyin_publisher stats --date 2026-12-18
```

默认每天 **12:10** 由 Windows 计划任务自动跑（后台约 12:00 更新数据）：

```bash
python -m douyin_publisher stats-schedule install
```

跑完后把当天的 JSON **发到 Grok 聊天**，由对方做复盘。日志：`logs/stats-daily-<账号>.log`。

路径默认：`douyin-publisher/stats/`（可在 `config.yaml` 的 `stats_dir` 修改）。

字段示例见同目录 `schema.example.json`（采集结果可缺字段，值为 `null` 表示未取到）。

## 每日单文件统计

同日重跑更新同名文件。作品列表翻页拉全量，包含未公开的定时作品和更早的旧作品。只读监听创作者后台，不保存完整网络响应、请求参数或登录信息。评论含用户昵称，分享前请检查隐私。

- published_at 取已发布作品的后台 create_time，scheduled_at 取定时时间。age_hours 是采集时的作品年龄，一天一次无法保证恰好满 24 小时。
- 划走率和文案展开率为 0 到 1 的小数。仅对已发布且 retention_complete 为 true 的作品计算完整留存分。
- last_7d 包含实际统计起止日期。后台未明确提供更新时间时 data_updated_at 留空。
- quality 记录分页完整性、缺失字段及评论差异。实采少于后台评论数记为 `comment_gaps`，视为采集不完整；实采多于计数记为 `comment_count_extra`，常见于空内容/图片评论未被计数，评论仍完整保留，不算失败。评论以 comment_id 去重，parent_comment_id 指向主评论。
