"""Opt-in daily collection. Business writes are atomic with job completion."""
import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ..storage import db_path, exclusive, startup
from publisher_store import (add_mp_review, next_work_seq, upsert_mp_alias,
                             upsert_mp_work, upsert_mp_account_daily)
from .. import mp_stats_scrape as web
from . import incremental as inc, pipeline
from .quality import assess
from .schema import SHEET_02, SHEET_05, record_key
from .util import captured_at_str, metrics_hash
from .work_id import publish_time_from_send_time


def card_meta(card, begin):
    if "已发表" not in card["status"] or "已删除" in card["status"]:
        return None
    stamp = publish_time_from_send_time(card.get("sendTime"))
    day = stamp[:10] if stamp else web._parse_row_date(card.get("timeText", ""))
    title = re.sub(r"\s+(原创|已修改)$", "", card["title"].strip()).strip()
    return dict(title=inc.clean_title(title), publish_date=str(day or ""), publish_time=stamp,
                msgid=f"{card['appmsgId']}_1" if card.get("appmsgId") else None,
                content_kind=card.get("contentKind"), url=card.get("articleUrl") or None,
                image_count=None if card.get("imageCountEvidence") == "list_cover_only" else card.get("imageCount"),
                multiple=card.get("multiple"), begin=begin)


class Browser:
    def __init__(self, page, folder, cfg):
        self.page, self.folder, self.cfg = page, folder, cfg
        page.set_default_timeout(cfg.timeout_ms)
        self.current = None
        self.attempts = 0
        if not web.check_login(page).logged_in:
            raise RuntimeError("登录失效，请重新登录")

    def cards(self, begin):
        web._goto_publish_list(self.page, begin=begin, count=10)
        web._human_pause(2.5, 4.5)
        cards = web._list_page_cards(self.page)
        if not cards:
            body = self.page.inner_text("body")
            if "200013" in body or "系统繁忙" in body:
                raise web._RateLimitedError("发表记录限流")
            if not web.check_login(self.page).logged_in:
                raise RuntimeError("登录失效")
        return cards

    def inventory(self):
        rows, seen = [], set()
        for i in range(self.cfg.max_pages):
            cards = self.cards(i*10)
            signature = tuple((c.get("appmsgId"), c.get("title")) for c in cards)
            if signature in seen:
                raise RuntimeError("发表列表重复页，无法确认分页完整")
            seen.add(signature)
            rows.extend(m for c in cards if (m := card_meta(c, i*10)))
            if len(cards) < 10:
                break
        else:
            raise RuntimeError("发表清单超过页数上限")
        if not rows:
            raise RuntimeError("未找到发表清单")
        return rows

    def trend(self, days):
        page = self.page
        web._goto_content_analysis(page)
        web._open_traffic_tab(page)
        # Require an explicit selection; a default 30-day export is unsafe.
        control = page.locator(".weui-desktop-picker__input:visible, .weui-desktop-picker__value:visible").first
        control.click(timeout=5000)
        for day in (days[0], days[-1]):
            target = datetime.fromisoformat(day)
            panels = page.locator(".weui-desktop-picker__panel_day:visible")
            for panel in panels.all():
                header = panel.locator(".weui-desktop-picker__panel__hd").inner_text()
                if re.findall(r"[0-9]+", header) != [str(target.year), str(target.month)]:
                    continue
                cells = panel.locator("td")
                numbers = [v.strip() for v in cells.all_inner_texts()]
                index = numbers.index("1") + target.day - 1
                if numbers[index] != str(target.day):
                    raise ValueError("日历布局无法核验")
                cells.nth(index).locator("a").click(timeout=5000)
                break
            else:
                raise RuntimeError("无法唯一定位日期 " + day)
        button = page.get_by_text("确定", exact=True)
        if button.count() == 1 and button.is_visible():
            button.click()
        web._human_pause(2, 4)
        return web._download_first_visible(page, self.folder, "trend")

    def detail(self, meta, index):
        if self.current != meta["begin"]:
            cards = self.cards(meta["begin"])
            self.current = meta["begin"]
        else:
            cards = web._list_page_cards(self.page)
        found = [c for c in cards if card_meta(c, meta["begin"]) == meta]
        if len(found) != 1:
            raise ValueError("发表清单变动，需重新核验")
        card = found[0]
        if card["dataDisabled"] or card["dataBtn"] < 0:
            raise LookupError("等待出数" if "第二日" in card["dataTip"] else "来源暂不可用")
        self.attempts += 1
        return web._click_publish_data_and_download(self.page, card_idx=card["idx"],
            data_btn_idx=card["dataBtn"], title_hint=meta["title"], dest=self.folder, file_idx=index)

    def fans(self):
        return web.scrape_user_analysis(self.page, dest=self.folder, days=7)


