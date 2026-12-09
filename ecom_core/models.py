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


class MarketEvidence(BaseModel):
    """市场联网调研或竞品抓取的真实来源依据。"""

    title: str
    url: str
    snippet: str = ""
    source: str = "live_web"
    fetched_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class VideoDecision(BaseModel):
    """大模型大脑基于商品 ROI 与预算上限作出的短视频规格决策。"""

    action: Literal["skip", "generate"] = "generate"
    size: Literal["768P", "2K"] = "768P"
    ratio: str = "16:9"
    duration_sec: int = 5
    estimated_cost_cny: float = 0.09
    budget_capped: bool = False
    reason: str = ""


class ReworkRecord(BaseModel):
    """审核官打回返工的单轮反馈与 AI 定向执行记录。"""

    round_no: int
    feedback_text: str = ""
    reference_image_url: str = ""
    routed_targets: list[Literal["copy", "image", "video"]] = Field(default_factory=list)
    routing_reason: str = ""
    status: Literal["running", "completed", "failed"] = "running"
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: str = ""


class VisualBrief(BaseModel):
    """单品统一视觉身份证：贯穿文案、母版主图、套图变体与图生视频。"""

    product_form: str = ""
    materials: str = ""
    color_palette: str = ""
    scene_style: str = ""
    motion_cue: str = ""
    forbidden_elements: list[str] = Field(default_factory=list)


class StageHandoffNote(BaseModel):
    """单次工作流中某个画布节点向下游传递的精炼交接记录。"""

    node: str
    summary: str
    refs: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class WorkflowMemory(BaseModel):
    """L1 单品工作流内部结构化上下文交接包（随 ProductContext 在 Langflow 节点间流转）。"""

    visual_brief: VisualBrief = Field(default_factory=VisualBrief)
    research_takeaways: list[str] = Field(default_factory=list)
    anchor_image_asset_id: str = ""
    review_constraints: list[str] = Field(default_factory=list)
    applied_store_rules: list[str] = Field(default_factory=list)
    handoff_notes: list[StageHandoffNote] = Field(default_factory=list)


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
    compliance_hits: list[str] = Field(
        default_factory=list, description="确定性词库命中的侵权或高危违禁词"
    )
    compliance_reason: str = Field(default="未发现明显侵权或违禁词风险", description="风险说明")
    image_prompt: str = Field(default="", description="大模型生成的中文生图提示词")
    video_prompt: str = Field(default="", description="大模型生成的中文电影级短视频运镜提示词")
    market_evidences: list[MarketEvidence] = Field(default_factory=list, description="真实市场调研来源")
    research_mode: Literal["live_web", "url_scrape", "offline_fallback"] = Field(
        default="offline_fallback", description="调研信息采集模式"
    )
    video_decision: VideoDecision | None = Field(default=None, description="短视频清晰度与预算决策")


class PricingConfig(BaseModel):
    """跨境自研站单品定价与全链路成本参数配置。"""

    selling_price_usd: float = Field(default=0.0, description="人工确认售价（0 表示采用建议售价）")
    shipping_cost_usd: float = Field(default=4.5, description="头程与尾程均摊物流费（美元）")
    payment_fee_pct: float = Field(default=2.9, description="独立站收单手续费率（%）")
    payment_fixed_usd: float = Field(default=0.3, description="单笔固定收单费（美元）")
    ad_spend_pct: float = Field(default=20.0, description="预设广告费占比（%）")
    platform_fee_pct: float = Field(default=0.0, description="平台佣金费率（自研站默认 0%）")


class LocalizedListing(BaseModel):
    """面向 C 端自研独立站的多语种本地化文案。"""

    locale: str = Field(description="语种代码，如 de / ja")
    title: str = ""
    bullet_points: list[str] = Field(default_factory=list)
    description_html: str = ""
    updated_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class StoreOrder(BaseModel):
    """C 端自研独立站真实下单记录。"""

    order_id: str
    product_id: str
    product_title: str
    locale: str = "en"
    currency: str = "USD"
    quantity: int = 1
    unit_price_usd: float
    total_usd: float
    customer_name: str
    customer_email: str
    shipping_country: str = "United States"
    status: Literal["paid", "cancelled"] = "paid"
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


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
    source_asset_id: str = ""
    source_image_url: str = ""
    generation_mode: str = ""
    remote_task_id: str = ""
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class PendingVideoTask(BaseModel):
    """云端异步生视频持久化任务凭证（防止超时/重启导致已扣费 task_id 丢失）。"""

    task_id: str
    model_used: str = ""
    provider: str = ""
    video_size: str = "768P"
    video_ratio: str = ""
    prompt_used: str = ""
    source_asset_id: str = ""
    source_image_url: str = ""
    generation_mode: str = ""
    status: Literal["submitted", "in_progress", "transferring", "completed", "failed"] = "submitted"
    delivery_status: str = ""
    progress: int = 0
    last_message: str = ""
    rework_round_no: int | None = None
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class ProductContext(BaseModel):
    """贯穿选品、生图、生视频、审核、上架全链路的上下文对象。"""

    product_id: str
    run_id: str
    source_url: str = ""
    raw_title: str = ""
    raw_description: str = ""
    raw_price_usd: float = 0.0
    category: str = "通用精品"
    source_type: str = "sim"
    original_images: list[str] = Field(default_factory=list)

    # 选品评估
    sourcing: SourcingReport = Field(default_factory=SourcingReport)

    # 生成素材与文案
    listing: ListingCopy = Field(default_factory=ListingCopy)
    localized_listings: dict[str, LocalizedListing] = Field(default_factory=dict)
    pricing: PricingConfig = Field(default_factory=PricingConfig)
    generated_assets: list[GeneratedAsset] = Field(default_factory=list)

    # 审核、上架状态与 L1 工作流交接上下文
    status: Literal[
        "sourcing_done",
        "pending_review",
        "reworking",
        "draft",
        "rejected",
        "published",
        "failed",
    ] = "sourcing_done"
    publish_channel: Literal["self_hosted", "shopify"] = "self_hosted"
    human_error_message: str = ""
    rework_history: list[ReworkRecord] = Field(default_factory=list)
    pending_video_tasks: list[PendingVideoTask] = Field(default_factory=list)
    workflow_memory: WorkflowMemory = Field(default_factory=WorkflowMemory)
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

    @property
    def effective_selling_price_usd(self) -> float:
        """返回生效中的对外售价（人工设定价优先，否则回退 AI 建议售价或参考价）。"""
        if self.pricing.selling_price_usd > 0:
            return round(float(self.pricing.selling_price_usd), 2)
        if self.sourcing.suggested_price_usd > 0:
            return round(float(self.sourcing.suggested_price_usd), 2)
        if self.raw_price_usd > 0:
            return round(float(self.raw_price_usd), 2)
        return 29.99
