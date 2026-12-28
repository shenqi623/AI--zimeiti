# 数据库及 Sheets 备份路径

日期：2026-12-25  
批次：`urlfill_20261225_batch1`

备份目录：

`D:\Project\python\gongzhonghao-piblisher\.wechat-mp-data\phase8_dev\2026-12-25\url_migrate\urlfill_20261225_batch1\`

## 生产执行前备份

| 类型 | 路径 | SHA256 |
|---|---|---|
| 数据库一致性备份 | `production_precheck_publisher.db.bak` | `30c096bbc378ab80b583ff5c29df6a4db4467c2267a01fd655b100550b37a429` |
| 表 01 URL 单元格备份 | `production_precheck_sheet01_url_backup.json` | `7b88c89249ed0c3c59b860f0bcacbfa8ab3431a7cdc3fc525b7a6868220d51d3` |

数据库备份完整性检查为 `ok`，备份时生产库仍为 96 篇作品、6 篇有效 URL。

同目录还保留 dry-run 备份：

- `publisher.db.bak`
- `sheet01_url_backup.json`

生产批次日志：

- `journal_production.json`
- `production_precheck.json`
- `production_verify.json`
- `production_verify_diff.csv`

这些备份用于核对和定向回滚依据。回滚不使用整库覆盖。
