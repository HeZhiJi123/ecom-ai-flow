"""跨境电商确定性业务规则：双层合规词库检测、净利润试算与多语种币种映射。"""

import re
from typing import Any, Literal

ComplianceLevel = Literal["green", "yellow", "red"]

# 1. 高危侵权商标与医疗违禁词（触发独立站支付通道风控红灯，强制拦截上架）
HIGH_RISK_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("Nike", re.compile(r"\bnike\b", re.I)),
    ("Adidas", re.compile(r"\badidas\b", re.I)),
    ("Disney", re.compile(r"\bdisney\b", re.I)),
    ("Apple", re.compile(r"\b(?:apple|airpods|iphone)\b", re.I)),
    ("Gucci", re.compile(r"\bgucci\b", re.I)),
    ("Louis Vuitton", re.compile(r"\blouis\s+vuitton\b", re.I)),
    ("Rolex", re.compile(r"\brolex\b", re.I)),
    ("Dyson", re.compile(r"\bdyson\b", re.I)),
    ("Starbucks", re.compile(r"\bstarbucks\b", re.I)),
    ("Marvel", re.compile(r"\bmarvel\b", re.I)),
    ("大牌商标词", re.compile(r"(?:耐克|阿迪达斯|迪士尼|劳力士|戴森|星巴克)")),
    ("FDA approved", re.compile(r"\bfda[\s-]*approved\b", re.I)),
    ("FDA认证", re.compile(r"fda\s*认证", re.I)),
    ("cure", re.compile(r"\bcure(?:s|d|ing)?\b", re.I)),
    ("treat cancer", re.compile(r"\btreat\s+cancer\b", re.I)),
    ("medical grade", re.compile(r"\bmedical[\s-]+grade\b", re.I)),
    ("heal disease", re.compile(r"\bheal\s+(?:disease|illness|pain)\b", re.I)),
    ("医疗宣称词", re.compile(r"(?:根治|治愈|医用级|抗癌)")),
]

# 2. 中危敏感/绝对化宣传词（触发黄灯提醒复核）
MEDIUM_RISK_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("100% guaranteed", re.compile(r"\b100%\s*guaranteed\b", re.I)),
    ("best in the world", re.compile(r"\bbest\s+in\s+the\s+world\b", re.I)),
    ("miracle", re.compile(r"\bmiracle\b", re.I)),
    ("waterproof forever", re.compile(r"\bwaterproof\s+forever\b", re.I)),
    ("绝对化宣传词", re.compile(r"(?:绝对有效|全网最强|永久防水)")),
]

# 支持的 C 端自研独立站语言与对应币种汇率（基准 USD）
SUPPORTED_LOCALES: dict[str, dict[str, Any]] = {
    "en": {"label": "English", "currency": "USD", "symbol": "$", "rate": 1.0},
    "de": {"label": "Deutsch", "currency": "EUR", "symbol": "€", "rate": 0.92},
    "ja": {"label": "日本語", "currency": "JPY", "symbol": "¥", "rate": 152.0},
}

_SEVERITY_RANK: dict[str, int] = {"green": 0, "yellow": 1, "red": 2}


def scan_compliance_hits(texts: list[str]) -> tuple[ComplianceLevel, list[str], str]:
    """扫描文本列表中的高危侵权与违禁词，返回 (红绿灯级别, 命中词列表, 风险说明)。"""
    combined = "\n".join(str(t) for t in texts if t)
    high_hits: list[str] = []
    med_hits: list[str] = []

    for label, pattern in HIGH_RISK_RULES:
        if pattern.search(combined) and label not in high_hits:
            high_hits.append(label)

    for label, pattern in MEDIUM_RISK_RULES:
        if pattern.search(combined) and label not in med_hits:
            med_hits.append(label)

    if high_hits:
        all_hits = high_hits + [h for h in med_hits if h not in high_hits]
        return (
            "red",
            all_hits,
            f"确定性词库命中高危侵权或医疗违禁词（{'、'.join(high_hits)}），已禁止上架",
        )
    if med_hits:
        return (
            "yellow",
            med_hits,
            f"命中敏感宣传词建议人工复核：{'、'.join(med_hits)}",
        )
    return ("green", [], "未发现已知商标侵权或医疗违禁词风险")


