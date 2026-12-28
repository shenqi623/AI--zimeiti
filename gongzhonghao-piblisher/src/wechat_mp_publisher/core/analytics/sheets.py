"""Google Sheets 写入协议：表头校验、合并、升序、dry-run / 模拟。"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from wechat_mp_publisher.core.analytics.schema import (
    DATE_ORDERED_SHEETS,
    FLOAT_FIELDS,
    FORBIDDEN_SHEETS,
    HEADERS,
    MANUAL_FIELDS_01,
    NUMERIC_FIELDS,
    SHEET_01,
    SHEET_02,
    UNIQUE_KEYS,
    capacity_limits,
    record_key,
)
from wechat_mp_publisher.core.analytics.util import to_float, to_int


@dataclass
class SheetWriteStats:
    sheet: str
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    conflicts: int = 0
    failed: int = 0
    messages: list[str] = field(default_factory=list)


class SheetBackend(Protocol):
    def worksheet_titles(self) -> list[str]: ...
    def get_headers(self, sheet: str) -> list[str]: ...
    def read_all(self, sheet: str) -> list[list[Any]]: ...
    def update_rows(self, sheet: str, start_row: int, values: list[list[Any]]) -> None: ...
    def append_rows(self, sheet: str, values: list[list[Any]]) -> None: ...
    def delete_rows(self, sheet: str, start_row: int, end_row: int) -> None: ...
    def clear_data_rows(self, sheet: str, start_row: int, end_row: int) -> None: ...
    def row_count(self, sheet: str) -> int: ...


class MockSheetBackend:
    """内存模拟表，用于离线测试；禁止当作正式采集成功。"""

    def __init__(self, seed: Optional[dict[str, list[list[Any]]]] = None):
        self.data: dict[str, list[list[Any]]] = {}
        for name, headers in HEADERS.items():
            self.data[name] = [list(headers)]
        if seed:
            for k, v in seed.items():
                self.data[k] = [list(row) for row in v]

    def worksheet_titles(self) -> list[str]:
        return list(self.data.keys())

    def get_headers(self, sheet: str) -> list[str]:
        rows = self.data.get(sheet) or [[]]
        return [str(c) for c in rows[0]]

    def read_all(self, sheet: str) -> list[list[Any]]:
        return [list(r) for r in self.data.get(sheet, [])]

    def update_rows(
        self,
        sheet: str,
        start_row: int,
        values: list[list[Any]],
        *,
        value_input_option: str = "RAW",
    ) -> None:
        _ = value_input_option
        # 1-based
        table = self.data.setdefault(sheet, [list(HEADERS.get(sheet, []))])
        for i, row in enumerate(values):
            idx = start_row - 1 + i
            while len(table) <= idx:
                table.append([""] * len(table[0]))
            table[idx] = list(row)

    def append_rows(self, sheet: str, values: list[list[Any]]) -> None:
        table = self.data.setdefault(sheet, [list(HEADERS.get(sheet, []))])
        for row in values:
            table.append(list(row))

    def delete_rows(self, sheet: str, start_row: int, end_row: int) -> None:
        table = self.data.setdefault(sheet, [list(HEADERS.get(sheet, []))])
        del table[start_row - 1 : end_row]

    def clear_data_rows(self, sheet: str, start_row: int, end_row: int) -> None:
        if end_row < start_row:
            return
        table = self.data.setdefault(sheet, [list(HEADERS.get(sheet, []))])
        width = len(table[0]) if table else len(HEADERS.get(sheet, []) or [])
        for row_i in range(start_row, end_row + 1):
            idx = row_i - 1
            while len(table) <= idx:
                table.append([""] * max(width, 1))
            table[idx] = [""] * max(width, 1)

    def row_count(self, sheet: str) -> int:
        return max(0, len(self.data.get(sheet, [])) - 1)


class GSpreadBackend:
    def __init__(self, spreadsheet_id: str, credentials_path: str):
        import gspread
        from google.oauth2.service_account import Credentials

        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ]
        creds = Credentials.from_service_account_file(credentials_path, scopes=scopes)
        gc = gspread.authorize(creds)
        self.api_calls = 0
        self.quota_hits = 0
        self._cache = {}
        original = gc.http_client.request

        def counted(*args, **kw):
            self.api_calls += 1
            event="request"
            try:
                return original(*args, **kw)
            except Exception as exc:
                self.quota_hits += int("429" in str(exc))
                event="429" if "429" in str(exc) else "error"
                raise
            finally:
                if os.getenv("WECHAT_SHADOW_METER")=="1":
                    from .shadow_run import BASE, g, datetime
                    path=BASE/str(datetime.now(g.TZ).date())/"api.log"
                    if path.parent.is_dir():
                        try:
                            with path.open("a") as meter:
                                meter.write(event+"\n")
                        except OSError:
                            pass

        gc.http_client.request = counted
        self.sh = _sheets_retry(lambda: gc.open_by_key(spreadsheet_id))
        self._ws = {ws.title: ws for ws in self.sh.worksheets()}

    def prefetch(self, names):
        names = [n for n in names if n in self._ws and n not in self._cache]
        if not names:
            return
        ranges = ["'" + n.replace("'", "''") + "'" for n in names]
        result = _sheets_retry(lambda: self.sh.values_batch_get(
            ranges, params={"valueRenderOption":"UNFORMATTED_VALUE"}))
        if len(result["valueRanges"]) != len(names):
            raise ValueError("批量读取返回不完整")
        self._cache.update({n:r.get("values", []) for n,r in zip(names,result["valueRanges"])})

    def invalidate(self, name):
        getattr(self, "_cache", {}).pop(name, None)

    def worksheet_titles(self) -> list[str]:
        return list(self._ws.keys())

    def _ws_get(self, sheet: str):
        if sheet not in self._ws:
            self._ws = {ws.title: ws for ws in self.sh.worksheets()}
        if sheet not in self._ws:
            raise KeyError(f"工作表不存在: {sheet}")
        return self._ws[sheet]

    def get_headers(self, sheet: str) -> list[str]:
        if sheet in getattr(self,"_cache",{}):
            return list((self._cache[sheet] or [[]])[0])
        return [str(c) for c in _sheets_retry(lambda: self._ws_get(sheet).row_values(1))]

    def read_all(self, sheet: str) -> list[list[Any]]:
        if sheet in getattr(self,"_cache",{}):
            return self._cache[sheet]
        # UNFORMATTED_VALUE：数字以 int/float 返回，避免 get_all_values 默认全是字符串
        ws = self._ws_get(sheet)
        try:
            return _sheets_retry(lambda: ws.get_all_values(value_render_option="UNFORMATTED_VALUE"))
        except TypeError:
            vals = _sheets_retry(lambda: ws.get("A1:ZZ", value_render_option="UNFORMATTED_VALUE"))
            return list(vals or [])

    def update_rows(
        self,
        sheet: str,
        start_row: int,
        values: list[list[Any]],
        *,
        value_input_option: str = "RAW",
    ) -> None:
        if not values:
            return
        ws = self._ws_get(sheet)
        self.invalidate(sheet)
        end_row = start_row + len(values) - 1
        end_col = len(values[0])
        a1 = f"A{start_row}:{_col_letter(end_col)}{end_row}"
        _sheets_retry(
            lambda: ws.update(a1, values, value_input_option=value_input_option)
        )

    def delete_rows(self, sheet: str, start_row: int, end_row: int) -> None:
        """
        物理删行会把「07/12」等按行引用公式打成 #REF!。
        分析源表请改用 clear_data_rows；此方法仅保留给确需压缩行的场景。
        """
        if end_row < start_row:
            return
        ws = self._ws_get(sheet)
        _sheets_retry(lambda: ws.delete_rows(start_row, end_row))

    def clear_data_rows(self, sheet: str, start_row: int, end_row: int) -> None:
        """清空单元格但不删行，避免下游 INDEX/直接引用变成 #REF!。"""
        if end_row < start_row:
            return
        ws = self._ws_get(sheet)
        headers = HEADERS.get(sheet) or self.get_headers(sheet)
        width = max(1, len(headers))
        blank = [[""] * width for _ in range(end_row - start_row + 1)]
        self.update_rows(sheet, start_row, blank)

    def append_rows(self, sheet: str, values: list[list[Any]]) -> None:
        if not values:
            return
        ws = self._ws_get(sheet)
        self.invalidate(sheet)
        # The server may have committed before a network error. Only retry an
        # explicit quota rejection. A new sync re-reads keys after other errors.
        # Anchor on the last physical record, even across gaps in the input.
        anchor = len(self.read_all(sheet)) if sheet in HEADERS else 1
        _sheets_retry(lambda: ws.append_rows(values, value_input_option="RAW", table_range=f"A{max(1,anchor)}"),
                      quota_only=True)

    def row_count(self, sheet: str) -> int:
        if sheet in getattr(self,"_cache",{}):
            return max(0,len(self._cache[sheet])-1)
        vals = _sheets_retry(lambda: self._ws_get(sheet).col_values(1))
        return max(0, len(vals) - 1)


