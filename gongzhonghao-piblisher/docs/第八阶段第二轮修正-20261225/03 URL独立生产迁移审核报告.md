# URL独立生产迁移审核报告

日期：2026-12-25  
状态：只读预演完成，未写生产库，未写生产表。  
URL 补齐已与增量策略回放解耦。策略评估不调用迁移写入。

逐篇差异：`03 URL迁移逐篇差异清单.csv`  
表库一致性：`03 生产表01与数据库URL一致性.csv`  
隔离产物：`.wechat-mp-data/phase8_dev/2026-12-25/url_migrate/`

## 迁移范围

只处理已有正式 msgid、数据库 URL 为空、清单按账户加 msgid 唯一命中的作品。

| 类别 | 数量 | 本轮处理 |
|---|---:|---|
| 待补空链接 | 61 | 仅生成计划，生产库未写 |
| 已有有效链接 | 6 | 禁止覆盖 |
| 缺 msgid 候选 | 28 | 保持不动 |
| 今日新作且不在本次清单 | 1 | `wx_20261225_01`，保持不动 |

匹配键是正式账户加 msgid。不按标题绑定。

## 指纹

迁移前生产库 URL 指纹：

- 作品 96
- 有链接 6
- SHA256 `abe7233898ee9690a5df0a76c33aa9c3a60a9e9654fdcff2229b3f2510a9e17c`

预演后生产库指纹不变。生产库备份 SHA256 `b230dfa7666051a0c73c108313795c686be122cf9effe0ba75d5768a0784588e`。  
生产表 01 的 URL 单元格已只读备份，SHA256 `d7ea9666a254175d0b76da08daa4658be187339d38d74a831abb8377208745b2`，共 98 行。

隔离库第一次补齐 61，第二次补齐 0。定向回滚 61 行后，隔离库指纹回到迁移前状态。

## 生产表 01 与数据库

当前并不一致。

- 数据库有链接 6 篇，这 6 篇与表 01 一致。
- 表 01 已有大量数据库仍为空的链接。
- 61 篇待补作品中，35 篇表内链接与清单计划一致，20 篇表内链接为空，6 篇表内链接与清单不一致。
- 28 篇缺 msgid 作品的表 01 链接均已有值，但数据库仍无 msgid，本轮不改。
- 表 01 另有 `wx_20261207_03`、`wx_20261209_05`，当前正式库作品集中没有这两行。

6 篇表库链接不一致：

| 作品 | 表 01 | 清单计划 |
|---|---|---|
| wx_20261213_01 | https://mp.weixin.qq.com/s/rwHH_f9ZBZwo3FFsxCeGzw | https://mp.weixin.qq.com/s/z8H8a_S4dIqZPaJMPr_aIg |
| wx_20261213_02 | https://mp.weixin.qq.com/s/z8H8a_S4dIqZPaJMPr_aIg | https://mp.weixin.qq.com/s/LJx44TaMvcLgQ7cRDZuWmw |
| wx_20261213_03 | https://mp.weixin.qq.com/s/LJx44TaMvcLgQ7cRDZuWmw | https://mp.weixin.qq.com/s/rwHH_f9ZBZwo3FFsxCeGzw |
| wx_20261214_01 | https://mp.weixin.qq.com/s/g3oXRM2sOoVZiFT1iOD4fg | https://mp.weixin.qq.com/s/QwIBTErnBm5rQirhLDvPZw |
| wx_20261214_02 | https://mp.weixin.qq.com/s/QwIBTErnBm5rQirhLDvPZw | https://mp.weixin.qq.com/s/g3oXRM2sOoVZiFT1iOD4fg |
| wx_20261218_01 | https://mp.weixin.qq.com/s/YGjJXTSkehZWPafpWy5yqw | https://mp.weixin.qq.com/s/Q0odjolWZzlFzV00SFnlag |

因此，即使以后只补数据库空链接，表 01 与数据库仍需单独核对。本轮不改表。

## 未来新作品自动同步

隔离链路已验证：

1. 新作品已有 msgid、URL 为空时，按清单 msgid 补齐。
2. 已有有效 URL 不被清单中的其他链接覆盖。
3. 重复执行第二次补齐 0 篇。

该链路尚未部署到生产。

## 审核建议

1. 61 篇数据库空链接补齐可以继续审核，但必须与表 01 的 6 篇错链、20 篇空链分开处理。
2. 28 篇缺 msgid 作品继续不动。
3. 未经确认，不执行生产写入。
