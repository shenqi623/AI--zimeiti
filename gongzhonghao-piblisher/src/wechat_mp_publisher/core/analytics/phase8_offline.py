"""Phase 8 isolated replay. Reads production inputs, writes only the development folder."""
from __future__ import annotations

import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from ..paths import default_data_dir
from ..storage import ACCOUNT, PRODUCTION
from .incremental import clean_title, match, readonly
from .parsers import parse_tendency_xls
from .trend_catalog import (
    assess_inputs,
    build_index,
    default_search_roots,
    pick_account_30d,
    recover_dates,
    rolling_union,
    thirty_day_delta,
)
from .trend_inspect import inspect_tendency

KEYS = ("read_uv", "like_uv", "save_uv", "share_uv", "follow_uv")


def dev_dir(day: str) -> Path:
    path = default_data_dir() / "phase8_dev" / day
    path.mkdir(parents=True, exist_ok=True)
    return path


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf8"))


def _freeze_identity(plan: dict):
    """Planning may only use identities already frozen. Do not load later DB aliases."""
    works = dict(plan.get("works") or {})
    aliases = {}
    for wid, work in works.items():
        mid = str(work.get("msgid") or "").strip()
        if mid:
            aliases[mid] = wid
            aliases[mid.removesuffix("_1")] = wid
    return works, aliases


def _aliases_and_works(plan: dict):
    """URL audit may read the current production library. Strategy planning must not."""
    return _freeze_identity(plan)


def score(plan_ids, observed, total=91, legacy_success=22, legacy_plan=24):
    plan_ids = set(plan_ids) & set(observed)
    changed, missed = [], []
    reads = loss = inter = inter_loss = follow = 0.0
    success = waiting = downloadable = 0
    unknown = []
    for wid, item in observed.items():
        status = item.get("status")
        if wid in plan_ids and status == "成功":
            success += 1
            downloadable += 1
        elif wid in plan_ids and status == "等待出数":
            waiting += 1
        elif wid in plan_ids:
            downloadable += 1
        if status == "等待出数" or (status == "成功" and not item.get("comparable")):
            continue
        if status != "成功" or not set(KEYS) <= set(item.get("comparable") or []):
            unknown.append(wid)
            continue
        delta = {k: pair for k, pair in (item.get("changes") or {}).items() if k in item["comparable"] and k in KEYS}
        if delta:
            changed.append(wid)
        if "read_uv" in delta:
            reads += max(0, delta["read_uv"][1] - delta["read_uv"][0])
        inter_delta = sum(max(0, delta[k][1] - delta[k][0]) for k in ("like_uv", "save_uv", "share_uv") if k in delta)
        inter += inter_delta
        if wid not in plan_ids and delta:
            missed.append(wid)
            if "read_uv" in delta:
                loss += max(0, delta["read_uv"][1] - delta["read_uv"][0])
            inter_loss += inter_delta
            if "follow_uv" in delta:
                follow += max(0, delta["follow_uv"][1] - delta["follow_uv"][0])
    return {
        "计划候选数量": len(plan_ids),
        "计划采集数量": len(plan_ids),
        "等待出数数量": waiting,
        "等待出数": waiting,
        "实际可下载数量": downloadable,
        "实际成功下载数量": success,
        "实际可下载数量_成功": success,
        "阅读遗漏量": loss,
        "阅读遗漏": loss,
        "已确认新增阅读": reads,
        "阅读遗漏比例": None if not reads else loss / reads,
        "阅读遗漏率": None if not reads else loss / reads,
        "变化作品": len(changed),
        "变化作品遗漏量": len(missed),
        "变化作品遗漏": len(missed),
        "变化作品遗漏比例": None if not changed else len(missed) / len(changed),
        "变化作品遗漏率": None if not changed else len(missed) / len(changed),
        "阅读覆盖率": None if not reads else 1 - loss / reads,
        "互动遗漏量": inter_loss,
        "已确认新增互动": inter,
        "互动遗漏比例": None if not inter else inter_loss / inter,
        "互动遗漏率": None if not inter else inter_loss / inter,
        "关注遗漏": follow,
        "可调度分母": total,
        "全量节省比例": None if not total else 1 - len(plan_ids) / total,
        "相对原七天计划差额": len(plan_ids) - legacy_plan,
        "相对原七天成功差额": success - legacy_success,
        "相对原七天差额": success - legacy_success,
        "遗漏作品": missed,
        "不可核验数量": len(unknown),
        "不可核验": unknown,
        "候选原因": "",
    }