def classify_sheets_error(exc: Exception) -> str:
    msg = f"{type(exc).__name__}: {exc}"
    mapping = (
        ("429", "配额限制"),
        ("Quota", "配额限制"),
        ("TransportError", "TransportError"),
        ("ConnectTimeout", "网络连接超时"),
        ("timed out", "网络连接超时"),
        ("NameResolutionError", "DNS解析失败"),
        ("getaddrinfo", "DNS解析失败"),
        ("Connection reset", "连接重置"),
        ("Connection aborted", "连接重置"),
        ("401", "认证失效"),
        ("403", "共享权限不足"),
        ("PERMISSION", "共享权限不足"),
        ("500", "500/502/503/504"),
        ("502", "500/502/503/504"),
        ("503", "500/502/503/504"),
        ("504", "500/502/503/504"),
    )
    for needle, label in mapping:
        if needle.lower() in msg.lower():
            return label
    return type(exc).__name__


def _sheets_retry(fn, *, retries: int = 6, quota_only: bool = False):
    """应对 Google Sheets 429 配额及可恢复传输异常。"""
    delay = 5.0
    last = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            msg = str(exc)
            retryable = (
                "429" in msg
                or "Quota" in msg
                or "RATE_LIMIT" in msg
                or "ProxyError" in msg
                or "SSL" in msg
                or "Remote end closed" in msg
                or "Max retries" in msg
                or "TransportError" in msg
                or "ConnectTimeout" in msg
                or "timed out" in msg
                or "Timeout" in msg
                or "Connection reset" in msg
                or "Connection aborted" in msg
                or "NameResolutionError" in msg
                or "Temporary failure" in msg
                or "502" in msg
                or "503" in msg
                or "504" in msg
            )
            if not retryable or attempt + 1 == retries or (quota_only and "429" not in msg):
                raise
            import random
            time.sleep(delay + random.uniform(0,delay/4))
            delay = min(delay * 1.8, 60.0)
    raise last  # type: ignore[misc]


