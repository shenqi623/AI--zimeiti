"""Deterministic plans. No browser or Sheets calls in this module."""
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from ..storage import db_path
from .parsers import parse_tendency_xls


@dataclass(frozen=True)
class Settings:
    collection_mode: str = "full"
    timezone: str = "Asia/Shanghai"
    trend_window_days: int = 2
    recent_work_hours: int = 72
    young_work_interval_days: int = 2
    middle_work_interval_days: int = 7
    old_work_interval_days: int = 30
    checkpoints: tuple = (1, 2, 3, 7, 30)
    daily_limit: int = 10
    p1_limit: int = 0
    p2_max_idle_days: int = 45
    fallback_expand_days: int = 3
    backlog_warning: int = 1
    anomaly_threshold: int = 1
    max_retries: int = 2
    pause_seconds: float = 6
    timeout_ms: int = 30000
    shadow_validation_days: int = 7
    sync_diff: bool = False
    max_pages: int = 100

    def __post_init__(self):
        if self.timezone != "Asia/Shanghai" or self.collection_mode not in ("full", "shadow", "incremental"):
            raise ValueError("检查时区或采集模式")
        if not 0 <= self.max_retries <= 5 or self.daily_limit < 0 or self.pause_seconds < 0:
            raise ValueError("检查重试次数、每日限额及请求间隔")
        if min(self.trend_window_days, self.timeout_ms, self.shadow_validation_days,
               self.max_pages, self.young_work_interval_days, self.middle_work_interval_days,
               self.old_work_interval_days, self.recent_work_hours) <= 0:
            raise ValueError("时间窗口和页数必须为正数")


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)


