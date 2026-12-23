"""Bootstrap scheduler state from an explicitly supplied, read-only Sheets export.

Only planner tables are written. Caller owns the transaction and backup.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import json
import re
from pathlib import Path

from . import incremental as inc
from .schema import NUMERIC_FIELDS, SHEET_02


def records(grid, required):
    header, *rows = grid
    if len(header) != len(set(header)) or not required <= set(header):
        raise ValueError("历史表头缺失或重复")
    return [dict(zip(header, row)) for row in rows if any(row)]


def identity(row):
    return row["publish_date"], inc.clean_title(row["title"])


def enrich(state, wid, work, now, cfg):
    values = state.get("values", {})
    if not values:
        return
    state["fingerprint"] = inc.compare({}, values)[2]
    state.setdefault("changed_at", None)
    last = state.get("success")
    if not last or state.get("hold"):
        state["next_collect_at"] = None
        return
    pub = datetime.fromisoformat(work.get("publish_time") or work["publish_date"])
    age = now.replace(tzinfo=None) - pub
    _, due = inc.cycle_date(wid, age, last, cfg)
    yesterday = date.fromisoformat(last[:10])
    options = [due, *(pub.date()+timedelta(days=n) for n in cfg.checkpoints)]
    if age <= timedelta(hours=cfg.recent_work_hours):
        options.append(yesterday + timedelta(days=1))
    state["next_collect_at"] = min(x for x in options if x > yesterday).isoformat()


def initialize(db, account, now, cfg, export, spreadsheet_id):
    """Fill missing production states, never rewrite historical metrics or bind IDs."""
    if (not spreadsheet_id or export["id"] != spreadsheet_id or export["account"] != account
            or not account or account.startswith(("default", "archived_"))):
        raise ValueError("正式账户或表格 ID 不一致")
    works = {r["work_id"]: dict(r) for r in db.execute("SELECT * FROM mp_works WHERE account=?", (account,))}
    remote = records(export["1"], {"work_id", "title", "publish_date", "note"})
    snapshots = records(export["2"], {"work_id", "window", "stat_date", "read_uv", "captured_at"})
    by_id = {r["work_id"]:r for r in remote}
    if not works or len(by_id) != len(remote) or not by_id or not (works.keys() & by_id.keys()):
        raise ValueError("作品表为空或主键重复")
    candidates = defaultdict(list)
    if not export.get("inventory"):
        raise ValueError("缺少发表清单")
    for row in export["inventory"]:
        title = re.sub(r"\s+(原创|已修改)$", "", row["title"])
        candidates[identity(dict(row, title=title))].append(row)
    mids = Counter(r.get("msgid") for r in export["inventory"])
    aliases = dict(db.execute("SELECT alias_value,work_id FROM mp_work_aliases WHERE account=? AND alias_kind='msgid'", (account,)))
    unique = Counter(identity(w) for w in works.values())
    seen, history = set(), defaultdict(list)
    disputed = {tuple(key) for key in export.get("disputed_keys", [])}
    for row in snapshots:
        wid = row["work_id"]
        key = wid, row["stat_date"], row["window"]
        if key in seen or wid not in by_id:
            raise ValueError("重复或孤立快照 " + str(key))
        seen.add(key)
        if key in disputed:
            continue
        if row["window"] == "calendar" and row.get("read_uv") not in (None, ""):
            history[wid].append(row)
    saved = inc.baseline(db, account, "production")
    holds, updates = {}, []
    for wid, work in works.items():
        state = dict(saved.get(wid, {}))
        remote_work = by_id.get(wid)
        hits = candidates[identity(work)]
        note = (remote_work or {}).get("note") or ""
        if len(hits)>1 and work.get("msgid") and aliases.get(work["msgid"])==wid:
            hits = [h for h in hits if h["msgid"]==work["msgid"] and h.get("publish_time")
                    and h["publish_time"]==work.get("publish_time")]
            if len(hits)==1 and len({r["msgid"] for r in candidates[identity(work)]})==unique[identity(work)]:
                # Same-day titles are routable only after every platform binding is verified.
                if not all(aliases.get(r["msgid"]) in works and
                           works[aliases[r["msgid"]]]["msgid"]==r["msgid"] for r in candidates[identity(work)]):
                    hits=[]
        if not remote_work and not work.get("msgid"):
            holds[wid] = "未找到线上作品且无本地平台ID"
        elif note.startswith(("ISOLATED:", "ISOLATED_DUP:", "REVIEW_DUP:")):
            holds[wid] = note.split(":")[0]
        elif any((wid, r["stat_date"], "calendar") in disputed for r in
                 db.execute("SELECT stat_date FROM mp_snapshots WHERE account=? AND work_id=? AND window='calendar'",
                            (account, wid))):
            holds[wid] = "本地快照与原始证据冲突"
        elif remote_work and identity(work) != identity(remote_work):
            holds[wid] = "线上与本地日期或标题冲突"
        elif len(hits) != 1 or (unique[identity(work)] != 1 and len(candidates[identity(work)]) != unique[identity(work)]):
            holds[wid] = "同日同名或清单无唯一记录"
        else:
            mid = hits[0].get("msgid")
            if remote_work and remote_work.get("publish_time") and hits[0].get("publish_time") and (
                    remote_work["publish_time"] != hits[0]["publish_time"]):
                holds[wid] = "精确发表时间冲突"
            if (not mid or mids[mid] != 1 or hits[0].get("multiple")
                    or work.get("msgid") not in (None, "", mid, mid.removesuffix("_1"))
                    or any(aliases.get(m, wid) != wid for m in (mid, mid.removesuffix("_1")))):
                holds[wid] = "平台 ID 冲突"
        if wid in holds:
            state["hold"] = holds[wid]
        elif not state.get("seeded") and (not state.get("attempt") or not state.get("success")):
            previous = {}
            for row in sorted(history.get(wid, []), key=lambda r:r["stat_date"]):
                day = date.fromisoformat(row["stat_date"])
                if not date.fromisoformat(work["publish_date"]) <= day <= now.date():
                    raise ValueError("快照日期异常 " + wid)
                metrics = {k:float(row[k]) for k in NUMERIC_FIELDS[SHEET_02] if row.get(k) not in (None, "")}
                captured = row.get("captured_at")
                if captured:
                    stamp = datetime.fromisoformat(captured)
                    if not day <= stamp.date() <= now.date():
                        raise ValueError("采集时间异常 " + wid)
                    if any(previous[k] != metrics[k] for k in previous.keys() & metrics.keys()):
                        state["changed_at"] = max(state.get("changed_at") or "", captured)
                    state["success"] = max(state.get("success") or "", captured)
                previous.update(metrics)
                if row["stat_date"] > state.get("cutoff", ""):
                    state.setdefault("values", {}).update(metrics)
                    state.update(cutoff=row["stat_date"], has_snapshot=True, source="sheet")
        enrich(state, wid, work, now, cfg)
        if state:
            updates.append((account, "production", wid, inc.encode(state)))
    db.executemany("""INSERT INTO mp_inc_state VALUES(?,?,?,?)
        ON CONFLICT(account,lane,work_id) DO UPDATE SET state=excluded.state
        WHERE mp_inc_state.state<>excluded.state""", updates)
    return {"排除争议快照":len(disputed & seen), "线上作品":len(remote), "线上快照":len(snapshots), "有阅读作品":len(history),
            "隔离":holds, "仅线上":sorted(by_id.keys()-works.keys()),
            "有效可调度":len(works)-len(holds), "初始化状态":len(updates)}


def read_export(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def prepare_copy(source, output, account, export, spreadsheet_id, now, cfg):
    """Create a new staging database. Never open the original for writing."""
    import sqlite3
    from contextlib import closing

    from ..storage import PRODUCTION, REFERENCE, startup
    source, output = Path(source).resolve(), Path(output).resolve()
    if output in (REFERENCE, PRODUCTION):
        raise ValueError("禁止将正式库或历史库作为初始化输出")
    if source == PRODUCTION and startup(account) != source:
        raise ValueError("生产源与配置不一致")
    with closing(inc.readonly(source)) as src:
        # Exclusive creation also prevents replacing the source through an alias.
        with output.open("xb"):
            pass
        with closing(sqlite3.connect(output)) as db:
            db.row_factory = sqlite3.Row
            src.backup(db)
            with db:
                db.execute("BEGIN IMMEDIATE")
                inc.migrate(db)
                result = initialize(db, account, now, cfg, export, spreadsheet_id)
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("初始化副本完整性检查失败")
                return result


if __name__ == "__main__":
    import argparse
    import os
    from zoneinfo import ZoneInfo
    from ...cli import _account_id

    parser = argparse.ArgumentParser(description="仅新建隔离副本并初始化历史调度状态")
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--history", required=True)
    parser.add_argument("--config")
    args = parser.parse_args()
    cfg = inc.Settings(**read_export(args.config)) if args.config else inc.Settings()
    account = _account_id()
    print(inc.encode(prepare_copy(args.source, args.output, account, read_export(args.history),
                                os.getenv("SPREADSHEET_ID"), datetime.now(ZoneInfo(cfg.timezone)), cfg)))

