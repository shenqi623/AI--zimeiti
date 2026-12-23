"""Phase 6 sheets 15-20. Production structure stays unchanged until approved."""
from __future__ import annotations

from .governance import SID
from .release import TEST
from . import sheets

SHEET_15 = "15 流量主收入日报"
SHEET_16 = "16 单篇广告收益"
SHEET_17 = "17 收入与内容分析"
SHEET_18 = "18 结算及提现记录"
SHEET_18_LEGACY = "18 结算记录"
SHEET_19 = "19 历史作品长尾分析"
SHEET_20 = "20 分类完整性检查"

HEADERS_CN = {
    SHEET_15: [
        ("stat_date", "统计日期"), ("account_id", "账户"), ("ad_slot_id", "广告位ID"),
        ("ad_slot_name", "广告位名称"), ("ad_requests", "拉取量"), ("ad_impressions", "曝光量"),
        ("ad_clicks", "点击量"), ("ad_ctr", "点击率"), ("ad_fill_rate", "曝光率"),
        ("ecpm_fen", "eCPM（分）"), ("estimated_income_fen", "预估收入（分）"),
        ("income_status", "收入状态"), ("captured_at", "采集时间"), ("source", "来源"),
        ("note", "备注"),
    ],
    SHEET_16: [
        ("stat_date", "统计日期"), ("account_id", "账户"), ("work_id", "作品ID"),
        ("platform_work_id", "平台作品ID"), ("title", "标题"), ("ad_slot_id", "广告位ID"),
        ("read_uv", "阅读人数"), ("read_pv", "阅读次数"), ("ad_impressions", "广告曝光"),
        ("ad_clicks", "广告点击"), ("estimated_income_fen", "预估收入（分）"),
        ("income_per_1000_readers", "每千阅读收入"), ("follow_uv", "归因关注"),
        ("content_category", "内容主题"), ("content_subcategory", "细分方向"),
        ("topic_angle", "选题切口"), ("attribution_status", "归因状态"),
        ("captured_at", "采集时间"), ("note", "备注"),
    ],
    SHEET_17: [
        ("section", "模块"), ("metric", "指标"), ("value", "数值"), ("unit", "单位"), ("note", "说明"),
    ],
    SHEET_18: [
        ("record_type", "记录类型"), ("record_id", "记录ID"), ("settlement_id", "结算单号"),
        ("withdrawal_id", "提现单号"), ("account_id", "账户"),
        ("period_start", "账期开始"), ("period_end", "账期结束"),
        ("estimated_income_fen", "预估收入（分）"), ("confirmed_income_fen", "确认收入（分）"),
        ("available_balance_fen", "可提现余额（分）"), ("withdrawal_amount_fen", "提现金额（分）"),
        ("deduction_fen", "扣除（分）"), ("actual_received_fen", "实际到账（分）"),
        ("estimated_income_yuan", "预估收入（元）"), ("confirmed_income_yuan", "确认收入（元）"),
        ("available_balance_yuan", "可提现余额（元）"), ("withdrawal_amount_yuan", "提现金额（元）"),
        ("deduction_yuan", "扣除（元）"), ("actual_received_yuan", "实际到账（元）"),
        ("withdrawal_apply_time", "提现申请时间"), ("withdrawal_completed_time", "提现完成时间"),
        ("settlement_status", "结算状态"), ("withdrawal_status", "提现状态"),
        ("captured_at", "采集时间"), ("source", "来源"), ("note", "备注"),
    ],
    SHEET_19: [
        ("work_id", "作品ID"), ("title", "标题"), ("publish_date", "发表日期"),
        ("first_read_date", "首次出现阅读日期"), ("first_surge_date", "首次明显放量日期"),
        ("days_since_publish", "距离发表天数"), ("peak_daily_read_uv", "历史最高单日阅读人数"),
        ("last_growth_date", "最近一次增长日期"), ("yesterday_read_delta", "昨日阅读增量"),
        ("yesterday_like_delta", "昨日点赞增量"), ("yesterday_share_delta", "昨日分享增量"),
        ("yesterday_save_delta", "昨日收藏增量"), ("yesterday_follow_delta", "昨日归因关注增量"),
        ("secondary_surge_count", "二次放量次数"), ("secondary_surge_dates", "二次放量日期"),
        ("d1_read_uv", "D+1阅读"), ("d2_read_uv", "D+2阅读"), ("d3_read_uv", "D+3阅读"),
        ("d7_read_uv", "D+7阅读"), ("d14_read_uv", "D+14阅读"), ("d30_read_uv", "D+30阅读"),
        ("window_kind", "观察窗口类型"), ("surge_reason", "放量原因"), ("note", "备注"),
    ],
    SHEET_20: [
        ("work_id", "作品ID"), ("platform_work_id", "平台作品ID"), ("title", "作品标题"),
        ("publish_date", "发表日期"), ("publish_time", "发布时间"),
        ("content_category", "当前内容主题"), ("content_subcategory", "细分方向"),
        ("topic_angle", "选题切口"), ("visual_feature", "视觉特点"), ("hotspot_type", "热点属性"),
        ("classification_source", "分类来源"), ("classification_status", "分类状态"),
        ("missing_fields", "缺失字段"), ("pending_reason", "待确认原因"),
        ("classified_at", "分类修改时间"), ("handle_status", "处理状态"),
    ],
}

