from pathlib import Path
from functools import lru_cache
import secrets
import sys

HOME = Path(__file__).resolve().parent / ".local"
SESSION = HOME / "quark.dpapi"
LOGIN = "Sign in with: python batch.py --login"


def client(cookie):
    sys.path.insert(0, str(HOME / "vendor"))
    from quark_client import QuarkClient
    return QuarkClient(cookies=cookie, auto_login=False)


class LoginError(Exception):
    """Safe to display without exposing session data."""


def verify_session(context):
    cookies = context.cookies("https://drive-pc.quark.cn/1/clouddrive/file/sort")
    cookie = "; ".join(c["name"] + "=" + c["value"] for c in cookies)
    if not cookie:
        raise LoginError("No Quark session in this Chrome window. Open your drive here first.")
    try:
        api = client(cookie)
        response = api.list_files("0", page=1, size=50)
        if (response.get("status") != 200 or response.get("code", 0) != 0
                or not isinstance(response.get("data", {}).get("list"), list)):
            raise LoginError("Quark did not confirm access to My Drive.")
    except LoginError:
        raise
    except Exception as exc:
        raise LoginError(f"My Drive API check failed ({type(exc).__name__}).") from None
    return cookie, api


def login(parent):
    import win32crypt
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=False)
        page = browser.new_page()
        page.goto("https://pan.quark.cn/list#/list/all", wait_until="domcontentloaded")
        while True:
            answer = input("Sign in in this Chrome window. Keep it open. Press Enter when files appear, or Q to cancel: ")
            if answer.strip().lower() == "q" or not browser.is_connected():
                raise LoginError("Login cancelled or Chrome closed.")
            try:
                cookie, api = verify_session(page.context)
                break
            except LoginError as exc:
                print(exc)
        try:
            tmp = SESSION.with_suffix(".tmp")
            tmp.write_bytes(win32crypt.CryptProtectData(cookie.encode(), "Quark", None, None, None, 1))
            tmp.replace(SESSION)
        except Exception as exc:
            raise LoginError(f"Signed in, but Windows session storage failed ({type(exc).__name__}).") from None
        connection.cache_clear()
        print("Signed in. Encrypted session saved.")
        try:
            rows = listing(api, parent)["file_list"]
        except Exception as exc:
            print(f"Destination check failed ({type(exc).__name__}). Check folder access before uploading.")
            return False
        if not rows:
            print("Destination is empty. Check the Quark account and folder.")
            return False
        print("Destination readable.")
        return True


@lru_cache(maxsize=1)
def connection():
    import win32crypt
    cookie = win32crypt.CryptUnprotectData(SESSION.read_bytes(), None, None, None, 1)[1]
    return client(cookie.decode())


def listing(api, parent):
    rows, seen = [], set()
    page, total = 1, None
    while True:
        result = api.list_files(parent, page=page, size=50)
        items = result["data"]["list"]
        count = result.get("metadata", {}).get("_total")
        # Quark can return _total=0 even on populated pages. In that
        # case read until an empty page, retaining duplicate-ID checks.
        if count is not None and (int(count) != 0 or not (items or rows)):
            if total is not None and total != int(count):
                raise ValueError("Listing changed")
            total = int(count)
        for item in items:
            fid = item["fid"]
            if not fid or fid in seen:
                raise ValueError("Invalid page")
            seen.add(fid)
            directory = item["dir"]
            if directory not in (True, False):
                raise ValueError("Unknown file type")
            rows.append(dict(filename=item["file_name"], fid=fid,
                             file_type="0" if directory else "1",
                             size=0 if directory else item["size"]))
        if not items or len(rows) == total:
            break
        if total is not None and len(rows) > total:
            raise ValueError("Invalid total")
        page += 1
    if total is not None and len(rows) != total:
        raise ValueError("Incomplete listing")
    return dict(file_list=rows, total=len(rows))


def upload_tree(api, root, parent, manifest):
    def mkdir(name, dest):
        data = api.create_folder(name, dest)["data"]
        if not data.get("fid") or data.get("file_name", name) != name:
            raise ValueError("Folder creation not confirmed")
        return data["fid"]

    ids = {root: mkdir(root.name, parent)}
    for name, info in sorted(manifest.items()):
        path = root / name
        if path.resolve(strict=True) != path or getattr(path.lstat(), "st_file_attributes", 0) & 1024:
            raise ValueError("Path changed")
        dest = ids[path.parent]
        if info["type"] == "directory":
            ids[path] = mkdir(path.name, dest)
        else:
            api.upload_file(str(path), parent_folder_id=dest)


def call(action, *args):
    if not SESSION.exists():
        raise RuntimeError(LOGIN)
    try:
        api = connection()
        if action == "share":
            code = "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(4))
            return api.create_share([args[0]], title=args[2], expire_days=0, password=code)
        parent = args[args.index("--parent-fid") + 1]
        if action == "browse":
            return listing(api, parent)
        if action == "create-folder":
            return api.create_folder(args[1], parent)
        if action == "upload":
            return upload_tree(api, Path(args[0]), parent, args[1])
        raise ValueError("Unknown action")
    except Exception as exc:
        raise RuntimeError(f"{action} failed ({type(exc).__name__}). Check network and account. {LOGIN}") from None