def _catalog_payload(path: Path) -> dict:
    parsed = parse_tendency_xls(path)
    info = inspect_tendency(path)
    return {"path": str(path), "info": info, "catalog": parsed.source_catalog, "account_daily": parsed.account_daily}


def _match_delta(delta: dict, works: dict, aliases: dict) -> list[str]:
    ids = set()
    for row in delta.get("grown_rows") or []:
        try:
            wid = match(works, aliases, row)
        except ValueError:
            continue
        if wid:
            ids.add(wid)
    return sorted(ids)


def _universe(day: str, plan: dict, observed: dict, freeze_works: dict) -> dict:
    isolated = list(plan.get("skipped_isolated") or [])
    pending = list(plan.get("pending_new") or [])
    schedulable = sorted(observed)
    freeze_ids = set(freeze_works)
    observed_only = sorted(set(observed) - freeze_ids)
    db = readonly(PRODUCTION)
    try:
        formal = [row[0] for row in db.execute("SELECT work_id FROM mp_works WHERE account=? ORDER BY work_id", (ACCOUNT,))]
        holds = {}
        for wid, state in db.execute("SELECT work_id, state FROM mp_inc_state WHERE account=? AND lane='production'", (ACCOUNT,)):
            holds[wid] = json.loads(state or "{}")
    finally:
        db.close()
    seven_cut = str(date.fromisoformat(day) - timedelta(days=7))
    seven = []
    for wid in schedulable:
        publish = (freeze_works.get(wid) or {}).get("publish_date") or ""
        if not publish and wid in observed_only and pending:
            publish = pending[0].get("publish_date") or ""
        if publish >= seven_cut:
            seven.append(wid)
    fox_pending = next((row for row in pending if "狐狸" in str(row.get("title") or "")), None)
    fox_freeze_match = None
    if fox_pending:
        try:
            fox_freeze_match = match(freeze_works, {str(w.get("msgid")): wid for wid, w in freeze_works.items() if w.get("msgid")}, fox_pending)
        except ValueError:
            fox_freeze_match = None
    excluded = []
    for wid in isolated:
        hold = (holds.get(wid) or {}).get("hold") or ""
        excluded.append({
            "work_id": wid,
            "排除原因": f"历史隔离，hold={hold or '未知'}，冻结时 skipped_isolated，不进入可调度集合",
            "hold": hold,
        })
    return {
        "正式作品总数_当前只读库": len(formal),
        "正式作品中未进入本日可调度或隔离的作品": sorted(set(formal) - set(schedulable) - set(isolated)),
        "冻结作品数量": len(freeze_works),
        "可调度作品数量": len(schedulable),
        "隔离作品数量": len(isolated),
        "可调度作品": schedulable,
        "原七天作品": seven,
        "隔离作品": isolated,
        "排除清单": excluded,
        "观察多出冻结的作品": observed_only,
        "pending_new": pending,
        "fox_identity": {
            "pending_new": bool(fox_pending),
            "freeze_match": fox_freeze_match,
            "freeze_works_contained_fox": "wx_20261224_02" in freeze_works,
            "planning_uses_post_freeze_alias": False,
            "note": "冻结时狐狸是 pending_new，冻结作品集无法匹配。目录恢复不得使用冻结后才写入的 work_id 和别名。",
        },
        "节省比例分母": len(schedulable),
        "禁止使用正式库总数作分母": True,
    }


