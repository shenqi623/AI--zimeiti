"""能力清单：可用性、来源、缺失原因。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class CapabilityItem:
    name: str
    sheet: str
    available: bool
    source: str
    history_range: str = ""
    granularity: str = ""
    delay: str = ""
    unit: str = ""
    missing_reason: str = ""


def default_capability_report(*, personal_subject: bool = True) -> list[CapabilityItem]:
    api_ok = not personal_subject
    items = [
        CapabilityItem(
            "作品目录", "01 作品", True,
            "单篇明细标题 + tendency 数据来源概况；可选 freepublish/batchget",
            history_range="导出文件覆盖区间", granularity="每篇",
            delay="导出即时", unit="文本",
            missing_reason="采集只核作品身份与内容指标；publish_time 来自 send_time",
        ),
        CapabilityItem(
            "单篇累计快照", "02 单篇快照", True,
            "单篇「下载数据明细」数据概况+阅读转化",
            granularity="calendar 窗口", delay="后台结算后",
            unit="人/秒/分/条",
            missing_reason="导出为自然日累计，默认 window=calendar；"
            "虽可回填 publish_time，但仍无法从明细反推 24h/48h/72h/7d/30d 截止窗口；"
            "exposure_uv/finish_rate/active_sec/word_count/read_pv 导出未提供",
        ),
        CapabilityItem(
            "逐日渠道", "03 逐日渠道", True,
            "单篇阅读数据趋势明细",
            granularity="日×渠道含全部", unit="人",
        ),
        CapabilityItem(
            "读者画像", "04 读者画像", True,
            "单篇性别/年龄/地域分布",
            granularity="截至导出日占比", unit="比例 0–1",
        ),
        CapabilityItem(
            "账号日报", "05 账号日报", True,
            "tendency 数据趋势概况左右块透视",
            granularity="自然日", delay="后台结算后", unit="人/篇",
        ),
        CapabilityItem(
            "引流明细", "06 引流明细", False,
            "无",
            missing_reason="后台导出无法验证贴图→长文入口点击，禁止用分享阅读替代",
        ),
        CapabilityItem(
            "粉丝日报", "10 粉丝日报", True,
            "用户分析「下载表格」/user_analysis（HTML-xls）",
            granularity="自然日", delay="后台结算后",
            unit="人",
        ),
        CapabilityItem(
            "关注来源（按日）", "11 关注来源", False,
            "用户分析饼图目前为区间汇总",
            missing_reason="仅有整段区间来源（如文章页关注），禁止逐日均摊；"
            "保留本地 mp_follow_sources_period 待核对",
        ),
        CapabilityItem(
            "官方 datacube", "API", api_ok,
            "datacube/getarticle* / getbizsummary",
            missing_reason="" if api_ok else "个人主体常见 48001，以浏览器导出为主路径",
        ),
    ]
    return items


def capability_as_dicts(items: Optional[list[CapabilityItem]] = None) -> list[dict[str, Any]]:
    return [asdict(i) for i in (items or default_capability_report())]
