"""Local control for the four publisher projects."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from publisher_store import database, db_path, exclusive, index_batch, resolve

ROOT = Path(__file__).resolve().parent
TOOLS = {
    "douyin": ("douyin-publisher", "douyin_publisher"),
    "toutiao": ("toutiao-publisher", "toutiao_publisher.cli"),
    "wechat": ("gongzhonghao-piblisher", "wechat_mp_publisher.cli"),
}


def launch(name, args):
    if name not in TOOLS:
        raise ValueError("This tool is disabled.")
    folder, module = TOOLS[name]
    cwd = ROOT / folder
    venv = cwd / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python = str(venv) if venv.exists() else sys.executable
    env = dict(os.environ, PUBLISHER_DB=str(db_path()))
    env["PYTHONPATH"] = os.pathsep.join([str(cwd / "src"), str(ROOT), env.get("PYTHONPATH", "")])
    if module.endswith(".cli"):
        cmd = ["-c", f"from {module} import app; app()"]
    else:
        cmd = ["-m", module]
    return subprocess.run([python, *cmd, *args], cwd=cwd, env=env).returncode


def sync():
    count = 0
    for platform in ("douyin",):
        for path in (ROOT / TOOLS[platform][0] / "state").rglob("????-??-??.json"):
            with exclusive(platform, path.stem):
                payload = json.loads(path.read_text(encoding="utf-8"))
                if payload.get("content_date") != path.stem or "posts" not in payload:
                    continue
                payload.setdefault("account_alias", "deve")
                index_batch(platform, path, payload)
                count += 1
    print(f"已索引 {count} 个批次")


def main(argv=None):
    parser = argparse.ArgumentParser(description="自媒体发布任务管理")
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", help="查看任务和评论状态")
    status.add_argument("--platform")
    status.add_argument("--account")
    status.add_argument("--status")
    status.add_argument("--json", action="store_true")
    status.add_argument("--comments", action="store_true", help="仅查看有评论计划或结果的任务")
    history = sub.add_parser("history", help="查看任务状态变更")
    history.add_argument("id", type=int)
    sub.add_parser("sync", help="导入默认目录下历史抖音状态")
    sub.add_parser("doctor", help="检查 SQLite 和三个命令入口")
    run = sub.add_parser("run", help="在对应工具目录执行原命令")
    run.add_argument("tool", choices=TOOLS)
    run.add_argument("args", nargs=argparse.REMAINDER)
    for action in ("verify", "retry"):
        op = sub.add_parser(action, help="按任务 ID 核对或重试抖音单篇任务")
        op.add_argument("id", type=int)
        op.add_argument("--content-root", type=Path)
    check = sub.add_parser("resolve", help="人工核对后更新结果，不会自动提交")
    check.add_argument("id", type=int)
    check.add_argument("result", choices=("submitted", "failed"))
    check.add_argument("--remote-id")
    check.add_argument("--confirmed", required=True, action="store_true")
    args = parser.parse_args(argv)
    if args.command in ("verify", "retry"):
        with database() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (args.id,)).fetchone()
        if not row or row["platform"] != "douyin":
            raise ValueError("仅支持抖音任务，请核对任务 ID")
        if args.command == "retry" and row["status"] != "failed":
            raise ValueError("仅可重试已确认失败的任务")
        date, post = row["item"].split("/", 1)
        if not post or "," in post:
            raise ValueError("无效的单篇任务")
        cmd = ["publish" if args.command == "retry" else "verify",
               "--date", date, "--account", row["account"], "--posts", post]
        if args.content_root:
            cmd.extend(["--content-root", str(args.content_root.resolve())])
        return launch(row["platform"], cmd)
    if args.command == "run":
        return launch(args.tool, args.args)
    if args.command == "resolve":
        resolve(args.id, args.result, args.remote_id)
        print("已记录核对结果，未发送内容")
        return 0
    if args.command == "sync":
        sync()
        return 0
    with database() as db:
        if args.command == "history":
            for row in db.execute("SELECT * FROM events WHERE task_id=? ORDER BY id", (args.id,)):
                print(row["changed_at"], row["status"], row["details"])
            return 0
        if args.command == "doctor":
            ok = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            print("SQLite", db_path(), "OK" if ok else "ERROR")
            for name in TOOLS:
                passed = launch(name, ["--help"]) == 0
                print(name, "OK" if passed else "ERROR")
                ok &= passed
            return int(not ok)
        filters = {k: getattr(args, k) for k in ("platform", "account", "status") if getattr(args, k)}
        where = " AND ".join(f"{k}=?" for k in filters) or "1"
        rows = [dict(row) for row in db.execute(
            f"SELECT * FROM tasks WHERE {where} ORDER BY updated_at DESC, id DESC", tuple(filters.values()))]
    for row in rows:
        row["details"] = json.loads(row["details"])
    if args.comments:
        rows = [row for row in rows if row["details"].get("comment_status")]
    for row in rows:
        if not args.json:
            info = row["details"]
            due = info.get("comment_due_at") or (info.get("comment_at") if row["platform"] == "douyin" else "")
            print(f"#{row['id']} {row['platform']} {row['account']} {row['status']} "
                  f"{row['title']} {info.get('scheduled_at') or ''} 评论={info.get('comment_status') or '-'} {due or ''}")
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    elif not rows:
        print("暂无匹配的任务")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        sys.exit(str(exc))