def evaluate_product_compliance(
    texts: list[str],
    prev_status: str = "green",
    prev_hits: list[str] | None = None,
    prev_reason: str = "",
    llm_status: str | None = None,
    llm_reason: str | None = None,
) -> tuple[ComplianceLevel, list[str], str]:
    """结合确定性词库与大模型初筛结果，给出最终合规状态并支持改词后自动解锁。"""
    rule_status, rule_hits, rule_reason = scan_compliance_hits(texts)

    # 首次评估带入 LLM 结果时，两者取更严格等级（高危词库一票否决）
    if llm_status is not None:
        norm_llm: ComplianceLevel = (
            llm_status if llm_status in _SEVERITY_RANK else "green"  # type: ignore[assignment]
        )
        if rule_status == "red":
            return ("red", rule_hits, rule_reason)
        if _SEVERITY_RANK[norm_llm] > _SEVERITY_RANK[rule_status]:
            merged_reason = (llm_reason or "").strip() or rule_reason
            return (norm_llm, rule_hits, merged_reason)
        return (rule_status, rule_hits, rule_reason if rule_hits else (llm_reason or rule_reason))

    # 后续运营行内编辑或发布重检阶段：词库命中优先，若原有命中词被清除则自动转绿放行
    if rule_status == "red":
        return ("red", rule_hits, rule_reason)
    if rule_status == "yellow":
        return ("yellow", rule_hits, rule_reason)

    if prev_hits:
        return ("green", [], "已完成违规词整改，合规复核通过")

    if prev_status in ("yellow", "red"):
        safe_status: ComplianceLevel = prev_status  # type: ignore[assignment]
        return (safe_status, [], prev_reason or rule_reason)

    return ("green", [], rule_reason)


def calculate_profit_metrics(
    selling_price_usd: float,
    sourcing_cost_usd: float,
    shipping_cost_usd: float = 4.5,
    payment_fee_pct: float = 2.9,
    payment_fixed_usd: float = 0.3,
    ad_spend_pct: float = 20.0,
    platform_fee_pct: float = 0.0,
) -> dict[str, float]:
    """计算跨境自研站单件全链路费用拆解、净利润、净利率与盈亏平衡 ROAS。"""
    selling = max(0.0, float(selling_price_usd or 0.0))
    sourcing = max(0.0, float(sourcing_cost_usd or 0.0))
    shipping = max(0.0, float(shipping_cost_usd or 0.0))

    payment_fee_usd = (
        round(selling * float(payment_fee_pct) / 100.0 + float(payment_fixed_usd), 2)
        if selling > 0
        else 0.0
    )
    platform_fee_usd = (
        round(selling * float(platform_fee_pct) / 100.0, 2)
        if selling > 0
        else 0.0
    )
    ad_spend_usd = (
        round(selling * float(ad_spend_pct) / 100.0, 2)
        if selling > 0
        else 0.0
    )
    total_cost_usd = round(
        sourcing + shipping + payment_fee_usd + platform_fee_usd + ad_spend_usd,
        2,
    )
    net_profit_usd = round(selling - total_cost_usd, 2)
    net_margin_pct = round((net_profit_usd / selling) * 100.0, 1) if selling > 0 else 0.0
    pre_ad_profit_usd = round(
        selling - sourcing - shipping - payment_fee_usd - platform_fee_usd,
        2,
    )
    breakeven_roas = (
        round(selling / pre_ad_profit_usd, 2)
        if pre_ad_profit_usd > 0 and selling > 0
        else 0.0
    )

    return {
        "selling_price_usd": round(selling, 2),
        "sourcing_cost_usd": round(sourcing, 2),
        "shipping_cost_usd": round(shipping, 2),
        "payment_fee_usd": payment_fee_usd,
        "platform_fee_usd": platform_fee_usd,
        "ad_spend_usd": ad_spend_usd,
        "total_cost_usd": total_cost_usd,
        "net_profit_usd": net_profit_usd,
        "net_margin_pct": net_margin_pct,
        "pre_ad_profit_usd": pre_ad_profit_usd,
        "breakeven_roas": breakeven_roas,
    }
