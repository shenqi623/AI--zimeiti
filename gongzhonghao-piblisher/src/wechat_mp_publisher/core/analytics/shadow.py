"""Compare frozen cohorts against the same download pass, never a seven-day proxy."""
from datetime import timedelta

METRICS=("read_uv","like_uv","save_uv","share_uv","follow_uv")


def _ready(row):
    return row.get("status")=="成功" and set(METRICS)<=set(row.get("comparable") or [])


def _deferred(row):
    if row.get("status")=="等待出数":
        return True
    return row.get("status")=="成功" and not row.get("comparable")


def compare(day,works,plan,observed,active,elapsed,initial,*,blocked=False):
    universe=set(works)
    recent={wid for wid,w in works.items() if w["publish_date"]>=str(day-timedelta(days=7))}
    old=universe-recent
    usable={wid for wid,r in observed.items() if _ready(r)}
    deferred={wid for wid,r in observed.items() if _deferred(r)}
    missing=universe-usable-deferred
    def costs(ids):
        rows=[observed[w] for w in ids if w in observed]
        return {"候选":len(ids),"尝试次数":sum(r.get("attempts",0) for r in rows),
                "下载成功":sum(r.get("status")=="成功" for r in rows),
                "等待出数":sum(r.get("status")=="等待出数" for r in rows),
                "限频":sum(r.get("limited",0) for r in rows),
                "单篇处理秒":round(sum(r.get("seconds",0) for r in rows),2),
                "失败重试次数":sum(max(0,r.get("attempts",0)-1) for r in rows),
                "复用下载":sum(bool(r.get("reused")) for r in rows),
                "无结果":sum(w not in observed or observed[w].get("status")=="未执行" for w in ids)}
    def misses(ids):
        return {w:changes for w in sorted((usable-ids)&universe)
                if (changes:={k:v for k,v in observed[w]["changes"].items()
                              if k in observed[w]["comparable"]})}
    history=misses(recent)
    result={"A 理论全量":costs(universe),"B 原7天":costs(recent),"C 冻结增量":costs(set(plan)),
            "初始化补采":costs(set(plan)&initial),"常规任务":costs(set(plan)-initial),
            "独立基准补充":costs(old-set(plan)),"重新活跃成本":costs(old&active),
            "历史重新活跃":sorted(old&active),"原7天遗漏阅读变化":
            {w:v["read_uv"] for w,v in history.items() if "read_uv" in v},
            "增量遗漏变化":misses(set(plan)),"历史不可比较":sorted(missing&old),
            "历史遗漏率可核验":bool(old) and not (missing&old) and not blocked,
            "全量可比较":bool(universe) and not missing and not blocked,
            "实际采集耗时秒":round(elapsed,2),"Sheets请求次数":0,
            "口径":"A 为单轮实采，B/C 为同轮子集投影。单篇处理时间不含共享步骤。未知样本不计入覆盖。"}
    return result


def reuse(root,account,day,meta):
    """A recent missing export is unknown, never trigger a second legacy pass."""
    import json
    mid=meta.get("msgid")
    if not mid:
        raise ValueError("缺少平台身份")
    hits=[]
    for file in root.glob("*/articles_manifest.json"):
        if str(day).replace("-","") not in file.parent.name:
            continue
        for r in json.loads(file.read_text(encoding="utf8")):
            if (r.get("account"),r.get("day"),r.get("msgid"))!=(account,str(day),mid):
                continue
            path=(file.parent/r["file"]).resolve()
            if (path.parent!=file.parent.resolve() or not path.is_file()
                    or r.get("publish_date")!=meta["publish_date"]
                    or r.get("publish_time")!=meta.get("publish_time")):
                raise ValueError("复用清单身份或文件异常")
            hits.append(path)
    if len(hits)>1:
        import hashlib
        digests={hashlib.sha256(path.read_bytes()).hexdigest() for path in hits}
        if len(digests)!=1:
            raise ValueError("同一平台ID重复导出")
        hits=sorted(set(hits), key=lambda path: path.parent.name)
    if hits:
        return hits[-1]
    if meta["publish_date"]>=str(day-timedelta(days=7)):
        raise LookupError("原任务未导出，等待核验")
    return None