def reconcile(db, account, rows, review):
    rows = [dict(m, title=inc.clean_title(m["title"])) for m in rows]
    works = {w["work_id"]: dict(w) for w in db.execute("SELECT * FROM mp_works WHERE account=?", (account,))}
    aliases = dict(db.execute("SELECT alias_value, work_id FROM mp_work_aliases WHERE account=? AND alias_kind='msgid'", (account,)))
    counts = Counter((m["publish_date"], re.sub(r"\s+(原创|已修改)$", "", m["title"]).strip()) for m in rows)
    ids = Counter(m["msgid"] for m in rows)
    live = {}
    if works and rows:
        known = {(w["msgid"],w["publish_date"],w["title"]) for w in works.values() if w["msgid"]}
        if known and not any((m["msgid"],m["publish_date"],m["title"]) in known for m in rows):
            raise RuntimeError("正式账户与浏览器清单没有共同平台ID、日期及标题，停止写入")
    titles = dict(db.execute("SELECT alias_value,work_id FROM mp_work_aliases WHERE account=? AND alias_kind='title'", (account,)))
    for m in rows:
        m = dict(m, title=re.sub(r"\s+(原创|已修改)$", "", m["title"]).strip())
        key = m["publish_date"], m["title"]
        mid = m["msgid"]
        try:
            if not all(key) or not mid:
                raise ValueError("缺少平台ID、发表日期或标题")
            if m.get("multiple"):
                raise ValueError("多图文缺少篇序")
            if counts[key] > 1 and not (aliases.get(mid) in works and works[aliases[mid]].get("msgid") == mid and works[aliases[mid]].get("publish_time") == m.get("publish_time") and m.get("publish_time")):
                raise ValueError("清单同日同名")
            if ids[mid] > 1:
                raise ValueError("清单平台ID重复")
            datetime.fromisoformat(key[0])
            wid = inc.match(works, aliases, m)
            bound = titles.get(m["title"])
            if not aliases.get(mid) and bound and bound != wid and (bound not in works or works[bound]["publish_date"] == key[0]):
                raise ValueError("已有标题别名冲突")
            if not wid:
                seq = next_work_seq(db, account, key[0])
                wid = f"wx_{key[0].replace('-', '')}_{seq:02d}"
            prior = works.get(wid, {})
            fields = dict(msgid=mid, publish_time=m.get("publish_time"), url=m.get("url"))
            fields = {k:v for k,v in fields.items() if v not in (None, "")}
            if any(prior.get(k) != v for k,v in fields.items()):
                upsert_mp_work(db, account, work_id=wid, title=m["title"], publish_date=m["publish_date"], **fields)
            if mid not in aliases:
                upsert_mp_alias(db, account, alias_kind="msgid", alias_value=mid, work_id=wid)
            works[wid] = {**works.get(wid, {}), **m}
            aliases[mid] = wid
            live[wid] = m
        except ValueError as e:
            review.append([{"title":key[1],"publish_date":key[0],"msgid":mid}, str(e)])
    return works, aliases, live


def import_one(db, account, wid, meta, path, at, previous):
    article = pipeline.parse_article_detail_xls(path)
    if inc.clean_title(article.title) != inc.clean_title(meta["title"]):
        raise ValueError("单篇标题冲突")
    values = inc.metrics(article)
    if "read_uv" not in values:
        raise LookupError("单篇阅读数据尚未提供")
    cutoff = max((r["stat_date"] for r in article.channels), default=None)
    if not cutoff:
        raise LookupError("无可确认统计日期")
    if cutoff < max(meta["publish_date"], previous.get("cutoff", "")) or cutoff > at[:10]:
        raise ValueError("单篇统计日期异常")
    if any(r["stat_date"] < meta["publish_date"] for r in article.channels):
        raise ValueError("渠道数据早于发表时间")
    if any(v < 0 for v in values.values()):
        raise ValueError("出现负数指标，需核验")
    merged, changes, fingerprint = inc.compare(previous.get("values", {}), values)
    result = pipeline.ImportResult(True, "")
    if changes or previous.get("cutoff") != cutoff:
        pipeline._import_article(db, account, path, at, result, verified=(wid, meta, article))
        if result.errors:
            raise ValueError(result.errors[0])
    else:
        result.observed[SHEET_02] = {}
        row = dict(work_id=wid, window="calendar", stat_date=cutoff, **article.overview, **article.conversion)
        result.observed[SHEET_02][record_key(SHEET_02, row)] = row
    state = dict(success=at, attempt=at, cutoff=cutoff, fingerprint=fingerprint, values=merged,
                 changed_at=at if changes else previous.get("changed_at"))
    return state, dict(changes=changes, comparable=sorted(values.keys() & previous.get("values", {}).keys()),
                       observed=result.observed, cutoff=cutoff, warnings=result.warnings)


