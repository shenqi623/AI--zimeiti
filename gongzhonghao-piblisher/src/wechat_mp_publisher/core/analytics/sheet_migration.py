"""Compile cell-level patches from the immutable export; no sheet or row deletion."""
from pathlib import Path
import argparse
from contextlib import closing
from . import governance as g, history, incremental as inc, pipeline
from .schema import HEADERS, UNIQUE_KEYS
from .targeted import TARGETS


def compile_rows(folder):
    data=history.read_export(folder/"sheets-before.json")
    ops=history.read_export(folder/"sheet-plan.json")
    with closing(inc.readonly(folder/"sandbox.db")) as db:
        local=pipeline._load_sheet_records(db,g.ACCOUNT)
    targets=set(history.read_export(folder/"targeted.json"))
    out=[]
    for sid in ("01","02","03","04"):
        name=next(n for n in HEADERS if n.startswith(sid))
        headers=data[sid][0]
        fields=UNIQUE_KEYS[name]
        def key(r):
            return tuple(r[k] for k in fields)
        def array(r):
            return [r.get(k) if r.get(k)!="" else None for k in headers] if r else [None]*len(headers)
        originals=g.read_grid(data,sid)
        index={key(r):(i,r) for i,r in enumerate(originals,2)}
        free=len(data[sid])+1
        changes=[op for op in ops if op["sheet"]==sid]
        for r in local[name]:
            if sid!="01" and r["work_id"] in targets and (key(r) not in index or any(op["before"] and not op["after"] and key(op["before"])==key(r) for op in changes)):
                changes.append(dict(before=None,after=r,source="targeted.json",reason="定向明细补充"))
        for op in changes:
            before,after=op["before"],op["after"]
            if before:
                row,actual=index[key(before)]
                g.require(array(before)==array(actual),"原值已变化")
            else:
                row=free
                free+=1
            out.append(dict(sheet=name,row=row,before=array(before),after=array(after),
                            reason=op["reason"],source=op["source"],scope=name+" 行 "+str(row),
                            rollback="原位置核对 after 后恢复 before，保留格式公式"))
    g.require(len({(o["sheet"],o["row"]) for o in out})==len(out),"行冲突")
    return out


def requests(ops, sheet_ids, rollback=False):
    result=[]
    for op in ops:
        name=op["sheet"]
        g.require(name in HEADERS and name[:2] in ("01","02","03","04"),"禁止写入分析页")
        def cell(v):
            if v is None:
                return {}
            typ="numberValue" if isinstance(v,(float,int)) else "stringValue"
            return {"userEnteredValue":{typ:v}}
        row=op["before" if rollback else "after"]
        result.append({"updateCells":{"start":{"sheetId":sheet_ids[name],"rowIndex":op["row"]-1,"columnIndex":0},
                       "rows":[{"values":[cell(x) for x in row]}],"fields":"userEnteredValue"}})
    return result


def check(ops, values, reverse=False):
    pending=[]
    for op in ops:
        table=values[op["sheet"]]
        row=op["row"]
        raw=table[row-1] if row<=len(table) else []
        actual=[v if v!="" else None for v in raw]
        width=len(op["before"])
        actual=(actual+[None]*width)[:width]
        if actual==op["before" if reverse else "after"]:
            continue
        g.require(actual==op["after" if reverse else "before"],f"远端冲突 {op['sheet']}:{row}")
        pending.append(op)
    return pending


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["dry-run","apply","rollback"])
    parser.add_argument("--folder",type=Path,required=True)
    parser.add_argument("--approve")
    args=parser.parse_args()
    folder=args.folder.resolve()
    ops=compile_rows(folder)
    print("行数",len(ops),"审核摘要",g.digest(ops))
    if args.action=="dry-run":
        g.dump(folder/"cells.json",ops)
    else:
        raise SystemExit("生产操作请使用 analytics.release 联合迁移入口")
