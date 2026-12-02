"""跨境电商全链路统一数据契约（ProductContext）。"""

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


class CostItem(BaseModel):
    """单次 AI 或接口调用的成本明细。"""

    stage: str = Field(description="所属环节：sourcing / image / copy / video / publish")
    provider: str = Field(description="模型或服务商名称")
    model: str = Field(default="", description="具体模型名称")
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    duration_ms: int = 0
    is_mock: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class SourcingReport(BaseModel):
    """选品分析结果（面向运营决策卡片）。"""

    score: int = Field(default=0, ge=0, le=100, description="综合推荐分 0-100")
    selling_points: list[str] = Field(default_factory=list, description="核心卖点")
    target_audience: str = Field(default="", description="目标受众")
    estimated_cost_usd: float = Field(default=0.0, description="参考采购成本（美元）")
    suggested_price_usd: float = Field(default=0.0, description="建议售价（美元）")
    estimated_margin_pct: float = Field(default=0.0, description="预估毛利率（%）")
    compliance_status: Literal["green", "yellow", "red"] = Field(
        default="green", description="合规/侵权风险灯"
    )
    compliance_reason: str = Field(default="未发现明显侵权或违禁词风险", description="风险说明")
    image_prompt: str = Field(default="", description="DeepSeek 生成的英文生图提示词")


class ListingCopy(BaseModel):
    """Shopify 英文 Listing 文案。"""

    title: str = ""
    bullet_points: list[str] = Field(default_factory=list)
    description_html: str = ""
    seo_tags: list[str] = Field(default_factory=list)


class GeneratedAsset(BaseModel):
    """单条生成的图片或视频素材。"""

    asset_id: str
    asset_type: Literal["image", "video"]
    local_path: str
    preview_url: str = ""
    prompt_used: str = ""
    adopted: bool = True
    model_used: str = ""
    duration_ms: int = 0
    cost_usd: float = 0.0
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class ProductContext(BaseModel):
    """贯穿选品、生图、生视频、审核、上架全链路的上下文对象。"""

    product_id: str
    run_id: str
    source_url: str = ""
    raw_title: str = ""
    raw_description: str = ""
    raw_price_usd: float = 0.0
    original_images: list[str] = Field(default_factory=list)

    # 选品评估
    sourcing: SourcingReport = Field(default_factory=SourcingReport)

    # 生成素材与文案
    listing: ListingCopy = Field(default_factory=ListingCopy)
    generated_assets: list[GeneratedAsset] = Field(default_factory=list)

    # 审核与上架状态
    status: Literal[
        "sourcing_done",
        "pending_review",
        "draft",
        "rejected",
        "published",
        "failed",
    ] = "sourcing_done"
    human_error_message: str = ""
    shopify_product_id: str = ""
    shopify_admin_url: str = ""
    shopify_storefront_url: str = ""

    # 成本追踪
    costs: list[CostItem] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    @property
    def total_cost_usd(self) -> float:
        """计算单品当前累计 AI 制作成本（美元）。"""
        return round(sum(item.cost_usd for item in self.costs), 6)