UNIQUE = {
    SHEET_15: ("stat_date", "account_id", "ad_slot_id"),
    SHEET_16: ("stat_date", "account_id", "work_id", "ad_slot_id"),
    SHEET_17: ("section", "metric"),
    SHEET_18: ("record_type", "record_id"),
    SHEET_19: ("work_id",),
    SHEET_20: ("work_id",),
}

WINDOW_FIELDS = {
    "D+1": "d1_read_uv",
    "D+2": "d2_read_uv",
    "D+3": "d3_read_uv",
    "D+7": "d7_read_uv",
    "D+14": "d14_read_uv",
    "D+30": "d30_read_uv",
}


def headers(sheet: str) -> list[str]:
    return [item[0] for item in HEADERS_CN[sheet]]


def cn_headers(sheet: str) -> list[str]:
    return [f"{en} {zh}" for en, zh in HEADERS_CN[sheet]]


def resolve_sid(test: bool, spreadsheet_id: str | None = None) -> str:
    if spreadsheet_id:
        if spreadsheet_id == SID and not test:
            from .phase6_schema import production_write_allowed
            if not production_write_allowed():
                raise ValueError("未经确认禁止修改生产表格结构")
        return spreadsheet_id
    return TEST if test else SID


def rename_legacy(backend) -> list[str]:
    renamed = []
    titles = set(backend.worksheet_titles())
    if hasattr(backend, "sh"):
        live = {ws.title: ws for ws in backend.sh.worksheets()}
        backend._ws = live
        titles = set(live)
    if SHEET_18_LEGACY in titles and SHEET_18 not in titles and hasattr(backend, "sh"):
        ws = backend.sh.worksheet(SHEET_18_LEGACY)
        ws.update_title(SHEET_18)
        backend._ws = {ws.title: ws for ws in backend.sh.worksheets()}
        renamed.append(SHEET_18)
    return renamed


def upgrade_headers(backend, sheet: str) -> bool:
    if sheet not in backend.worksheet_titles():
        return False
    current = backend.read_all(sheet)
    wanted = cn_headers(sheet)
    current_head = [str(c) for c in (current[0] if current else [])]
    if current_head[:len(wanted)] == wanted:
        return False
    if hasattr(backend, "update_rows"):
        backend.update_rows(sheet, 1, [wanted])
        appended = bool(current_head) and wanted[:len(current_head)] == current_head
        if (not appended) and len(current) > 1 and hasattr(backend, "clear_data_rows"):
            backend.clear_data_rows(sheet, 2, len(current))
        return True
    return False


