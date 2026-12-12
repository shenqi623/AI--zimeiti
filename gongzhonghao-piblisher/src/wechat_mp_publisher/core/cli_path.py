from __future__ import annotations

from pathlib import Path

import typer


def resolve_material_path(parts: list[str]) -> Path:
    """
    把命令行路径参数拼成目录。

    支持：
    - 带引号的完整路径（通常只有 1 段）
    - 无引号、含空格的路径（被 shell 拆成多段，这里用空格拼回）
    """
    if not parts:
        raise typer.BadParameter("请提供素材目录路径")

    cleaned: list[str] = []
    for part in parts:
        s = str(part).strip().strip('"').strip("'")
        if s:
            cleaned.append(s)
    if not cleaned:
        raise typer.BadParameter("请提供素材目录路径")

    raw = " ".join(cleaned)
    path = Path(raw)
    if path.exists():
        if not path.is_dir():
            raise typer.BadParameter(f"不是目录: {raw}")
        return path.resolve()

    # 兜底：若整段不存在，尝试把首段当已存在前缀、其余用空格拼接
    # （兼容偶发的多余空格拆分）
    raise typer.BadParameter(
        f"目录不存在: {raw}\n"
        "提示：路径可带引号，也可不带引号直接粘贴（含空格会自动拼接）。"
    )
