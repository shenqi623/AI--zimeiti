"""Write trend blocks and native charts on sheet 17. Avoid large empty formula ranges."""
from __future__ import annotations

TREND_HEADER = ["stat_date", "read_uv", "new_followers", "ad_impressions", "ad_clicks",
                "estimated_income_yuan", "income_per_1000_readers_yuan", "ecpm_yuan", "income_status"]


def _yuan(fen, digits=2):
    if fen is None:
        return None
    return round(float(fen) / 100, digits)


def trend_values(rows: list[dict]) -> list[list]:
    values = [TREND_HEADER]
    for row in rows:
        mapped = {
            "stat_date": row.get("stat_date"),
            "read_uv": row.get("read_uv"),
            "new_followers": row.get("new_followers"),
            "ad_impressions": row.get("ad_impressions"),
            "ad_clicks": row.get("ad_clicks"),
            "estimated_income_yuan": _yuan(row.get("estimated_income_fen")),
            "income_per_1000_readers_yuan": _yuan(row.get("income_per_1000_readers"), 4),
            "ecpm_yuan": _yuan(row.get("ecpm_fen")),
            "income_status": row.get("income_status"),
        }
        values.append(["" if mapped.get(k) is None else mapped.get(k) for k in TREND_HEADER])
    return values


def write_trend(backend, sheet: str, rows: list[dict], *, start_col: int = 8, slots: dict | None = None) -> dict:
    values = trend_values(rows)
    if hasattr(backend, "sh"):
        ws = backend.sh.worksheet(sheet)
        try:
            ws.resize(rows=max(ws.row_count, len(values) + 5), cols=max(ws.col_count, 22))
        except Exception:
            pass
        ws.update(range_name="H1", values=values, value_input_option="RAW")
        if slots:
            share = [["ad_slot_name", "estimated_income_yuan"]]
            for name, item in slots.items():
                share.append([name, "" if item.get("预估收入分") is None else round(item.get("预估收入分") / 100, 2)])
            ws.update(range_name="R1", values=share, value_input_option="RAW")
        return {"rows": max(0, len(values) - 1), "charts": add_charts(backend, sheet, len(values), slot_rows=1 + len(slots or {}))}
    # Mock backend: append trend columns onto existing rows.
    table = backend.read_all(sheet)
    for i, line in enumerate(values):
        if i >= len(table):
            table.append([""] * 7 + line)
        else:
            table[i] = list(table[i]) + [""] * max(0, start_col - 1 - len(table[i])) + line
        backend.data[sheet] = table
    return {"rows": max(0, len(values) - 1), "charts": 0}


def add_charts(backend, sheet: str, nrows: int, slot_rows: int = 0) -> int:
    if not hasattr(backend, "sh") or nrows < 3:
        return 0
    ws = backend.sh.worksheet(sheet)
    existing = backend.sh.fetch_sheet_metadata({"fields": "sheets(properties(sheetId,title),charts(chartId,spec(title)))"})
    present = set()
    for item in existing.get("sheets") or []:
        if (item.get("properties") or {}).get("sheetId") == ws.id:
            for chart in item.get("charts") or []:
                title = ((chart.get("spec") or {}).get("title") or "")
                if title:
                    present.add(title)
    sheet_id = ws.id
    end = nrows
    charts = [
        ("每日收入趋势", 5, "LINE"),
        ("阅读与收入变化趋势", 1, "LINE"),
        ("广告曝光趋势", 3, "LINE"),
        ("每千阅读收入趋势", 6, "LINE"),
    ]
    requests = []
    anchor_row = 1
    for title, col, kind in charts:
        if title in present:
            continue
        requests.append({
            "addChart": {
                "chart": {
                    "spec": {
                        "title": title,
                        "basicChart": {
                            "chartType": kind,
                            "legendPosition": "BOTTOM_LEGEND",
                            "axis": [{"position": "BOTTOM_AXIS"}, {"position": "LEFT_AXIS"}],
                            "domains": [{"domain": {"sourceRange": {"sources": [{
                                "sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": end,
                                "startColumnIndex": 7, "endColumnIndex": 8,
                            }]}}}],
                            "series": [{"series": {"sourceRange": {"sources": [{
                                "sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": end,
                                "startColumnIndex": 7 + col, "endColumnIndex": 8 + col,
                            }]}}, "targetAxis": "LEFT_AXIS"}],
                            "headerCount": 1,
                        },
                    },
                    "position": {"overlayPosition": {
                        "anchorCell": {"sheetId": sheet_id, "rowIndex": anchor_row, "columnIndex": 16},
                        "widthPixels": 480, "heightPixels": 240,
                    }},
                }
            }
        })
        anchor_row += 14
    if slot_rows >= 3 and "广告位收入占比" not in present:
        requests.append({
            "addChart": {
                "chart": {
                    "spec": {
                        "title": "广告位收入占比",
                        "pieChart": {
                            "legendPosition": "RIGHT_LEGEND",
                            "domain": {"sourceRange": {"sources": [{
                                "sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": slot_rows,
                                "startColumnIndex": 17, "endColumnIndex": 18,
                            }]}},
                            "series": {"sourceRange": {"sources": [{
                                "sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": slot_rows,
                                "startColumnIndex": 18, "endColumnIndex": 19,
                            }]}},
                        },
                    },
                    "position": {"overlayPosition": {
                        "anchorCell": {"sheetId": sheet_id, "rowIndex": anchor_row, "columnIndex": 16},
                        "widthPixels": 480, "heightPixels": 240,
                    }},
                }
            }
        })
    if not requests:
        return 0
    try:
        backend.sh.batch_update({"requests": requests})
        return len(requests)
    except Exception as exc:
        Path = __import__("pathlib").Path
        log = Path(__file__).resolve().parents[4] / ".wechat-mp-data" / "phase7" / "chart-error.txt"
        log.write_text(type(exc).__name__ + ": " + str(exc)[:500], encoding="utf8")
        return 0
