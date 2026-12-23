"""Separate source availability, metric changes and fetch failures."""
import json
from collections import Counter

from .schema import (HEADERS, NUMERIC_FIELDS, SHEET_01, SHEET_02, SHEET_03,
                     SHEET_04, SHEET_05, SHEET_06, SHEET_10, SHEET_11, record_key)
from .sheets import _col_letter, validate_headers
from .work_id import normalize_title

NOTE = "采集备注"
SUMMARY = "13 采集状态"
GROUP = {SHEET_01: "articles", SHEET_02: "articles", SHEET_03: "articles",
         SHEET_04: "articles", SHEET_05: "account", SHEET_10: "fans"}


def evaluate(sheet, row, old):
    fields = NUMERIC_FIELDS[sheet]
    missing = sorted(k for k in fields if row.get(k) in (None, ""))
    present = fields.difference(missing)
    if not present:
        return "暂无数据｜保留已有值" if old else "暂无数据"
    changed = any(old.get(k) != row[k] for k in present)
    state = "首次采集" if not old else "已更新" if changed else "已核对，数值未变"
    if missing:
        state += "｜来源未提供 " + ", ".join(missing)
        if any(old.get(k) not in (None, "") for k in missing):
            state += "，缺项沿用历史值"
    return state


def assess(before, observed, context, errors, at):
    notes = {}
    issues = list(context.get("errors", []))
    if errors:
        issues.append(f"{len(errors)} 个文件导入失败，详见本地日志")
    articles = {}
    for item in context.get("articles", []):
        status = item.get("collection_status", "未确认")
        if status in ("下载失败", "未找到数据入口"):
            issues.append(status)
        articles[normalize_title(item["title"])] = status
    counts = Counter(articles.values())
    sections = {}
    latest_dates = {}
    for sheet, group in GROUP.items():
        if context.get("mode", "all") not in ("all", group):
            continue
        old = {record_key(sheet, r): r for r in before.get(sheet, [])}
        records = observed.get(sheet, {})
        dates = [r.get("stat_date") for r in records.values() if r.get("stat_date")]
        if dates:
            latest_dates[sheet] = max(dates)
        current = notes[sheet] = {}
        for key, row in records.items():
            current[key] = evaluate(sheet, row, old.get(key, {}))
        if sheet == SHEET_01:
            sections[sheet] = dict(counts)
        else:
            sections[sheet] = dict(Counter(n.split("｜")[0] for n in current.values()))
            if not current:
                sections[sheet] = {"本次无新记录": 0}
    if not context:
        sections = {k: v for k, v in sections.items() if observed.get(k)}
    summary = "采集异常" if issues and not observed else "部分失败" if issues else "已采集"
    if not issues and not any(observed.values()):
        summary = "暂无新数据"
    if not issues and any("本次无新记录" in section for section in sections.values()):
        summary = "部分暂无数据" if any(observed.values()) else "暂无新数据"
    if counts["来源暂不可用"]:
        summary += f"｜{counts['来源暂不可用']} 篇来源暂不可用"
    if counts["等待出数"]:
        summary += f"｜{counts['等待出数']} 篇等待出数"
    return dict(at=at, summary=summary, errors=issues, articles=articles,
                sections=sections, notes=notes, latest_dates=latest_dates)


def row_note(sheet, row, report):
    if sheet in (SHEET_06, SHEET_11):
        return "当前未自动采集｜保留原记录"
    note = report.get("notes", {}).get(sheet, {}).get(record_key(sheet, row))
    if sheet == SHEET_01:
        note = (report["by_work"].get(str(row.get("work_id"))) if "by_work" in report
                else report.get("articles", {}).get(normalize_title(str(row.get("title") or ""))))
        if note == "已下载":
            found = any(k.startswith(str(row["work_id"]) + "|")
                        for k in report["notes"].get(SHEET_02, {}))
            note = "已下载并入库" if found else "已下载，未匹配快照，待核对"
    if note:
        return f"{report['at']}｜{note}"
    if report.get("errors"):
        return f"{report['at']}｜本次未核实，保留原值｜见采集状态"
    return "历史记录｜本次未采集"


def sync_notes(backend, db, account):
    """Write only the dedicated column. Manual notes and analysis formulas stay intact."""
    reports = [json.loads(r[0]) for r in db.execute(
        "SELECT report FROM mp_collection_runs WHERE account=? ORDER BY run_id DESC LIMIT 100",
        (account,))]
    history = []
    for report in reports:
        for sheet, counts in report["sections"].items():
            info = "，".join(f"{key} {value}" for key, value in counts.items())
            latest_date = report.get("latest_dates", {}).get(sheet)
            if latest_date:
                info += "｜统计截至 " + latest_date
            history.append([report["at"], sheet, report["summary"], info,
                            "；".join(sorted(set(report["errors"])))])
    changes = []
    for sheet in HEADERS:
        if sheet not in backend.worksheet_titles():
            continue
        validate_headers(backend, sheet)
        grid = backend.read_all(sheet)
        headers = list(grid[0])
        col = headers.index(NOTE) if NOTE in headers else max(len(r) for r in grid)
        if col < len(HEADERS[sheet]):
            raise RuntimeError("备注列与原始数据列冲突")
        ws = backend._ws_get(sheet)
        if col >= ws.col_count:
            ws.add_cols(col + 1 - ws.col_count)
        values = [[NOTE]]
        latest = next((r for r in reports if sheet in r["sections"]), {})
        for raw in grid[1:]:
            row = dict(zip(headers, raw))
            key = record_key(sheet, row).strip("|")
            note = row_note(sheet, row, latest) if key else ""
            if key and sheet in NUMERIC_FIELDS and sheet not in (SHEET_01, SHEET_06, SHEET_11):
                blank = sorted(k for k in NUMERIC_FIELDS[sheet] if row.get(k) in (None, ""))
                if blank and "来源未提供" not in note:
                    note += "｜表内空缺 " + ", ".join(blank)
            values.append([note])
        letter = _col_letter(col + 1)
        for i, value in enumerate(values):
            if (grid[i][col] if col < len(grid[i]) else "") != value[0]:
                changes.append({"range": f"'{sheet}'!{letter}{i+1}", "values": [value]})
    names = ["采集时间", "数据表", "本轮评定", "本表结果", "本轮异常备注"]
    if SUMMARY not in backend.worksheet_titles():
        backend._ws[SUMMARY] = backend.sh.add_worksheet(title=SUMMARY, rows=1000, cols=len(names))
    elif backend.get_headers(SUMMARY) not in ([], names):
        raise RuntimeError("采集状态表已有其他用途，停止写入")
    changes.append({"range": f"'{SUMMARY}'!A1:E{len(history)+1}", "values": [names, *history]})
    backend.sh.values_batch_update({"valueInputOption": "RAW", "data": changes})
