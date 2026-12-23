"""将公众平台「下载数据明细」导出文件解析写入 publisher.db。"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from .storage import database
from publisher_store import (
    upsert_wechat_biz_summary,
    upsert_wechat_daily_stats,
    upsert_wechat_detail_snapshot,
    upsert_wechat_published,
)


@dataclass
class ImportResult:
    ok: bool
    message: str
    rows: int = 0
    files: int = 0
    errors: list[str] = field(default_factory=list)


def _read_table(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """读 CSV/TSV；兼容 utf-8 / gbk / utf-16。"""
    raw = path.read_bytes()
    text = None
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "utf-16"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")

    # 简易 Excel：若是 xlsx 则提示需 CSV（避免强依赖 openpyxl）
    if path.suffix.lower() in {".xlsx", ".xls"}:
        raise ValueError(
            f"暂不直接解析 Excel（{path.name}）。请在后台下载 CSV，或另存为 CSV 后再导入。"
        )

    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(text.splitlines(), dialect=dialect)
    if not reader.fieldnames:
        return [], []
    headers = [h.strip() if h else f"col{i}" for i, h in enumerate(reader.fieldnames)]
    rows: list[dict[str, str]] = []
    for raw_row in reader:
        item = {}
        for h, v in raw_row.items():
            key = (h or "").strip()
            item[key] = (v or "").strip()
        if any(item.values()):
            rows.append(item)
    return headers, rows


def _pick(row: dict[str, str], *names: str) -> str:
    lower_map = {k.lower(): v for k, v in row.items()}
    for n in names:
        if n in row and row[n]:
            return row[n]
        if n.lower() in lower_map and lower_map[n.lower()]:
            return lower_map[n.lower()]
    # 模糊包含
    for k, v in row.items():
        for n in names:
            if n in k and v:
                return v
    return ""


def _to_int(val: str) -> Optional[int]:
    if not val:
        return None
    s = val.replace(",", "").replace("%", "").strip()
    m = re.search(r"-?\d+", s)
    if not m:
        return None
    try:
        return int(m.group(0))
    except ValueError:
        return None


def _to_float(val: str) -> Optional[float]:
    if not val:
        return None
    s = val.replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _parse_date(val: str) -> Optional[str]:
    if not val:
        return None
    m = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", val)
    if not m:
        return None
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return d.isoformat()
    except ValueError:
        return None


def _msgid_from_row(row: dict[str, str], fallback: str) -> str:
    mid = _pick(row, "msgid", "消息id", "消息ID", "图文id", "内容id", "id")
    if mid:
        return mid
    title = _pick(row, "标题", "内容标题", "title", "内容")
    day = _parse_date(_pick(row, "日期", "时间", "发表时间", "统计日期", "date")) or "unknown"
    key = re.sub(r"\s+", "", title or fallback)[:48] or fallback
    return f"export:{day}:{key}"


def import_export_file(path: Path, *, account: str) -> int:
    headers, rows = _read_table(path)
    if not rows:
        return 0
    n = 0
    with database(account) as db:
        for i, row in enumerate(rows):
            msgid = _msgid_from_row(row, f"{path.stem}_{i}")
            title = _pick(row, "标题", "内容标题", "title", "内容")
            url = _pick(row, "url", "链接", "内容url", "内容URL", "文章链接")
            pub = _parse_date(_pick(row, "发表时间", "发布时间", "发表日期"))
            stat = _parse_date(
                _pick(row, "日期", "统计日期", "时间", "数据时间", "date")
            ) or date.today().isoformat()

            read_user = _to_int(
                _pick(row, "阅读人数", "阅读", "read_user", "图文页阅读人数")
            )
            share_user = _to_int(
                _pick(row, "分享人数", "分享", "share_user", "分享转发人数")
            )

            upsert_wechat_published(
                db,
                account,
                msgid=msgid,
                title=title,
                url=url,
                publish_date=pub or "",
            )
            upsert_wechat_daily_stats(
                db,
                account,
                msgid=msgid,
                stat_date=stat,
                read_user=read_user,
                share_user=share_user,
                raw={"file": str(path), "row": row},
            )

            # 详情类指标（能取则取）
            metrics: dict[str, Any] = {
                "source_file": str(path),
                "imported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            for label, keys in {
                "read_user": ("阅读人数", "阅读"),
                "share_user": ("分享人数", "分享"),
                "like_user": ("点赞人数", "点赞", "喜欢"),
                "comment_count": ("留言", "留言条数", "评论"),
                "collection_user": ("收藏人数", "收藏"),
                "read_avg_activetime": ("平均阅读时长", "阅读时长"),
                "read_finish_rate": ("阅读完成率", "完成率"),
                "read_subscribe_user": ("阅读后关注", "新增关注"),
            }.items():
                raw_v = _pick(row, *keys)
                if not raw_v:
                    continue
                if label.endswith("rate") or label.endswith("activetime"):
                    metrics[label] = _to_float(raw_v)
                else:
                    metrics[label] = _to_int(raw_v)
            if len(metrics) > 2:
                upsert_wechat_detail_snapshot(
                    db, account, msgid=msgid, stat_date=stat, metrics=metrics
                )

            # 账号级无标题行：汇总到 biz_daily_summary
            if not title and (read_user is not None or share_user is not None):
                upsert_wechat_biz_summary(
                    db,
                    account,
                    stat_date=stat,
                    metrics={
                        "read_user": read_user,
                        "share_user": share_user,
                        "source_file": str(path),
                        "headers": headers,
                        "row": row,
                    },
                )
            n += 1
    return n


def import_export_paths(
    paths: list[str | Path],
    *,
    account: str,
) -> ImportResult:
    total = 0
    files = 0
    errors: list[str] = []
    for p in paths:
        path = Path(p)
        if not path.is_file():
            errors.append(f"文件不存在: {path}")
            continue
        try:
            n = import_export_file(path, account=account)
            total += n
            files += 1
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
    ok = files > 0 and total >= 0
    msg = f"导入完成：{files} 个文件，{total} 行"
    if errors:
        msg += f"；失败 {len(errors)} 个"
    return ImportResult(ok=ok and not (files == 0), message=msg, rows=total, files=files, errors=errors)
