# 验收记录

日期：2026-12-17 · Spreadsheet `1PyhDGjrGgdfupD90cJUzy6PYxl4DTYHfFsiP-1JIpGI`

## 1. 离线样本测试

样例文件（`tests/fixtures/`）：

- `article_buy_plane.xls` / `article_ruibao.xls` → 01–04
- `tendency_sample.xls` → 05 + 作品目录辅助
- `user_analysis.xls` → 10

命令：

```bash
cd D:\Project\python\gongzhonghao-piblisher
python -m pip install -e ".[dev]"
pytest tests/test_analytics_parsers.py tests/test_analytics_pipeline.py -q
```

预期：解析字段与后台导出一致；`wx_20261210_01` / `wx_20261216_01` 别名绑定；模拟 Sheets 三次幂等；01 人工列不覆盖；05/10 按日期升序；§4 粉丝样例净增列可留空。

## 2. 模拟 Sheets

`wechat-mp sync --mock-sheets` 或单测 `MockSheetBackend`。不写正式表。

## 3. 授权数据源 / 正式表联调

前置：

- `.env` 已配置 `SPREADSHEET_ID` 与 `GOOGLE_SERVICE_ACCOUNT_JSON`
- 表格已共享给服务账号编辑者
- 表头只读校验已通过（8 张输入页与任务书一致）

### 已执行联调（2026-12-17）

导入 4 个真实导出样例 → `work-set` 两篇 format=长文 → `sync`：

| 表 | 结果摘要 |
|---|---|
| 01 作品 | 更新 2（`wx_20261210_01` / `wx_20261216_01`） |
| 02 单篇快照 | 更新 2 |
| 03 逐日渠道 | 无变化 23 |
| 04 读者画像 | 新增 63 / 更新 22 |
| 05 账号日报 | 重排写入 30 日 |
| 10 粉丝日报 | 写入 31 日 |
| 06 / 11 | 未写（能力清单：无可靠按日来源 / 无入口点击） |

`verify`：`ok=True`，表头均 OK。

复现命令：

```bash
wechat-mp import tests\fixtures\article_buy_plane.xls tests\fixtures\article_ruibao.xls tests\fixtures\tendency_sample.xls tests\fixtures\user_analysis.xls
wechat-mp work-set --work-id wx_20261210_01 --format 长文
wechat-mp work-set --work-id wx_20261216_01 --format 长文
wechat-mp sync --dry-run
wechat-mp sync
wechat-mp verify
```

## 4. 故障场景

| 场景 | 期望 |
|---|---|
| 网络中断 | 保留本地库与待同步状态，重启 `sync`/`retry` |
| 表头改名 | 该表中止写入并报错 |
| 登录过期 | `stats-scrape` 提示重新 `login`，不绕过验证 |
| 重复执行 | 键与行数稳定，指标无变化不强制重写逻辑 |

## 5. 仍需授权 / 人工项

- 每篇 `format`（一图一句/多图贴图/长文）需 `work-set` 或后续素材侧写入
- 按日关注来源（11）需后台提供按日明细后再启用
- 引流（06）需可验证入口点击数据
- 精确窗口 48h 等需可核验的发表时分秒与截止时刻