def persist(db, key, report):
    db.execute("INSERT OR REPLACE INTO mp_inc_runs VALUES(?,?,?,?)", (*key, inc.encode(report)))
    db.commit()


def sync(account, db, key, report):
    try:
        result = pipeline.sync_sheets(account=account, diff_only=True)
        report["表格"] = dict(ok=result.ok, errors=result.errors, written=result.written, verified=result.verified, api_calls=result.api_calls, quota_hits=result.quota_hits,
                            rows=sum(s.updated+s.added for s in result.sheets) if result.ok else None)
        if result.ok:
            report["上次同步成功"] = captured_at_str()
    except Exception as e:
        report["表格"] = dict(ok=False, errors=[type(e).__name__])
    if "方案对比" in report:
        report["方案对比"]["Sheets请求次数"]=report["表格"].get("api_calls")
        report["方案对比"]["Sheets限频"]=report["表格"].get("quota_hits")
    persist(db, key, report)


def seed(db, account, lane, works, states):
    db.executemany("INSERT OR IGNORE INTO mp_inc_state VALUES(?,?,?,?)",
                   ((account, lane, wid, inc.encode(states.get(wid, {}))) for wid in works))


def collect(db, account, now, cfg, source=None, trend=None, dry=False, forced=()):
    started = time.monotonic()
    mode, day = cfg.collection_mode, now.date()
    key = account, mode, str(day)
    days = inc.window(day, cfg)
    at = captured_at_str(now)
    lane = "shadow" if mode == "shadow" else "production"
    existing = db.execute("SELECT report FROM mp_inc_runs WHERE account=? AND mode=? AND day=?", key).fetchone()
    prior = json.loads(existing[0]) if existing else {}
    if prior.get("完成") and mode == "shadow" and not dry and not prior.get("告警"):
        return prior
    warnings, review = [], []
    before = pipeline._load_sheet_records(db, account) if not dry else {}
    rows = source.inventory() if source else []
    works, aliases, live = reconcile(db, account, rows, review)
    states = inc.baseline(db, account, lane)
    if mode == "shadow":
        # Honor bootstrap holds; don't start the simulator from a partial local history.
        initial = inc.baseline(db, account, "production")
        for wid, s in initial.items():
            if s.get("source") == "sheet" or s.get("hold"):
                states.setdefault(wid, dict(s))
                if s.get("hold"):
                    states[wid]["hold"] = s["hold"]
    held = {wid for wid,w in works.items() if states.get(wid, {}).get("hold")
            or (w.get("note") or "").startswith(("ISOLATED:", "ISOLATED_DUP:", "REVIEW_DUP:"))}
    for wid in held:
        works.pop(wid)
        live.pop(wid, None)
    actual = inc.baseline(db, account, "observed") if mode == "shadow" else states
    if mode == "shadow" and not dry:
        production = inc.baseline(db, account, "production")
        for wid in works:
            production.setdefault(wid, {"seeded": True})
        seed(db, account, "production", works, production)
    if not dry:
        seed(db, account, lane, works, states)
        if mode == "shadow":
            seed(db, account, "observed", works, actual)
        db.commit()
    observed = {}
    active, catalog = set(), []
    try:
        if not trend and not source:
            raise ValueError("只读计划未提供本地趋势表")
        table = inc.validate(trend or source.trend(days), days)
    except web._RateLimitedError:
        raise
    except Exception as e:
        message = str(e) if isinstance(e, ValueError) else type(e).__name__
        warnings.append(f"趋势表不可用，待恢复，不推断零阅读。{message}")
    else:
        for entry in table.source_catalog:
            try:
                wid = inc.match(works, aliases, entry)
                if not wid:
                    raise ValueError("未匹配")
                active.add(wid)
            except ValueError as e:
                wid = None
                review.append([entry, str(e)])
            catalog.append(dict(entry, work_id=wid))
        if not dry:
            for r in table.account_daily:
                pipeline.upsert_mp_account_daily(db, account, dict(r, metrics_hash=metrics_hash(r)))
                observed.setdefault(SHEET_05, {})[record_key(SHEET_05, r)] = r
    if not dry:
        for wid in active:
            states.setdefault(wid, {})["active_window"] = [days[0], days[-1]]
            inc.save_state(db, account, lane, wid, states[wid])
    if set(forced) - works.keys():
        raise ValueError("强制采集ID不属于正式账户")
    jobs = {wid: (json.loads(task), status, json.loads(result)) for wid, task, status, result in db.execute(
        "SELECT work_id,task,status,result FROM mp_inc_jobs WHERE account=? AND mode=? AND day=?", key)}
    used = sum(task["priority"] == 2 for task, _, _ in jobs.values())
    pending = {w for w, (t, status, _) in jobs.items() if status == "待采集" and t["priority"] == 2}
    # Reserve pending slots once, even on repeated same-day starts.
    plan, backlog = inc.schedule(works, states, active, now, cfg, forced, used)
    backlog = [w for w in backlog if w not in pending]
    if mode == "shadow" and prior.get("冻结"):
        plan = prior["计划"]
        backlog = prior["积压"]
        if prior["来源"]:
            catalog = prior["来源"]
        else:
            warnings.append("冻结时趋势缺失，本日不计入验收")
    else:
        for wid, (task, status, _) in jobs.items():
            if wid not in plan and wid in works and status == "待采集" and task["priority"] <= 2:
                plan[wid] = task
    if len(backlog) >= cfg.backlog_warning and backlog:
        warnings.append(f"普通补采积压 {len(backlog)} 篇")
    targets = dict(plan)
    if mode in ("full", "shadow"):
        for wid in works:
            targets.setdefault(wid, dict(priority=3, reasons=["全量"]))
    report = {"清单条数": len(rows) if source else None, "统计区间": days if observed.get(SHEET_05) or catalog else None, "数据库": str(db_path()), "模式": mode, "日期": str(day), "期望区间": days,
              "历史作品": len(works), "有效作品": len(live) if source else None,
              "来源": catalog, "活跃": len(active) if catalog else None, "计划": plan,
              "计划数": len(plan), "执行目标": len(targets), "积压": backlog, "冻结": True,
              "核验": review, "告警": warnings, "完成": False,
              "首次": sum("首次" in t["reasons"] for t in plan.values()),
              "周期": sum(t["priority"] == 2 for t in plan.values())}
    report["优先级"] = {f"P{i}":sum(t["priority"] == i for t in plan.values()) for i in range(3)}
    report["P0原因"] = dict(Counter(reason for t in plan.values() if t["priority"] == 0
                                   for reason in t["reasons"] if reason not in ("活跃","周期")))
    report["多原因作品"] = sum(len(t["reasons"]) > 1 for t in plan.values())
    report["额外命中"] = sum(len(t["reasons"])-1 for t in plan.values())
    report["暂停调度"] = sorted(held)
    if dry:
        return report
    existing_reviews = {inc.encode(json.loads(r[0])) for r in db.execute(
        "SELECT payload_json FROM mp_review_queue WHERE account=? AND kind='incremental_identity' AND status='open'",
        (account,))}
    for item in review:
        issue = {"issue":item}
        if inc.encode(issue) not in existing_reviews:
            add_mp_review(db, account, kind="incremental_identity", payload=issue)
            existing_reviews.add(inc.encode(issue))
    for wid, task in targets.items():
        db.execute("INSERT OR IGNORE INTO mp_inc_jobs VALUES(?,?,?,?,?,?,?)",
                   (*key, wid, inc.encode(task), "待采集", "{}"))
    persist(db, key, report)
    results = {wid: result for wid, (_, status, result) in jobs.items() if status != "待采集"}
    halted = False
    for index, wid in enumerate(sorted(targets, key=lambda w: (targets[w]["priority"], live.get(w, {}).get("begin", 0), w)), 1):
        if wid in results and wid not in forced and (
                results[wid]["status"] == "成功" or results[wid].get("retry_at", "") > now.isoformat()):
            continue
        start = time.monotonic()
        reused=False
        prior_attempts = getattr(source,"attempts",0)
        limited = 0
        previous = actual.get(wid, {})
        task = targets[wid]
        attempt = captured_at_str(datetime.now(now.tzinfo))
        db.execute("SAVEPOINT detail")
        try:
            if wid not in live:
                raise LookupError("清单缺失或身份待核验")
            for n in range(cfg.max_retries+1):
                try:
                    path = None
                    if mode=="shadow" and isinstance(source,Browser):
                        from .shadow import reuse
                        path=reuse(web.downloads_dir(),account,day,live[wid])
                        reused=bool(path)
                    if not path:
                        path = source.detail(live[wid], index)
                    break
                except (web._RateLimitedError, web._BrowserClosedError, ValueError, LookupError):
                    raise
                except Exception as e:
                    if "200013" in str(e) or "系统繁忙" in str(e):
                        raise web._RateLimitedError("限流") from e
                    if n == cfg.max_retries:
                        raise
                    time.sleep(cfg.pause_seconds * 2**n)
            state, result = import_one(db, account, wid, live[wid], path, attempt, previous)
            result["status"] = "成功"
        except Exception as e:
            db.execute("ROLLBACK TO detail")
            halted = isinstance(e, (web._RateLimitedError, web._BrowserClosedError)) or "登录失效" in str(e)
            limited = int(isinstance(e,web._RateLimitedError))
            count = previous.get("failures", 0)+1
            retry = (now + timedelta(hours=min(24, 2**min(count, 4)))).isoformat()
            message = str(e) if isinstance(e, (ValueError, LookupError)) else type(e).__name__
            if isinstance(e, ValueError):
                add_mp_review(db, account, kind="detail_conflict", payload={"id":wid,"reason":message})
            state = dict(previous, attempt=attempt, failures=count, error=message, retry_at=retry)
            result = dict(status=message if isinstance(e, LookupError) else "失败", error=message, retry_at=retry)
        if states.get(wid, {}).get("active_window"):
            state["active_window"] = states[wid]["active_window"]
        if mode == "shadow":
            inc.save_state(db, account, "observed", wid, state)
        if mode != "shadow" or wid in plan:
            simulated = state
            if mode == "shadow" and "error" in state:
                simulated = {**states.get(wid, {}), **{k:state[k] for k in ("attempt","error","failures","retry_at")}}
            inc.save_state(db, account, lane, wid, simulated)
        earlier=results.get(wid,{})
        result["reused"]=reused
        result["attempts"]=earlier.get("attempts",0)+getattr(source,"attempts",0)-prior_attempts
        result["limited"]=earlier.get("limited",0)+limited
        result["seconds"] = time.monotonic()-start+earlier.get("seconds",0)
        results[wid] = result
        db.execute("UPDATE mp_inc_jobs SET task=?,status=?,result=? WHERE account=? AND mode=? AND day=? AND work_id=?",
                   (inc.encode(task), result["status"], inc.encode(result), *key, wid))
        db.execute("RELEASE detail")
        db.commit()
        if halted:
            warnings.append("限流、登录失效或浏览器中断，保留未完成任务")
            break
        if wid in live:
            time.sleep(cfg.pause_seconds)

    for result in results.values():
        for sheet, records in result.get("observed", {}).items():
            observed.setdefault(sheet, {}).update(records)
    if not halted:
        db.execute("SAVEPOINT fans")
        try:
            fans = pipeline.ImportResult(True, "")
            pipeline._import_fans(db, account, source.fans(), fans)
            observed.update(fans.observed)
            warnings.extend(fans.errors)
        except Exception as e:
            db.execute("ROLLBACK TO fans")
            warnings.append("粉丝数据不可用 " + type(e).__name__)
        finally:
            db.execute("RELEASE fans")
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        warnings.append("SQLite 完整性异常")
    statuses = {wid: r["status"] for wid,r in results.items()}
    if any(s == "清单缺失或身份待核验" for s in statuses.values()):
        warnings.append("发表清单未覆盖全部目标，未匹配项保留历史值")
    if len(review) >= cfg.anomaly_threshold or "失败" in statuses.values():
        warnings.append("存在待核验作品或下载失败")
    context = {"mode":"all", "errors":warnings, "articles":[
        {"title": wid, "collection_status": status} for wid,status in statuses.items()]}
    summary = assess(before, observed, context, [], at)
    summary["by_work"] = {
        wid: (f"已核对，截止 {r['cutoff']}，来源日期较早" if r.get("cutoff") and r["cutoff"] < days[-1]
              else "成功，指标已更新" if r.get("changes") else "成功，指标未变" if r["status"] == "成功"
              else r.get("error", r["status"]))
        for wid,r in results.items()
    }
    db.execute("INSERT OR REPLACE INTO mp_collection_runs VALUES(?,?,?)",
               (account, now.strftime("%Y%m%d_%H%M%S"), inc.encode(summary)))
    report.update({"完成": not halted, "状态":dict(Counter(statuses.values())),
                   "跳过":len(works)-len(results), "单篇截止":{w:r.get("cutoff") for w,r in results.items()}})
    if mode == "shadow":
        evaluated = {wid:dict(results.get(wid, {"status":"未执行"}),
                              stale=results.get(wid, {}).get("cutoff", "") < days[-1])
                     for wid in targets}
        from .shadow import compare
        initial={w for w,t in plan.items() if "首次" in t["reasons"] and works[w]["publish_date"]<str(day-timedelta(days=7))}
        report["方案对比"]=compare(day,works,plan,evaluated,active,time.monotonic()-started,initial,
                                  blocked=bool(review or halted or warnings))
        report.update(inc.evaluate(plan, evaluated))
        if not report["方案对比"]["全量可比较"]:
            report["变化覆盖率"]=report["阅读覆盖率"]=None
    else:
        report["变化作品"] = sum(bool(r.get("changes")) for r in results.values())
    report["过期截止"] = {w:r["cutoff"] for w,r in results.items() if r.get("cutoff") and r["cutoff"] < days[-1]}
    report["成功"] = sum(v == "成功" for v in statuses.values())
    report["失败"] = sum(v == "失败" for v in statuses.values())
    report["未完成"] = sorted(set(targets) - set(results))
    report["状态明细"] = {w:r.get("error", r["status"]) for w,r in results.items()}
    report["下载减少比例估计"] = 1 - len(plan)/len(works) if works else "不适用"
    persist(db, key, report)
    if mode == "shadow":
        report["验收"] = inc.assessment(db, account, day, cfg)
        persist(db, key, report)
    if cfg.sync_diff:
        sync(account, db, key, report)
    return report


