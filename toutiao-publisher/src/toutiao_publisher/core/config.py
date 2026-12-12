from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from toutiao_publisher.core.paths import default_config_path, default_data_dir, project_root
from toutiao_publisher.models import Declarations, WORK_CLAIM_OPTIONS, resolve_cover_mode

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib  # type: ignore


class BaijiahaoConfig(BaseModel):
    """百家号开放平台凭证与规则。"""

    app_id: str = ""
    app_token: str = ""
    is_original: bool = True
    # origin_url 必填；用模板为每篇文章生成唯一地址（平台用其去重）
    origin_url_template: str = "https://example.local/articles/{slug}"
    # 相对头条发布标记，满多少小时才允许发百家号（首发 72 小时）
    first_publish_wait_hours: int = 72


class AppConfig(BaseModel):
    """项目默认配置。"""

    # auto=按文件夹封面数量自动：0无图 / 1～2单图 / ≥3三图
    cover_mode: str = "auto"
    ad: bool = True
    # 「头条首发」：true=勾选，false=不勾选（发百家号规则请自行把握）
    toutiao_first: bool = True
    sync_weitoutiao: bool = False
    work_claims: list[str] = Field(
        default_factory=lambda: ["个人观点，仅供参考"]
    )

    keep_open: bool = False
    # 浏览器代理：direct=强制直连不走代理；system=跟随系统/环境变量；也可填 http://host:port
    browser_proxy: str = "direct"
    content_format: str = "markdown"
    content_names: list[str] = Field(
        default_factory=lambda: ["article.md", "content.md", "正文.md", "index.md"]
    )
    cover_names: list[str] = Field(
        default_factory=lambda: [
            "cover.jpg",
            "cover.jpeg",
            "cover.png",
            "cover.webp",
            "封面.jpg",
            "封面.png",
        ]
    )
    # 默认评论文案：未传 --text / --text-file 时使用
    comment_text: str = ""
    # 若非空，每次优先从该文件读取（相对项目根或绝对路径）；改文件即改默认评论
    comment_text_file: str = ""
    # 正式发布成功后，延时自动发默认评论（draft 不触发）
    comment_after_publish: bool = True
    # 发布成功后等待分钟数再评论（建议 6～8）
    comment_after_publish_minutes: int = 7
    baijiahao: BaijiahaoConfig = Field(default_factory=BaijiahaoConfig)

    def to_declarations(self, n_covers: int = 0) -> Declarations:
        return Declarations(
            cover_mode=resolve_cover_mode(self.cover_mode, n_covers),
            ad=self.ad,
            toutiao_first=self.toutiao_first,
            sync_weitoutiao=self.sync_weitoutiao,
            work_claims=list(self.work_claims),
        )


def config_path() -> Path:
    return default_config_path()


def _toml_str(value: Optional[str]) -> str:
    if value is None:
        return '""'
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _toml_multiline(value: Optional[str]) -> str:
    """适合较长中文评论文案；空串仍写 \"\"。"""
    if not value:
        return '""'
    if "\n" not in value and '"' not in value and "\\" not in value:
        return _toml_str(value)
    # TOML 多行基本字符串
    body = value.replace("\r\n", "\n").replace('"""', '\\"""')
    return f'"""\n{body}\n"""'


def _toml_bool(value: bool) -> str:
    return "true" if value else "false"


def resolve_comment_text(
    cfg: AppConfig,
    *,
    text: Optional[str] = None,
    text_file: Optional[Path] = None,
) -> str:
    """解析评论正文：CLI > 配置文件路径 > 配置内嵌文案。"""
    if text is not None and str(text).strip():
        return str(text).strip()
    if text_file is not None:
        path = Path(text_file)
        if not path.is_file():
            raise FileNotFoundError(f"评论文件不存在: {path}")
        return path.read_text(encoding="utf-8").strip()

    file_cfg = (cfg.comment_text_file or "").strip()
    if file_cfg:
        path = Path(file_cfg)
        if not path.is_absolute():
            path = project_root() / path
        if not path.is_file():
            raise FileNotFoundError(
                f"配置 comment_text_file 指向的文件不存在: {path}"
            )
        return path.read_text(encoding="utf-8").strip()

    return (cfg.comment_text or "").strip()


def _toml_array(values: list[str]) -> str:
    if not values:
        return "[]"
    inner = ", ".join(_toml_str(v) for v in values)
    return f"[{inner}]"


