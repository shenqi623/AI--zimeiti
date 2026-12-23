"""WeChat database boundary. Production must exist and belong to the official account."""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
import sys

import publisher_store as store

ACCOUNT = "wxea32786210638e43"
PRODUCTION = Path("C:/Users/Dream/.publisher/publisher.db").resolve() if os.name == "nt" else (Path.home()/".publisher"/"publisher.db").resolve()
REFERENCE = Path("D:/Project/python/data/publisher.db").resolve()
_announced = set()


def db_path():
    value = os.getenv("PUBLISHER_DB")
    path = Path(value) if value else PRODUCTION
    if not path.is_absolute():
        raise ValueError("PUBLISHER_DB 必须为绝对路径")
    path = path.resolve()
    if path == REFERENCE or (path.exists() and REFERENCE.exists() and path.samefile(REFERENCE)):
        raise ValueError("历史参考库仅可通过只读核验入口访问")
    if path != PRODUCTION and path.exists() and PRODUCTION.exists() and path.samefile(PRODUCTION):
        raise ValueError("不允许通过其他文件名打开生产库")
    return path


def inspect_db(path, account=ACCOUNT):
    if not path.is_file():
        raise FileNotFoundError(f"生产库不存在，停止执行 {path}")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        accounts = {r[0] for r in db.execute("SELECT DISTINCT account FROM mp_works")
                    if not str(r[0]).startswith("archived_")}
        if accounts != {account} or account != ACCOUNT:
            raise ValueError(f"生产账户不符，停止执行 {path}")
        if db.execute("SELECT 1 FROM mp_snapshots WHERE account<>? AND account NOT LIKE 'archived_%' LIMIT 1",
                      (account,)).fetchone():
            raise ValueError("快照账户不一致")
        version = db.execute("PRAGMA schema_version").fetchone()[0]
        inc = 0
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='mp_inc_version'").fetchone():
            inc = db.execute("SELECT MAX(version) FROM mp_inc_version").fetchone()[0]
        return version, inc


def startup(account=None):
    path = db_path()
    account = account or os.getenv("WECHAT_MP_ACCOUNT") or ACCOUNT
    if path == PRODUCTION:
        if os.getenv("WECHAT_MP_ACCOUNT", ACCOUNT).strip() not in ("", ACCOUNT):
            raise ValueError("生产账户配置不符")
        version, inc = inspect_db(path, account)
    else:
        version, inc = "test", "-"
        if path.is_file() and path.stat().st_size:
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
                version = db.execute("PRAGMA schema_version").fetchone()[0]
    label = (str(path),account,version,inc)
    if label not in _announced:
        print(f"[wechat] database={path} account={account} schema={version} incremental={inc}",file=sys.stderr)
        _announced.add(label)
    return path


@contextmanager
def database(account=None):
    path = startup(account)
    with store.database(path=path, must_exist=path == PRODUCTION) as db:
        yield db


def exclusive(*scope):
    return store.exclusive(*scope, lock_dir=startup().parent/"locks")


def submission(key, title):
    return store.submission(key, title, database=database, exclusive=exclusive)