def run(account, mode, config, trend, dry, headless, force, sync_only, history=None):
    startup(account)
    if not account or account.lower().startswith(("default", "archived_default")):
        raise ValueError("需要正式账户")
    cfg = inc.Settings(**json.loads(Path(config).read_text(encoding="utf-8-sig"))) if config else inc.Settings()
    if mode:
        cfg = replace(cfg, collection_mode=mode)
    now = datetime.now(ZoneInfo(cfg.timezone))
    if history and (not dry or sync_only or cfg.collection_mode != "incremental"):
        raise ValueError("--history 仅用于 incremental --dry-run 隔离预演")
    if dry:
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            with closing(inc.readonly(db_path())) as src:
                src.backup(db)
            inc.migrate(db)
            if history:
                import os
                from .history import initialize, read_export
                audit = initialize(db, account, now, cfg, read_export(history), os.getenv("SPREADSHEET_ID"))
            report = collect(db, account, now, cfg, trend=trend, dry=True, forced=force)
            if history:
                report["历史核验"] = audit
            return report
    with exclusive("mp", "daily", account):
        inc.backup()
        with pipeline.database() as db:
            if not db.in_transaction:
                db.execute("BEGIN")
            inc.migrate(db)
            db.commit()
            if sync_only:
                report = {}
                sync(account, db, (account,"sync",str(now.date())), report)
                return report
            folder = web.downloads_dir() / now.strftime("daily_%Y%m%d_%H%M%S")
            folder.mkdir(exist_ok=True)
            try:
                with web.MpBrowserSession(account_alias="default", headless=headless) as browser:
                    source = Browser(browser.page, folder, cfg)
                    report = collect(db, account, now, cfg, source, trend, forced=force)
            except Exception as exc:
                db.rollback()
                reason = type(exc).__name__
                if isinstance(exc, (ValueError, RuntimeError)) and "http" not in str(exc):
                    reason = str(exc)[:160]
                report = {"模式":cfg.collection_mode, "完成":False, "告警":[reason], "数据库":str(db_path())}
                summary = assess({}, {}, {"mode":"all","errors":[reason]}, [], captured_at_str(now))
                db.execute("INSERT OR REPLACE INTO mp_collection_runs VALUES(?,?,?)",
                           (account, now.strftime("%Y%m%d_%H%M%S_%f"), inc.encode(summary)))
                db.commit()
            (folder/"report.json").write_text(inc.encode(report), encoding="utf8")
            return report

