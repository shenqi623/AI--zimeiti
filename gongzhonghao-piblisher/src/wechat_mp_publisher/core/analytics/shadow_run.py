"""Read-only production inputs and a separate seven-day acceptance ledger."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import time

from publisher_store import atomic_write
from . import daily, governance as g, incremental as inc, shadow, sheets
from ..paths import default_data_dir, shadow_home
from ..storage import ACCOUNT, PRODUCTION, db_path, startup, exclusive

ROOT = default_data_dir()
BASE = shadow_home()
CFG = inc.Settings(collection_mode="shadow", sync_diff=False)
METRICS = ["read_uv","like_uv","save_uv","share_uv","follow_uv"]
LABELS = ["阅读","点赞","收藏","分享","关注"]
load = g.history.read_export


def save(path, value):
    atomic_write(path, inc.encode(value))


def eligible(works, states):
    return {w:v for w,v in works.items() if not states.get(w,{}).get("hold") and
            not (v.get("note") or "").startswith(("ISOLATED:","ISOLATED_DUP:","REVIEW_DUP:"))}


def previous_observe_failed(day):
    prev = BASE/str(day-timedelta(days=1))/"report.json"
    if not prev.exists():
        return True
    report = load(prev)
    unknown = report.get("不可核验样本")
    verified = report.get("历史基准已核验")
    target = report.get("独立历史全量目标")
    if report.get("合格") is False:
        return True
    if isinstance(unknown, dict) and unknown:
        return True
    if target and verified is not None and verified < target:
        return True
    return False


def stale_history_ids(works, states, day, previous_failed=False):
    """Historical works whose baseline is missing or stale. Uses only pre-freeze state."""
    forced=set()
    cutoff_limit=str(day-timedelta(days=2))
    for wid, work in works.items():
        if work.get("publish_date","") >= str(day-timedelta(days=7)):
            continue
        state=states.get(wid, {})
        cutoff=str(state.get("cutoff") or "")
        last=str(state.get("success") or "")[:10]
        missing_baseline = (not cutoff or not last)
        if missing_baseline:
            forced.add(wid)
    return forced


def freeze_legacy(now, folder, ledger):
    """Keep the last committed 09:00 freeze until v2 is explicitly enabled."""
    if (folder/"plan.json").exists():
        return
    with closing(inc.readonly(db_path())) as db:
        works=eligible(g.get_works(db),inc.baseline(db,ACCOUNT,"production"))
    failed=previous_observe_failed(now.date())
    forced=stale_history_ids(works, ledger.get("scheduled") or {}, now.date(), failed)
    from .trend_recovery import conservative_fallback, find_tendency_files, load_state, missing_ranges, recover_from_files, save_state, state_path
    trend_file=state_path(BASE)
    trend_state=load_state(trend_file)
    last_active=set(trend_state.get("last_active_ids") or ledger.get("active") or [])
    recovered=set()
    recovery={"status":"空闲"}
    latest_available=str(now.date()-timedelta(days=1))
    missing=missing_ranges(trend_state.get("last_successful_trend_end") or "", latest_available)
    if failed or missing:
        aliases={}
        try:
            with closing(inc.readonly(db_path())) as src:
                for wid, kind, value in src.execute("SELECT work_id, alias_kind, alias_value FROM mp_work_aliases"):
                    if kind in ("msgid","appmsgid","platform"):
                        aliases[wid]=value
                for wid, msgid in src.execute("SELECT work_id, msgid FROM mp_works"):
                    if msgid:
                        aliases[wid]=msgid
        except Exception:
            aliases={}
        recovery=recover_from_files(works, aliases, find_tendency_files(), missing or [[latest_available, latest_available]])
        recovered=set(recovery.get("recovered_ids") or [])
        if not recovered and (failed or missing):
            recovered=set(conservative_fallback(works, now.date(), CFG.fallback_expand_days))
            recovery=dict(recovery, status="保守降级", extra_cost=len(recovered), coverage="不完整")
        trend_state["missing_date_ranges"]=missing
        trend_state["recovery_status"]=recovery.get("status")
        save_state(trend_state, trend_file)
    active=last_active | recovered | set(ledger.get("active") or [])
    tasks,backlog=inc.schedule(works,ledger["scheduled"],active,now,CFG,forced=forced,recovered=recovered)
    save(folder/"plan.json",dict(day=str(now.date()),at=now.isoformat(),works=works,
         plan=tasks,backlog=backlog,baseline=g.digest(ledger),forced=sorted(forced),
         previous_observe_failed=failed,recovered=sorted(recovered),recovery=recovery,
         trend_state=trend_state, planner="legacy-head"))


def freeze(now, folder, ledger):
    if (folder/"plan.json").exists():
        return
    # Production 09:00 still calls this freeze first. Keep HEAD behavior unless v2 is explicit.
    if os.getenv("WECHAT_SHADOW_V2") != "1" and not os.getenv("WECHAT_BASE_INPUTS"):
        return freeze_legacy(now, folder, ledger)
    with closing(inc.readonly(db_path())) as db:
        works=eligible(g.get_works(db),inc.baseline(db,ACCOUNT,"production"))
    failed=previous_observe_failed(now.date())
    forced=stale_history_ids(works, ledger.get("scheduled") or {}, now.date(), failed)
    from .trend_recovery import find_account_trend_files, load_state, missing_ranges, save_state, state_path
    from .schedule_v2 import VERSION, catalog_ids, recover_gap, schedule_v2
    from .plan_report import write_plan_detail, summarize
    trend_file=state_path(BASE)
    trend_state=load_state(trend_file)
    last_active=set(trend_state.get("last_active_ids") or ledger.get("active") or [])
    recovered=set()
    recovery={"status":"空闲"}
    latest_available=str(now.date()-timedelta(days=1))
    missing=missing_ranges(trend_state.get("last_successful_trend_end") or "", latest_available)
    aliases={}
    try:
        with closing(inc.readonly(db_path())) as src:
            for wid, kind, value in src.execute("SELECT work_id, alias_kind, alias_value FROM mp_work_aliases"):
                if kind in ("msgid","appmsgid","platform"):
                    aliases[value]=wid
            for wid, msgid in src.execute("SELECT work_id, msgid FROM mp_works"):
                if msgid:
                    aliases[msgid]=wid
                    aliases[str(msgid).removesuffix("_1")]=wid
    except Exception:
        aliases={}
    from .preflight import load_preflight
    from .base_inputs import load_base_inputs, require_valid
    base=load_base_inputs(folder)
    if os.getenv("WECHAT_BASE_INPUTS") and (not base or not base.get("ok")):
        raise RuntimeError("基础输入无效，禁止静默使用旧文件")
    if base and base.get("ok") and base.get("files"):
        preflight=require_valid(base, account=ACCOUNT)
    else:
        preflight=load_preflight(folder) or {}
    files=find_account_trend_files()
    if preflight.get("trend_file"):
        files=[Path(preflight["trend_file"]), *files]
    daily_active, interval_active = set(), set()
    latest_one = None
    waiting=set()
    inventory={}
    pending_new=[]
    for row in preflight.get("inventory") or []:
        try:
            wid=inc.match(works, aliases, row)
        except ValueError:
            pending_new.append(row)
            continue
        if not wid:
            pending_new.append(row)
            continue
        tip=str(row.get("collection_status") or row.get("data_tip") or "")
        if "等待出数" in tip or "第二日" in tip:
            waiting.add(wid)
        else:
            inventory[wid]={"opened": True}
    for path in files:
        try:
            info=catalog_ids(path, works, aliases)
        except Exception:
            continue
        if info.get("day_count")==1 and info.get("end")==latest_available:
            latest_one=info
        elif info.get("day_count")==2 and info.get("end")==latest_available:
            interval_active |= set(info.get("active") or [])
    if latest_one:
        daily_active=set(latest_one.get("active") or [])
    if failed or missing:
        recovery=recover_gap(works, aliases, files, missing or [[latest_available, latest_available]],
                             trend_state.get("last_successful_trend_end") or "")
        recovered=set(recovery.get("recovered_ids") or [])
        daily_active |= set(recovery.get("daily_active_ids") or [])
        interval_active |= set(recovery.get("interval_active_ids") or [])
        trend_state=dict(trend_state)
        trend_state["missing_date_ranges"]=missing
        trend_state["recovery_status"]=recovery.get("status")
    risk=set()
    if (failed or missing) and not daily_active:
        risk |= last_active
    tasks,backlog,details=schedule_v2(works, ledger["scheduled"], now, daily_active=daily_active,
                                      interval_active=interval_active, last_active=last_active,
                                      recovered=recovered, risk=risk, waiting=waiting, inventory=inventory)
    write_plan_detail(folder/"plan_detail.csv", details)
    freeze_complete=bool(latest_one) and not pending_new
    save(folder/"plan.json",dict(day=str(now.date()),at=now.isoformat(),works=works,
         plan=tasks,backlog=backlog,baseline=g.digest(ledger),forced=sorted(forced),
         previous_observe_failed=failed,recovered=sorted(recovered),recovery=recovery,
         trend_state=trend_state, planner=VERSION, summary=summarize(details, recovery, latest_one),
         activity={"daily":sorted(daily_active),"interval":sorted(interval_active),"last_active":sorted(last_active)},
         pending_new=pending_new, waiting=sorted(waiting), freeze_complete=freeze_complete,
         inputs={"preflight": bool(preflight), "trend_file": (latest_one or {}).get("path") or preflight.get("trend_file") or "",
                 "inventory_at": preflight.get("inventory_at") or "", "used_history_file": not bool(preflight)}))


def sheets_check(folder):
    from ...cli import _account_id
    g.require(_account_id()==ACCOUNT,"账户变化")
    b=sheets.open_backend(spreadsheet_id=g.SID)
    errors=[]
    names=[n for n in b.worksheet_titles() if n in g.pipeline.HEADERS]
    baseline=load(ROOT/"phase5"/"sheets-before.json")
    g.require(set(names)==set(g.pipeline.HEADERS),"缺少业务页")
    b.prefetch(names)
    for n in names:
        from .schema import UNIQUE_KEYS
        data=b.read_all(n)
        if not data or data[0]!=baseline[n[:2]][0]:
            errors.append(n+" 表头异常")
            continue
        keys=[tuple(dict(zip(data[0],row)).get(k) for k in UNIQUE_KEYS[n]) for row in data[1:] if row and row[0]]
        if len(keys)!=len(set(keys)):
            errors.append(n+" 主键重复")
        if n[:2] in ("02","03","04","06") and any(k[0] in ("wx_20261207_03","wx_20261209_05") for k in keys):
            errors.append(n+" 隔离记录回流")
    ranges=["'07 单篇分析'","'12 粉丝分析'"]
    old=load(ROOT/"phase5"/"prodstructure.json")[1]
    for option in ("FORMULA","UNFORMATTED_VALUE"):
        values=sheets._sheets_retry(lambda:b.sh.values_batch_get(ranges,params={"valueRenderOption":option}))["valueRanges"]
        if option=="FORMULA" and old!=values:
            errors.append("分析页公式变化")
        if option!="FORMULA" and any(v in ("#REF!","#DIV/0!","#N/A","#VALUE!","#NAME?","#ERROR!") for t in values for r in t["values"] for v in r):
            errors.append("分析页出现错误值")
    save(folder/"sheets.json",dict(errors=errors,calls=b.api_calls,quota=b.quota_hits))


def status(day, meta, path, prev):
    x=daily.pipeline.parse_article_detail_xls(path)
    g.require(inc.clean_title(x.title)==inc.clean_title(meta["title"]),"导出标题冲突")
    v=inc.metrics(x)
    if "read_uv" not in v:
        raise LookupError("等待出数")
    dates=[r["stat_date"] for r in x.channels]
    if not dates:
        raise LookupError("无可核验统计日期")
    cutoff=max(dates)
    g.require(min(dates)>=meta["publish_date"] and (prev.get("cutoff") or "")<=cutoff<=str(day),"统计日期异常")
    old=prev.get("values",{})
    merged,changes,fp=inc.compare(old,v)
    state=dict(success=daily.captured_at_str(),values=merged,fingerprint=fp,cutoff=cutoff,has_snapshot=True)
    return state,dict(status="成功",changes=changes,comparable=sorted(v.keys() & old.keys()),
                      stale=cutoff<str(day-timedelta(days=1)),cutoff=cutoff)


RESUME_DONE=("成功","等待出数")


def miss_rate(loss, reads):
    if loss is None or reads in (None, 0):
        return None
    return loss / reads


def observe(folder, day, frozen, ledger, statuses, existing=None):
    works=frozen["works"].copy()
    plan=frozen["plan"]
    out=dict(existing or {})
    issues=[]
    web=daily.web
    with web.MpBrowserSession(account_alias="default",headless=True) as session:
        source=daily.Browser(session.page,folder,CFG)
        rows=source.inventory()
        save(folder/"inventory.json",rows)
        with closing(sqlite3.connect(":memory:")) as db,closing(inc.readonly(db_path())) as src:
            db.row_factory=sqlite3.Row
            src.backup(db)
            g.require(db.execute("pragma integrity_check").fetchone()[0]=="ok" and not db.execute("pragma foreign_key_check").fetchall(),"生产库完整性异常")
            current,_,live=daily.reconcile(db,ACCOUNT,rows,issues)
            known=g.get_works(src)
            current=eligible(current,inc.baseline(db,ACCOUNT,"production"))
            for wid,w in current.items():
                if wid not in known:
                    issues.append(wid+" 未在生产库建档")
                    continue
                if wid in works and (g.history.identity(works[wid])!=g.history.identity(w) or
                   works[wid].get("msgid") and works[wid]["msgid"]!=w["msgid"]):
                    raise ValueError(wid+" 身份变化")
                works[wid]=w
        g.require(not issues and set(works)<=live.keys(),"发表身份存在冲突或缺失 "+str(len(issues)))
        ordered=sorted(works,key=lambda w:(live[w]["begin"],w))
        for i,wid in enumerate(ordered,1):
            if (BASE/"paused").exists():
                issues.append("手动暂停")
                break
            meta=live[wid]
            prev_row=out.get(wid) or {}
            if prev_row.get("status") in RESUME_DONE:
                continue
            start=time.monotonic()
            attempts=source.attempts
            reused=False
            limited=False
            try:
                path=shadow.reuse(web.downloads_dir(),ACCOUNT,day,meta)
                reused=bool(path)
                if not path:
                    if meta["msgid"] in statuses:
                        raise LookupError(statuses[meta["msgid"]])
                    for retry in range(CFG.max_retries+1):
                        try:
                            path=source.detail(meta,i)
                            break
                        except (ValueError,LookupError,web._RateLimitedError,web._BrowserClosedError):
                            raise
                        except Exception as exc:
                            if "200013" in str(exc) or "系统繁忙" in str(exc):
                                raise web._RateLimitedError("限频") from exc
                            if retry==CFG.max_retries:
                                raise
                            time.sleep(CFG.pause_seconds*2**retry)
                prev=ledger["observed"].get(wid,{})
                state,r=status(day,meta,path,prev)
                ledger["observed"][wid]=state
                if wid in plan:
                    ledger["scheduled"][wid]=state
            except Exception as exc:
                limited=isinstance(exc,web._RateLimitedError)
                message=str(exc) if isinstance(exc,(ValueError,LookupError)) else type(exc).__name__
                if message=="原任务未导出，等待核验":
                    message=statuses.get(meta["msgid"],message)
                r=dict(status=message)
                if limited or isinstance(exc,web._BrowserClosedError):
                    issues.append("限频或浏览器中断")
            r.update(attempts=source.attempts-attempts,reused=reused,limited=int(limited),seconds=round(time.monotonic()-start,2))
            out[wid]=r
            save(folder/"observed.json",out)
            if issues:
                break
            if r["attempts"]:
                web._human_pause(8,16)
    return works,out,issues


def ratio(a,b):
    return round(1-a/b,6) if b else None


def _ready(row):
    return row.get("status")=="成功" and set(METRICS)<=set(row.get("comparable") or [])


def _deferred_label(row):
    if row.get("status")=="等待出数":
        return "等待出数"
    if row.get("status")=="成功" and not row.get("comparable"):
        return "首次建档"
    return None


def evaluate(day, frozen, works, rows, errors, legacy, elapsed, calls, quota):
    plan=frozen["plan"]
    results={w:rows.get(w,dict(status="未执行")) for w in works}
    initial={w for w,t in plan.items() if "首次" in t["reasons"] and works[w]["publish_date"]<str(day-timedelta(days=7))}
    active={w for w,v in results.items() if _ready(v) and any(k in v.get("changes",{}) for k in METRICS)}
    summary=shadow.compare(day,works,plan,results,active,elapsed,initial,blocked=bool(errors))
    deferred={w:label for w,v in results.items() if (label:=_deferred_label(v))}
    unknown={w:(v["status"] if v["status"]!="成功" else "缺少可比指标")
             for w,v in results.items() if w not in deferred and not _ready(v)}
    scored={w:{**v,"comparable":list(set(v.get("comparable") or []) & set(METRICS))} for w,v in results.items()}
    e=inc.evaluate(plan,scored)
    misses=e["遗漏"]
    interactions=sum(max(0,v[1]-v[0]) for item in scored.values()
                     for k,v in item.get("changes",{}).items()
                     if k in ("like_uv","save_uv","share_uv") and k in item["comparable"])
    lost=sum(e["遗漏新增"][k] or 0 for k in ("like_uv","save_uv","share_uv"))
    success=sum(results[w]["status"]=="成功" for w in plan)
    total=len(works)
    comparable=sum(_ready(v) for v in results.values())
    if unknown:
        errors.append("存在不可核验样本")
    if e["关键任务"]!=e["关键成功"]:
        errors.append("关键任务未全部成功")
    if e["遗漏新增"]["follow_uv"]!=0:
        errors.append("新增关注遗漏或未知")
    if unknown:
        summary["全量可比较"]=False
        summary["历史遗漏率可核验"]=False
    if not comparable or not summary["全量可比较"]:
        errors.append("未完成全量基准")
    history=[w for w in works if works[w]["publish_date"]<str(day-timedelta(days=7))]
    first={w:works[w]["title"] for w,label in deferred.items() if label=="首次建档"}
    return {"验证日期":str(day),"有效作品":total,"原七天实际下载":legacy,"增量计划":len(plan),
            "增量预计实际下载":success,"优先级":{"P"+str(i):sum(t["priority"]==i for t in plan.values()) for i in range(3)},
            "历史重新活跃":sorted(active & set(history)),"历史重新活跃数量":len(active & set(history)),
            "独立历史全量目标":len(history),"历史基准已核验":len([w for w in history if _ready(results[w])]),"抽检数量":0,
            "变化作品数量":e["变化作品"],"遗漏作品":{w:works[w]["title"] for w in misses},
            "遗漏新增":{label:e["遗漏新增"][k] for k,label in zip(METRICS,LABELS)},
            "已确认新增互动":None if unknown else interactions,"遗漏互动":None if unknown else lost,
            "已确认新增阅读":e["已确认新增阅读"],"关键任务成功率":e["关键成功"]/e["关键任务"] if e["关键任务"] else "不适用",
            "阅读增量覆盖率":None if unknown else e["阅读覆盖率"],"变化作品覆盖率":None if unknown else e["变化覆盖率"],
            "阅读增量遗漏率":None if unknown else miss_rate(e["遗漏新增"]["read_uv"], e["已确认新增阅读"]),
            "变化作品遗漏率":None if unknown else miss_rate(len(misses), e["变化作品"]),
            "七日门槛预检":{
                "阅读遗漏不超过1%": None if unknown else (None if not e["已确认新增阅读"] else e["遗漏新增"]["read_uv"]<=e["已确认新增阅读"]*0.01),
                "变化作品遗漏不超过5%": None if unknown else (None if not e["变化作品"] else len(misses)<=e["变化作品"]*0.05),
                "说明":"每日合格只检查不可核验、关键任务、关注遗漏和全量基准。1%/5%/50% 属于连续七日门槛。",
            },
            "理论全量":total,"冻结作品":len(frozen.get("works") or works),
            "增量实际需要下载":sum(1 for w in plan if results[w]["status"] not in ("成功","等待出数")),
            "相对理论全量计划节省":None if (errors or unknown) else ratio(len(plan),total),
            "相对原七天实际下载预计节省":None if (errors or unknown) else ratio(success,legacy),
            "相对原七天预计下载差额":None if (errors or unknown) else success-legacy,"新增基准下载尝试":sum(r.get("attempts",0) for r in rows.values()),
            "异常补采计划":sum("重试" in t["reasons"] or "核验" in t["reasons"] for t in plan.values()),
            "等待出数":sum(v["status"]=="等待出数" for v in results.values()),
            "首次建档":len(first),"首次建档作品":first,"运行秒":round(elapsed,2),
            "Sheets请求次数":calls,"限频次数":quota+summary["A 理论全量"]["限频"],
            "失败重试次数":summary["A 理论全量"]["失败重试次数"],"不可核验样本":unknown,
            "合格":not errors,"不合格原因":errors,"成本对比":summary,
            "生产任务执行状态": None,
            "Shadow执行状态": "失败" if errors else "成功",
            "基准完整性": "完整" if not unknown and summary.get("全量可比较") else "不完整",
            "当日质量门槛": "通过" if not errors else "未通过",
            "七日质量门槛": None,
            "正式切换资格": "未通过",
            "失败原因": errors,
            "建议处理措施": "继续观察，禁止自动切换增量模式" if not errors else "查看本地日报与任务日志，保留不可核验样本"}


def publish(folder, report, ledger):
    day=datetime.fromisoformat(report["验证日期"]).date()
    if ledger.get("last")!=str(day-timedelta(days=1)) or not report["合格"]:
        ledger["days"]=[]
    if report["合格"]:
        ledger["days"].append(str(day))
    ledger["last"]=str(day)
    from .trend_recovery import (
        catalog_active_ids, find_account_trend_files, load_state, mark_trend_failure,
        mark_trend_success, save_state, state_path,
    )
    trend_file=state_path(BASE)
    state=load_state(trend_file)
    article_ok=float(report.get("关键任务成功率") or 0)==1.0
    sheets_ok=not any("Sheets" in str(x) or "同步" in str(x) for x in (report.get("不合格原因") or []))
    trend_ok=False
    trend_info=None
    from .trend_recovery import find_account_trend_files
    files=find_account_trend_files()
    if files:
        try:
            trend_info=catalog_active_ids(files[-1], {})
            trend_ok=bool(trend_info.get("end"))
        except Exception:
            trend_ok=False
    if article_ok:
        state["last_successful_article_at"]=datetime.now().isoformat(timespec="seconds")
    if sheets_ok:
        state["last_successful_sync_at"]=datetime.now().isoformat(timespec="seconds")
    if trend_ok and trend_info:
        active_ids=list(report.get("历史重新活跃") or state.get("last_active_ids") or [])
        if report.get("历史重新活跃") is not None and not report.get("不可核验样本"):
            ledger["active"]=report.get("历史重新活跃",[])
            active_ids=list(ledger["active"])
        state=mark_trend_success(state, start=trend_info.get("start") or "", end=trend_info.get("end") or "",
                                 active_ids=active_ids or list(state.get("last_active_ids") or []),
                                 queried_at=trend_info.get("queried_at"))
    elif not trend_ok:
        state=mark_trend_failure(state, reason="趋势采集或解析失败，保留上次成功水位")
    if report.get("合格"):
        state["last_successful_observation_date"]=str(day)
    else:
        state["trend_data_status"]=state.get("trend_data_status") or "成功"
        if not trend_ok:
            state["note"]="观察失败；趋势水位与活跃名单保持上次成功值"
        else:
            state["note"]="观察失败，趋势水位独立保留"
    save_state(state, trend_file)
    report["连续有效日"]=len(ledger["days"])
    report["连续有效天数"]=report["连续有效日"]
    week=report.get("七日门槛预检") or {}
    week_ok=all(week.get(k) is True for k in ("阅读遗漏不超过1%","变化作品遗漏不超过5%","关注遗漏为0"))
    report["七日质量门槛"]="通过" if week_ok and report.get("合格") and report["连续有效日"]>=7 else "未通过"
    report["正式切换资格"]="未通过"
    if "成本对比" in report:
        report["一次性初始化"]=report["成本对比"]["初始化补采"]
        report["常规增量"]=report["成本对比"]["常规任务"]
    save(folder/"report.json",report)
    def markdown(title, obj):
        lines=["# "+title,""]
        for k,v in obj.items():
            value=json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else str(v)
            lines.append(f"- **{k}**　{value}")
        return "\n".join(lines)
    atomic_write(folder/"日报.md",markdown("公众号 Shadow 验收日报",report))
    if len(ledger["days"])==7:
        days=[load(BASE/d/"report.json") for d in ledger["days"]]
        reads_list=[d.get("已确认新增阅读") for d in days]
        count_list=[d.get("变化作品数量") for d in days]
        loss_list=[(d.get("遗漏新增") or {}).get("阅读") for d in days]
        saving_list=[d.get("相对理论全量计划节省") for d in days]
        comparable=all(v not in (None, "不适用") for v in reads_list+count_list+loss_list+saving_list)
        reads=sum(reads_list) if comparable else None
        count=sum(count_list) if comparable else None
        loss=sum(loss_list) if comparable else None
        missed=sum(len(d.get("遗漏作品") or {}) for d in days) if comparable else None
        saving=sum(saving_list)/7 if comparable else None
        passed=bool(comparable and reads and count and loss<=reads*.01 and missed<=count*.05 and saving>=.5)
        result={"日期":ledger["days"],"阅读遗漏率":loss/reads if reads else None,
                "变化作品遗漏率":missed/count if count else None,"全量平均节省":saving,
                "原七天实际下载":sum(d["原七天实际下载"] for d in days),
                "预计增量下载":sum(d["增量预计实际下载"] for d in days),
                "验收结果":"满足数值门槛，等待人工审核" if passed else "未满足门槛或缺少可比变化",
                "生产模式":"保留原有七天采集，禁止自动切换"}
        atomic_write(BASE/"最终验收.md",markdown("连续七日验收",result))
        save(BASE/"final.json",result)
    save(BASE/"ledger.json",ledger)


def failure_reason(exc):
    if isinstance(exc, str):
        return exc[:140]
    if isinstance(exc, FileNotFoundError):
        missing = getattr(exc, "filename", None) or (exc.args[0] if exc.args else "")
        return f"FileNotFoundError: {missing}"[:240]
    if isinstance(exc, ValueError) and "http" not in str(exc):
        return str(exc)[:140]
    return type(exc).__name__


def production_download_folder(day, frozen_at):
    files=[x for x in daily.web.downloads_dir().glob(day.strftime("%Y%m%d")+"_*") if x.is_dir()]
    files=[x for x in files if x.name>=datetime.fromisoformat(frozen_at).strftime("%Y%m%d_%H%M%S")]
    usable=[x for x in files if (x/"publish_meta.json").is_file()]
    if usable:
        usable.sort(key=lambda p: p.name)
        return usable[-1], files
    expected = (files[0]/"publish_meta.json") if files else daily.web.downloads_dir()/f"{day.strftime('%Y%m%d')}_*/publish_meta.json"
    err = FileNotFoundError(f"缺少生产下载清单 {expected}")
    err.filename = str(expected)
    raise err


def log_stage_error(folder, *, stage, exc, run_id="", attempt_id="", expected_file="", recovery_action=""):
    import traceback
    folder.mkdir(parents=True, exist_ok=True)
    payload = {
        "exception_type": type(exc).__name__,
        "exception_message": str(exc)[:400],
        "traceback": traceback.format_exc()[-4000:],
        "failed_stage": stage,
        "expected_file": expected_file or getattr(exc, "filename", "") or "",
        "actual_path": getattr(exc, "filename", "") or "",
        "run_id": run_id,
        "attempt_id": attempt_id,
        "recovery_action": recovery_action,
    }
    save(folder/"stage_error.json", payload)
    return payload


def write_failure(folder, day, stage, exc):
    folder.mkdir(parents=True, exist_ok=True)
    path=folder/"report.json"
    if path.exists():
        return load(path)
    reason=failure_reason(exc)
    detail=log_stage_error(folder, stage=stage, exc=exc if not isinstance(exc, str) else RuntimeError(exc),
                           recovery_action="保留失败证据，禁止伪造成功")
    report=dict(验证日期=str(day),合格=False,不合格原因=[f"{stage}: {reason}"],
                不可核验样本=None,有效作品=None,实际完成阶段=stage,
                异常详情=detail,
                处理建议="查看本地日报与任务日志，修复后按失败阶段恢复",连续有效日=0)
    save(path, report)
    atomic_write(folder/"日报.md", "# 公众号 Shadow 验收日报\n\n- **验证日期**　"+str(day)+
                 "\n- **合格**　False\n- **实际完成阶段**　"+stage+"\n- **异常原因**　"+reason+"\n")
    return report


def execute(action, codes):
    now=datetime.now(g.TZ)
    day=now.date()
    folder=BASE/str(day)
    ledger_path=BASE/"ledger.json"
    if action=="sync":
        from .shadow_sheet import upload
        upload()
        return
    if action=="reevaluate":
        reevaluate(folder, day)
        return
    if action=="resume-observe":
        resume_observe(folder, day, codes)
        return
    if action=="audit":
        from .shadow_audit import audit_days
        print(json.dumps(audit_days(), ensure_ascii=False, indent=2))
        return
    if action=="pause":
        BASE.mkdir(exist_ok=True)
        atomic_write(BASE/"paused","paused")
        return
    if action=="resume":
        (BASE/"paused").unlink(missing_ok=True)
        return
    if action=="enable":
        g.require(not ledger_path.exists(),"已初始化，不允许重置")
        with closing(inc.readonly(db_path())) as db:
            check=load(ROOT/"phase5"/"acceptance.json")
            g.require(g.digest(g.tables(db))==check["db_after"] and not any(check["errors"]),"验收指纹异常")
            states=inc.baseline(db,ACCOUNT,"production")
            g.require(len(states)==82,"基线异常")
            save(ledger_path,dict(start=str(day+timedelta(days=1)),scheduled=states,observed=states,days=[],active=[]))
    if not ledger_path.exists():
        return
    ledger=load(ledger_path)
    if action in ("enable","status"):
        print("start",ledger["start"],"paused",(BASE/"paused").exists(),"days",ledger["days"],"last",ledger.get("last"))
        return
    if (BASE/"paused").exists() or (BASE/"final.json").exists() or str(day)<ledger["start"]:
        return
    if ledger.get("last")==str(day):
        if action in ("observe","attempt-observe"):
            record_same_day_attempt(folder, day, codes, ledger)
        return
    folder.mkdir(exist_ok=True)
    if action=="freeze":
        try:
            freeze(now,folder,ledger)
        except Exception as exc:
            write_failure(folder, day, "freeze", exc)
            raise
        return
    if action=="check":
        try:
            sheets_check(folder)
        except Exception as exc:
            from .sheets import classify_sheets_error
            save(folder/"sheets.json", dict(errors=["表格核验失败 "+classify_sheets_error(exc)+": "+failure_reason(exc)],
                                            error_class=classify_sheets_error(exc), calls=0, quota=0))
            write_failure(folder, day, "check", exc)
            raise
        return
    if (folder/"started").exists():
        if not (folder/"report.json").exists():
            write_failure(folder, day, "observe", "observe interrupted")
        return
    (folder/"started").touch(exist_ok=False)
    try:
        frozen=load(folder/"plan.json")
        g.require(frozen["baseline"]==g.digest(ledger),"冻结基线变化")
        errors=[]
        issues=[]
        if codes!="0,0,0":
            errors.append("生产采集、同步或校验异常 "+codes)
        check=load(folder/"sheets.json") if (folder/"sheets.json").exists() else {"errors":["缺少表格核验"]}
        errors.extend(check["errors"])
        logs=(folder/"api.log").read_text().splitlines() if (folder/"api.log").exists() else []
        calls=len(logs)+check.get("calls",0)
        quota=logs.count("429")+check.get("quota",0)
        folder_used, candidates = production_download_folder(day, frozen["at"])
        files=[folder_used]
        manifest=load(files[0]/"articles_manifest.json") if (files[0]/"articles_manifest.json").exists() else []
        mids={x["msgid"] for x in manifest if x.get("account")==ACCOUNT and x.get("day")==str(day) and (files[0]/x["file"]).is_file()}
        g.require(len(mids)==len(manifest),"下载清单身份冲突")
        metadata=load(files[0]/"publish_meta.json")
        statuses={x["msgid"]:x.get("collection_status","未知") for x in metadata if x.get("msgid")}
        stopped=sum(x=="限频停止" for x in statuses.values())
        if codes.split(",")[0]!="0" or stopped:
            errors.append("采集异常，停止额外下载")
            works,rows=frozen["works"],{}
        else:
            works,rows,issues=observe(folder,day,frozen,ledger,statuses)
            errors.extend(issues)
        elapsed=(datetime.now(g.TZ)-datetime.fromisoformat(frozen["at"])).total_seconds()
        report=evaluate(day,frozen,works,rows,errors,len(mids),elapsed,calls,quota)
        report["生产任务执行状态"]="成功" if codes=="0,0,0" else "失败"
        report["Shadow执行状态"]="成功" if report.get("合格") else ("部分成功" if rows else "失败")
        report["原七天下载尝试"]=sum(x in ("限频停止","下载失败","已下载") for x in statuses.values())
        report["原七天等待出数"]=sum(x=="等待出数" for x in statuses.values())
        report["限频次数"]+=stopped
        report["成本对比"]["Sheets请求次数"]=calls
        report["成本对比"]["Sheets限频"]=quota
    except Exception as exc:
        reason=failure_reason(exc)
        log_stage_error(folder, stage="observe", exc=exc, recovery_action="生产失败后不读取不存在的结果文件")
        if (folder/"plan.json").exists():
            f=load(folder/"plan.json")
            partial=load(folder/"observed.json") if (folder/"observed.json").exists() else {}
            report=evaluate(day,f,f["works"],partial,[reason],0,(now-datetime.fromisoformat(f["at"])).total_seconds(),None,0)
            report.update(原七天实际下载=None,增量预计实际下载=None,相对原七天预计下载差额=None,异常详情=load(folder/"stage_error.json") if (folder/"stage_error.json").exists() else {})
        else:
            report=dict(验证日期=str(day),合格=False,不合格原因=[reason],不可核验样本=None,有效作品=None,
                        实际完成阶段="observe",处理建议="查看本地日报与任务日志，修复后按失败阶段恢复")
    publish(folder,report,ledger)
    print("shadow",day,report["合格"],report["连续有效日"])


EVAL_REASONS={"存在不可核验样本","关键任务未全部成功","新增关注遗漏或未知","未完成全量基准"}


def reevaluate(folder, day):
    g.require((folder/"plan.json").exists() and (folder/"observed.json").exists(),"缺少冻结计划或观察结果")
    frozen=load(folder/"plan.json")
    rows=load(folder/"observed.json")
    previous=load(folder/"report.json") if (folder/"report.json").exists() else {}
    errors=[reason for reason in previous.get("不合格原因") or [] if reason not in EVAL_REASONS]
    check=load(folder/"sheets.json") if (folder/"sheets.json").exists() else {"errors":["缺少表格核验"],"calls":0,"quota":0}
    for err in check.get("errors") or []:
        if err not in errors:
            errors.append(err)
    works=dict(frozen["works"])
    missing=[wid for wid in rows if wid not in works]
    if missing:
        with closing(inc.readonly(db_path())) as db:
            known=g.get_works(db)
        for wid in missing:
            g.require(wid in known,"观察作品不在正式库 "+wid)
            works[wid]=known[wid]
    ledger=load(BASE/"ledger.json")
    elapsed=previous.get("运行秒") or 0
    calls=previous.get("Sheets请求次数")
    quota=previous.get("限频次数") or 0
    legacy=previous.get("原七天实际下载")
    report=evaluate(day,frozen,works,rows,errors,legacy,elapsed,calls,quota)
    for key in ("原七天下载尝试","原七天等待出数"):
        if key in previous:
            report[key]=previous[key]
    if "成本对比" in report:
        report["成本对比"]["Sheets请求次数"]=calls
        report["成本对比"]["Sheets限频"]=quota
    publish(folder,report,ledger)
    print("shadow-reevaluate",day,report["合格"],report["连续有效日"])


def record_same_day_attempt(folder, day, codes, ledger):
    """Keep the first failure evidence. A later production success is not automatic Shadow acceptance."""
    folder.mkdir(parents=True, exist_ok=True)
    attempts=folder/"attempts"
    attempts.mkdir(exist_ok=True)
    stamp=datetime.now(g.TZ).strftime("%H%M%S")
    dest=attempts/stamp
    dest.mkdir(exist_ok=True)
    original=load(folder/"report.json") if (folder/"report.json").exists() else {}
    frozen=load(folder/"plan.json") if (folder/"plan.json").exists() else {}
    freeze_complete=bool(frozen.get("freeze_complete"))
    production_ok=codes=="0,0,0"
    payload={
        "day": str(day),
        "codes": codes,
        "production_recovered": production_ok,
        "original_shadow_passed": bool(original.get("合格")),
        "original_reasons": original.get("不合格原因") or original.get("失败原因") or [],
        "freeze_complete": freeze_complete,
        "shadow_acceptable": bool(production_ok and freeze_complete and original.get("合格")),
        "status": "生产恢复成功、Shadow不可验收" if production_ok and not freeze_complete else (
            "同日重跑已记录" if production_ok else "同日重跑仍失败"),
        "note": "保留首次失败记录，不覆盖 plan.json / report.json，不重复累计验收有效天数",
        "ledger_last": ledger.get("last"),
    }
    if not freeze_complete:
        payload["shadow_acceptable"]=False
        payload["status"]="生产恢复成功、Shadow不可验收" if production_ok else payload["status"]
    save(dest/"attempt.json", payload)
    print("shadow-attempt", day, payload["status"])
    return payload


def resume_observe(folder, day, codes="unknown"):
    """Continue an interrupted observe from the frozen plan. Never rebuild today's plan."""
    from .shadow_audit import parse_log_codes
    g.require((folder/"plan.json").exists(),"缺少冻结计划，禁止补验")
    g.require(not (BASE/"paused").exists(),"Shadow 已暂停")
    frozen=load(folder/"plan.json")
    g.require(frozen.get("day")==str(day),"冻结计划日期不一致")
    logged=parse_log_codes(str(day))
    g.require(logged.get("codes"), "缺少真实任务日志退出码，禁止补验")
    if codes in ("unknown", "", None):
        codes=logged["codes"]
    g.require(codes==logged["codes"], "传入退出码与真实日志不一致，禁止伪造成功状态")
    existing=load(folder/"observed.json") if (folder/"observed.json").exists() else {}
    limited=any(r.get("limited") or r.get("status")=="_RateLimitedError" for r in existing.values())
    if limited:
        time.sleep(max(60.0, CFG.pause_seconds*16))
    ledger=load(BASE/"ledger.json")
    previous=load(folder/"report.json") if (folder/"report.json").exists() else {}
    errors=[]
    if codes not in ("0,0,0","unknown"):
        errors.append("生产采集、同步或校验异常 "+codes)
    check=load(folder/"sheets.json") if (folder/"sheets.json").exists() else {"errors":["缺少表格核验"],"calls":0,"quota":0}
    errors.extend(check.get("errors") or [])
    folder_used, _candidates = production_download_folder(day, frozen["at"])
    files=[folder_used]
    metadata=load(files[0]/"publish_meta.json") if (files[0]/"publish_meta.json").exists() else []
    statuses={x["msgid"]:x.get("collection_status","未知") for x in metadata if x.get("msgid")}
    started=time.monotonic()
    works,rows,issues=observe(folder,day,frozen,ledger,statuses,existing=existing)
    errors.extend(issues)
    elapsed=(previous.get("运行秒") or 0)+round(time.monotonic()-started,2)
    report=evaluate(day,frozen,works,rows,errors,previous.get("原七天实际下载") or 0,elapsed,
                    previous.get("Sheets请求次数"), previous.get("限频次数") or 0)
    for key in ("原七天下载尝试","原七天等待出数","正式生产耗时秒"):
        if key in previous:
            report[key]=previous[key]
    report["Shadow额外耗时秒"]=round((previous.get("Shadow额外耗时秒") or 0)+(time.monotonic()-started),2)
    report["补验"]="使用采集前冻结计划继续观察，未用后续数据重建当日计划"
    report["生产任务执行状态"]="成功" if codes=="0,0,0" else "失败"
    report["Shadow执行状态"]="成功" if report.get("合格") else "部分成功"
    publish(folder,report,ledger)
    print("shadow-resume",day,report["合格"],report["连续有效日"])


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("action",choices=["enable","status","freeze","check","observe","pause","resume","sync","reevaluate","resume-observe","audit","attempt-observe"])
    cli.add_argument("--codes",default="unknown")
    args=cli.parse_args()
    current = startup(ACCOUNT)
    g.require(current == PRODUCTION or bool(os.getenv("WECHAT_RUNTIME_DIR")), "仅允许读取正式库或隔离库")
    if args.action=="pause":
        execute(args.action,args.codes)
    else:
        with exclusive("wechat-release"):
            execute(args.action,args.codes)

