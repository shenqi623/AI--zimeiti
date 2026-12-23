"""后台导出解析：单篇明细 / 账号趋势 / 用户增长。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional

from wechat_mp_publisher.core.analytics.schema import CHANNEL_TO_ACCOUNT_FIELD
from wechat_mp_publisher.core.analytics.util import (
    captured_at_str,
    cell_text,
    detect_file_kind,
    parse_date,
    to_float,
    to_int,
    to_ratio,
)


@dataclass
class ArticleParse:
    title: str
    overview: dict[str, Any] = field(default_factory=dict)
    conversion: dict[str, Any] = field(default_factory=dict)
    channels: list[dict[str, Any]] = field(default_factory=list)
    audience: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class TendencyParse:
    channel_reads: list[dict[str, Any]] = field(default_factory=list)
    daily_misc: list[dict[str, Any]] = field(default_factory=list)
    source_catalog: list[dict[str, Any]] = field(default_factory=list)
    account_daily: list[dict[str, Any]] = field(default_factory=list)
    period_label: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass
class FansDailyParse:
    rows: list[dict[str, Any]] = field(default_factory=list)
    period_start: Optional[str] = None
    period_end: Optional[str] = None
    warnings: list[str] = field(default_factory=list)


# ---- grid helpers ----

def _load_biff_grid(path: Path) -> list[list[Any]]:
    import xlrd

    book = xlrd.open_workbook(str(path))
    sh = book.sheet_by_index(0)
    grid: list[list[Any]] = []
    for r in range(sh.nrows):
        row = []
        for c in range(sh.ncols):
            cell = sh.cell(r, c)
            v = cell.value
            if cell.ctype == xlrd.XL_CELL_DATE:
                try:
                    v = xlrd.xldate_as_datetime(v, book.datemode)
                except Exception:
                    pass
            row.append(v)
        grid.append(row)
    return grid


def _find_label_row(grid: list[list[Any]], label: str) -> Optional[int]:
    for i, row in enumerate(grid):
        for cell in row:
            if cell_text(cell) == label:
                return i
    return None


def _section_kv(grid: list[list[Any]], start: int, stop: int) -> dict[str, Any]:
    """数据指标|数值 两列。"""
    out: dict[str, Any] = {}
    for i in range(start, stop):
        row = grid[i]
        texts = [cell_text(c) for c in row if cell_text(c)]
        if len(texts) < 2:
            continue
        if texts[0] in {"数据指标", "数值"}:
            continue
        out[texts[0]] = texts[1]
    return out


def _map_overview(raw: dict[str, Any]) -> dict[str, Any]:
    mapping = {
        "阅读(人)": "read_uv",
        "阅读（人）": "read_uv",
        "平均停留时长(秒)": "stay_sec",
        "平均停留时长（秒）": "stay_sec",
        "听全文（人）": "listen_uv",
        "听全文(人)": "listen_uv",
        "新增关注（人）": "follow_uv",
        "新增关注(人)": "follow_uv",
        "分享(人)": "share_uv",
        "分享（人）": "share_uv",
        "在看(人)": "wow_uv",
        "在看（人）": "wow_uv",
        "点赞(人)": "like_uv",
        "点赞（人）": "like_uv",
        "收藏(人)": "save_uv",
        "收藏（人）": "save_uv",
        "赞赏(分)": "reward_fen",
        "赞赏（分）": "reward_fen",
        "评论（条）": "comments",
        "评论(条)": "comments",
    }
    out: dict[str, Any] = {}
    for k, v in raw.items():
        field = mapping.get(k)
        if not field:
            continue
        if field == "stay_sec":
            out[field] = to_float(v)
        else:
            out[field] = to_int(v)
    return out


def _map_conversion(raw: dict[str, Any]) -> dict[str, Any]:
    mapping = {
        "送达人数": "delivery_uv",
        "公众号消息阅读人数": "message_uv",
        "首次分享人数": "first_share_uv",
        "总分享人数": "total_share_uv",
        "分享产生的阅读人数": "share_read_uv",
    }
    out: dict[str, Any] = {}
    for k, v in raw.items():
        field = mapping.get(k)
        if field:
            out[field] = to_int(v)
    return out


def parse_article_detail_xls(path: Path) -> ArticleParse:
    path = Path(path)
    kind = detect_file_kind(path)
    if kind != "biff_xls":
        raise ValueError(f"单篇明细需 BIFF .xls，实际为 {kind}: {path.name}")
    grid = _load_biff_grid(path)
    warnings: list[str] = []

    title = ""
    for cell in grid[0] if grid else []:
        t = cell_text(cell)
        if t:
            title = t
            break
    if not title:
        warnings.append("未找到正文标题")

    markers = {
        "数据概况": _find_label_row(grid, "数据概况"),
        "阅读转化": _find_label_row(grid, "阅读转化"),
        "阅读数据趋势明细": _find_label_row(grid, "阅读数据趋势明细"),
        "性别分布": _find_label_row(grid, "性别分布"),
        "年龄分布": _find_label_row(grid, "年龄分布"),
        "地域分布": _find_label_row(grid, "地域分布"),
    }
    for name, idx in markers.items():
        if idx is None:
            warnings.append(f"缺少分块: {name}")

    def next_marker(after: int) -> int:
        candidates = [i for i in markers.values() if i is not None and i > after]
        return min(candidates) if candidates else len(grid)

    overview: dict[str, Any] = {}
    conversion: dict[str, Any] = {}
    if markers["数据概况"] is not None:
        start = markers["数据概况"] + 1
        stop = next_marker(markers["数据概况"])
        overview = _map_overview(_section_kv(grid, start, stop))
    if markers["阅读转化"] is not None:
        start = markers["阅读转化"] + 1
        stop = next_marker(markers["阅读转化"])
        conversion = _map_conversion(_section_kv(grid, start, stop))

    channels: list[dict[str, Any]] = []
    if markers["阅读数据趋势明细"] is not None:
        header_i = markers["阅读数据趋势明细"] + 1
        stop = next_marker(markers["阅读数据趋势明细"])
        for i in range(header_i + 1, stop):
            row = grid[i]
            vals = [cell_text(c) for c in row]
            # 期望: 日期|渠道|阅读|分享（常在 B–E）
            nonempty = [v for v in vals if v]
            if len(nonempty) < 3:
                continue
            # 找日期列
            d = None
            for v in vals:
                d = parse_date(v)
                if d:
                    break
            if not d:
                continue
            # 渠道：非日期非数字
            channel = ""
            nums: list[int] = []
            for v in vals:
                if not v or parse_date(v) == d:
                    continue
                if to_int(v) is not None and re.fullmatch(r"-?\d+(\.0)?", v.replace(",", "")):
                    nums.append(to_int(v) or 0)
                elif not channel:
                    channel = v
            if not channel:
                continue
            channels.append(
                {
                    "stat_date": d,
                    "channel": channel,
                    "read_uv": nums[0] if len(nums) > 0 else None,
                    "share_uv": nums[1] if len(nums) > 1 else None,
                }
            )

    audience: list[dict[str, Any]] = []
    # 画像截至日：渠道最大日期，否则今天无法确认则用渠道末日
    max_day = max((c["stat_date"] for c in channels), default=None)

    def parse_dist(label: str, dimension: str) -> None:
        idx = markers.get(label)
        if idx is None:
            return
        stop = next_marker(idx)
        for i in range(idx + 1, stop):
            texts = [cell_text(c) for c in grid[i] if cell_text(c)]
            if len(texts) < 2:
                continue
            if texts[0] in {"性别", "年龄", "省份/直辖市", "占比"}:
                continue
            ratio = to_ratio(texts[1])
            if ratio is None:
                continue
            audience.append(
                {
                    "stat_date": max_day,
                    "dimension": dimension,
                    "segment": texts[0],
                    "ratio": ratio,
                }
            )

    parse_dist("性别分布", "性别")
    parse_dist("年龄分布", "年龄")
    parse_dist("地域分布", "省份或直辖市")

    return ArticleParse(
        title=title,
        overview=overview,
        conversion=conversion,
        channels=channels,
        audience=audience,
        warnings=warnings,
    )


def parse_tendency_xls(path: Path) -> TendencyParse:
    path = Path(path)
    kind = detect_file_kind(path)
    if kind != "biff_xls":
        raise ValueError(f"账号趋势需 BIFF .xls，实际为 {kind}: {path.name}")
    grid = _load_biff_grid(path)
    warnings: list[str] = []
    labels = [cell_text(c) for row in grid for c in row
              if cell_text(c).startswith(("数据趋势概况", "数据来源概况"))]
    period_label = next(iter(labels), "")
    if len({x[6:] for x in labels if "(" in x}) > 1:
        raise ValueError("三个区域统计区间冲突")

    def region(names):
        hits = []
        for i, row in enumerate(grid):
            cells = list(map(cell_text, row))
            for j in range(len(cells) - len(names) + 1):
                block = cells[j:j + len(names)]
                if set(block) == set(names):
                    hits.append((i, [j + block.index(n) for n in names]))
        if len(hits) != 1:
            raise ValueError(f"趋势表头缺失或重复 {names}")
        start, cols = hits[0]
        for row in grid[start + 1:]:
            values = [row[k] if k < len(row) else None for k in cols]
            if any(map(cell_text, values)):
                yield values

    channel_reads, daily_misc, source_catalog = [], [], []
    for day, channel, uv in region(("日期", "渠道", "阅读人数")):
        channel_reads.append(dict(stat_date=parse_date(day), channel=cell_text(channel), read_uv=to_int(uv)))
    for day, share, original, save, count in region(
            ("日期", "分享人数", "跳转阅读原文人数", "微信收藏人数", "发表篇数")):
        daily_misc.append(dict(stat_date=parse_date(day), share_uv=to_int(share),
                               original_uv=to_int(original), save_uv=to_int(save), publish_count=to_int(count)))
    for channel, pub, title, uv, ratio in region(
            ("传播渠道", "发表日期", "内容标题", "阅读人数", "阅读人数占比")):
        source_catalog.append(dict(channel=cell_text(channel), publish_date=parse_date(pub),
                                   title=cell_text(title), read_uv=to_int(uv), read_ratio=to_float(ratio)))
    if not channel_reads or not daily_misc or any(not r["stat_date"] for r in channel_reads + daily_misc):
        raise ValueError("趋势日报缺失或日期无效")
    if any(not r["publish_date"] or not r["title"] or not r["channel"] for r in source_catalog):
        raise ValueError("来源区域记录不完整")

    # 透视成 05 账号日报
    by_date: dict[str, dict[str, Any]] = {}
    for item in channel_reads:
        d = item["stat_date"]
        rec = by_date.setdefault(d, {"stat_date": d})
        field = CHANNEL_TO_ACCOUNT_FIELD.get(item["channel"])
        if field:
            rec[field] = item.get("read_uv")
    for item in daily_misc:
        d = item["stat_date"]
        rec = by_date.setdefault(d, {"stat_date": d})
        for k in ("share_uv", "original_uv", "save_uv", "publish_count"):
            if item.get(k) is not None:
                rec[k] = item[k]

    account_daily = [by_date[k] for k in sorted(by_date)]
    return TendencyParse(
        channel_reads=channel_reads,
        daily_misc=daily_misc,
        source_catalog=source_catalog,
        account_daily=account_daily,
        period_label=period_label,
        warnings=warnings,
    )


class _TableHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._row: list[str] = []
        self._in_cell = False
        self._buf = ""

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in {"th", "td"}:
            self._in_cell = True
            self._buf = ""

    def handle_endtag(self, tag):
        if tag in {"th", "td"} and self._in_cell:
            self._row.append(re.sub(r"\s+", " ", self._buf).strip())
            self._in_cell = False
            self._buf = ""
        elif tag == "tr":
            if self._row:
                self.rows.append(self._row)

    def handle_data(self, data):
        if self._in_cell:
            self._buf += data


def parse_user_analysis_export(path: Path) -> FansDailyParse:
    path = Path(path)
    kind = detect_file_kind(path)
    warnings: list[str] = []
    rows_out: list[dict[str, Any]] = []
    period_start = period_end = None
    captured = captured_at_str()

    if kind == "html_xls":
        text = None
        raw = path.read_bytes()
        for enc in ("utf-8", "gbk", "gb18030", "utf-16"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = raw.decode("utf-8", errors="replace")
        m = re.search(
            r"用户增长[（(](20\d{2}-\d{1,2}-\d{1,2}).{1,3}(20\d{2}-\d{1,2}-\d{1,2})[）)]",
            text,
        )
        if m:
            period_start = parse_date(m.group(1))
            period_end = parse_date(m.group(2))
        parser = _TableHTMLParser()
        parser.feed(text)
        header_seen = False
        for row in parser.rows:
            joined = "".join(row)
            if "新关注人数" in joined and "取消关注" in joined:
                header_seen = True
                continue
            if "用户增长" in joined:
                continue
            if not header_seen:
                continue
            if len(row) < 5:
                continue
            d = parse_date(row[0])
            if not d:
                continue
            rows_out.append(
                {
                    "stat_date": d,
                    "new_followers": to_int(row[1]),
                    "unfollows": to_int(row[2]),
                    "net_followers": to_int(row[3]),
                    "total_followers": to_int(row[4]),
                    "captured_at": captured,
                }
            )
    elif kind == "biff_xls":
        grid = _load_biff_grid(path)
        header_i = None
        for i, row in enumerate(grid):
            texts = [cell_text(c) for c in row]
            if any("新关注" in t for t in texts) and any("取消关注" in t for t in texts):
                header_i = i
                break
            if any("用户增长" in t for t in texts):
                m = re.search(
                    r"(20\d{2}-\d{1,2}-\d{1,2}).{1,3}(20\d{2}-\d{1,2}-\d{1,2})",
                    " ".join(texts),
                )
                if m:
                    period_start = parse_date(m.group(1))
                    period_end = parse_date(m.group(2))
        if header_i is None:
            raise ValueError("用户分析表未找到表头")
        for row in grid[header_i + 1 :]:
            texts = [cell_text(c) for c in row if cell_text(c)]
            if len(texts) < 5:
                continue
            d = parse_date(texts[0])
            if not d:
                continue
            rows_out.append(
                {
                    "stat_date": d,
                    "new_followers": to_int(texts[1]),
                    "unfollows": to_int(texts[2]),
                    "net_followers": to_int(texts[3]),
                    "total_followers": to_int(texts[4]),
                    "captured_at": captured,
                }
            )
    else:
        raise ValueError(f"无法识别用户分析导出格式: {path.name}")

    if not rows_out:
        warnings.append("用户增长表无数据行")
    return FansDailyParse(
        rows=rows_out,
        period_start=period_start,
        period_end=period_end,
        warnings=warnings,
    )


def classify_export(path: Path) -> str:
    """article | tendency | fans | unknown"""
    path = Path(path)
    kind = detect_file_kind(path)
    name = path.name.lower()
    if "user_analysis" in name or "用户" in path.name:
        return "fans"
    if "tendency" in name:
        return "tendency"
    if kind == "html_xls":
        raw = path.read_bytes()[:2000].decode("utf-8", errors="ignore")
        if "用户增长" in raw or "新关注人数" in raw:
            return "fans"
    if kind == "biff_xls":
        grid = _load_biff_grid(path)
        flat = " ".join(cell_text(c) for row in grid[:5] for c in row)
        if "数据趋势概况" in flat or "数据来源概况" in flat:
            return "tendency"
        if "数据概况" in flat or "阅读数据趋势明细" in flat:
            return "article"
        if "新关注人数" in flat:
            return "fans"
    return "unknown"