def _col_letter(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def validate_headers(backend: SheetBackend, sheet: str) -> None:
    if sheet in FORBIDDEN_SHEETS:
        raise RuntimeError(f"禁止写入工作表: {sheet}")
    expected = HEADERS[sheet]
    actual = backend.get_headers(sheet)
    if len(actual) < len(expected):
        raise RuntimeError(f"{sheet} 表头列数不足: 期望 {expected} 实际 {actual}")
    actual = actual[: len(expected)]
    if actual != expected:
        raise RuntimeError(f"{sheet} 表头不匹配:\n期望 {expected}\n实际 {actual}")


def coerce_sheet_number(sheet: str, field: str, value: Any) -> Any:
    """
    RAW 写入用：空 → \"\"；真实 0 → 0；无法解析 → \"\"。
    禁止把数字变成字符串。
    """
    if value is None or value == "":
        return ""
    floats = FLOAT_FIELDS.get(sheet, set())
    if field in floats:
        f = to_float(value)
        return f if f is not None else ""
    i = to_int(value)
    return i if i is not None else ""


def _row_to_values(sheet: str, row: dict[str, Any], headers: list[str]) -> list[Any]:
    numeric = NUMERIC_FIELDS.get(sheet, set())
    out: list[Any] = []
    for h in headers:
        v = row.get(h)
        if v is None or v == "":
            out.append("")
        elif h in numeric:
            out.append(coerce_sheet_number(sheet, h, v))
        else:
            out.append("" if v is None else str(v))
    return out


def _values_to_dict(headers: list[str], values: list[Any]) -> dict[str, Any]:
    d: dict[str, Any] = {}
    for i, h in enumerate(headers):
        v = values[i] if i < len(values) else ""
        if v == "":
            d[h] = None
        else:
            d[h] = v
    return d


def _merge_row(
    sheet: str,
    existing: dict[str, Any],
    incoming: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    """合并字段。返回 (merged, changed)。未提供的值不清空；明确 0 可覆盖。"""
    headers = HEADERS[sheet]
    manual = MANUAL_FIELDS_01 if sheet == SHEET_01 else set()
    merged = dict(existing)
    changed = False
    for h in headers:
        if h not in incoming:
            continue
        new_v = incoming[h]
        if (h in manual or h == "note") and existing.get(h) not in (None, ""):
            continue
        # format：允许显式空串清掉错误的「长文」等误标（进入待确认）
        if h == "format":
            nv = "" if new_v is None else str(new_v)
            ov = "" if existing.get(h) is None else str(existing.get(h))
            if nv != ov:
                merged[h] = nv
                changed = True
            continue
        if new_v is None or new_v == "":
            continue
        old_v = existing.get(h)
        # 数值列统一比较
        if h in NUMERIC_FIELDS.get(sheet, set()):
            new_c = coerce_sheet_number(sheet, h, new_v)
            old_c = coerce_sheet_number(sheet, h, old_v)
            if new_c != old_c:
                merged[h] = new_c if new_c != "" else new_v
                changed = True
            continue
        if new_v != old_v and str(new_v) != str(old_v if old_v is not None else ""):
            merged[h] = new_v
            changed = True
    return merged, changed


def upsert_records(
    backend: SheetBackend,
    sheet: str,
    records: list[dict[str, Any]],
    *,
    dry_run: bool = False,
    diff_only: bool = False,
) -> SheetWriteStats:
    stats = SheetWriteStats(sheet=sheet)
    if not records:
        return stats
    if sheet in FORBIDDEN_SHEETS:
        stats.failed += len(records)
        stats.messages.append(f"禁止写入 {sheet}")
        return stats

    try:
        validate_headers(backend, sheet)
    except RuntimeError as exc:
        stats.failed += len(records)
        stats.messages.append(str(exc))
        return stats

    headers = HEADERS[sheet]
    key_fields = UNIQUE_KEYS[sheet]
    all_rows = backend.read_all(sheet)
    # 建键 → 行号（1-based），检测重复
    key_to_row: dict[str, int] = {}
    conflicts: set[str] = set()
    for i, raw in enumerate(all_rows[1:], start=2):
        d = _values_to_dict(headers, raw)
        k = record_key(sheet, {kf: d.get(kf) for kf in key_fields})
        if not k or k == "|" * (len(key_fields) - 1):
            continue
        if k in key_to_row:
            conflicts.add(k)
            stats.conflicts += 1
            stats.messages.append(f"远端重复键隔离: {k}")
            continue
        key_to_row[k] = i

    # 容量告警
    limits = capacity_limits()
    limit = limits.get(sheet)
    used = backend.row_count(sheet)
    if limit and used >= int(limit * 0.9):
        stats.messages.append(f"{sheet} 容量已用 {used}/{limit}（≥90%），请扩容")
    if limit and used >= limit:
        stats.failed += len(records)
        stats.messages.append(f"{sheet} 已达容量上限 {limit}，停止写入")
        return stats

    updates: dict[int, list[Any]] = {}
    appends: list[list[Any]] = []
    working = {k: v for k, v in key_to_row.items() if k not in conflicts}

    # 对 DATE_ORDERED：收集全量再排序写回（仅影响输入区）
    if sheet in DATE_ORDERED_SHEETS and not diff_only:
        if conflicts:
            stats.failed += len(conflicts)
            return stats
        by_key: dict[str, dict[str, Any]] = {}
        for i, raw in enumerate(all_rows[1:], start=2):
            d = _values_to_dict(headers, raw)
            k = record_key(sheet, {kf: d.get(kf) for kf in key_fields})
            if k and k not in conflicts:
                by_key[k] = d
        for rec in records:
            k = record_key(sheet, rec)
            if k in conflicts:
                stats.conflicts += 1
                continue
            if k in by_key:
                merged, changed = _merge_row(sheet, by_key[k], rec)
                by_key[k] = merged
                if changed:
                    stats.updated += 1
                else:
                    stats.unchanged += 1
            else:
                by_key[k] = {h: rec.get(h) for h in headers}
                stats.added += 1
        ordered = sorted(by_key.values(), key=lambda r: str(r.get("stat_date") or ""))
        values = [_row_to_values(sheet, r, headers) for r in ordered]
        if dry_run:
            stats.messages.append(f"dry-run: 将重排写入 {len(values)} 行")
            return stats
        # 覆盖数据区：从第 2 行写满，多余旧行留空不主动删（避免公式损失）；
        # 若新长度小于旧长度，用空行占位清掉多余键列
        backend.update_rows(sheet, 2, values)
        old_n = max(0, len(all_rows) - 1)
        if old_n > len(values):
            blank = [[""] * len(headers) for _ in range(old_n - len(values))]
            backend.update_rows(sheet, 2 + len(values), blank)
        return stats

    if diff_only:
        unique = {}
        for rec in records:
            key = record_key(sheet, rec)
            if any(rec.get(k) in ("", None) for k in key_fields):
                stats.failed += 1
                stats.messages.append("缺少同步主键")
                continue
            if key in unique and unique[key] != rec:
                conflicts.add(key)
                stats.messages.append(f"本地重复键冲突: {key}")
            unique[key] = rec
        records = list(unique.values())
    for rec in records:
        k = record_key(sheet, rec)
        if k in conflicts:
            stats.conflicts += 1
            continue
        if k in working:
            row_i = working[k]
            existing = _values_to_dict(headers, all_rows[row_i - 1])
            if diff_only:
                rec = {name:value for name,value in rec.items() if value not in (None, "")}
                if sheet == SHEET_01 and (
                    str(existing.get("note") or "").startswith(("ISOLATED:", "ISOLATED_DUP:", "REVIEW_DUP:"))
                    or any(existing.get(name) and rec.get(name) and existing[name] != rec[name]
                           for name in ("title", "publish_date"))
                ):
                    stats.conflicts += 1
                    stats.messages.append(f"作品隔离或身份冲突: {k}")
                    continue
                if sheet == SHEET_02 and str(existing.get("captured_at") or "") > str(rec.get("captured_at") or ""):
                    stats.unchanged += 1
                    continue
            merged, changed = _merge_row(sheet, existing, rec)
            if not changed:
                stats.unchanged += 1
                continue
            updates[row_i] = _row_to_values(sheet, merged, headers)
            if diff_only:
                original = all_rows[row_i - 1]
                updates[row_i] = [value if h in rec else (original[i] if i < len(original) else "")
                                  for i,(h,value) in enumerate(zip(headers,updates[row_i]))]
                if not isinstance(backend, GSpreadBackend):
                    updates[row_i].extend(original[len(headers):])
            stats.updated += 1
        else:
            appends.append(_row_to_values(sheet, {h: rec.get(h) for h in headers}, headers))
            stats.added += 1

    if dry_run:
        stats.messages.append(
            f"dry-run: update={len(updates)} append={len(appends)}"
        )
        return stats

    if diff_only and isinstance(backend, GSpreadBackend) and updates:
        # Only write changed cells. Reading unformatted values must not flatten
        # a formula in an adjacent column of the same source row.
        changes = []
        for number, row in updates.items():
            old = all_rows[number - 1]
            for col, value in enumerate(row, 1):
                original = old[col-1] if col <= len(old) else ""
                if value != original and value not in ("", None):
                    changes.append({"range": f"'{sheet}'!{_col_letter(col)}{number}", "values": [[value]]})
        backend.invalidate(sheet)
        for offset in range(0, len(changes), 500):
            payload = {"valueInputOption": "RAW", "data": changes[offset:offset+500]}
            _sheets_retry(lambda: backend.sh.values_batch_update(payload))
        updates.clear()

    # 合并连续行号为批量 update，降低 Sheets 写配额压力
    for start, block in _contiguous_blocks(updates):
        backend.update_rows(sheet, start, block)
        time.sleep(0.4)
    if appends:
        # 分批追加
        chunk = 50
        for i in range(0, len(appends), chunk):
            backend.append_rows(sheet, appends[i : i + chunk])
            time.sleep(0.8)
    return stats


def _contiguous_blocks(
    updates: dict[int, list[Any]],
) -> list[tuple[int, list[list[Any]]]]:
    if not updates:
        return []
    items = sorted(updates.items())
    blocks: list[tuple[int, list[list[Any]]]] = []
    start = items[0][0]
    buf = [items[0][1]]
    prev = start
    for row_i, vals in items[1:]:
        if row_i == prev + 1:
            buf.append(vals)
            prev = row_i
            continue
        blocks.append((start, buf))
        start = row_i
        buf = [vals]
        prev = row_i
    blocks.append((start, buf))
    return blocks


def repair_numeric_types(
    backend: SheetBackend,
    *,
    sheets: Optional[list[str]] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """扫描已有行，把数值列从字符串纠正为真正 number（不改公式表/人工列语义）。"""
    targets = sheets or [
        s for s in HEADERS if s not in FORBIDDEN_SHEETS and s in set(HEADERS)
    ]
    report: dict[str, Any] = {"ok": True, "sheets": {}}
    for sheet in targets:
        if sheet not in HEADERS:
            continue
        try:
            validate_headers(backend, sheet)
        except RuntimeError as exc:
            report["ok"] = False
            report["sheets"][sheet] = {"error": str(exc)}
            continue
        headers = HEADERS[sheet]
        numeric = NUMERIC_FIELDS.get(sheet, set())
        if not numeric:
            report["sheets"][sheet] = {"fixed_cells": 0, "rows": 0}
            continue
        all_rows = backend.read_all(sheet)
        fixed_cells = 0
        updates: dict[int, list[Any]] = {}
        for i, raw in enumerate(all_rows[1:], start=2):
            d = _values_to_dict(headers, raw)
            changed = False
            for h in numeric:
                old = d.get(h)
                if old is None or old == "":
                    continue
                # 已是 int/float 且非 bool
                if isinstance(old, (int, float)) and not isinstance(old, bool):
                    continue
                if isinstance(old, str) and old.strip() == "":
                    continue
                new = coerce_sheet_number(sheet, h, old)
                # 字符串 "0" / "12.5" 等需要纠正
                if isinstance(old, str) or new != old:
                    if new == "" and str(old).strip() not in {"", "None"}:
                        # 无法解析则保持原样，避免误清空
                        continue
                    if new != old and str(new) != str(old).strip():
                        d[h] = new
                        changed = True
                        fixed_cells += 1
                    elif isinstance(old, str) and new != "":
                        d[h] = new
                        changed = True
                        fixed_cells += 1
            if changed:
                updates[i] = _row_to_values(sheet, d, headers)
        report["sheets"][sheet] = {
            "fixed_cells": fixed_cells,
            "rows_touched": len(updates),
            "dry_run": dry_run,
        }
        if dry_run or not updates:
            continue
        for start, block in _contiguous_blocks(updates):
            backend.update_rows(sheet, start, block)
            time.sleep(0.5)
    return report


def open_backend(
    *,
    spreadsheet_id: Optional[str] = None,
    credentials_path: Optional[str] = None,
    mock: bool = False,
) -> SheetBackend:
    if mock:
        return MockSheetBackend()
    sid = spreadsheet_id or os.getenv("SPREADSHEET_ID", "").strip()
    path = credentials_path or os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not sid or not path:
        raise RuntimeError(
            "缺少 SPREADSHEET_ID 或 GOOGLE_SERVICE_ACCOUNT_JSON；"
            "可用 --dry-run / --mock-sheets"
        )
    return GSpreadBackend(sid, path)


def _formula_07_row(r: int) -> list[str]:
    """07 单篇分析：用 INDEX+ROW 对齐 02，删除源表行后不再变 #REF!。"""
    snap = "'02 单篇快照'"
    works = "'01 作品'"
    a = f"INDEX({snap}!$A:$A,ROW())"
    return [
        f'=IF({a}="","",{a})',
        f'=IF({a}="","",IFERROR(VLOOKUP(A{r},{works}!$A$2:$E$3000,4,FALSE),""))',
        f'=IF({a}="","",IFERROR(VLOOKUP(A{r},{works}!$A$2:$E$3000,5,FALSE),""))',
        f'=IF({a}="","",INDEX({snap}!$B:$B,ROW()))',
        f'=IF({a}="","",INDEX({snap}!$C:$C,ROW()))',
        f'=IF({a}="","",IF(ISNUMBER(INDEX({snap}!$F:$F,ROW())),INDEX({snap}!$F:$F,ROW()),""))',
        f'=IF({a}="","",IFERROR(IF(ISNUMBER(INDEX({snap}!$L:$L,ROW())),INDEX({snap}!$L:$L,ROW())/F{r},""),""))',
        f'=IF({a}="","",IFERROR(IF(ISNUMBER(INDEX({snap}!$J:$J,ROW())),INDEX({snap}!$J:$J,ROW())/F{r},""),""))',
        f'=IF({a}="","",IFERROR(IF(ISNUMBER(INDEX({snap}!$M:$M,ROW())),INDEX({snap}!$M:$M,ROW())/F{r},""),""))',
        f'=IF({a}="","",IFERROR(IF(ISNUMBER(INDEX({snap}!$I:$I,ROW())),INDEX({snap}!$I:$I,ROW())/F{r},""),""))',
        f'=IF({a}="","",IF(ISNUMBER(INDEX({snap}!$V:$V,ROW())),INDEX({snap}!$V:$V,ROW()),""))',
        f'=IF({a}="","",IFERROR(IF(ISNUMBER(INDEX({snap}!$O:$O,ROW())),INDEX({snap}!$O:$O,ROW())/F{r},""),""))',
        f'=IF({a}="","",IF(ISNUMBER(INDEX({snap}!$G:$G,ROW())),INDEX({snap}!$G:$G,ROW()),""))',
        (
            f'=IF({a}="","",IF(B{r}="","作品未匹配",'
            f'IF(COUNTIFS({snap}!$A$2:$A$5998,A{r},{snap}!$B$2:$B$5998,D{r},{snap}!$C$2:$C$5998,E{r})>1,"重复快照",'
            f'IF(NOT(ISNUMBER(F{r})),"缺阅读人数",'
            f'IF(E{r}="calendar","自然日 · 仅观察",'
            f'IF(OR(INDEX({snap}!$E:$E,ROW())="",IFERROR(VLOOKUP(A{r},{works}!$A$2:$E$3000,3,FALSE),"")=""),'
            f'"缺精确时间","待核验窗口"))))))'
        ),
    ]


def _formula_12_row(r: int) -> list[str]:
    """12 粉丝分析：INDEX+ROW 对齐 10，避免删行破坏。"""
    fans = "'10 粉丝日报'"
    src = "'11 关注来源'"
    a = f"INDEX({fans}!$A:$A,ROW())"
    prev = r - 1
    return [
        f'=IF({a}="","",{a})',
        f'=IF({a}="","",IF(ISNUMBER(INDEX({fans}!$B:$B,ROW())),INDEX({fans}!$B:$B,ROW()),""))',
        f'=IF({a}="","",IF(ISNUMBER(INDEX({fans}!$C:$C,ROW())),INDEX({fans}!$C:$C,ROW()),""))',
        f'=IF({a}="","",IF(ISNUMBER(INDEX({fans}!$D:$D,ROW())),INDEX({fans}!$D:$D,ROW()),""))',
        (
            f'=IF({a}="","",IF(ISNUMBER(INDEX({fans}!$E:$E,ROW())),INDEX({fans}!$E:$E,ROW()),'
            f'IF(COUNT(C{r}:D{r})=2,C{r}-D{r},"")))'
        ),
        (
            f'=IF({a}="","",IF(ISNUMBER(INDEX({fans}!$E:$E,ROW())),"后台",'
            f'IF(ISNUMBER(E{r}),"计算","待补")))'
        ),
        (
            f'=IF({a}="","",IF(COUNT(C{r}:E{r})<3,"缺项",'
            f'IF(F{r}="计算","计算值",IF(C{r}-D{r}=E{r},"一致","待复核"))))'
        ),
        (
            f'=IF({a}="","",IFERROR(IF(AND(ISNUMBER(B{prev}),ISNUMBER(B{r}),ISNUMBER(E{r}),'
            f'DATEVALUE(A{r})-DATEVALUE(A{prev})=1),IF(B{r}-B{prev}=E{r},"一致","待复核"),"不可比"),"不可比"))'
            if r > 2
            else (
                f'=IF({a}="","",IFERROR(IF(AND(ISNUMBER(B1),ISNUMBER(B{r}),ISNUMBER(E{r}),'
                f'DATEVALUE(A{r})-DATEVALUE(A1)=1),IF(B{r}-B1=E{r},"一致","待复核"),"不可比"),"不可比"))'
            )
        ),
        (
            f'=IF({a}="","",IF(COUNTIFS({src}!$A$2:$A$30000,A{r},{src}!$C$2:$C$30000,"<>")=0,"",'
            f'SUMIF({src}!$A$2:$A$30000,A{r},{src}!$C$2:$C$30000)))'
        ),
    ]


def repair_analysis_formulas(
    backend: SheetBackend,
    *,
    sheets: Optional[list[str]] = None,
    rows: int = 300,
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    重写 07/12 分析页为 INDEX+ROW 引用，修复已有 #REF!，
    并降低后续清空/删源表行对看板的破坏。
    不改表头、不改 00 复盘看板结构。
    """
    targets = sheets or ["07 单篇分析", "12 粉丝分析"]
    report: dict[str, Any] = {"ok": True, "sheets": {}}
    builders = {
        "07 单篇分析": _formula_07_row,
        "12 粉丝分析": _formula_12_row,
    }
    for sheet in targets:
        builder = builders.get(sheet)
        if not builder:
            report["sheets"][sheet] = {"skipped": True, "reason": "无模板"}
            continue
        n = max(1, int(rows))
        values = [builder(r) for r in range(2, 2 + n)]
        report["sheets"][sheet] = {
            "rows": n,
            "start_row": 2,
            "dry_run": dry_run,
        }
        if dry_run:
            continue
        # 分块写入，避免单次过大
        chunk = 50
        for i in range(0, len(values), chunk):
            block = values[i : i + chunk]
            start = 2 + i
            if isinstance(backend, GSpreadBackend):
                backend.update_rows(
                    sheet, start, block, value_input_option="USER_ENTERED"
                )
            else:
                backend.update_rows(sheet, start, block)
            time.sleep(0.5)
    return report


def pending_sync_path() -> "os.PathLike[str]":
    from pathlib import Path
    from wechat_mp_publisher.core.paths import runtime_dir
    return runtime_dir() / "pending_sync.json"


def save_pending_sync(sheet: str, rows: list[dict], error_class: str, message: str) -> None:
    import json
    from pathlib import Path
    path = Path(pending_sync_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    current = []
    if path.exists():
        try:
            current = json.loads(path.read_text(encoding="utf8"))
        except Exception:
            current = []
    current.append({
        "sheet": sheet,
        "rows": len(rows),
        "error_class": error_class,
        "message": message[:200],
        "keys": [record_key(sheet, row) for row in rows[:50]],
    })
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def confirm_write_readback(backend: SheetBackend, sheet: str, keys: list[str]) -> dict:
    """If a write response is lost, read back keys before retrying the write."""
    data = backend.read_all(sheet)
    headers = data[0] if data else HEADERS.get(sheet, [])
    found = set()
    for raw in data[1:]:
        row = dict(zip(headers, raw))
        found.add(record_key(sheet, row))
    missing = [k for k in keys if k not in found]
    return {"found": len(keys) - len(missing), "missing": missing, "ok": not missing}
