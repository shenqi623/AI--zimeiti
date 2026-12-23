"""One approved batch. Reconcile live fingerprints before every transition."""
import argparse
import json
import os
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import governance as g, sheet_migration as sm, sheets
from ..storage import exclusive, startup

TEST = "1r9nE3ThqD4XHYodv_CfbDL9ZOicDwLrRLgKEaiSjA9I"
load = g.history.read_export
require = g.require


def normalize(grid):
    result = {}
    for name, rows in grid.items():
        out = []
        for row in rows:
            v = ["" if x is None else int(x) if isinstance(x,float) and x.is_integer() else x for x in row]
            while v and v[-1] == "":
                v.pop()
            out.append(v)
        while out and not out[-1]:
            out.pop()
        result[name] = out
    return result


def projection(folder):
    raw = load(folder/"sheets-before.json")
    before = normalize({k:v for k,v in raw.items() if k not in ("07","12")})
    after = normalize(before)
    ops = load(folder/"cells.json")
    require(sm.check(ops,{o["sheet"]:before[o["sheet"][:2]] for o in ops})==ops,"补丁原值不符")
    for op in ops:
        rows = after[op["sheet"][:2]]
        while len(rows)<op["row"]:
            rows.append([])
        rows[op["row"]-1] = op["after"]
    after = normalize(after)
    for key, fields in {"01":[0],"02":[0,1,2],"03":[0,1,2],"04":[0,1,2,3]}.items():
        keys=[tuple(r[i] for i in fields) for r in after[key][1:] if r]
        require(len(keys)==len(set(keys)),key+" 重复键")
    return before,after


def snapshot(b, expected):
    def get():
        return b.sh.fetch_sheet_metadata(params={"fields":"sheets(properties(sheetId,title,gridProperties))"})
    meta=sheets._sheets_retry(get)
    # The independent acceptance tab was added after the phase 5 fingerprint.
    meta["sheets"]=[x for x in meta["sheets"] if not (
        x["properties"]["title"]=="14 增量采集验收" and x["properties"]["sheetId"]==140014)]
    names=[s["properties"]["title"] for s in meta["sheets"] if s["properties"]["title"][:2] in expected]
    names+=["07 单篇分析","12 粉丝分析"]
    raw=sheets._sheets_retry(lambda:b.sh.values_batch_get(
        ["'"+n.replace("'","''")+"'" for n in names],params={"valueRenderOption":"FORMULA"}))["valueRanges"]
    require(len(raw)==len(names),"读取不完整")
    return normalize({n[:2]:r.get("values",[]) for n,r in zip(names[:-2],raw)}),[meta,raw[-2:]]


def patch(before,after):
    ops=[]
    for name in sm.HEADERS:
        k=name[:2]
        if k not in ("01","02","03","04"):
            continue
        a,b=before[k],after[k]
        require(a[0]==b[0],"表头已变化")
        for i in range(1,max(len(a),len(b))):
            left=a[i] if i<len(a) else []
            right=b[i] if i<len(b) else []
            if left==right:
                continue
            width=max(len(left),len(right))
            require(width<=len(a[0]),"额外列禁止覆盖")
            ops.append(dict(sheet=name,row=i+1,before=left+[None]*(width-len(left)),
                            after=right+[None]*(width-len(right))))
    return ops


def identify(value, hashes):
    matches=[k for k,v in hashes.items() if v==g.digest(value)]
    require(len(matches)==1,"检测到批次以外的变化，禁止覆盖，重新预演")
    return matches[0]


