"""日志与结果报告。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from xhs_publisher.content_pack import ContentPack
from xhs_publisher.schedule import BJ, ScheduleItem, fmt, fmt_iso


class RunLogger:
    def __init__(self, logs_dir: Path, content_date: str) -> None:
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = datetime.now(BJ).strftime("%H%M%S") + "-" + uuid.uuid4().hex[:6]
        self.path = self.logs_dir / f"{content_date}-{self.run_id}.jsonl"

    def log(
        self,
        *,
        post_id: str | None = None,
        step: str,
        result: str,
        error: str | None = None,
        screenshot: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        record = {
            "time": fmt_iso(datetime.now(BJ)),
            "post_id": post_id,
            "step": step,
            "result": result,
            "error": error,
            "screenshot": screenshot,
        }
        if extra:
            record["extra"] = extra
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def render_preview_table(
    content_date: str,
    packs: Sequence[ContentPack],
    schedules: Sequence[ScheduleItem],
    token: str,
) -> str:
    lines = [
        f"批次：{content_date}  平台：小红书",
        "序号 | 篇目 | 标题 | 图片数 | 话题数 | 定时时间（北京时间） | 校验",
    ]
    for i, (pack, sched) in enumerate(zip(packs, schedules), start=1):
        status = "通过" if pack.ok and not any(
            "早于" in w or "晚于" in w for w in sched.warnings
        ) else "失败"
        if pack.ok and sched.warnings and status == "通过":
            # 仅有间隔警告时仍算通过，但标警告
            if all("间隔" in w or "默认日程" in w for w in sched.warnings):
                status = "通过(警告)"
            elif any("早于" in w or "晚于" in w for w in sched.warnings):
                status = "失败"
        title = pack.title or "(无标题)"
        if len(title) > 24:
            title = title[:24] + "…"
        lines.append(
            f"{i} | {pack.post_id} | {title} | {len(pack.images)} | {len(pack.tags)} | "
            f"{fmt(sched.scheduled_at)} | {status}"
        )
    lines.append("")
    lines.append(f"confirm-token: {token}")
    lines.append("")
    lines.append("封面路径：")
    for pack in packs:
        cover = str(pack.cover_path) if pack.cover_path else "(无)"
        lines.append(f"- {pack.post_id}: {cover}")

    # 详细问题
    detail_lines: list[str] = []
    for pack, sched in zip(packs, schedules):
        problems = [f"[{i.level}] {i.message}" for i in pack.issues] + [
            f"[warning] {w}" for w in sched.warnings
        ]
        if problems:
            detail_lines.append(f"### {pack.post_id}")
            detail_lines.extend(f"- {p}" for p in problems)
    if detail_lines:
        lines.append("")
        lines.append("问题明细：")
        lines.extend(detail_lines)
    return "\n".join(lines)


def save_preview_report(
    reports_dir: Path,
    content_date: str,
    packs: Sequence[ContentPack],
    schedules: Sequence[ScheduleItem],
    token: str,
) -> Path:
    reports_dir = Path(reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    text = render_preview_table(content_date, packs, schedules, token)
    md_path = reports_dir / f"{content_date}-preview.md"
    md_path.write_text(text + "\n", encoding="utf-8")
    return md_path


def write_result_report(
    reports_dir: Path,
    content_date: str,
    results: list[dict[str, Any]],
) -> tuple[Path, Path]:
    reports_dir = Path(reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / f"{content_date}-result.json"
    md_path = reports_dir / f"{content_date}-result.md"

    payload = {
        "content_date": content_date,
        "generated_at": fmt_iso(datetime.now(BJ)),
        "posts": results,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# 发布结果报告 — {content_date}",
        "",
        f"生成时间：{payload['generated_at']}",
        "",
        "| 篇目 | 标题 | 排期 | 提交 | 核对 | 评论 | 备注 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    manual: list[str] = []
    for r in results:
        lines.append(
            f"| {r.get('post_id')} | {r.get('title','')} | {r.get('scheduled_at','')} | "
            f"{r.get('submit_result','')} | {r.get('verify_result','')} | "
            f"{r.get('comment_result','')} | {r.get('note','') or r.get('comment_note','')} |"
        )
        if r.get("needs_manual") or r.get("submit_result") == "failed" or r.get("duplicate"):
            manual.append(
                f"- **{r.get('post_id')}** {r.get('title','')}: {r.get('note') or r.get('error') or '需人工处理'}"
            )
        if r.get("screenshot"):
            lines.append(f"  - 截图: `{r['screenshot']}`")

    if manual:
        lines.extend(["", "## 需人工处理", ""])
        lines.extend(manual)

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path, json_path