def ensure_sheets(backend, *, allow_create: bool) -> list[str]:
    created = []
    rename_legacy(backend)
    titles = set(backend.worksheet_titles())
    for name in HEADERS_CN:
        if name in titles:
            continue
        if not allow_create:
            raise ValueError("工作表不存在且未允许创建: " + name)
        ws = backend.sh.add_worksheet(title=name, rows=2000, cols=max(8, len(headers(name))))
        backend._ws[name] = ws
        values = [cn_headers(name)]
        if name == SHEET_16:
            values.append(["", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "",
                           "不可用", "", "官方接口未提供单篇广告收入，禁止按阅读比例分摊"])
        ws.update("A1", values, value_input_option="RAW")
        ws.freeze(rows=1)
        ws.set_basic_filter()
        created.append(name)
        titles.add(name)
    for name in HEADERS_CN:
        if name in backend.worksheet_titles():
            upgrade_headers(backend, name)
    return created


def row_values(sheet: str, record: dict) -> list:
    return ["" if record.get(key) is None else record.get(key) for key in headers(sheet)]


def _cell(value) -> str:
    return "" if value is None else str(value)


def _cell_eq(left, right) -> bool:
    if _cell(left) == _cell(right):
        return True
    if left in ("", None) or right in ("", None):
        return False
    try:
        return float(left) == float(right)
    except (TypeError, ValueError):
        return False


def _same_row(old: list, new: list) -> bool:
    width = len(new)
    left = list(old) + [""] * max(0, width - len(old))
    return all(_cell_eq(a, b) for a, b in zip(left[:width], new))


def _keep_existing(old: list, new: list) -> list:
    """Empty incoming cells must not wipe previously written real values, including 0."""
    kept = list(new)
    for i, value in enumerate(kept):
        if value not in ("", None):
            continue
        if i < len(old) and old[i] not in ("", None):
            kept[i] = old[i]
    return kept


def _flush_updates(backend, sheet: str, pending: list[tuple[int, list]]) -> None:
    if not pending:
        return
    pending = sorted(pending, key=lambda item: item[0])
    start = pending[0][0]
    block = [pending[0][1]]
    prev = pending[0][0]
    for row_no, values in pending[1:]:
        if row_no == prev + 1:
            block.append(values)
            prev = row_no
            continue
        backend.update_rows(sheet, start, block)
        start = row_no
        block = [values]
        prev = row_no
    backend.update_rows(sheet, start, block)


def longtail_sheet_rows(db, account: str) -> list[dict]:
    rows = [dict(r) for r in db.execute(
        "SELECT * FROM mp_longtail WHERE account=? ORDER BY publish_date, work_id", (account,))]
    windows = {}
    for item in db.execute(
        "SELECT work_id, window_name, read_uv FROM mp_longtail_windows WHERE account=? AND window_kind='calendar'",
        (account,),
    ):
        windows.setdefault(item["work_id"], {})[item["window_name"]] = item["read_uv"]
    out = []
    for row in rows:
        mapped = {
            "work_id": row["work_id"], "title": row["title"], "publish_date": row["publish_date"],
            "first_read_date": row["first_read_date"], "first_surge_date": row["first_surge_date"],
            "days_since_publish": row["days_since_publish"], "peak_daily_read_uv": row["peak_daily_read_uv"],
            "last_growth_date": row["last_growth_date"], "yesterday_read_delta": row["yesterday_read_delta"],
            "yesterday_like_delta": row["yesterday_like_delta"], "yesterday_share_delta": row["yesterday_share_delta"],
            "yesterday_save_delta": row["yesterday_save_delta"], "yesterday_follow_delta": row["yesterday_follow_delta"],
            "secondary_surge_count": row["secondary_surge_count"], "secondary_surge_dates": row["secondary_surge_dates"],
            "window_kind": row["window_kind"], "surge_reason": row["surge_reason"], "note": row["note"],
        }
        for name, field in WINDOW_FIELDS.items():
            mapped[field] = windows.get(row["work_id"], {}).get(name)
        out.append(mapped)
    return out


