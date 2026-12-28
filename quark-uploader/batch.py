"""Batch wallpaper upload. Local ledger contains private share links."""
from datetime import date, datetime, timedelta, timezone
import argparse, json, os, time, unicodedata
from pathlib import Path
from hashlib import sha256
from probe import scan
import registry
from standalone import call, login, LoginError

HOME=Path(__file__).resolve().parent/'.local'
PARENT='7e207ebff286414ba2345717a7f1096e'
DEST='1bbe5307d16c4c6685a35507cefdd0ef'


def browse(fid):
    result=call('browse','--parent-fid',fid,'--all')
    rows=result['file_list']
    if len(rows)!=int(result['total']):
        raise RuntimeError('Incomplete remote listing')
    return rows


def key(name):
    return unicodedata.normalize('NFKC',name).casefold().rstrip(' .')


def match(rows,name):
    return [x for x in rows if key(x['filename'])==key(name)]


def inventory(fid,prefix=''):
    result={}
    for item in browse(fid):
        name=prefix+item['filename']
        if name in result:
            raise RuntimeError('Ambiguous remote path')
        if str(item['file_type'])=='0':
            result[name]=None
            result.update(inventory(item['fid'],name+'/'))
        else:
            result[name]=int(item['size'])
    return result


def save(path,data):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    os.replace(temp,path)


def wait_for_listing(read):
    # Only retry reads. Quark may acknowledge writes before listing them.
    result=read()
    for delay in (1,2,4,8):
        if result:
            break
        time.sleep(delay)
        result=read()
    return result


def date_folder(day, apply, parent=DEST):
    name=date.fromisoformat(day).isoformat()
    hits=match(browse(parent),name)
    created=None
    if not hits:
        if not apply:
            return None
        reply=call('create-folder','--dir-path',name,'--parent-fid',parent)
        created=((reply or {}).get('data') or {}).get('fid')
        hits=wait_for_listing(lambda: match(browse(parent),name))
        if not hits:
            raise RuntimeError(f'{name} still not visible after creation. Check Quark before retrying.')
    if len(hits)!=1 or hits[0]['filename']!=name or str(hits[0]['file_type'])!='0':
        raise RuntimeError(f'{name}: found {len(hits)} matches, expected one exact directory')
    if created and hits[0]['fid']!=created:
        raise RuntimeError(f'{name}: folder ID differs from creation response')
    return hits[0]['fid']


def process(folder,state,commit,apply,dest):
    name=folder.name
    if folder.is_symlink() or getattr(folder.lstat(),'st_file_attributes',0)&1024:
        return 'BLOCKED_LINK'
    local=scan(folder)
    if not any(v['type']=='file' for v in local.values()):
        return 'EMPTY'
    for path in local:
        if any(p.startswith('.') or p.lower() in ('desktop.ini','thumbs.db','node_modules','id_rsa') or p.lower().endswith(('.key','.pem','.pfx','.kdbx')) for p in path.split('/')):
            return 'REVIEW_PRIVATE_OR_HIDDEN_FILES'
    digest=sha256(json.dumps(local,sort_keys=True).encode()).hexdigest()
    prior=state.get(key(name))
    if apply and not dest:
        raise RuntimeError('Date folder required')
    hits=match(browse(dest),name) if dest else []
    if prior:
        if prior['digest']!=digest or prior['name']!=name or len(hits)!=1 or hits[0]['filename']!=name:
            return 'REVIEW_CHANGED'
        if prior['stage']!='complete':
            return 'REVIEW_INTERRUPTED'
        if prior['fid']!=hits[0]['fid']:
            return 'REVIEW_ID'
        if inventory(prior['fid'])!={k:v.get('size') for k,v in local.items()}:
            return 'REVIEW_REMOTE'
        return 'REUSED'
    if hits:
        return 'SKIP_EXISTING'
    if not apply:
        return 'READY'
    entry=state[key(name)]=dict(name=name,digest=digest,stage='uploading')
    commit()
    call('upload',str(folder),local,'--parent-fid',dest)
    hits=wait_for_listing(lambda: match(browse(dest),name))
    if len(hits)!=1 or hits[0]['filename']!=name or str(hits[0]['file_type'])!='0':
        return 'REVIEW_UPLOAD'
    fid=hits[0]['fid']
    entry.update(fid=fid,stage='checking')
    commit()
    expected={k:v.get('size') for k,v in local.items()}
    if not wait_for_listing(lambda: inventory(fid)==expected) or scan(folder)!=local:
        return 'REVIEW_CONTENT'
    entry['stage']='sharing'
    commit()
    share=call('share',fid,'--title',name,'--url-type','2','--expired-type','1')
    if not share.get('passcode') or not share.get('share_url','').startswith('https://pan.quark.cn/s/'):
        return 'REVIEW_SHARE'
    entry.update(stage='complete',url=share['share_url'],passcode=share['passcode'])
    commit()
    return 'SHARED'