def migrate(db):
    db.execute("CREATE TABLE IF NOT EXISTS mp_inc_version(version INTEGER PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_inc_runs(
        account TEXT, mode TEXT, day TEXT, report TEXT, PRIMARY KEY(account,mode,day))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_inc_state(
        account TEXT, lane TEXT, work_id TEXT, state TEXT, PRIMARY KEY(account,lane,work_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_inc_jobs(
        account TEXT, mode TEXT, day TEXT, work_id TEXT, task TEXT, status TEXT, result TEXT,
        PRIMARY KEY(account,mode,day,work_id))""")
    db.execute("INSERT OR IGNORE INTO mp_inc_version VALUES(1)")


def readonly(path):
    db = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def backup():
    path = db_path()
    if not path.exists():
        return
    src = readonly(path)
    try:
        if not src.execute("SELECT 1 FROM sqlite_master WHERE name='mp_inc_version'").fetchone():
            dest = sqlite3.connect(str(path) + datetime.now().strftime(".pre-inc-%Y%m%d%H%M%S%f.bak"))
            try:
                src.backup(dest)
            finally:
                dest.close()
    finally:
        src.close()


def window(day, cfg):
    return [(day - timedelta(days=i)).isoformat() for i in range(cfg.trend_window_days, 0, -1)]


def validate(path, days):
    t = parse_tendency_xls(path)
    channels = [(x["stat_date"], x["channel"]) for x in t.channel_reads]
    dates = sorted(x["stat_date"] for x in t.daily_misc)
    label = [v.replace(".", "-") for v in re.findall(r"\d{4}[.-]\d\d[.-]\d\d", t.period_label)]
    if (dates != days or sorted(set(d for d, _ in channels)) != days
            or label and label != [days[0], days[-1]]):
        raise ValueError(f"统计日期不符，实际日报 {dates}，来源区间 {label}")
    if (len(set(channels)) != len(channels) or any((d, "全部") not in channels for d in days)
            or any(not c["channel"] or c["read_uv"] is None for c in t.channel_reads)
            or any(c["publish_date"] > days[-1] or c["read_uv"] is None for c in t.source_catalog)
            or any(any(v is None for v in r.values()) for r in t.daily_misc)
            or not t.source_catalog and any(c["read_uv"] for c in t.channel_reads)):
        raise ValueError("趋势区域数据不完整或重复")
    return t


def clean_title(title):
    # The publish list uses NBSP in place of a normal space, and may append 原创.
    text = str(title or "").replace("\u00a0", " ").replace("\n", " ")
    text = text.strip()
    if text.endswith("原创"):
        text = text[: -2].strip()
    return text


def match(works, aliases, row):
    key = row["publish_date"], clean_title(row["title"])
    exact = {k for k, w in works.items() if (w["publish_date"], clean_title(w["title"])) == key}
    mid = row.get("msgid")
    ids = set()
    if mid:
        forms = {mid, mid.removesuffix("_1")}
        ids = {k for k, w in works.items() if w.get("msgid") in forms}
        ids.update(aliases[m] for m in forms if m in aliases)
        if len(exact) > 1 and len(ids) == 1 and not ids - exact:
            bound = next(iter(ids))
            if (aliases.get(mid) == bound and works[bound].get("msgid") == mid
                    and row.get("publish_time") and row["publish_time"] == works[bound].get("publish_time")):
                return bound
        if ids - exact or any(works[k].get("msgid") and works[k]["msgid"] not in forms for k in exact):
            raise ValueError("平台ID、标题、日期或别名冲突")
    if len(exact) > 1:
        raise ValueError("同日同名")
    return next(iter(exact), None)


def cycle_date(wid, age, last, cfg, idle_days=None):
    if idle_days is None:
        gap = (cfg.young_work_interval_days if age <= timedelta(days=7) else
               cfg.middle_work_interval_days if age <= timedelta(days=30) else cfg.old_work_interval_days)
    else:
        gap = (cfg.young_work_interval_days if idle_days <= 7 else
               cfg.middle_work_interval_days if idle_days <= 30 else cfg.old_work_interval_days)
    jitter = int(hashlib.sha256(wid.encode()).hexdigest()[:8], 16) % max(1, gap // 3)
    due = date.fromisoformat(last[:10]) + timedelta(days=gap)
    return due, due - timedelta(days=jitter)


def schedule(works, states, active, now, cfg, forced=(), used=0, recovered=()):
    tasks, ordinary, p1_items = {}, [], []
    recovered = set(recovered or ())
    active = set(active or ())
    for wid, work in works.items():
        state = states.get(wid, {})
        if state.get("hold") or (work.get("note") or "").startswith(("ISOLATED:", "ISOLATED_DUP:", "REVIEW_DUP:")):
            continue
        last = state.get("success") or ""
        if wid not in forced and wid not in recovered and (last[:10] == str(now.date()) or state.get("retry_at", "") > now.isoformat()):
            continue
        pub = datetime.fromisoformat(work.get("publish_time") or work["publish_date"])
        age = now.replace(tzinfo=None) - pub.replace(tzinfo=None)
        reasons = []
        if not last:
            reasons.append("缺少有效历史基线" if state.get("has_snapshot") else "新发表且已出数")
            if state.get("has_snapshot"):
                reasons.append("历史采集时间待核")
            else:
                reasons.append("首次")
        if age <= timedelta(hours=cfg.recent_work_hours) or (
                not work.get("publish_time") and age.days * 24 <= cfg.recent_work_hours):
            reasons.append("近期")
        for day in cfg.checkpoints:
            point = pub.date() + timedelta(days=day)
            if last and last[:10] < str(point) <= str(now.date()):
                reasons.append(f"复盘D+{day}")
        if state.get("error"):
            reasons.append("上次采集失败且已满足重试条件")
            reasons.append("重试")
        if wid in forced or state.get("verify"):
            reasons.append("核验")
        if state.get("fast_growth"):
            reasons.append("正在快速放量且需要关键观察")
        priority = 0 if reasons else 1
        if wid in recovered:
            reasons.append("断档恢复期间识别的活跃作品")
        if wid in active or state.get("changed_signal"):
            reasons.append("活跃")
            if state.get("search_rebound"):
                reasons.append("搜一搜重新产生流量")
            if state.get("recommend_growth"):
                reasons.append("推荐渠道重新增长")
        idle_days = None
        last_active = str(state.get("changed_at") or state.get("last_active") or "")[:10]
        if last_active:
            idle_days = (now.date() - date.fromisoformat(last_active)).days
        elif last:
            idle_days = (now.date() - date.fromisoformat(last[:10])).days
        if last:
            due, start = cycle_date(wid, age, last, cfg)
            if now.date() >= start:
                if not reasons:
                    priority = 2
                    ordinary.append((due, wid, idle_days or 0))
                reasons.append("周期")
                if idle_days is not None and idle_days > 30:
                    reasons.append("长期未变化历史作品")
        if reasons:
            tasks[wid] = dict(priority=priority, reasons=reasons)
            if priority == 1:
                p1_items.append(wid)
    backlog = []
    if cfg.p1_limit:
        overflow = p1_items[cfg.p1_limit:]
        for wid in overflow:
            if tasks.get(wid, {}).get("priority") == 1:
                tasks.pop(wid)
                backlog.append(wid)
    starving = [wid for _, wid, idle in ordinary if idle >= cfg.p2_max_idle_days]
    ordinary_sorted = [wid for _, wid, _ in sorted(ordinary)]
    keep_p2 = []
    for wid in starving + ordinary_sorted:
        if wid not in keep_p2:
            keep_p2.append(wid)
    p2_backlog = keep_p2[max(0, cfg.daily_limit - used):]
    for wid in p2_backlog:
        if wid in starving:
            continue
        tasks.pop(wid, None)
        backlog.append(wid)
    return tasks, backlog


def metrics(article):
    data = {**article.overview, **article.conversion}
    for r in article.channels:
        for k in ("read_uv", "share_uv"):
            data[f"channel/{r['stat_date']}/{r['channel']}/{k}"] = r.get(k)
    for r in article.audience:
        data["audience/" + encode({k: v for k, v in r.items() if k != "ratio"})] = r.get("ratio")
    return {k: float(v) for k, v in data.items() if v not in (None, "")}


def compare(old, new):
    merged = {**old, **new}
    changes = {k: [old.get(k), v] for k, v in new.items() if v != old.get(k)}
    fingerprint = hashlib.sha256(encode(merged).encode()).hexdigest()
    return merged, changes, fingerprint


def baseline(db, account, lane):
    from .schema import NUMERIC_FIELDS, SHEET_02
    saved = {k: json.loads(s) for k, s in db.execute(
        "SELECT work_id,state FROM mp_inc_state WHERE account=? AND lane=?", (account, lane))}
    # Preserve frozen simulation clocks, including intentionally empty states.
    states = {}
    rows = db.execute("SELECT * FROM mp_snapshots WHERE account=? AND window='calendar' "
                      "AND read_uv IS NOT NULL ORDER BY stat_date", (account,))
    for row in rows:
        wid = row["work_id"]
        if wid in saved and lane != "production":
            continue
        values = {k: float(row[k]) for k in NUMERIC_FIELDS[SHEET_02]
                  if k in row.keys() and row[k] is not None}
        state = states.setdefault(wid, {"values": {}, "has_snapshot": True})
        captured = row["captured_at"]
        if captured:
            if any(k in state["values"] and state["values"][k] != v for k,v in values.items()):
                state["changed_at"] = captured
            state["success"] = max(captured, state.get("success", ""))
        state.update(cutoff=row["stat_date"])
        state["values"].update(values)
    for row in db.execute("SELECT * FROM mp_daily_channels WHERE account=?", (account,)):
        if row["work_id"] in states:
            for k in ("read_uv", "share_uv"):
                if row[k] is not None:
                    states[row["work_id"]]["values"][f"channel/{row['stat_date']}/{row['channel']}/{k}"] = float(row[k])
    for row in db.execute("SELECT * FROM mp_audience WHERE account=?", (account,)):
        if row["work_id"] in states and row["ratio"] is not None:
            ident = {k: row[k] for k in ("stat_date", "dimension", "segment")}
            states[row["work_id"]]["values"]["audience/" + encode(ident)] = float(row["ratio"])
    for wid, state in states.items():
        old = saved.get(wid, {})
        if old.get("seeded") or old.get("success"):
            continue
        state["fingerprint"] = compare({}, state["values"])[2]
        saved[wid] = {**old, **state}
    return saved


def save_state(db, account, lane, wid, state):
    db.execute("INSERT OR REPLACE INTO mp_inc_state VALUES(?,?,?,?)", (account, lane, wid, encode(state)))


def _metrics_ready(item, keys):
    return item.get("status") == "成功" and set(keys) <= set(item.get("comparable") or [])


def _deferred(item):
    if item.get("status") == "等待出数":
        return True
    return item.get("status") == "成功" and not item.get("comparable")


def evaluate(plan, results):
    missed, changed, unknown = {}, [], []
    keys = ("read_uv", "like_uv", "save_uv", "share_uv", "follow_uv")
    loss = dict.fromkeys(keys, 0)
    missing = set()
    reads = 0
    saved = 0
    seconds = 0
    for wid, item in results.items():
        if _deferred(item):
            continue
        if not _metrics_ready(item, keys):
            unknown.append(wid)
            missing.update(keys)
            continue
        delta = {k: pair for k, pair in item["changes"].items() if k in item["comparable"]}
        if delta:
            changed.append(wid)
        if wid not in plan:
            saved += 1
            seconds += item["seconds"]
            if delta:
                missed[wid] = delta
        for k in keys:
            if k in delta:
                a, b = delta[k]
                if k == "read_uv":
                    reads += max(0, b-a)
                if wid not in plan:
                    loss[k] += max(0, b-a)
    p0 = [w for w, t in plan.items() if t["priority"] == 0]
    return {"关键覆盖率": (None if any(w in unknown for w in p0) else
                          sum(w in results for w in p0)/len(p0) if p0 else "不适用"),
            "变化作品": len(changed), "覆盖变化": len(changed)-len(missed), "遗漏": missed,
            "未知": unknown, "遗漏新增": {k: None if k in missing else v for k,v in loss.items()},
            "已确认新增阅读": reads, "预计减少下载": saved, "预计节省秒": round(seconds, 2),
            "关键任务": len(p0),
            "关键成功": sum(results.get(w, {}).get("status") in ("成功", "等待出数") for w in p0),
            "变化覆盖率": None if unknown else 1-len(missed)/len(changed) if changed else "不适用",
            "阅读覆盖率": None if "read_uv" in missing else 1-loss["read_uv"]/reads if reads else "不适用"}


def assessment(db, account, day, cfg):
    reports = [json.loads(r[0]) for r in db.execute(
        "SELECT report FROM mp_inc_runs WHERE account=? AND mode='shadow' AND day BETWEEN ? AND ? ORDER BY day",
        (account, str(day-timedelta(days=cfg.shadow_validation_days-1)), str(day)))]
    valid = [r for r in reports if r.get("完成") and r.get("方案对比",{}).get("全量可比较") and not r["告警"] and not r["核验"]
             and not r["未知"] and r["有效作品"] and r["关键任务"] == r["关键成功"]
             and r["遗漏新增"]["follow_uv"] == 0 and r["遗漏新增"]["read_uv"] is not None]
    if len(valid) != cfg.shadow_validation_days:
        return {"连续窗口有效天数": len(valid), "建议": "暂不切换，数据不足或异常"}
    reads = sum(r["已确认新增阅读"] for r in valid)
    changes = sum(r["变化作品"] for r in valid)
    reduction = sum(r["预计减少下载"]/r["有效作品"] for r in valid)/len(valid)
    ok = (reads and changes and sum(r["遗漏新增"]["read_uv"] for r in valid) <= reads*.01
          and sum(len(r["遗漏"]) for r in valid) <= changes*.05 and reduction >= .5)
    return {"平均节省比例": reduction, "建议": "达到数值门槛，需人工核验公式、重复键及映射" if ok else "暂不切换"}

