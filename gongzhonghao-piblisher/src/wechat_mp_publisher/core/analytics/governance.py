"""Build an auditable offline projection. Never bind two stores by sequence number."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path
import argparse
import csv
import hashlib
import json
import sqlite3
from zoneinfo import ZoneInfo

from publisher_store import upsert_mp_alias, upsert_mp_work, next_work_seq
from ..storage import ACCOUNT, PRODUCTION, REFERENCE, inspect_db
from . import daily, history, incremental as inc, pipeline
from .schema import NUMERIC_FIELDS, SHEET_02
from .targeted import TARGETS

SID = "1PyhDGjrGgdfupD90cJUzy6PYxl4DTYHfFsiP-1JIpGI"
FIRST, SECOND = "wx_20261129_01", "wx_20261129_02"
PAIR = {FIRST:("2247484449_1","2026-11-29 13:13:21"), SECOND:("2247484427_1","2026-11-29 13:00:13")}
TABLES = ("mp_works","mp_work_aliases","mp_snapshots","mp_daily_channels","mp_audience",
          "mp_inc_state","mp_inc_version","mp_inc_runs","mp_inc_jobs")
CFG = inc.Settings(collection_mode="incremental")
FIELDS = sorted(NUMERIC_FIELDS[SHEET_02])
TZ = ZoneInfo("Asia/Shanghai")


def dump(path, obj):
    path.write_text(inc.encode(obj),encoding="utf8")


def save_csv(path, header, rows):
    with path.open("w",encoding="utf-8-sig",newline="") as out:
        writer=csv.writer(out)
        writer.writerow(header)
        writer.writerows(rows)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def signature(row):
    return (row["stat_date"],*(float(row[k]) if row.get(k) not in (None,"") else None for k in FIELDS))


def exported(article):
    return dict(stat_date=max(x["stat_date"] for x in article.channels),
                **article.overview, **article.conversion)


def read_grid(data, sheet):
    return [dict(zip(data[sheet][0],r)) for r in data[sheet][1:] if r and r[0]]


def inventory(folder):
    rows = history.read_export(folder/"inventory.json")
    ids = {}
    for r in rows:
        r["title"] = inc.clean_title(r["title"].removesuffix("\n原创").removesuffix("\n已修改"))
        require(r["msgid"] and r["msgid"] not in ids and not r["multiple"],"清单身份不唯一")
        ids[r["msgid"]] = r
    for wid,(mid,stamp) in PAIR.items():
        require(ids[mid]["publish_time"]==stamp and ids[mid]["publish_date"]==stamp[:10],wid+" 时间冲突")
    require(len({ids[m]["url"] for m,_ in PAIR.values()})==2,"同名链接异常")
    return ids


def get_works(db):
    return {r["work_id"]:dict(r) for r in db.execute("SELECT * FROM mp_works WHERE account=?",(ACCOUNT,))}


def evidence(folder,online,ids,local,ref):
    files = defaultdict(list)
    by_title = defaultdict(list)
    for path in sorted((folder.parent/"downloads").rglob("*数据明细*.xls")):
        if "tendency" in path.name:
            continue
        try:
            x=pipeline.parse_article_detail_xls(path)
            sig=signature(exported(x))
        except (ValueError,KeyError):
            continue
        files[sig].append((path,x))
        by_title[inc.clean_title(x.title)].append(str(path))
    works = get_works(local)
    other = get_works(ref)
    clashes = {w for w in works.keys() & other.keys()
               if history.identity(works[w])!=history.identity(other[w])}
    verified = {}
    for wid,r in works.items():
        hits=[x for x in ids.values() if history.identity(x)==history.identity(r)]
        if len(hits)==1 and r["msgid"] in (None,"",hits[0]["msgid"]):
            verified[wid]=hits[0]
    targets = {r["msgid"]:k for k,r in verified.items()}
    audit=[]
    for wid in sorted(clashes):
        for source,db,row in (("production",local,works[wid]),("reference",ref,other[wid])):
            mid=row["msgid"]
            raw=ids[mid]
            target=targets[mid]
            require(history.identity(raw)==history.identity(row) and row["publish_time"]==raw["publish_time"],
                    f"{source}/{wid} 不能确认时间或标题")
            counts=[db.execute("SELECT COUNT(*) FROM "+table+" WHERE account=? AND work_id=?",
                               (ACCOUNT,wid)).fetchone()[0] for table in TABLES[2:5]]
            audit.append([ACCOUNT,wid,mid,row["title"],inc.clean_title(row["title"]),raw["publish_time"],
                          str(PRODUCTION if source=="production" else REFERENCE),
                          "\n".join(by_title[raw["title"]]) or "未取得",*counts,target,
                          "平台 ID、清单标题、精确时间一致 "+raw["url"],
                          "保留正式编号" if source=="production" else "参考库只读，不按同号迁移"])
    save_csv(folder/"同号异作.csv",["account_id","work_id","平台msgid","原始标题","标准化标题","发表时间",
             "数据库","同标题原始文件","快照数","渠道数","画像数","建议归属","判断证据","处理方式"],audit)
    return verified,files,clashes


def project(folder, db, ref):
    data=history.read_export(folder/"sheets-before.json")
    ids=inventory(folder)
    verified,files,clashes=evidence(folder,data,ids,db,ref)
    remote={r["work_id"]:r for r in read_grid(data,"01")}
    require(SECOND not in remote and SECOND not in get_works(db),"第二编号已占用")
    snapshots=read_grid(data,"02")
    by_key={(r["work_id"],r["stat_date"],r["window"]):r for r in snapshots}
    require(len(by_key)==len(snapshots),"快照重复")
    original=history.read_export(folder.parent/"audit-dec20"/"history.json")
    require(original["account"]==ACCOUNT and original["id"]==SID,"账号或表格不符")
    patch, dispute, related = [], [], defaultdict(list)
    def change(sheet, before, after, reason, source):
        patch.append(dict(sheet=sheet,before=before,after=after,reason=reason,source=source,
                          scope={"01":"身份及标题","02":"累计快照及07公式输入","03":"逐日渠道","04":"画像"}[sheet],
                          rollback="原行恢复 before 值，新增行仅清空本次新增字段"))
    if (folder/"final-input.json").exists():
        final=history.read_export(folder/"final-input.json")
        for wid,mid in final["new"].items():
            row=ids[mid]
            require(wid not in remote and wid not in get_works(db) and row["publish_date"]=="2026-12-20","新作冲突")
            require(not any(w["msgid"]==mid for w in get_works(db).values()),"平台号重复")
            fields=dict(work_id=wid,title=row["title"],publish_date=row["publish_date"],
                        publish_time=row["publish_time"],url=row["url"])
            upsert_mp_work(db,ACCOUNT,msgid=mid,**fields)
            upsert_mp_alias(db,ACCOUNT,alias_kind="msgid",alias_value=mid,work_id=wid)
            remote[wid]=fields
            change("01",None,fields,"新增发表，等待出数",mid)
        for bad,good,mid in final["review"]:
            row=ids[mid]
            require(remote[bad]["note"].startswith("REVIEW_DUP:") and remote[bad]["title"]==row["title"]
                    and remote[good]["publish_time"]==row["publish_time"] and remote[good]["title"]==row["title"]
                    and sum(x["title"]==row["title"] for x in ids.values())==1,"重复身份变化")
            for sheet in ("02","03","04"):
                for r in read_grid(data,sheet):
                    if r["work_id"]==bad:
                        change(sheet,r,None,"REVIEW_DUP 历史指标单独隔离，不转给同名作品",mid)
    old=remote[FIRST]
    for wid,(mid,stamp) in PAIR.items():
        row=ids[mid]
        verified[wid]=row
        require(old["title"]==row["title"],"同名标题不一致")
        if wid==FIRST:
            require((old["publish_time"],old["url"])==(stamp,row["url"]),"旧编号身份不一致")
        else:
            require(next_work_seq(db,ACCOUNT,stamp[:10])==2,"新编号与现有序列不符")
            change("01",None,dict(work_id=wid,title=row["title"],publish_time=stamp,
                   publish_date=stamp[:10],url=row["url"]),"同名不同平台 ID，独立建档",mid)
        existing=db.execute("SELECT work_id FROM mp_work_aliases WHERE account=? AND alias_kind='msgid' AND alias_value=?",
                            (ACCOUNT,mid)).fetchone()
        require(existing is None or existing[0]==wid,"已有别名冲突")
        upsert_mp_work(db,ACCOUNT,work_id=wid,title=row["title"],publish_date=stamp[:10],
                       publish_time=stamp,msgid=mid,url=row["url"])
        upsert_mp_alias(db,ACCOUNT,alias_kind="msgid",alias_value=mid,work_id=wid)
    db.execute("DELETE FROM mp_work_aliases WHERE account=? AND work_id=? AND alias_kind IN ('title','title_norm')",
               (ACCOUNT,FIRST))
    for wid in clashes:
        require(history.identity(remote[wid])==history.identity(verified[wid]),"线上身份冲突")
        require(db.execute("SELECT work_id FROM mp_work_aliases WHERE account=? AND alias_kind='msgid' AND alias_value=?",
                           (ACCOUNT,verified[wid]["msgid"])).fetchone()[0]==wid,"别名冲突")
    for r in snapshots:
        wid=r["work_id"]
        if wid==FIRST:
            change("02",r,None,"同日同名历史指标没有唯一文件级平台ID，隔离", "inventory.json")
            continue
        if wid not in clashes:
            continue
        sig=signature(r)
        matches=files[sig]
        require(len({inc.clean_title(x.title) for p,x in matches})==1,"无法确认原始文件 "+wid)
        path,x=matches[0]
        title=inc.clean_title(x.title)
        candidates=[k for k,m in verified.items() if m["title"]==title and
                    m["publish_date"]<=min(c["stat_date"] for c in x.channels)]
        require(len(candidates)==1 and candidates[0] in clashes,"目标不唯一 "+title)
        target=candidates[0]
        related[target].append((r["captured_at"],path,x))
        if target==wid:
            continue
        dest=by_key.get((target,r["stat_date"],r["window"]))
        if not dest:
            action="迁移"
            after=dict(r,work_id=target,采集备注="核实源文件后修正归属")
        elif signature(dest)==sig:
            action="重复清理"
            after=None
        else:
            action="冲突隔离"
            after=None
        change("02",r,after,action,str(path))
        dispute.append([wid,remote[wid]["title"],target,verified[target]["msgid"],title,r["stat_date"],
                        r["read_uv"],r["stay_sec"],r["like_uv"],action,str(path),inc.encode(exported(x)),
                        inc.encode({k:r.get(k) for k in FIELDS}),inc.encode(dest)])
    require(len(dispute)==5,"争议数量变化，需要重新审核")
    save_csv(folder/"争议快照.csv",["原编号","当前标题","候选编号","核实msgid","原始文件标题","统计截止日",
             "阅读","停留秒","点赞","处理","源文件","原始全指标","当前全指标","目标原记录"],dispute)
    for sheet,key_fields,fields,attr in [
            ("03",("work_id","stat_date","channel"),("read_uv","share_uv"),"channels"),
            ("04",("work_id","stat_date","dimension","segment"),("ratio",),"audience")]:
        def key(r):
            return tuple(r[f] for f in key_fields)
        confirmed={}
        for wid,items in related.items():
            for _,path,x in sorted(items,key=lambda item:item[0]):
                for raw in getattr(x,attr):
                    if sheet=="04" and raw.get("ratio") is None:
                        continue
                    item=dict(raw,work_id=wid)
                    item["stat_date"]=item.get("stat_date") or exported(x)["stat_date"]
                    confirmed[key(item)]=(item,str(path))
        supported = defaultdict(set)
        for _,group in files.items():
            for path,x in group:
                for raw in getattr(x,attr):
                    ident=tuple(raw.get(k) for k in key_fields[1:])+tuple(raw.get(k) for k in fields)
                    supported[ident].add(inc.clean_title(x.title))
        for row in read_grid(data,sheet):
            if row["work_id"]==FIRST:
                change(sheet,row,None,"同名缺少唯一身份，隔离","inventory.json")
            if row["work_id"] not in clashes:
                continue
            if key(row) not in confirmed:
                ident=tuple(row.get(k) for k in key_fields[1:])+tuple(row.get(k) for k in fields)
                hits=supported[ident]
                if remote[row["work_id"]]["title"] in hits:
                    continue
                reason="其他标题有同键同值，隔离" if hits else "缺少可确认的原始行，隔离"
                change(sheet,row,None,reason,"；".join(sorted(hits)) or "逐篇导出未匹配")
                continue
            item,path=confirmed.pop(key(row))
            if any(row.get(f)!=item.get(f) and (row.get(f) is None or item.get(f) is None or
                   abs(float(row[f])-float(item[f]))>1e-9) for f in fields):
                change(sheet,row,dict(item,采集备注="按原始明细核对"),"同键值不一致，预演采用原始明细",path)
        for item,path in confirmed.values():
            change(sheet,None,item,"补齐正确归属",path)
    require(not read_grid(data,"06") and not db.execute("SELECT 1 FROM mp_referral WHERE account=?", (ACCOUNT,)).fetchone(),
            "引流非空，需另行核验")
    for sheet in ("01","02","03","04"):
        headers=data[sheet][0]
        records=read_grid(data,sheet)
        for step in [op for op in patch if op["sheet"]==sheet]:
            if step["before"]:
                records.remove(step["before"])
            if step["after"]:
                records.append(step["after"])
        keys={"01":("work_id",),"02":("work_id","stat_date","window"),
              "03":("work_id","stat_date","channel"),"04":("work_id","stat_date","dimension","segment")}[sheet]
        require(len({tuple(r[k] for k in keys) for r in records})==len(records),"修复产生重复键 "+sheet)
        require(all(r["work_id"] in remote or r["work_id"]==SECOND for r in records),"孤立键")
        data[sheet]=[headers]+[[r.get(k) for k in headers] for r in records]
    dump(folder/"sheet-plan.json",patch)
    dump(folder/"projected.json",data)
    return data,ids,verified,patch


def prepare(folder,db):
    with closing(inc.readonly(folder/"reference.bak")) as ref:
        data,ids,verified,patch=project(folder,db,ref)
    inc.migrate(db)
    require(not db.execute("SELECT 1 FROM mp_inc_state").fetchone(),"已有增量状态，停止自动初始化")
    targets=history.read_export(folder/"targeted.json")
    final=history.read_export(folder/"final-input.json") if (folder/"final-input.json").exists() else {}
    require(set(targets)==set(TARGETS)|set(final.get("pair",[])),"定向数据不完整")
    now=datetime.fromisoformat(max(r["at"] for r in targets.values())).replace(tzinfo=TZ)
    old={r["work_id"]:r for r in sorted(read_grid(data,"02"),key=lambda x:x["stat_date"])}
    audit=[]
    for wid,item in targets.items():
        raw=verified[wid]
        require(raw["msgid"]==item["msgid"] and item["status"]=="ok",wid+" 身份或下载异常")
        f=folder/Path(item["file"]).name
        article=pipeline.parse_article_detail_xls(f)
        require(article.title==raw["title"] and exported(article)["stat_date"]==item["cutoff"],wid+" 文件不匹配")
        previous=old.get(wid,{})
        require(not previous or previous["stat_date"]<item["cutoff"],"不得覆盖已有快照")
        require(not db.execute("SELECT 1 FROM mp_snapshots WHERE account=? AND work_id=? AND stat_date>=?",
                              (ACCOUNT,wid,item["cutoff"])).fetchone(),"已存在更新快照")
        existing=db.execute("SELECT work_id FROM mp_work_aliases WHERE account=? AND alias_kind='msgid' AND alias_value=?",
                            (ACCOUNT,item["msgid"])).fetchone()
        require(not existing or existing[0]==wid,"平台别名已被占用")
        upsert_mp_alias(db,ACCOUNT,alias_kind="msgid",alias_value=item["msgid"],work_id=wid)
        upsert_mp_work(db,ACCOUNT,work_id=wid,title=raw["title"],publish_date=raw["publish_date"],
                       msgid=raw["msgid"],publish_time=raw["publish_time"],url=raw["url"])
        state,result=daily.import_one(db,ACCOUNT,wid,raw,f,item["at"],{})
        require(state["values"]["read_uv"]==item["read"],"导入数值不一致")
        audit.append([wid,item["msgid"],item["title"],previous.get("stat_date"),previous.get("read_uv"),
                      item["cutoff"],item["read"],item["attempts"],item["at"],str(f)])
    save_csv(folder/"定向采集.csv",["work_id","平台ID","标题","上次截止","上次阅读","本次截止","本次阅读","尝试次数","采集时间","原文件"],audit)
    bootstrap=history.initialize(db,ACCOUNT,now,CFG,
        {"id":SID,"account":ACCOUNT,"1":data["01"],"2":data["02"],"inventory":list(ids.values())},SID)
    states=inc.baseline(db,ACCOUNT,"production")
    raw_status=history.read_export(folder.parent/"downloads"/"20261220_090004"/"publish_meta.json")
    waiting={x["msgid"] for x in raw_status if x.get("collection_status")=="等待出数"}
    waiting.update(final.get("new",{}).values())
    works=get_works(db)
    for wid,w in works.items():
        s=states.get(wid,{})
        if s.get("hold"):
            status="历史隔离" if s["hold"].startswith("ISOLATED") else "身份冲突"
        elif w.get("msgid") in waiting:
            status="等待出数"
        elif not s.get("has_snapshot"):
            status="历史缺失"
        else:
            status="真实零阅读" if s["values"].get("read_uv")==0 else "正常有效快照"
        if wid in targets and wid in old and targets[wid]["read"]!=old[wid]["read_uv"]:
            s["changed_at"]=targets[wid]["at"]
        s.update(status=status,paused=bool(s.get("hold")),disputed_history=any(
            op["sheet"]=="02" and op["before"]["work_id"]==wid for op in patch))
        inc.save_state(db,ACCOUNT,"production",wid,s)
    require(not db.execute("PRAGMA foreign_key_check").fetchall(),"外键校验失败")
    for table in TABLES[1:6]:
        require(not db.execute(f"SELECT 1 FROM {table} t LEFT JOIN mp_works w USING(account,work_id) "
            "WHERE t.account=? AND w.work_id IS NULL LIMIT 1",(ACCOUNT,)).fetchone(),"孤立记录 "+table)
    for k in set(PAIR)-targets.keys():
        require(not db.execute("SELECT 1 FROM mp_snapshots WHERE account=? AND work_id=?",(ACCOUNT,k)).fetchone(),
                "同名指标禁止复制")
    report=daily.collect(db,ACCOUNT,now,CFG,trend=folder.parent/"audit-dec20"/"verified-trend.xls",dry=True)
    report["数据库"]="隔离内存副本"
    report["状态"]=dict(Counter(json.loads(x[0])["status"] for x in db.execute("SELECT state FROM mp_inc_state")))
    report["初始化"]=bootstrap
    dump(folder/"dry-run.json",report)
    return report


def tables(db):
    out={}
    for table in TABLES:
        info=db.execute("PRAGMA table_info("+table+")").fetchall()
        if not info:
            continue
        keys=[r[1] for r in sorted(info,key=lambda r:r[5]) if r[5]]
        out[table]={inc.encode([row[k] for k in keys]):dict(row) for row in db.execute("SELECT * FROM "+table)}
    return out


def digest(d):
    return hashlib.sha256(inc.encode(d).encode()).hexdigest()


def build(folder):
    before_path=folder/"production.bak"
    print(before_path,ACCOUNT,inspect_db(before_path))
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory=sqlite3.Row
        with closing(inc.readonly(before_path)) as src:
            src.backup(db)
        before=tables(db)
        if (folder/"db-plan.json").exists():
            frozen=history.read_export(folder/"db-plan.json")
            require(frozen["before"]==digest(before) and frozen["account"]==ACCOUNT,"输入已变化，请使用新目录重新预演")
            print("读取已冻结计划，重新生成请使用新目录",len(frozen["changes"]),digest(frozen))
            return
        report=prepare(folder,db)
        after=tables(db)
        changes=[]
        for t in TABLES:
            left,right=before.get(t,{}),after.get(t,{})
            for k in sorted(left.keys()|right.keys()):
                if left.get(k)==right.get(k):
                    continue
                row=right.get(k) or left[k]
                wid=row.get("work_id")
                reason=("新增发表" if str(wid).startswith("wx_20261220_") else "同名拆分及独立补采" if wid in PAIR else "历史状态初始化" if t.startswith("mp_inc")
                        else "指定单篇明细入库")
                changes.append(dict(table=t,key=k,before=left.get(k),after=right.get(k),reason=reason,
                    source="inventory.json + pair.json" if wid in PAIR else "inventory.json" if str(wid).startswith("wx_20261220_") else
                           "projected.json + targeted.json" if t.startswith("mp_inc") else "targeted.json",
                    scope=wid or t,rollback="按主键核对 after 后恢复 before"))
        plan=dict(before=digest(before),after=digest(after),changes=changes,
                  created=sorted(after.keys()-before.keys()),account=ACCOUNT)
        dump(folder/"db-plan.json",plan)
        print("隔离预演",len(changes),report["状态"],report["计划数"],"计划摘要",digest(plan))


def execute(folder,path,rollback,approval=None, *, coordinated=False):
    path=path.resolve()
    require(path.is_file() and path!=REFERENCE and not (REFERENCE.is_file() and path.samefile(REFERENCE)),"拒绝历史库或不存在的库")
    require(not any(path.samefile(folder/n) for n in ("production.bak","reference.bak")),"不可覆盖备份")
    print(path,ACCOUNT,inspect_db(path))
    plan=history.read_export(folder/"db-plan.json")
    require(plan["account"]==ACCOUNT,"计划账户异常")
    if path == PRODUCTION or (PRODUCTION.exists() and path.samefile(PRODUCTION)):
        require(coordinated and (folder/"final-input.json").is_file(),"生产操作仅允许第四阶段联合迁移入口")
        require(approval==digest(plan),"生产操作需显式确认最新计划摘要")
    backup=path.with_name(path.name+datetime.now().strftime(".%Y%m%d%H%M%S%f.bak"))
    with closing(inc.readonly(path)) as src,closing(sqlite3.connect(backup)) as dest:
        src.backup(dest)
        require(dest.execute("PRAGMA integrity_check").fetchone()[0]=="ok","备份损坏")
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        origin,goal=("after","before") if rollback else ("before","after")
        current=digest(tables(db))
        if current==plan[goal]:
            print("已经执行，无变化")
            return
        require(current==plan[origin],"数据已变化，禁止应用过期计划")
        if not rollback:
            inc.migrate(db)
        changes=plan["changes"]
        for step in (reversed(changes) if rollback else changes):
            t=step["table"]
            require(t in TABLES,"未知表")
            if t=="mp_inc_version":
                continue
            old,new=step[origin],step[goal]
            info=db.execute("PRAGMA table_info("+t+")").fetchall()
            cols=[r[1] for r in info]
            pk=[r[1] for r in info if r[5]]
            where=" AND ".join(k+"=?" for k in pk)
            require((new or old)["account"]==ACCOUNT,"非正式账户变更")
            if old and new:
                db.execute("UPDATE "+t+" SET "+",".join(c+"=?" for c in cols)+" WHERE "+where,
                           [new[c] for c in cols]+[old[k] for k in pk])
            elif old:
                db.execute("DELETE FROM "+t+" WHERE "+where,[old[k] for k in pk])
            else:
                db.execute("INSERT INTO "+t+" VALUES("+",".join("?" for _ in cols)+")",[new[c] for c in cols])
        if rollback:
            for t in plan["created"]:
                require(t in ("mp_inc_version","mp_inc_state","mp_inc_jobs","mp_inc_runs"),"回滚表名异常")
                db.execute("DROP TABLE "+t)

        require(digest(tables(db))==plan[goal],"变更后指纹不一致")
        require(db.execute("PRAGMA integrity_check").fetchone()[0]=="ok","数据库损坏")
    print("回滚完成" if rollback else "应用完成",backup)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["dry-run","apply","rollback"])
    parser.add_argument("--folder",type=Path,required=True)
    parser.add_argument("--db",type=Path)
    parser.add_argument("--approve")
    args=parser.parse_args()
    folder=args.folder.resolve()
    if args.action=="dry-run":
        build(folder)
    else:
        execute(folder,args.db or folder/"sandbox.db",args.action=="rollback",args.approve)

