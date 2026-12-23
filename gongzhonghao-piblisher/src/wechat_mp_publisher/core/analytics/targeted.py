"""Stage only the seven approved details. No business writes."""
import json
import time
from pathlib import Path
from . import daily as d
from . import incremental as inc

TARGETS = ("wx_20261201_03", "wx_20261206_04", "wx_20261206_05", "wx_20261206_06",
           "wx_20261210_04", "wx_20261206_02", "wx_20261212_02")


def fetch(folder, account, db, cfg, *, bindings=None):
    targets = tuple(bindings) if bindings else TARGETS
    works = {r["work_id"]:dict(r) for r in db.execute("SELECT * FROM mp_works WHERE account=?", (account,))}
    assert all(k in works for k in targets)
    path = folder/"targeted.json"
    results = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    with d.web.MpBrowserSession(account_alias="default",headless=True) as session:
        source = d.Browser(session.page, folder, cfg)
        rows = source.inventory()
        if sum((w["publish_date"],inc.clean_title(w["title"])) == (row["publish_date"],row["title"]) for k,w in works.items() if w["msgid"]
               for row in rows if row["msgid"]==w["msgid"]) < 2:
            raise ValueError("清单账户核验失败")
        (folder/"inventory.json").write_text(inc.encode(rows), encoding="utf8")
        for i,wid in enumerate(targets,1):
            if results.get(wid,{}).get("status")=="ok":
                continue
            matches = [r for r in rows if (r["publish_date"],r["title"]) ==
                       (works[wid]["publish_date"],inc.clean_title(works[wid]["title"]))]
            if bindings:
                mid, stamp = bindings[wid]
                matches = [r for r in matches if r["msgid"] == mid and r["publish_time"] == stamp
                           and works[wid]["msgid"] == mid]
            if len(matches)!=1 or not matches[0]["msgid"] or matches[0]["multiple"]:
                raise ValueError(wid)
            m = matches[0]
            aliases=dict(db.execute("SELECT alias_value,work_id FROM mp_work_aliases WHERE account=? AND alias_kind='msgid'",(account,)))
            if inc.match(works,aliases,m)!=wid:
                raise ValueError("身份冲突")
            entry=results[wid]=dict(msgid=m["msgid"],title=m["title"],attempts=0)
            for n in range(cfg.max_retries+1):
                try:
                    entry["attempts"]+=1
                    f=source.detail(m,i)
                    x=d.pipeline.parse_article_detail_xls(f)
                    if inc.clean_title(x.title)!=m["title"] or x.overview.get("read_uv") is None:
                        raise ValueError("标题或阅读缺失")
                    entry.update(status="ok",file=f.name,at=d.captured_at_str(),read=x.overview["read_uv"],
                                 cutoff=max(c["stat_date"] for c in x.channels))
                except Exception as e:
                    entry.update(status=str(e)[:80] if isinstance(e,LookupError) else type(e).__name__)
                    if isinstance(e,(d.web._RateLimitedError,d.web._BrowserClosedError)) or "200013" in str(e) or "系统繁忙" in str(e):
                        path.write_text(inc.encode(results),encoding="utf8")
                        raise
                    if not isinstance(e,(ValueError,LookupError)) and n<cfg.max_retries:
                        time.sleep(cfg.pause_seconds*2**n)
                        source.current=None
                        continue
                break
            path.write_text(inc.encode(results),encoding="utf8")
            print(wid,entry["status"],flush=True)
            d.web._human_pause(8,16)