def upload(args,kind,day):
    root=args.parent.resolve(strict=True)
    if root==Path(root.anchor) or HOME.is_relative_to(root):
        raise ValueError("Choose a dedicated batch folder")
    folders=sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not folders or len({key(p.name) for p in folders})!=len(folders):
        raise ValueError("No folders or duplicate names")
    tab=registry.TABS[kind]
    print(f"Destination: /来自：分享/{tab}/{day}")
    target=match(browse(PARENT),tab)
    if len(target)!=1 or str(target[0]["file_type"])!="0":
        raise RuntimeError("Target identity mismatch")
    prefix="emoji-" if kind=="emoji" else ""
    ledger=HOME/f"{prefix}links-{day}.json"
    state=json.loads(ledger.read_text("utf8")) if ledger.exists() else {}
    dest=date_folder(day,args.apply,target[0]["fid"])
    reports=[]
    for folder in folders:
        status=process(folder,state,lambda:save(ledger,state),args.apply,dest)
        record=dict(date=day,category=kind,folder=folder.name,status=status)
        if status in ("SHARED","REUSED"):
            entry=state[key(folder.name)]
            record.update(url=entry["url"],passcode=entry["passcode"],expiry="permanent")
        reports.append(record)
        print(status,folder.name,flush=True)
        save(HOME/(prefix+("batch.json" if args.apply else "plan.json")),reports)
    return 2 if any(r["status"] not in ("READY","SHARED","REUSED") for r in reports) else 0


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("parent",type=Path,nargs="?")
    parser.add_argument("--type",choices=registry.TABS)
    actions=parser.add_mutually_exclusive_group()
    for flag in ("apply","sync-only","sync-preview","login"):
        actions.add_argument("--"+flag,action="store_true")
    parser.add_argument("--date",type=date.fromisoformat)
    args=parser.parse_args()
    only=args.login or args.sync_only or args.sync_preview
    if only==bool(args.parent):
        parser.error("Provide a folder for upload or omit it for sync")
    import msvcrt
    HOME.mkdir(exist_ok=True)
    with (HOME/"batch.lock").open("a+b") as lock:
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        if args.login:
            try:
                return 0 if login(PARENT) else 2
            except LoginError as exc:
                print(exc)
                return 1
            except Exception as exc:
                print("Sign-in failed:", type(exc).__name__, "Check Google Chrome, network and Quark account.")
                return 1
        day=args.date.isoformat() if args.date else None
        kind=args.type
        rc=0
        if not only:
            kind=kind or "wallpaper"
            day=day or datetime.now(timezone(timedelta(hours=8))).date().isoformat()
            try:
                rc=upload(args,kind,day)
            except Exception as exc:
                print("Quark stopped:",type(exc).__name__,str(exc)[:140])
                rc=1
            if not args.apply:
                return rc
        try:
            items=registry.records(HOME,kind,day)
            result=registry.sync(items,dry=args.sync_preview)
            return rc or result
        except Exception as exc:
            print("Sheets pending:",type(exc).__name__,getattr(getattr(exc,"response",None),"status_code",""))
            print("Check Google access and retry: python batch.py --sync-only")
            return 3


if __name__=="__main__":
    raise SystemExit(main())
