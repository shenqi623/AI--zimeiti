"""Idempotent share registry. Never retry an ambiguous write blindly."""
import json
import os
import re
import unicodedata
from datetime import date
from pathlib import Path

BOOK="16rQKhWzdggy0gOe53CRLLmC-KVH478iFhXjxuVXeC04"
TABS={"wallpaper":"壁纸","emoji":"表情包"}
HEAD=["归档日期","素材名称","完整分享信息（复制此格）","分享状态"]
ROOT=Path(__file__).resolve().parent


def key(name):
    return unicodedata.normalize("NFKC",name).casefold().rstrip(" .")


def records(home,kind=None,day=None):
    result={}
    for path in sorted(home.glob("*links-*.json")):
        m=re.fullmatch(r"(emoji-)?links-(\d{4}-\d{2}-\d{2})\.json",path.name)
        if not m:
            continue
        category="emoji" if m[1] else "wallpaper"
        if (kind and kind!=category) or (day and day!=m[2]):
            continue
        stamp=date.fromisoformat(m[2]).isoformat()
        for entry in json.loads(path.read_text("utf8")).values():
            if entry.get("stage")!="complete":
                continue
            name,url,code=(entry[k] for k in ("name","url","passcode"))
            if not name or not url.startswith("https://pan.quark.cn/s/") or not code:
                raise ValueError("Invalid saved share")
            ident=(TABS[category],stamp,key(name))
            if ident in result:
                raise ValueError("Duplicate local record")
            result[ident]=[stamp,name,f"链接：{url}  提取码：{code}","永久有效"]
    return result


def diff(grids,items):
    pending=[]
    conflicts=[]
    for tab,grid in grids.items():
        if not grid or grid[0]!=HEAD:
            raise ValueError("Unexpected sheet header")
        index={}
        for i,r in enumerate(grid[1:],2):
            if not any(r):
                continue
            if len(r)<2 or not r[0] or not r[1]:
                raise ValueError("Incomplete sheet key")
            k=(tab,str(r[0]),key(r[1]))
            if k in index:
                raise ValueError("Duplicate sheet key")
            index[k]=i
        last=len(grid)
        for k,row in items.items():
            if k[0]!=tab:
                continue
            i=index.get(k)
            if i:
                old=(grid[i-1]+[""]*4)[:4]
                if old==row:
                    continue
                if old[2] and old[2].replace(" ","")!=row[2].replace(" ","") or old[3] not in ("","待核实","永久有效"):
                    conflicts.append(k)
                    continue
                col="C"
                values=row[2:]
            else:
                last+=1
                i=last
                col="A"
                values=row
            pending.append(dict(range=f"'{tab}'!{col}{i}:D{i}",values=[values]))
    return pending,conflicts


def connect():
    from dotenv import dotenv_values
    from google.oauth2.service_account import Credentials
    from google.auth.transport.requests import AuthorizedSession
    source=ROOT.parent/"gongzhonghao-piblisher"
    config={**dotenv_values(source/".env"),**dotenv_values(ROOT/".env"),**os.environ}
    file=config.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not file:
        raise ValueError("Missing Google service account configuration")
    path=Path(file)
    if not path.is_absolute():
        path=(ROOT if (ROOT/path).exists() else source)/path
    proxy=config.get("QUARK_SHEETS_PROXY")
    if proxy:
        os.environ["HTTPS_PROXY"]=proxy
    cred=Credentials.from_service_account_file(str(path),scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return AuthorizedSession(cred)


def sync(items,dry=False,session=None):
    if not items:
        return 0
    client=session or connect()
    url=f"https://sheets.googleapis.com/v4/spreadsheets/{BOOK}/values"
    names=sorted({k[0] for k in items})
    def read():
        response=client.get(url+":batchGet",params={"ranges":[f"'{n}'!A:D" for n in names],
                            "valueRenderOption":"FORMULA"},timeout=25)
        response.raise_for_status()
        data=response.json()["valueRanges"]
        if len(data)!=len(names):
            raise ValueError("Partial sheet response")
        return diff({n:r.get("values",[]) for n,r in zip(names,data)},items)
    changes,conflicts=read()
    if changes and not dry:
        response=client.post(url+":batchUpdate",json={"valueInputOption":"RAW","data":changes},timeout=30)
        response.raise_for_status()
        remaining,conflicts=read()
        if remaining:
            raise RuntimeError("Unverified write")
    if not dry and not conflicts:
        layout(client,names)
    print("Sheets:",len(items),"records,",len(changes),"planned" if dry else "written,",len(conflicts),"conflicts")
    for k in conflicts:
        print("REVIEW_SHEET",*k)
    return 2 if conflicts else 0

def layout_plan(sheet):
    sid = sheet["properties"]["sheetId"]
    grid = sheet["data"][0]["rowData"]
    def values(row):
        return tuple(c.get("userEnteredValue", {}).get("stringValue", "") for c in row.get("values", [])[:4])
    if list(values(grid[0])) != HEAD:
        raise ValueError("Unexpected registry headers")
    rows = [row for row in grid[1:] if any(values(row))]
    if not rows:
        return [], []
    if rows != grid[1:1+len(rows)]:
        raise ValueError("Unexpected blank registry row")
    before = [values(row) for row in rows]
    for row in before:
        if len(row)!=4 or date.fromisoformat(row[0]).isoformat()!=row[0]:
            raise ValueError("Invalid registry row")
    ordered = sorted(before, key=lambda row: row[0], reverse=True)
    formats = [[cell.get("userEnteredFormat", {}) for cell in row["values"][:4]] for row in rows]
    statuses = {}
    for row, fmt in zip(before, formats):
        if fmt[3].get("backgroundColorStyle"):
            statuses.setdefault(row[3], fmt[3])
    desired = [formats[i%min(2,len(rows))][:3]+[statuses.get(row[3],formats[before.index(row)][3])]
               for i,row in enumerate(ordered)]
    requests = []
    area = dict(sheetId=sid,startRowIndex=1,endRowIndex=len(rows)+1,startColumnIndex=0,endColumnIndex=4)
    if ordered != before:
        requests.append(dict(sortRange=dict(range=area,sortSpecs=[dict(dimensionIndex=0,sortOrder="DESCENDING")])))
    if requests or desired != formats:
        data = [dict(values=[dict(userEnteredFormat=f) for f in line]) for line in desired]
        requests.append(dict(updateCells=dict(range=area,rows=data,fields="userEnteredFormat")))
    return requests, ordered


def layout(client, names):
    url=f"https://sheets.googleapis.com/v4/spreadsheets/{BOOK}"
    def inspect():
        params={"ranges":[f"'{n}'!A:D" for n in names],
                "fields":"sheets(properties(sheetId,title),data(rowData(values(userEnteredValue,userEnteredFormat))))"}
        response=client.get(url,params=params,timeout=30)
        response.raise_for_status()
        plans={s["properties"]["title"]:layout_plan(s) for s in response.json()["sheets"]}
        if set(plans)!=set(names):
            raise ValueError("Incomplete layout response")
        return plans
    plans=inspect()
    requests=[req for ops,_ in plans.values() for req in ops]
    if requests:
        response=client.post(url+":batchUpdate",json={"requests":requests},timeout=30)
        response.raise_for_status()
        for name,(ops,rows) in inspect().items():
            if ops or rows!=plans[name][1]:
                raise RuntimeError("Layout verification failed: "+name)
    return {name:[row[0] for row in rows] for name,(_,rows) in plans.items()}
