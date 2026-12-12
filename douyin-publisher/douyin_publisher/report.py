"""日志与结果报告。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from douyin_publisher.content_pack import ContentPack
from douyin_publisher.schedule import ScheduleResult, format_scheduled_at, make_confirm_token


@dataclass
class RunLogger:
    path: Path
    run_id: str

    def log(
        self,
        *,
        post_id: str | None = None,
        step: str,
        result: str,
        message: str = "",
        screenshot: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        record = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "run_id": self.run_id,
            "post_id": post_id,
            "step": step,
            "result": result,
            "message": message,
            "screenshot": screenshot,
            "extra": extra or {},
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def create_run_logger(logs_dir: Path, content_date: str) -> RunLogger:
    run_id = datetime.now().strftime("%H%M%S") + "-" + uuid4().hex[:6]
    path = logs_dir / f"{content_date}-{run_id}.jsonl"
    return RunLogger(path=path, run_id=run_id)


@dataclass
class PostResult:
    post_id: str
    title: str
    scheduled_at: str | None
    validation: str
    submit_result: str = "未提交"
    verify_result: str = "未核对"
    entry_count: int | None = None
    status_text: str | None = None
    matched_time: bool | None = None
    screenshot: str | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    needs_manual: bool = False


def build_preview_table(
    content_date: str,
    packs: list[ContentPack],
    schedules: list[ScheduleResult],
) -> str:
    lines = [
        f"批次：{content_date}  平台：抖音",
        "序号 | 篇目 | 标题 | 图片数 | 话题数 | 定时时间（北京时间） | 校验",
    ]
    for i, (pack, sched) in enumerate(zip(packs, schedules, strict=True), start=1):
        status = "通过" if pack.ok else "失败"
        if pack.warnings and pack.ok:
            status = "通过(有警告)"
        sched_warn = "；".join(sched.warnings) if sched.warnings else ""
        if sched_warn:
            status = f"{status}/{sched_warn}" if status != "通过" else f"警告:{sched_warn}"
        lines.append(
            f"{i} | {pack.post_id} | {pack.title} | {len(pack.images)} | {len(pack.tags)} | "
            f"{format_scheduled_at(sched.scheduled_at)} | {status}"
        )
    token = make_confirm_token(packs, schedules)
    lines.append("")
    lines.append(f"confirm-token: {token}")
    lines.append("")
    lines.append("封面路径：")
    for pack in packs:
        cover = pack.cover_path
        lines.append(f"- {pack.post_id}: {cover if cover else '(无)'}")
    return "\n".join(lines)


def save_preview_report(
    reports_dir: Path,
    content_date: str,
    packs: list[ContentPack],
    schedules: list[ScheduleResult],
) -> Path:
    reports_dir.mkdir(parents=True, exist_ok=True)
    text = build_preview_table(content_date, packs, schedules)
    path = reports_dir / f"{content_date}-preview.md"
    path.write_text(text + "\n", encoding="utf-8")
    return path


def save_result_report(
    reports_dir: Path,
    content_date: str,
    results: list[PostResult],
    *,
    extra_notes: list[str] | None = None,
) -> tuple[Path, Path]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    md_path = reports_dir / f"{content_date}-result.md"
    json_path = reports_dir / f"{content_date}-result.json"

    lines = [
        f"# 抖音发布结果：{content_date}",
        "",
        "| 篇目 | 标题 | 定时 | 提交 | 核对 | 条数 | 状态 | 截图 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    manual: list[str] = []
    for r in results:
        lines.append(
            f"| {r.post_id} | {r.title} | {r.scheduled_at or '-'} | {r.submit_result} | "
            f"{r.verify_result} | {r.entry_count if r.entry_count is not None else '-'} | "
            f"{r.status_text or '-'} | {r.screenshot or '-'} |"
        )
        if r.needs_manual or r.submit_result.startswith("失败") or r.verify_result.startswith("失败"):
            manual.append(f"- {r.post_id}: {'; '.join(r.errors) or r.verify_result or r.submit_result}")
        for w in r.warnings:
            manual.append(f"- {r.post_id} 警告: {w}")

    lines.append("")
    lines.append("## 需人工处理")
    if manual or extra_notes:
        lines.extend(manual)
        if extra_notes:
            lines.extend(f"- {n}" for n in extra_notes)
    else:
        lines.append("- 无")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload = {
        "content_date": content_date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "results": [asdict(r) for r in results],
        "manual_notes": manual + (extra_notes or []),
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return md_path, json_path