def run(folder,action,production,approval):
    from ...cli import _account_id
    require(_account_id()==g.ACCOUNT,"账户异常")
    sid=g.SID if production else TEST
    path=g.PRODUCTION if production else folder/"sandbox.db"
    if production:
        require(startup(g.ACCOUNT)==path,"生产路径错误")
        require(datetime.now(g.TZ).hour not in (8,9,10) or action=="dry-run","生产采集保护时段")
    else:
        require(path.is_file() and not path.samefile(g.PRODUCTION),"隔离库异常")
    before,after=projection(folder)
    if not production:
        before=normalize(load(folder/"test4.json"))
    structure=load(folder/"prodstructure.json")
    plan=load(folder/"db-plan.json")
    batch=dict(sid=sid,db=g.digest(plan),sheet=g.digest(load(folder/"cells.json")),
               structure=g.digest(structure),before=g.digest(before),after=g.digest(after))
    code=g.digest(batch)
    print("batch",code,flush=True)
    b=sheets.open_backend(spreadsheet_id=sid)
    require(b.sh.id==sid,"表格身份错误")
    def inspect():
        grid,live=snapshot(b,before)
        require(g.digest(live)==batch["structure"],"结构或公式变化")
        with closing(g.inc.readonly(path)) as db:
            left=identify(g.tables(db),{k:plan[k] for k in ("before","after")})
        right=identify(grid,{k:batch[k] for k in ("before","after")})
        return left,right
    if action!="dry-run":
        require(approval==code,"批次未确认")
    if production and action=="apply":
        require((folder/"inventory.json").exists(),"缺少当日清单")
        record=folder/code
        record.mkdir(exist_ok=True)
        backup=record/("before-"+uuid.uuid4().hex+".db")
        import sqlite3
        with closing(g.inc.readonly(path)) as src, closing(sqlite3.connect(backup)) as dst:
            src.backup(dst)
            dst.row_factory=sqlite3.Row
            require(dst.execute("pragma integrity_check").fetchone()[0]=="ok" and
                    g.digest(g.tables(dst))==plan["before"],"备份与批次不符，请检查恢复日志")
        grid,live=snapshot(b,before)
        require(grid==before and live==structure,"备份前表格变化")
        snap=backup.with_suffix(".json")
        g.dump(snap,[grid,live,batch])
        require(load(snap)==[grid,live,batch],"表格备份不完整")
        print("backups",backup,snap,flush=True)
    dbstate,remote=inspect()
    print("DB",dbstate,"Sheets",remote,flush=True)
    if action=="dry-run":
        return
    require(approval==code,"批次未确认")
    require(action!="apply" or dbstate==remote=="before","部分完成请使用 resume")
    root=folder/code
    root.mkdir(exist_ok=True)
    def log(stage):
        with (root/"journal.jsonl").open("a",encoding="utf8") as f:
            f.write(json.dumps([datetime.now(g.TZ).isoformat(),stage])+"\n")
            f.flush()
            os.fsync(f.fileno())
    reverse=action=="rollback"
    goal="before" if reverse else "after"
    if dbstate==remote==goal:
        log("verified "+goal)
        return
    prefix=uuid.uuid4().hex
    g.dump(root/(prefix+".json"),dict(batch=batch,db=dbstate,remote=remote,
           values=before if remote=="before" else after))
    log([prefix,action,dbstate,remote])
    def database():
        if dbstate!=goal:
            require(inspect()[0]==dbstate,"数据库变化")
            require(g.digest(load(folder/"db-plan.json"))==batch["db"],"计划变化")
            log("database begin")
            g.execute(folder,path,reverse,batch["db"],coordinated=True)
            log("database committed")
    def spreadsheet():
        if remote!=goal:
            require(inspect()==(dbstate if reverse else goal,remote),"写前状态变化")
            ops=patch(before,after)
            log(["sheet begin",len(ops)])
            b.sh.batch_update({"requests":sm.requests(ops,{o["sheet"]:b._ws_get(o["sheet"]).id for o in ops},reverse)})
            log("sheet committed")
    try:
        if reverse:
            spreadsheet()
            require(inspect()[1]==goal,"表格回滚未核验")
            database()
        else:
            database()
            spreadsheet()
        require(inspect()==(goal,goal),"最终核验失败")
        log("verified "+goal)
        print("verified",goal,b.api_calls,b.quota_hits)
    except Exception as exc:
        log(["interrupted",type(exc).__name__])
        raise


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["dry-run","apply","resume","rollback"])
    parser.add_argument("--folder",type=Path,required=True)
    parser.add_argument("--production",action="store_true")
    parser.add_argument("--approve")
    args=parser.parse_args()
    with exclusive("wechat-release" if args.production else "wechat-rehearsal"):
        run(args.folder.resolve(),args.action,args.production,args.approve)