def sync_records(backend, sheet: str, records: list[dict]) -> dict:
    if sheet not in backend.worksheet_titles():
        raise ValueError("缺少工作表 " + sheet)
    existing = backend.read_all(sheet)
    keys = UNIQUE.get(sheet)
    index = {}
    if keys and existing:
        head = [(str(c).split()[0] if str(c).strip() else f"col{i}") for i, c in enumerate(existing[0])]
        for i, row in enumerate(existing[1:], 2):
            rec = dict(zip(head, row))
            index[tuple(str(rec.get(k) or "") for k in keys)] = i
    added = updated = unchanged = 0
    pending_updates = []
    pending_adds = []
    for record in records:
        values = row_values(sheet, record)
        if keys:
            key = tuple(str(record.get(k) or "") for k in keys)
            if key in index:
                row_no = index[key]
                old = existing[row_no - 1] if row_no - 1 < len(existing) else []
                values = _keep_existing(old, values)
                if _same_row(old, values):
                    unchanged += 1
                else:
                    pending_updates.append((row_no, values))
                    updated += 1
                continue
        pending_adds.append(values)
        added += 1
    _flush_updates(backend, sheet, pending_updates)
    if pending_adds:
        backend.append_rows(sheet, pending_adds)
    return {"sheet": sheet, "added": added, "updated": updated, "unchanged": unchanged}


def fen_yuan(value):
    if value is None or value == "":
        return None
    return round(float(value) / 100, 2)


def map_settlement_row(item: dict, account: str) -> dict:
    row = {
        "record_type": item.get("record_type") or "settlement",
        "record_id": item.get("record_id") or item.get("settlement_id") or "NONE",
        "settlement_id": item.get("settlement_id"),
        "withdrawal_id": item.get("withdrawal_id"),
        "account_id": item.get("account_id") or account,
        "period_start": item.get("period_start"),
        "period_end": item.get("period_end"),
        "estimated_income_fen": item.get("estimated_income_fen"),
        "confirmed_income_fen": item.get("confirmed_income_fen"),
        "available_balance_fen": item.get("available_balance_fen"),
        "withdrawal_amount_fen": item.get("withdrawal_amount_fen"),
        "deduction_fen": item.get("deduction_fen"),
        "actual_received_fen": item.get("actual_received_fen"),
        "withdrawal_apply_time": item.get("withdrawal_apply_time"),
        "withdrawal_completed_time": item.get("withdrawal_completed_time"),
        "settlement_status": item.get("settlement_status"),
        "withdrawal_status": item.get("withdrawal_status"),
        "captured_at": item.get("captured_at"),
        "source": item.get("source") or "publisher_settlement",
        "note": item.get("note") or "余额为时点数据；后台未提供的字段保持空",
    }
    for fen_key, yuan_key in (
        ("estimated_income_fen", "estimated_income_yuan"),
        ("confirmed_income_fen", "confirmed_income_yuan"),
        ("available_balance_fen", "available_balance_yuan"),
        ("withdrawal_amount_fen", "withdrawal_amount_yuan"),
        ("deduction_fen", "deduction_yuan"),
        ("actual_received_fen", "actual_received_yuan"),
    ):
        row[yuan_key] = fen_yuan(row.get(fen_key))
    return row