def replay_day(day: str = "2026-12-25") -> dict:
    root = default_data_dir()
    plan = _load(root / "shadow_v2" / day / "plan.json")
    observed = _load(root / "shadow5" / day / "observed.json")
    works, aliases = _freeze_identity(plan)
    freeze_at = datetime.fromisoformat(plan["at"])
    index = build_index(default_search_roots(), account=ACCOUNT, freeze_at=freeze_at, works=works, aliases=aliases)
    missing = list((plan.get("recovery") or {}).get("missing_dates") or [])
    recovery = recover_dates(index, missing)
    yesterday = str(date.fromisoformat(day) - timedelta(days=1))
    roll2 = rolling_union(index, yesterday, 2)
    roll3 = rolling_union(index, yesterday, 3)
    universe = _universe(day, plan, observed, works)

    current_30 = Path(plan["inputs"]["account_daily_file"])
    previous_row = pick_account_30d(index, str(date.fromisoformat(yesterday) - timedelta(days=1)))
    previous_30 = Path(previous_row["path"]) if previous_row else None
    delta_ids = []
    delta = {"kind": "相邻30天目录差异", "grown_rows": [], "note": "缺少冻结前相邻30天报表"}
    if previous_30 and current_30.exists() and datetime.fromtimestamp(current_30.stat().st_mtime) <= freeze_at.replace(tzinfo=None):
        delta = thirty_day_delta(_catalog_payload(previous_30), _catalog_payload(current_30))
        delta_ids = _match_delta(delta, works, aliases)

    schedulable = set(universe["可调度作品"])
    base = set(plan.get("plan") or {}) & schedulable
    seven = set(universe["原七天作品"])
    full = set(schedulable)
    recovered = set(recovery["recovered_ids"]) & set(works)
    roll2_ids = set(roll2["active"]) & set(works)
    roll3_ids = set(roll3["active"]) & set(works)
    delta_ids = [wid for wid in delta_ids if wid in works]
    strategies = {
        "A": {"plan": sorted(base), "reason": "当前冻结计划", "replayable": True},
        "原七天": {"plan": sorted(seven), "reason": "发表日位于原七天窗口", "replayable": True},
        "理论全量": {"plan": sorted(full), "reason": "可调度作品全集", "replayable": True},
        "G": {"plan": sorted((base | recovered) & schedulable), "reason": "当前策略加历史失败区间的单日目录恢复", "replayable": recovery["status"] != "DEGRADED"},
        "H": {"plan": sorted((base | roll2_ids) & schedulable), "reason": "当前策略加滚动2日单日目录合集", "replayable": roll2["complete"]},
        "I": {"plan": sorted((base | roll3_ids) & schedulable), "reason": "当前策略加滚动3日单日目录合集", "replayable": roll3["complete"]},
        "J": {"plan": sorted((base | set(delta_ids)) & schedulable), "reason": "当前策略加相邻30天目录差异", "replayable": bool(previous_30)},
    }
    k_ids = set(base) | recovered
    k_reason = ["当前策略", "历史失败区间恢复"]
    if roll2["complete"]:
        k_ids |= roll2_ids
        k_reason.append("滚动2日合集")
    if previous_30:
        k_ids |= set(delta_ids)
        k_reason.append("相邻30天目录差异")
    strategies["K"] = {"plan": sorted(k_ids & schedulable), "reason": "+".join(k_reason), "replayable": True}

    scored = {}
    details = []
    denom = len(schedulable)
    legacy_plan = len(seven)
    legacy_success = sum(1 for wid in seven if (observed.get(wid) or {}).get("status") == "成功")
    for name, spec in strategies.items():
        if not spec["replayable"]:
            scored[name] = {"replayable": False, "reason": spec["reason"], "note": "冻结前输入不完整，不可回放", "可调度分母": denom}
            continue
        result = score(spec["plan"], observed, total=denom, legacy_success=legacy_success, legacy_plan=legacy_plan)
        result["replayable"] = True
        result["reason"] = spec["reason"]
        result["候选原因"] = spec["reason"]
        result["成本_计划作品数"] = result["计划候选数量"]
        result["新增作品"] = sorted(set(spec["plan"]) - base)
        scored[name] = result
        plan_ids = set(spec["plan"])
        missed = set(result["遗漏作品"])
        for wid, item in observed.items():
            changes = item.get("changes") or {}
            read_pair = changes.get("read_uv")
            read_delta = None
            if isinstance(read_pair, list) and len(read_pair) == 2 and read_pair[0] is not None and read_pair[1] is not None:
                read_delta = read_pair[1] - read_pair[0]
            details.append({
                "策略": name,
                "work_id": wid,
                "是否计划": "是" if wid in plan_ids else "否",
                "观察状态": item.get("status") or "",
                "阅读变化": "" if read_delta is None else read_delta,
                "是否遗漏": "是" if wid in missed else "否",
                "相对A": "新增" if wid in plan_ids - base else ("减少" if wid in base - plan_ids else "相同"),
                "候选原因": spec["reason"],
                "计划成本": len(plan_ids),
            })

    payload = {
        "day": day,
        "freeze_at": plan["at"],
        "production_shadow_untouched": True,
        "universe": universe,
        "fox_identity": universe["fox_identity"],
        "shadow_acceptance_days_not_inherited": True,
        "index_issues": index["issues"],
        "input_assessment": assess_inputs(index, missing or [yesterday]),
        "recovery": recovery,
        "rolling_2d": roll2,
        "rolling_3d": roll3,
        "thirty_day_delta_ids": delta_ids,
        "thirty_day_previous": str(previous_30) if previous_30 else "",
        "strategies": scored,
        "details": details,
    }
    out = dev_dir(day)
    (out / "replay.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    with (out / "universe_diff.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["work_id", "类别", "排除原因", "hold"])
        writer.writeheader()
        for row in universe["排除清单"]:
            writer.writerow({"work_id": row["work_id"], "类别": "隔离排除", "排除原因": row["排除原因"], "hold": row["hold"]})
        for wid in universe["观察多出冻结的作品"]:
            writer.writerow({"work_id": wid, "类别": "冻结后进入可调度观察", "排除原因": "冻结时 pending_new，观察宇宙计入可调度分母，但目录恢复不得使用冻结后身份", "hold": ""})
        for wid in universe.get("正式作品中未进入本日可调度或隔离的作品") or []:
            writer.writerow({"work_id": wid, "类别": "正式库多出作品", "排除原因": "不属于2026-12-25冻结或观察可调度集合，不进入节省比例分母", "hold": ""})
    with (out / "strategy_detail.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["策略", "work_id", "是否计划", "观察状态", "阅读变化", "是否遗漏", "相对A", "候选原因", "计划成本"])
        writer.writeheader()
        writer.writerows(details)
    summary_rows = []
    for name, spec in scored.items():
        summary_rows.append({
            "策略": name,
            "可回放": "是" if spec.get("replayable") else "否",
            "计划候选数量": spec.get("计划候选数量", ""),
            "等待出数数量": spec.get("等待出数数量", ""),
            "实际可下载数量": spec.get("实际可下载数量", ""),
            "实际成功下载数量": spec.get("实际成功下载数量", ""),
            "阅读遗漏量": spec.get("阅读遗漏量", ""),
            "阅读遗漏比例": spec.get("阅读遗漏比例", ""),
            "变化作品遗漏量": spec.get("变化作品遗漏量", ""),
            "变化作品遗漏比例": spec.get("变化作品遗漏比例", ""),
            "互动遗漏量": spec.get("互动遗漏量", ""),
            "互动遗漏比例": "不适用" if spec.get("互动遗漏比例") is None and spec.get("replayable") else spec.get("互动遗漏比例", ""),
            "关注遗漏": spec.get("关注遗漏", ""),
            "全量节省比例": spec.get("全量节省比例", ""),
            "可调度分母": spec.get("可调度分母", denom),
            "相对原七天计划差额": spec.get("相对原七天计划差额", ""),
            "相对原七天成功差额": spec.get("相对原七天成功差额", ""),
            "不可核验数量": spec.get("不可核验数量", ""),
            "遗漏作品": " ".join(spec.get("遗漏作品") or []),
            "候选原因": spec.get("reason") or "",
            "说明": spec.get("note") or "",
        })
    eval_root = out / "strategy_eval"
    eval_root.mkdir(parents=True, exist_ok=True)
    for name, spec in scored.items():
        folder = eval_root / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "result.json").write_text(json.dumps({
            "strategy": name,
            "day": day,
            "shadow_days_inherited": False,
            "note": "本结果独立保存，不计入正式 Shadow 连续验收天数",
            "result": spec,
        }, ensure_ascii=False, indent=2), encoding="utf8")
    with (out / "strategy_summary.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(summary_rows[0]))
        writer.writeheader()
        writer.writerows(summary_rows)
    return payload


def capability_30d(day: str = "2026-12-25") -> dict:
    root = default_data_dir()
    plan = _load(root / "shadow_v2" / day / "plan.json")
    works, aliases = _freeze_identity(plan)
    freeze_at = datetime.fromisoformat(plan["at"])
    current = _catalog_payload(Path(plan["inputs"]["account_daily_file"]))
    index = build_index(default_search_roots(), account=ACCOUNT, freeze_at=freeze_at, works=works, aliases=aliases)
    yesterday = str(date.fromisoformat(day) - timedelta(days=1))
    previous_path = ""
    previous = None
    previous_row = pick_account_30d(index, str(date.fromisoformat(yesterday) - timedelta(days=1)))
    if previous_row:
        previous_path = previous_row["path"]
        previous = _catalog_payload(Path(previous_path))
    targets = ["wx_20261216_02", "wx_20261220_01"]
    checks = {}
    delta = thirty_day_delta(previous, current) if previous else {"grown_rows": []}
    grown_ids = set(_match_delta(delta, works, aliases)) if previous else set()
    for wid in targets:
        work = works[wid]
        rows = [row for row in current["catalog"] if clean_title(row.get("title")) == clean_title(work["title"]) and row.get("publish_date") == work["publish_date"]]
        prev_rows = []
        if previous:
            prev_rows = [row for row in previous["catalog"] if clean_title(row.get("title")) == clean_title(work["title"]) and row.get("publish_date") == work["publish_date"]]
        checks[wid] = {
            "title_date_matched": bool(rows),
            "current_rows": rows,
            "previous_rows": prev_rows,
            "adjacent_delta_detected": wid in grown_ids,
            "growth_discoverable_before_freeze": wid in grown_ids,
        }
    info = current["info"]
    catalog_fields = set(info.get("catalog_fields") or [])
    account_fields = set(info.get("account_fields") or [])
    return {
        "file": current["path"],
        "period": info.get("period_label"),
        "catalog_fields": sorted(catalog_fields),
        "account_fields": sorted(account_fields),
        "work_daily_reads": False,
        "work_share": "share_uv" in catalog_fields,
        "work_like": "like_uv" in catalog_fields,
        "work_save": "save_uv" in catalog_fields,
        "work_follow": "follow_uv" in catalog_fields,
        "account_daily_share_save": {"share_uv", "save_uv"} <= account_fields,
        "stable_work_id": "msgid" in catalog_fields or "work_id" in catalog_fields,
        "identity_keys": ["publish_date", "title"],
        "delayed_backfill_detectable": False,
        "adjacent_delta_possible": bool(previous),
        "reuse_existing_30d": True,
        "previous_file": previous_path,
        "targets": checks,
        "matrix": [
            {"能力": "作品级逐日阅读", "结论": "否", "依据": "目录只有区间累计 read_uv，账户日表只有账户合计"},
            {"能力": "作品级分享", "结论": "是" if "share_uv" in catalog_fields else "否", "依据": "作品目录字段 " + ",".join(sorted(catalog_fields))},
            {"能力": "作品级点赞", "结论": "是" if "like_uv" in catalog_fields else "否", "依据": "作品目录无点赞字段"},
            {"能力": "作品级收藏", "结论": "是" if "save_uv" in catalog_fields else "否", "依据": "作品目录无收藏字段；账户日表有 save_uv"},
            {"能力": "作品级关注", "结论": "是" if "follow_uv" in catalog_fields else "否", "依据": "作品目录无关注字段"},
            {"能力": "识别历史延迟回补", "结论": "否", "依据": "30天目录是滚动累计，相邻差额同时包含新日进入和旧日滚出，不能定位回补日期"},
            {"能力": "稳定作品标识", "结论": "否", "依据": "目录没有 msgid 或 work_id，只能用发表日和标题匹配"},
            {"能力": "相邻日报差异发现变化", "结论": "部分可以", "依据": "同一作品同一渠道累计阅读上升可记为目录差异，标题日期匹配本身不算增长"},
            {"能力": "复用已有30天报表", "结论": "是", "依据": "冻结输入已包含当日30天报表，前一日30天报表也已在本地"},
        ],
        "note": "只能匹配标题和日期，不能据此判定发现了阅读增长。",
    }


def write_capability(day: str = "2026-12-25") -> dict:
    payload = capability_30d(day)
    out = dev_dir(day)
    (out / "capability_30d.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    with (out / "capability_30d.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["能力", "结论", "依据"])
        writer.writeheader()
        writer.writerows(payload["matrix"])
    return payload


def isolated_url_audit(day: str = "2026-12-25") -> dict:
    import os
    import shutil
    import sqlite3

    from .url_sync import apply_url_fill, load_inventory, plan_url_fill

    root = default_data_dir()
    inventory = load_inventory(root / "runs" / "20261225_090002" / "inventory.json")
    out = dev_dir(day)
    iso = out / "url_iso.db"
    if iso.exists():
        iso.unlink()
    shutil.copy2(PRODUCTION, iso)
    previous = os.environ.get("PUBLISHER_DB")
    os.environ["PUBLISHER_DB"] = str(iso.resolve())
    try:
        db = sqlite3.connect(iso)
        db.row_factory = sqlite3.Row
        plan = plan_url_fill(db, ACCOUNT, inventory)
        before = {
            row["work_id"]: {"msgid": row["msgid"], "url": row["url"]}
            for row in db.execute("SELECT work_id, msgid, url FROM mp_works WHERE account=?", (ACCOUNT,))
        }
        first = apply_url_fill(db, ACCOUNT, plan, bind_verified_msgid=False)
        db.commit()
        second = apply_url_fill(db, ACCOUNT, plan, bind_verified_msgid=False)
        db.commit()
        after = {
            row["work_id"]: {"msgid": row["msgid"], "url": row["url"]}
            for row in db.execute("SELECT work_id, msgid, url FROM mp_works WHERE account=?", (ACCOUNT,))
        }
        db.close()
    finally:
        if previous is None:
            os.environ.pop("PUBLISHER_DB", None)
        else:
            os.environ["PUBLISHER_DB"] = previous

    prod = readonly(PRODUCTION)
    try:
        prod_urls = {
            row["work_id"]: row["url"]
            for row in prod.execute("SELECT work_id, url FROM mp_works WHERE account=?", (ACCOUNT,))
        }
        prod_count = sum(1 for url in prod_urls.values() if str(url or "").strip())
    finally:
        prod.close()

    rows = []
    works = {row["work_id"]: row for row in _works_from_plan(day)}
    confirmed = {row["work_id"]: row for row in plan["confirmed"]}
    missing = {row["work_id"]: row for row in plan["missing_msgid"]}
    conflicts = {row["work_id"]: row for row in plan["conflicts"]}
    for inv in inventory:
        mid = str(inv.get("msgid") or "").strip()
        work = next((item for item in works.values() if mid and str(item.get("msgid") or "") == mid), None)
        if work is None:
            same = [
                item for item in works.values()
                if item.get("publish_date") == inv.get("publish_date") and (item.get("title") or "") == (inv.get("title") or "")
            ]
            work = same[0] if len(same) == 1 else {}
        wid = work.get("work_id") or ""
        db_url = str((before.get(wid) or {}).get("url") or "")
        action = "保持"
        status = "已有URL"
        if wid in confirmed:
            action = "隔离补齐空URL"
            status = "可确认补齐"
        elif wid in missing:
            action = "只核验，不按标题写链"
            status = missing[wid]["status"]
        elif wid in conflicts:
            action = "禁止覆盖"
            status = conflicts[wid]["reason"]
        elif wid in plan["unchanged"]:
            status = "已有有效URL，保持不变"
        rows.append({
            "work_id": wid,
            "msgid": inv.get("msgid") or "",
            "publish_date": inv.get("publish_date") or "",
            "title": inv.get("title") or "",
            "inventory_url": inv.get("url") or "",
            "production_url": str(prod_urls.get(wid) or ""),
            "isolated_url_after": str((after.get(wid) or {}).get("url") or ""),
            "status": status,
            "action": action,
            "production_changed": "否",
        })
    with (out / "url_audit.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    payload = {
        "inventory": len(inventory),
        "confirmed": len(plan["confirmed"]),
        "missing_msgid": len(plan["missing_msgid"]),
        "conflicts": plan["conflicts"],
        "unchanged": len(plan["unchanged"]),
        "first_apply": first,
        "second_apply": second,
        "production_url_count": prod_count,
        "production_untouched": prod_count == sum(1 for url in before.values() if str(url.get("url") or "").strip()),
        "missing_rows": plan["missing_msgid"],
        "rows": rows,
    }
    (out / "url_audit.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    return payload


def _works_from_plan(day: str) -> list[dict]:
    db = readonly(PRODUCTION)
    try:
        return [dict(row) for row in db.execute(
            "SELECT work_id, msgid, title, publish_date, publish_time, url FROM mp_works WHERE account=?",
            (ACCOUNT,),
        )]
    finally:
        db.close()


def isolated_referral_case(day: str = "2026-12-25", observed_at: str = "2026-12-25 11:05:00") -> dict:
    from .referral_observe import build_case

    db = readonly(PRODUCTION)
    try:
        snaps = [
            dict(row)
            for row in db.execute(
                "SELECT stat_date, window, captured_at, read_uv, share_uv, save_uv, follow_uv, stay_sec "
                "FROM mp_snapshots WHERE account=? AND work_id=? ORDER BY captured_at",
                (ACCOUNT, "wx_20261223_02"),
            )
        ]
        fox = db.execute(
            "SELECT work_id, publish_time, msgid, url FROM mp_works WHERE account=? AND work_id=?",
            (ACCOUNT, "wx_20261224_02"),
        ).fetchone()
        existing = [
            dict(row)
            for row in db.execute(
                "SELECT from_id, to_id, entry, window FROM mp_referral WHERE account=? AND from_id=? AND to_id=?",
                (ACCOUNT, "wx_20261224_02", "wx_20261223_02"),
            )
        ]
    finally:
        db.close()
    publish_at = (fox["publish_time"] if fox else "") or "2026-12-24 17:53:50"
    case = build_case(
        "wx_20261224_02",
        "wx_20261223_02",
        publish_at=publish_at,
        effective_at=None,
        confirmed=False,
        target_snapshots=snaps,
        observed_at=observed_at,
    )
    second = build_case(
        "wx_20261224_01",
        "wx_20261223_02",
        publish_at="2026-12-24 15:36:22",
        effective_at=None,
        confirmed=False,
        target_snapshots=snaps,
        observed_at=observed_at,
        counted_targets={"wx_20261223_02"},
    )
    case["second_referral_same_target"] = {
        "from_id": "wx_20261224_01",
        "duplicate_target_growth": second["duplicate_target_growth"],
        "growth": second["concurrent_growth"],
    }
    case["existing_referral_rows"] = existing
    case["fox"] = dict(fox) if fox else {}
    case["snapshots"] = snaps
    case["production_sheet_written"] = False
    out = dev_dir(day)
    (out / "referral_case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf8")
    with (out / "referral_case.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["from_id", "to_id", "stat_date", "window", "source_pv", "click_pv", "entry", "note"])
        writer.writeheader()
        writer.writerows(case["rows"])
    return case