def render_config_toml(cfg: AppConfig) -> str:
    claims_help = "\n".join(f"#   - {c}" for c in WORK_CLAIM_OPTIONS)
    bjh = cfg.baijiahao
    return f"""# ============================================================
# 今日头条 + 百家号 发布配置
# 登录态目录：.toutiao-data/chrome-profile/（勿提交 git）
# ============================================================

# ---------- 展示封面（头条）----------
# auto = 按文件夹内封面数量自动选择：
#   0 张 → 无图；1～2 张 → 单图；≥3 张 → 三图
# 也可强制写死：单图 / 三图 / 无图
cover_mode = {_toml_str(cfg.cover_mode)}

# ---------- 投放广告（头条）----------
# true=投放广告收益  false=不投放广告
ad = {_toml_bool(cfg.ad)}

# ---------- 声明原创（头条）----------
# 「头条首发」：true=勾选，false=不勾选；发百家号请自行把握时限
toutiao_first = {_toml_bool(cfg.toutiao_first)}

# ---------- 同时发布至微头条（头条）----------
sync_weitoutiao = {_toml_bool(cfg.sync_weitoutiao)}

# ---------- 作品声明（头条，可多选）----------
{claims_help}
work_claims = {_toml_array(cfg.work_claims)}

# ---------- 运行行为 ----------
keep_open = {_toml_bool(cfg.keep_open)}
# 浏览器代理：direct=强制不走代理（本机出口 IP）；system=跟随系统；或 http://127.0.0.1:7890
browser_proxy = {_toml_str(cfg.browser_proxy)}
content_format = {_toml_str(cfg.content_format)}
content_names = {_toml_array(cfg.content_names)}
cover_names = {_toml_array(cfg.cover_names)}

# ---------- 默认评论（toutiao comment post）----------
# 未传 --text / --text-file 时：优先读 comment_text_file，否则用 comment_text
# comment_text_file 相对项目根目录，每次命令都会重新读取
comment_text = {_toml_multiline(cfg.comment_text)}
comment_text_file = {_toml_str(cfg.comment_text_file)}
# 正式发布成功后延时自动评论（用上面的默认文案；draft 不触发）
comment_after_publish = {_toml_bool(cfg.comment_after_publish)}
comment_after_publish_minutes = {int(cfg.comment_after_publish_minutes)}

# ============================================================
# 百家号（官方 API）
# 后台：开发 → 基本配置 → 获取 app_id / app_token
# 注意：部分新号可能已关闭开发者入口，以你后台实际为准
# ============================================================
[baijiahao]
app_id = {_toml_str(bjh.app_id)}
app_token = {_toml_str(bjh.app_token)}

# 是否原创：1/0 对应接口 is_original
is_original = {_toml_bool(bjh.is_original)}

# 原文地址模板（接口必填，用于去重）。可用 {{slug}} = 文章文件夹名
origin_url_template = {_toml_str(bjh.origin_url_template)}

# 相对头条 publish_status.json 中的发布时间，满几小时才允许发百家号
# 对应头条首发规则：发出后 72 小时内不得在其他平台发布
first_publish_wait_hours = {bjh.first_publish_wait_hours}
"""


def _normalize_loaded(data: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)

    if "work_claims" not in out:
        claims: list[str] = []
        old = out.get("work_claim") or out.get("work_claim_text") or ""
        mapping = {
            "个人观点": "个人观点，仅供参考",
            "个人观点，仅供参考": "个人观点，仅供参考",
            "取材网络": "取材网络",
            "虚构演绎，仅供娱乐": "虚构演绎，故事纯属虚构",
            "虚构演绎，故事纯属虚构": "虚构演绎，故事纯属虚构",
        }
        if old in mapping:
            claims.append(mapping[old])
        elif old:
            claims.append(str(old))
        if out.get("cite_ai") is True and "引用AI" not in claims:
            claims.append("引用AI")
        out["work_claims"] = claims

    out.pop("work_claim", None)
    out.pop("work_claim_text", None)
    out.pop("cite_ai", None)
    out.pop("original", None)

    if "baijiahao" in out and out["baijiahao"] is None:
        out.pop("baijiahao")
    return out


def _load_from_toml(path: Path) -> AppConfig:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return AppConfig.model_validate(_normalize_loaded(data))


def load_config() -> AppConfig:
    path = config_path()
    if path.exists():
        return _load_from_toml(path)

    legacy_candidates = [
        project_root() / "toutiao.config.json",
        default_data_dir() / "config.json",
    ]
    for legacy in legacy_candidates:
        if legacy.exists():
            data = json.loads(legacy.read_text(encoding="utf-8"))
            return AppConfig.model_validate(_normalize_loaded(data))
    return AppConfig()


def save_config(cfg: AppConfig) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_config_toml(cfg), encoding="utf-8")
    return path


def merge_declarations(
    base: Declarations,
    **overrides: Any,
) -> Declarations:
    data = base.model_dump()
    for key, value in overrides.items():
        if value is not None:
            data[key] = value
    return Declarations.model_validate(data)