def replace_dashboard(backend, records: list[dict]) -> dict:
    """Rewrite 17 metric block so renamed modules do not leave stale rows."""
    sheet = SHEET_17
    if sheet not in backend.worksheet_titles():
        raise ValueError("缺少工作表 " + sheet)
    existing = backend.read_all(sheet)
    values = [cn_headers(sheet)] + [row_values(sheet, record) for record in records]
    backend.update_rows(sheet, 1, values)
    leftover = max(0, len(existing) - len(values))
    if leftover and hasattr(backend, "sh"):
        ws = backend.sh.worksheet(sheet)
        blank = [[""] * 5 for _ in range(leftover)]
        ws.update(range_name=f"A{len(values)+1}:E{len(existing)}", values=blank, value_input_option="RAW")
    elif leftover and hasattr(backend, "clear_data_rows"):
        backend.clear_data_rows(sheet, len(values) + 1, len(existing))
    format_dashboard(backend, records)
    return {"sheet": sheet, "rows": len(records), "cleared": leftover}


def format_dashboard(backend, records: list[dict]) -> None:
    if not hasattr(backend, "sh"):
        return
    ws = backend.sh.worksheet(SHEET_17)
    requests = []
    sheet_id = ws.id
    for idx, record in enumerate(records, 2):
        unit = record.get("unit")
        metric = record.get("metric") or ""
        pattern = None
        if unit == "比例":
            pattern = "0.00%"
        elif unit == "元" and metric in ("每千阅读人数收入", "每千阅读次数收入"):
            pattern = "0.0000"
        elif unit == "元":
            pattern = "0.00"
        if not pattern:
            continue
        requests.append({
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": idx - 1,
                    "endRowIndex": idx,
                    "startColumnIndex": 2,
                    "endColumnIndex": 3,
                },
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER" if unit == "元" else "PERCENT", "pattern": pattern}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        })
    if requests:
        backend.sh.batch_update({"requests": requests})


DICT_ROWS = [
    ["15 流量主收入日报", "A", "stat_date", "统计日期", "YYYY-MM-DD", "必填", "官方广告位日报日期"],
    ["15 流量主收入日报", "K", "estimated_income_fen", "预估收入（分）", "整数分", "必填", "数据库与原始表保留整数分"],
    ["16 单篇广告收益", "Q", "attribution_status", "归因状态", "文本", "必填", "官方单篇接口不可用时保持不可用，禁止按阅读比例分摊"],
    ["17 收入与内容分析", "C", "value", "数值", "数值或文本", "必填", "金额以人民币元展示，百分比使用表格百分比格式"],
    ["18 结算及提现记录", "H", "estimated_income_fen", "预估收入（分）", "整数分", "选填", "同时提供人民币元展示字段"],
    ["19 历史作品长尾分析", "P", "d1_read_uv", "D+1阅读", "数值", "选填", "缺少可比快照时留空，不伪造 24 小时指标"],
    ["20 分类完整性检查", "F", "content_category", "当前内容主题", "文本", "核心必填", "由 ChatGPT 或人工确认后填写，程序只同步和校验"],
    ["20 分类完整性检查", "G", "content_subcategory", "细分方向", "文本", "核心必填", "ChatGPT 按 work_id 填写"],
    ["20 分类完整性检查", "H", "topic_angle", "选题切口", "文本", "核心必填", "ChatGPT 按 work_id 填写"],
    ["20 分类完整性检查", "I", "visual_feature", "视觉特点", "文本", "辅助选填", "缺少原图时保持空值。空值不判定分类不完整，不阻止同步、分析或调权，程序不自动生成视觉描述"],
    ["20 分类完整性检查", "J", "hotspot_type", "热点属性", "文本", "核心必填", "ChatGPT 按 work_id 填写"],
]


NOTE_ROWS = [
    ["06  收入模块", "15 至 20", "生产表新增 15 至 20。00 至 14 保持原工作表 ID、公式和业务数据。"],
    ["收入采集", "wechat-mp-revenue-daily", "独立任务在 09:30/14:00/20:00 采集。原 09:00 作品采集保持不变。"],
    ["金额口径", "分与元", "库内整数分。15/16 保留分。17 展示元。18 同时保留分和元。尚未出数保持空，真实零值保留 0。"],
    ["分类填写", "20 表 F:J", "ChatGPT 在 20 表按 work_id 填写主题、细分方向、选题切口、视觉特点和热点属性。程序维护缺失检查、同步和冲突保护。"],
    ["分类完整性", "核心必填", "内容主题、细分方向、选题切口、热点属性为核心必填。视觉特点为辅助选填，空值不计入缺失告警，也不阻止同步、分析和调权。不强制体裁。"],
    ["每日分类同步", "09:00", "每日采集先读取 20 表人工分类并同步到数据库，再采集新作品。新作品缺少分类进入待分类清单。禁止用空值或旧分类覆盖 20 表已填写结果，禁止全表重建。"],
    ["单篇收入", "16 表", "官方接口当前不可用，16 表保持空值和不可用状态。"],
    ["财务只读", "18 表", "只读记录官方接口实际返回值。可提现余额等无证据字段保持空。禁止程序提现或改财务资料。"],
]


def update_access_docs(backend) -> dict:
    updated = []
    if "08 字段字典" in backend.worksheet_titles():
        current = backend.read_all("08 字段字典")
        existing = {(str(row[0]), str(row[2]) if len(row) > 2 else str(row[1]) if len(row) > 1 else "") for row in current[1:] if row}
        adds = [row for row in DICT_ROWS if (str(row[0]), str(row[2])) not in existing]
        if adds and hasattr(backend, "append_rows"):
            backend.append_rows("08 字段字典", adds)
            updated.append("08 字段字典")
    if "09 接入说明" in backend.worksheet_titles():
        current = backend.read_all("09 接入说明")
        existing = {str(row[0]) for row in current[1:] if row}
        adds = [row for row in NOTE_ROWS if row[0] not in existing]
        if adds and hasattr(backend, "append_rows"):
            backend.append_rows("09 接入说明", adds)
            updated.append("09 接入说明")
    return {"updated": updated}


def patch_classification_docs(backend) -> dict:
    updated = []
    if "08 字段字典" in backend.worksheet_titles() and hasattr(backend, "update_rows"):
        current = backend.read_all("08 字段字典")
        wanted = {(row[0], row[2]): row for row in DICT_ROWS if row[0] == SHEET_20}
        pending = []
        for idx, row in enumerate(current[1:], 2):
            key = (str(row[0]) if row else "", str(row[2]) if len(row) > 2 else "")
            if key in wanted and list(row[:7]) != wanted[key]:
                pending.append((idx, wanted[key]))
        _flush_updates(backend, "08 字段字典", pending)
        if pending:
            updated.append("08 字段字典")
    if "09 接入说明" in backend.worksheet_titles() and hasattr(backend, "update_rows"):
        current = backend.read_all("09 接入说明")
        wanted = {row[0]: row for row in NOTE_ROWS if row[0] in {"分类填写", "分类完整性", "每日分类同步"}}
        pending = []
        existing = set()
        for idx, row in enumerate(current[1:], 2):
            key = str(row[0]) if row else ""
            existing.add(key)
            if key in wanted and list(row[:3]) != wanted[key]:
                pending.append((idx, wanted[key]))
        _flush_updates(backend, "09 接入说明", pending)
        adds = [wanted[key] for key in wanted if key not in existing]
        if adds and hasattr(backend, "append_rows"):
            backend.append_rows("09 接入说明", adds)
        if pending or adds:
            updated.append("09 接入说明")
    extra = update_access_docs(backend)
    for name in extra.get("updated") or []:
        if name not in updated:
            updated.append(name)
    return {"updated": updated}


DATE_COLS = {
    SHEET_15: (0,),
    SHEET_16: (0,),
    SHEET_18: (5, 6),
    SHEET_19: (2, 3, 4, 7),
    SHEET_20: (3, 4, 14),
}
PERCENT_COLS = {
    SHEET_15: (7, 8),
    SHEET_17: (),
}
MONEY_YUAN_COLS = {
    SHEET_18: tuple(range(13, 19)),
}
WIDTHS = {
    SHEET_15: 120,
    SHEET_16: 130,
    SHEET_17: 160,
    SHEET_18: 140,
    SHEET_19: 130,
    SHEET_20: 140,
}


def format_revenue_sheets(backend) -> dict:
    if not hasattr(backend, "sh"):
        return {"formatted": []}
    formatted = []
    requests = []
    titles = {ws.title: ws.id for ws in backend.sh.worksheets()}
    for name in HEADERS_CN:
        if name not in titles:
            continue
        sid = titles[name]
        width = len(headers(name))
        requests.append({"repeatCell": {
            "range": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": width},
            "cell": {"userEnteredFormat": {
                "backgroundColor": {"red": 0.16, "green": 0.35, "blue": 0.55},
                "textFormat": {"bold": True, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                "horizontalAlignment": "CENTER",
                "wrapStrategy": "WRAP",
            }},
            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,wrapStrategy)",
        }})
        requests.append({"updateSheetProperties": {
            "properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": 1}},
            "fields": "gridProperties.frozenRowCount",
        }})
        requests.append({"updateDimensionProperties": {
            "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": 0, "endIndex": width},
            "properties": {"pixelSize": WIDTHS.get(name, 120)},
            "fields": "pixelSize",
        }})
        for col in DATE_COLS.get(name, ()):
            requests.append({"repeatCell": {
                "range": {"sheetId": sid, "startRowIndex": 1, "endRowIndex": 2000, "startColumnIndex": col, "endColumnIndex": col + 1},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "yyyy-mm-dd"}}},
                "fields": "userEnteredFormat.numberFormat",
            }})
        for col in PERCENT_COLS.get(name, ()):
            requests.append({"repeatCell": {
                "range": {"sheetId": sid, "startRowIndex": 1, "endRowIndex": 2000, "startColumnIndex": col, "endColumnIndex": col + 1},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "PERCENT", "pattern": "0.00%"}}},
                "fields": "userEnteredFormat.numberFormat",
            }})
        for col in MONEY_YUAN_COLS.get(name, ()):
            requests.append({"repeatCell": {
                "range": {"sheetId": sid, "startRowIndex": 1, "endRowIndex": 2000, "startColumnIndex": col, "endColumnIndex": col + 1},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "0.00"}}},
                "fields": "userEnteredFormat.numberFormat",
            }})
        formatted.append(name)
    if requests:
        backend.sh.batch_update({"requests": requests})
    return {"formatted": formatted}


def backup_sheets(backend, sheets: list[str] | None = None) -> dict:
    names = sheets or list(HEADERS_CN)
    payload = {}
    for name in names:
        if name in backend.worksheet_titles():
            payload[name] = backend.read_all(name)
    return payload


def restore_sheets(backend, backup: dict) -> dict:
    restored = []
    for name, rows in backup.items():
        if name not in backend.worksheet_titles():
            raise ValueError("回滚目标工作表不存在: " + name)
        current = backend.read_all(name)
        if len(current) > 1 and hasattr(backend, "clear_data_rows"):
            backend.clear_data_rows(name, 2, len(current))
        if rows:
            backend.update_rows(name, 1, rows)
        if hasattr(backend, "delete_rows") and len(current) > len(rows):
            backend.delete_rows(name, len(rows) + 1, len(current))
        restored.append(name)
    return {"restored": restored}


def open_target(*, test: bool = True, spreadsheet_id: str | None = None):
    sid = resolve_sid(test, spreadsheet_id)
    if sid == SID:
        from .phase6_schema import production_write_allowed
        if not production_write_allowed():
            raise ValueError("未经确认禁止修改生产表格结构")
    return sheets.open_backend(spreadsheet_id=sid)
