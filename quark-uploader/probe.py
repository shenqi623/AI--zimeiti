import hashlib
import json
import sys
from pathlib import Path


def scan(root):
    result = {}
    def walk(folder):
        for item in sorted(folder.iterdir()):
            name = item.relative_to(root).as_posix()
            if item.is_symlink() or getattr(item.lstat(), "st_file_attributes", 0) & 1024:
                raise ValueError("Link refused: " + name)
            if item.is_dir():
                result[name] = {"type": "directory"}
                walk(item)
            else:
                with item.open("rb") as f:
                    result[name] = dict(type="file", size=item.stat().st_size,
                                        sha256=hashlib.file_digest(f, "sha256").hexdigest())
    walk(root)
    return result


def plan(local, remote):
    return {k: "new" if k not in remote else "skip" if v == remote[k] else "review"
            for k, v in local.items()}


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    items = scan(folder)
    assert set(plan(items, {}).values()) == {"new"}
    assert set(plan(items, items).values()) == {"skip"}
    modified = dict(items)
    modified["根目录.txt"] = dict(items["根目录.txt"], sha256="different")
    assert list(plan(modified,items).values()).count("review")==1
    print(len(items), "entries",sum(x.get("size",0) for x in items.values()),"bytes")
    print(*items, sep="\n")
