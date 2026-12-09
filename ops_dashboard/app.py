"""运营审核、自研独立站前台与可观测看板服务（FastAPI + 原生静态双端工作台）。"""

import asyncio
from contextlib import asynccontextmanager
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
from typing import Any, Literal
import uuid

from fastapi import Body, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from ecom_core.commerce_rules import SUPPORTED_LOCALES, calculate_profit_metrics
from ecom_core.config import get_settings, is_offline_demo_mode, set_offline_demo_mode
from ecom_core.cost_tracker import EcomLedger
from ecom_core.crm_service import (
    create_coupon,
    get_crm_overview,
    record_traffic_event,
    trigger_abandoned_cart_recovery,
    validate_coupon,
)
from ecom_core.data_sources import fetch_hybrid_sourcing_candidates, find_cached_category_image, render_studio_product_image
from ecom_core.db import close_db_connections, ensure_schema, get_conn
from ecom_core.erp_service import ErpService, assert_role
from ecom_core.fulfillment_service import (
    advance_shipment,
    list_shipments,
    process_rma_refund,
    resolve_shipment_exception,
    track_order_or_shipment,
)
from ecom_core.growth_engine import (
    apply_roas_guardrails,
    get_growth_overview,
    launch_campaigns_for_product,
    update_campaign_budget,
    update_campaign_status,
)
from ecom_core.job_manager import (
    get_job,
    list_jobs,
    submit_autopilot_job,
    submit_pipeline_job,
    submit_redraw_job,
    submit_rework_job,
    submit_video_job,
)
from ecom_core.job_queue import (
    publish_event,
    recover_interrupted_jobs,
    subscribe_events,
    unsubscribe_events,
)
from ecom_core.memory_service import StoreMemoryService
from ecom_core.models import PricingConfig, ProductContext, StoreOrder
from ecom_core.pipeline import (
    discover_trending_products,
    refresh_product_compliance,
    resolve_ref_local_path,
    run_creative_step,
    run_localize_step,
    run_publish_step,
    run_redraw_step,
    run_sourcing_step,
    run_unpublish_step,
    run_video_step,
    suggest_media_prompts,
    sync_pending_video_tasks,
)
from ecom_core.sim_engine import (
    batch_generate_products,
    feedback_performance_to_memory,
    get_clock_state,
    import_public_crossborder_dataset,
    run_full_chain_stress,
    run_simulation_days,
    run_single_tick,
    set_clock_state,
    sim_clock_loop,
)
from ecom_core.supplier_service import (
    add_custom_supplier_quote,
    confirm_product_supplier,
    create_supplier,
    get_product_supply_chain,
    list_suppliers_directory,
    update_sample_status,
)
from ecom_core.workflow_runner import export_flow_json, inspect_active_flow


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    ensure_schema()
    recover_interrupted_jobs()
    clock_task = asyncio.create_task(sim_clock_loop())
    try:
        yield
    finally:
        clock_task.cancel()
        try:
            await clock_task
        except asyncio.CancelledError:
            pass
        close_db_connections()


app = FastAPI(title="跨境电商 AI 工作台与自研独立站", version="2.0.0", lifespan=_lifespan)

settings = get_settings()
media_root = Path(settings.media_storage_dir)
media_root.mkdir(parents=True, exist_ok=True)
static_dir = Path(__file__).resolve().parent / "static"

_NO_STORE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}
_STATIC_ASSET_RE = re.compile(r'(/static/[^"\']+\.(?:css|js))(?:\?[^"\']*)?')
_asset_ver_cache: dict[str, tuple[int, int, str]] = {}


class _VersionedStaticFiles(StaticFiles):
    """强制静态资源走 ETag 协商校验，禁止长期强缓存旧版 JS/CSS。"""

    async def get_response(self, path: str, scope: dict[str, Any]) -> Response:
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        return resp


def _static_asset_version(rel_url: str) -> str:
    rel_path = rel_url.removeprefix("/static/").lstrip("/")
    target = (static_dir / rel_path).resolve()
    if not target.is_relative_to(static_dir.resolve()) or not target.is_file():
        return "0"
    st = target.stat()
    cached = _asset_ver_cache.get(rel_path)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    digest = hashlib.sha1(f"{st.st_mtime_ns}:{st.st_size}".encode("ascii")).hexdigest()[:10]
    _asset_ver_cache[rel_path] = (st.st_mtime_ns, st.st_size, digest)
    return digest


def _render_versioned_html(filename: str) -> HTMLResponse:
    """读取静态 HTML 入口，为所有 CSS/JS 引用注入文件指纹 ?v=hash 并禁强缓存。"""
    raw = (static_dir / filename).read_text(encoding="utf-8")
    rendered = _STATIC_ASSET_RE.sub(
        lambda m: f"{m.group(1)}?v={_static_asset_version(m.group(1))}",
        raw,
    )
    return HTMLResponse(content=rendered, headers=_NO_STORE_HEADERS)


@app.get("/static/app.js", include_in_schema=False)
def legacy_app_js_redirect() -> Response:
    """老版强缓存 HTML 兜底自愈引导：若仍请求旧版 app.js 则带时间戳刷新切到新版零白屏。"""
    js = (
        "(function(){"
        "var p=new URLSearchParams(location.search);"
        "if(!p.has('_v')){p.set('_v',String(Date.now()));"
        "location.replace(location.pathname+'?'+p.toString()+location.hash);}"
        "})();"
    )
    return Response(content=js, media_type="application/javascript; charset=utf-8", headers=_NO_STORE_HEADERS)


app.mount("/static", _VersionedStaticFiles(directory=str(static_dir)), name="static")

_MAX_REF_UPLOAD_BYTES = 8 * 1024 * 1024


@app.get("/media/{file_path:path}")
def get_media_file(file_path: str) -> FileResponse:
    """按实时配置的媒体目录安全提供图片与视频文件（支持 Range 分段与批量商品按需影棚主图渲染）。"""
    base = Path(get_settings().media_storage_dir).resolve()
    rel_clean = file_path.lstrip("/")
    target = (base / rel_clean).resolve()
    if not target.is_relative_to(base):
        raise HTTPException(status_code=404, detail="媒体文件不存在")
    if not target.is_file():
        rel_parts = Path(rel_clean).parts
        if len(rel_parts) == 2 and rel_parts[1] in {"hero.png", "hero.jpg"}:
            pid = rel_parts[0]
            row = get_conn().execute(
                "SELECT raw_title, category, selling_price_usd FROM products WHERE product_id = ? LIMIT 1",
                (pid,),
            ).fetchone()
            if row:
                cat_str = str(row["category"] or "智能家居")
                cached_real = find_cached_category_image(cat_str, seed_index=abs(hash(pid)))
                if cached_real is not None:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(cached_real, target)
                else:
                    render_studio_product_image(
                        save_path=target,
                        title=str(row["raw_title"] or pid),
                        category=cat_str,
                        price_usd=float(row["selling_price_usd"] or 49.9),
                    )
        if not target.is_file():
            raise HTTPException(status_code=404, detail="媒体文件不存在")
    return FileResponse(target)


@app.post("/api/media/upload-ref")
async def api_upload_reference_image(
    file: UploadFile = File(...),
    product_id: str = Form(default=""),
) -> dict[str, Any]:
    """安全校验并落盘审核打回/人工生图参考效果图（仅限 PNG/JPEG/WEBP，<= 8MB）。"""
    raw = await file.read(_MAX_REF_UPLOAD_BYTES + 1)
    if len(raw) == 0:
        raise HTTPException(status_code=400, detail="上传图片内容为空")
    if len(raw) > _MAX_REF_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="参考图片大小不能超过 8MB")

    try:
        with Image.open(io.BytesIO(raw)) as im_check:
            fmt = (im_check.format or "").upper()
            im_check.verify()
        if fmt not in {"PNG", "JPEG", "WEBP"}:
            raise ValueError(f"unsupported format: {fmt}")
        with Image.open(io.BytesIO(raw)) as im_meta:
            w, h = im_meta.size
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"仅支持有效的 PNG / JPEG / WEBP 图片：{exc}") from exc

    ext = ".jpg" if fmt == "JPEG" else (".webp" if fmt == "WEBP" else ".png")
    cleaned_pid = product_id.strip()
    sub_dir = cleaned_pid if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", cleaned_pid) else "_refs"

    media_base = Path(get_settings().media_storage_dir).resolve()
    target_dir = media_base / sub_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    fname = f"ref_{uuid.uuid4().hex[:10]}{ext}"
    dest = target_dir / fname
    dest.write_bytes(raw)

    return {
        "reference_image_url": f"/media/{sub_dir}/{fname}",
        "local_path": str(dest),
        "width": int(w),
        "height": int(h),
    }


class NewTaskRequest(BaseModel):
    source_input: str
    estimated_cost_usd: float = 8.5
    image_count: int = 2
    generate_video: bool = False
    custom_image_prompt: str = ""
    custom_video_prompt: str = ""
    video_ratio: str | None = None
    video_size: str | None = None


class DiscoverRequest(BaseModel):
    niche: str = ""
    count: int = 3


class SuggestPromptsRequest(BaseModel):
    source_input: str


class ReviewUpdateRequest(BaseModel):
    title: str | None = None
    raw_title: str | None = None
    bullet_points: list[str] | None = None
    description_html: str | None = None
    adopted_asset_ids: list[str] | None = None
    pricing: PricingConfig | None = None


class LocalizeRequest(BaseModel):
    locales: list[str] | None = None


class RedrawRequest(BaseModel):
    feedback_prompt: str = ""
    mode: Literal["direct", "append"] = "direct"
    count: int = 1
    reference_image_url: str = ""


class AutopilotJobRequest(BaseModel):
    niche: str = ""
    count: int = 1
    image_count: int = 2
    video_policy: Literal["auto", "768P", "2K", "skip"] = "auto"
    budget_limit_cny: float = 0.50
    auto_localize: bool = True


class ReworkJobRequest(BaseModel):
    feedback_text: str = ""
    reference_image_url: str = ""
    targets: list[Literal["copy", "image", "video"]] | None = None


class VideoGenerateRequest(BaseModel):
    prompt: str = ""
    ratio: str | None = None
    size: str | None = None
    source_image_asset_id: str = ""
    reference_image_url: str = ""
    use_first_frame: bool = True


class PublishRequest(BaseModel):
    publish_immediately: bool = False
    channel: Literal["self_hosted", "shopify"] = "self_hosted"


class OfflineDemoRequest(BaseModel):
    enabled: bool = False


class StoreOrderRequest(BaseModel):
    product_id: str
    quantity: int = 1
    locale: str = "en"
    customer_name: str
    customer_email: str
    shipping_country: str = "United States"
    coupon_code: str = ""
    campaign_id: str = ""
    channel: str = "direct"
    session_id: str = ""


class HybridFetchRequest(BaseModel):
    niche: str = ""
    count: int = 6
    allow_live: bool = True


class BatchGenerateRequest(BaseModel):
    count: int = 12
    niche: str = ""
    auto_publish: bool = True
    auto_campaign: bool = True


class PublicDatasetImportRequest(BaseModel):
    product_count: int = 16
    days: int = 30


class CampaignCreateRequest(BaseModel):
    product_id: str
    channels: list[str] | None = None
    daily_budget_usd: float | None = None
    target_roas: float = 2.5


class CampaignStatusRequest(BaseModel):
    status: str


class CampaignBudgetRequest(BaseModel):
    daily_budget_usd: float


class CouponCreateRequest(BaseModel):
    code: str
    discount_type: str = "pct"
    discount_value: float = 10.0
    min_order_usd: float = 0.0
    max_uses: int = 200


class CouponValidateRequest(BaseModel):
    code: str
    subtotal_usd: float


class StoreEventRequest(BaseModel):
    stage: str
    product_id: str
    session_id: str = ""
    campaign_id: str = ""
    channel: str = "direct"
    customer_email: str = ""
    value_usd: float = 0.0


class ShipmentAdvanceRequest(BaseModel):
    target_status: str | None = None
    trigger_exception: bool = False
    exception_reason: str = "申报品名核验补充资料"


class ShipmentResolveRequest(BaseModel):
    memo: str = "已完成补充申报，海关放行转入干线派送"


class RmaRefundRequest(BaseModel):
    reason: str = "买家申请七天无理由退货"
    restock: bool = True


class SimClockUpdateRequest(BaseModel):
    mode: Literal["paused", "realtime", "fast"] = "paused"
    speed_multiplier: int | None = None


class SimAdvanceDaysRequest(BaseModel):
    days: int = 30
    ensure_campaigns: bool = True


class SimStressRequest(BaseModel):
    sku_count: int = 500
    persist_to_live: bool = False


class MemoryRuleCreateRequest(BaseModel):
    content: str
    rule_type: Literal["sourcing", "copy", "visual", "video"] = "visual"
    pinned: bool = True


class MemoryPinRequest(BaseModel):
    pinned: bool = True


class MemoryClearRequest(BaseModel):
    include_pinned: bool = False


class SyncVideoTaskRequest(BaseModel):
    task_id: str | None = None


class ErpInventoryUpdateRequest(BaseModel):
    stock_qty: int | None = None
    safety_stock: int | None = None
    owner_id: str | None = None
    warehouse: str | None = None


class ErpPurchaseOrderCreateRequest(BaseModel):
    product_id: str
    qty: int = 20
    supplier_name: str = ""


class ErpEmployeeCreateRequest(BaseModel):
    name: str
    department: str = "运营部"
    role: str = "ops"
    commission_pct: float = 5.0


class SupplierConfirmRequest(BaseModel):
    quote_id: str
    role: Literal["primary", "backup"] = "primary"


class SupplierSampleRequest(BaseModel):
    sample_status: Literal["unrequested", "sampling", "passed", "failed"]
    sample_note: str = ""


class CustomSupplierQuoteRequest(BaseModel):
    name: str
    region: str
    unit_cost_usd: float
    moq: int = 50
    lead_time_days: int = 7
    certifications: str = "CE / RoHS"
    contact_channel: str = ""
    set_primary: bool = True


class ErpSupplierCreateRequest(BaseModel):
    name: str
    region: str
    specialty_category: str = "居家收纳"
    certifications: str = "ISO9001"
    lead_time_days: int = 7
    moq: int = 50
    contact_channel: str = ""


def _serialize_product(p: ProductContext) -> dict[str, Any]:
    selling_price = p.effective_selling_price_usd
    profit = calculate_profit_metrics(
        selling_price_usd=selling_price,
        sourcing_cost_usd=p.sourcing.estimated_cost_usd,
        shipping_cost_usd=p.pricing.shipping_cost_usd,
        payment_fee_pct=p.pricing.payment_fee_pct,
        payment_fixed_usd=p.pricing.payment_fixed_usd,
        ad_spend_pct=p.pricing.ad_spend_pct,
        platform_fee_pct=p.pricing.platform_fee_pct,
    )
    return {
        **p.model_dump(),
        "total_cost_usd": p.total_cost_usd,
        "effective_selling_price_usd": selling_price,
        "profit_metrics": profit,
        "supply_chain": get_product_supply_chain(p.product_id, ctx_or_none=p),
    }


def _serialize_store_product(
    p: ProductContext,
    locale: str = "en",
    erp: ErpService | None = None,
    inv: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """序列化面向 C 端自研独立站的安全商品投影（严格隐藏内部成本与风控字段）。"""
    norm_locale = (locale or "en").strip().lower()
    if norm_locale not in SUPPORTED_LOCALES:
        norm_locale = "en"

    loc_copy = p.localized_listings.get(norm_locale) if norm_locale != "en" else None
    title = (loc_copy.title if loc_copy else "") or p.listing.title or p.raw_title
    bullet_points = (loc_copy.bullet_points if loc_copy and loc_copy.bullet_points else p.listing.bullet_points)
    description_html = (loc_copy.description_html if loc_copy and loc_copy.description_html else p.listing.description_html)

    adopted = [a for a in p.generated_assets if a.adopted]
    visible_assets = adopted if adopted else list(p.generated_assets)
    media = [
        {
            "asset_id": a.asset_id,
            "asset_type": a.asset_type,
            "preview_url": a.preview_url,
        }
        for a in visible_assets
        if a.preview_url
    ]
    images = [m["preview_url"] for m in media if m["asset_type"] == "image"]
    if not images:
        fallback_imgs = [a for a in p.generated_assets if a.asset_type == "image" and a.preview_url]
        if fallback_imgs:
            first_img = fallback_imgs[0]
            images = [first_img.preview_url]
            media.insert(0, {"asset_id": first_img.asset_id, "asset_type": "image", "preview_url": first_img.preview_url})
        elif p.original_images:
            images = list(p.original_images[:1])
            media.insert(0, {"asset_id": "orig_0", "asset_type": "image", "preview_url": p.original_images[0]})
    videos = [m["preview_url"] for m in media if m["asset_type"] == "video"]

    price_usd = p.effective_selling_price_usd
    compare_at_price_usd = round(price_usd * 1.28, 2)
    available_locales = ["en"] + [k for k in ("de", "ja") if k in p.localized_listings]

    inv_row = inv if inv is not None else (erp or ErpService()).ensure_inventory_for_product(p)
    stock_qty = int(inv_row["stock_qty"])
    safety_stock = int(inv_row["safety_stock"])

    return {
        "product_id": p.product_id,
        "sku": inv_row["sku"],
        "stock_qty": stock_qty,
        "safety_stock": safety_stock,
        "in_stock": stock_qty > 0,
        "low_stock": 0 < stock_qty <= safety_stock,
        "title": title,
        "bullet_points": bullet_points,
        "description_html": description_html,
        "seo_tags": list(p.listing.seo_tags or []),
        "locale": norm_locale if (norm_locale == "en" or loc_copy is not None) else "en",
        "requested_locale": norm_locale,
        "available_locales": available_locales,
        "price_usd": price_usd,
        "compare_at_price_usd": compare_at_price_usd,
        "images": images,
        "videos": videos,
        "media": media,
        "primary_image": images[0] if images else "",
        "has_video": len(videos) > 0,
        "updated_at": p.updated_at,
    }


def _get_product_or_404(product_id: str) -> tuple[EcomLedger, ProductContext]:
    ledger = EcomLedger()
    ctx = ledger.get_product(product_id)
    if not ctx:
        raise HTTPException(status_code=404, detail="未找到该商品")
    return ledger, ctx


@app.get("/api/system/status")
def api_system_status() -> dict[str, Any]:
    """返回各模块当前运行状态与画布/自研商城入口（仅返回连接状态与模型名，不暴露任何密钥）。"""
    cfg = get_settings()
    wf = inspect_active_flow()
    return {
        "mode": cfg.mock_mode_raw,
        "mock_mode": cfg.mock_mode,
        "offline_demo": is_offline_demo_mode(),
        "self_store_url": "/store",
        "langflow_url": f"http://{cfg.langflow_host}:{cfg.langflow_port}/flow/{wf['flow_id']}",
        "workflow": {
            "engine": "Native Async DAG v2",
            "dag_mode": "native_async",
            "flow_id": wf["flow_id"],
            "flow_name": wf["flow_name"],
            "source": wf["source"],
            "source_label": wf["source_label"],
            "node_count": wf["node_count"],
            "edge_count": wf["edge_count"],
            "updated_at": wf["updated_at"],
        },
        "llm": {"ready": cfg.is_llm_live, "model": cfg.llm_model},
        "image": {"ready": cfg.is_image_live, "model": cfg.image_model},
        "video": {"ready": cfg.is_video_live, "enabled": cfg.enable_video_gen, "model": cfg.video_model},
        "shopify": {"ready": cfg.is_shopify_live, "domain": cfg.shopify_shop_domain if cfg.is_shopify_live else ""},
    }


@app.get("/api/workflow/active")
def api_active_workflow() -> dict[str, Any]:
    """返回当前生效的原生工作流画布拓扑与节点顺序，供前端动态渲染轨道。"""
    cfg = get_settings()
    wf = inspect_active_flow()
    return {
        **wf,
        "engine": "Native Async DAG v2",
        "dag_mode": "native_async",
        "langflow_url": f"http://{cfg.langflow_host}:{cfg.langflow_port}/flow/{wf['flow_id']}",
    }


@app.get("/api/workflow/export")
def api_export_workflow() -> dict[str, Any]:
    """只读导出 Langflow 标准 JSON 兼容画布拓扑。"""
    return export_flow_json()


@app.post("/api/system/offline-demo")
def api_toggle_offline_demo(req: OfflineDemoRequest) -> dict[str, Any]:
    """切换内存级离线演示降级模式（不修改 .env，适用于无网演示现场）。"""
    set_offline_demo_mode(req.enabled)
    return api_system_status()


@app.get("/api/metrics")
def api_metrics() -> dict[str, Any]:
    """获取运营看板顶部汇总指标（纯 SQL 亚毫秒聚合）。"""
    return EcomLedger().get_ops_metrics()


@app.get("/api/analytics/overview")
def api_overview_analytics(days: int = 30) -> dict[str, Any]:
    """获取概览页近 N 日趋势曲线、环比涨幅与品类/渠道收入构成。"""
    return EcomLedger().get_overview_analytics(days=days)


@app.get("/api/products")
def api_list_products(
    status: str | None = None,
    view: str | None = None,
    page: int | None = None,
    page_size: int = 24,
    q: str = "",
    category: str = "",
) -> Any:
    """获取商品队列（支持 summary 关系投影极速分页，未传 view/page 时向下兼容全量明细列表）。"""
    ledger = EcomLedger()
    if view == "summary" or page is not None:
        return ledger.list_product_summaries(
            status=status,
            q=q,
            category=category,
            page=page or 1,
            page_size=page_size,
        )
    items = ledger.list_products(status=status)
    return [_serialize_product(p) for p in items]


@app.get("/api/products/{product_id}")
def api_get_product_detail(product_id: str) -> dict[str, Any]:
    """按需加载单品完整全链路详情（仅在此接口读取 product_blobs 大 JSON）。"""
    _, ctx = _get_product_or_404(product_id)
    return _serialize_product(ctx)


@app.post("/api/sourcing/discover")
def api_discover_products(req: DiscoverRequest | None = Body(default=None)) -> dict[str, Any]:
    """AI 自动选品发掘：主动输出高毛利强视觉蓝海爆品与图文视频导演词。"""
    niche = req.niche if req else ""
    count = req.count if req else 3
    try:
        items = discover_trending_products(niche=niche, count=count)
        return {"niche": niche, "items": items}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"AI 选品发掘失败：{exc}") from exc


@app.post("/api/sourcing/suggest-prompts")
def api_suggest_prompts(req: SuggestPromptsRequest) -> dict[str, str]:
    """根据商品名称一键生成中文解读对应的英文生图与短视频导演词。"""
    try:
        return suggest_media_prompts(req.source_input)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"生成提示词失败：{exc}") from exc


@app.post("/api/products/run")
def api_run_pipeline(req: NewTaskRequest) -> dict[str, Any]:
    """发起一条新的选品 -> 生图文案 -> 短视频（按勾选）全链路任务，进入待审核队列。"""
    try:
        img_count = max(1, min(int(req.image_count), 4))
        ctx = run_sourcing_step(req.source_input, estimated_cost_usd=req.estimated_cost_usd)
        ctx = run_creative_step(
            ctx,
            image_count=img_count,
            custom_image_prompt=req.custom_image_prompt.strip() or None,
        )
        ctx = run_video_step(
            ctx,
            force=req.generate_video,
            custom_video_prompt=(req.custom_video_prompt.strip() or None) if req.generate_video else None,
            video_size=req.video_size if req.generate_video else None,
            video_ratio=req.video_ratio if req.generate_video else None,
        )
        return _serialize_product(ctx)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"任务执行失败：{exc}") from exc


@app.post("/api/products/{product_id}/review")
def api_update_review(product_id: str, req: ReviewUpdateRequest) -> dict[str, Any]:
    """运营行内修改标题/卖点/定价或勾选采纳素材，并实时触发合规重检。"""
    ledger, ctx = _get_product_or_404(product_id)
    if req.title is not None:
        ctx.listing.title = req.title.strip()
    if req.raw_title is not None and req.raw_title.strip():
        ctx.raw_title = req.raw_title.strip()
    if req.bullet_points is not None:
        ctx.listing.bullet_points = [str(b).strip() for b in req.bullet_points if str(b).strip()]
    if req.description_html is not None:
        ctx.listing.description_html = req.description_html.strip()
    if req.adopted_asset_ids is not None:
        adopted_set = set(req.adopted_asset_ids)
        for asset in ctx.generated_assets:
            asset.adopted = asset.asset_id in adopted_set
    if req.pricing is not None:
        ctx.pricing = req.pricing
        if ctx.pricing.selling_price_usd > 0:
            price = round(float(ctx.pricing.selling_price_usd), 2)
            ctx.sourcing.suggested_price_usd = price
            cost = float(ctx.sourcing.estimated_cost_usd or 0.0)
            ctx.sourcing.estimated_margin_pct = round(((price - cost) / price) * 100, 1) if price > 0 else 0.0

    refresh_product_compliance(ctx)
    ledger.save_product(ctx)
    return _serialize_product(ctx)


@app.post("/api/products/{product_id}/localize")
def api_localize_product(
    product_id: str,
    req: LocalizeRequest | None = Body(default=None),
) -> dict[str, Any]:
    """AI 一键生成多语种独立站 Listing（德语 DE / 日语 JA）。"""
    _, ctx = _get_product_or_404(product_id)
    try:
        ctx = run_localize_step(ctx, locales=req.locales if req else None)
        return _serialize_product(ctx)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"生成多语言失败：{exc}") from exc


@app.post("/api/products/{product_id}/redraw")
def api_redraw_image(product_id: str, req: RedrawRequest) -> dict[str, Any]:
    """运营按自定义提示词或参考效果图直接生图/微调重绘（1-4 张）。"""
    if not req.feedback_prompt.strip() and not req.reference_image_url.strip():
        raise HTTPException(status_code=400, detail="请输入生图提示词或上传参考效果图")
    _, ctx = _get_product_or_404(product_id)
    try:
        ref_local = resolve_ref_local_path(req.reference_image_url)
        ctx = run_redraw_step(
            ctx,
            req.feedback_prompt,
            mode=req.mode,
            count=req.count,
            reference_image_path=ref_local,
        )
        return _serialize_product(ctx)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"生成图片失败：{exc}") from exc


@app.post("/api/products/{product_id}/video")
def api_generate_video(
    product_id: str,
    req: VideoGenerateRequest | None = Body(default=None),
) -> dict[str, Any]:
    """针对审核商品单点生成 5 秒展示短视频（默认锁定主图首帧，支持指定图片/比例/清晰度）。"""
    _, ctx = _get_product_or_404(product_id)
    try:
        ref_path = resolve_ref_local_path(req.reference_image_url) if req and req.reference_image_url else None
        ctx = run_video_step(
            ctx,
            force=True,
            custom_video_prompt=(req.prompt.strip() or None) if req else None,
            video_size=req.size if req else None,
            video_ratio=req.ratio if req else None,
            source_image_asset_id=(req.source_image_asset_id.strip() or None) if req else None,
            reference_image_path=ref_path,
            use_first_frame=bool(req.use_first_frame) if req else True,
        )
        return _serialize_product(ctx)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"生成短视频失败：{exc}") from exc


@app.post("/api/products/{product_id}/reject")
def api_reject_product(product_id: str) -> dict[str, Any]:
    """运营将不满意的商品标记为已淘汰。"""
    ledger, ctx = _get_product_or_404(product_id)
    ctx.status = "rejected"
    ledger.save_product(ctx)
    return _serialize_product(ctx)


@app.delete("/api/products/{product_id}")
def api_delete_product(product_id: str) -> dict[str, Any]:
    """删除商品记录（用于清理测试数据）。"""
    if not EcomLedger().delete_product(product_id):
        raise HTTPException(status_code=404, detail="未找到该商品")
    return {"deleted": True, "product_id": product_id}


@app.post("/api/products/{product_id}/publish")
def api_publish_shopify(product_id: str, req: PublishRequest) -> dict[str, Any]:
    """确认审核通过并推送至自研独立站或 Shopify 店铺。"""
    _, ctx = _get_product_or_404(product_id)
    try:
        ctx = run_publish_step(
            ctx,
            publish_immediately=req.publish_immediately,
            channel=req.channel,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _serialize_product(ctx)


@app.post("/api/products/{product_id}/unpublish")
def api_unpublish_product(product_id: str) -> dict[str, Any]:
    """将商品从前台下架，退回草稿状态。"""
    _, ctx = _get_product_or_404(product_id)
    ctx = run_unpublish_step(ctx)
    return _serialize_product(ctx)


@app.post("/api/products/{product_id}/sync-video-tasks")
def api_sync_video_tasks(product_id: str, req: SyncVideoTaskRequest | None = None) -> dict[str, Any]:
    """零费用只读查询并同步云端已生成的异步视频成品。"""
    _, ctx = _get_product_or_404(product_id)
    tid = (req.task_id or "").strip() if req is not None else ""
    try:
        res = sync_pending_video_tasks(ctx, task_id=tid or None)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"同步云端视频失败：{exc}") from exc
    _, fresh = _get_product_or_404(product_id)
    return {"result": res, "product": _serialize_product(fresh)}


@app.get("/api/orders")
def api_list_orders(
    limit: int = 100,
    page: int = 1,
    include_metrics: bool = True,
    status: str | None = None,
) -> dict[str, Any]:
    """返回自研独立站真实订单、单笔净利拆解与全库经营摘要（支持分页与可选关闭重复 metrics）。"""
    ledger = EcomLedger()
    eff_limit = max(1, min(int(limit), 200))
    offset = (max(1, int(page)) - 1) * eff_limit
    orders, summary = ledger.list_orders_enriched(limit=eff_limit, offset=offset, status=status)
    payload: dict[str, Any] = {"orders": orders, "summary": summary}
    if include_metrics:
        payload["metrics"] = ledger.get_ops_metrics()
    return payload


@app.delete("/api/orders/{order_id}")
def api_delete_order(order_id: str) -> dict[str, Any]:
    """删除指定测试订单。"""
    if not EcomLedger().delete_order(order_id):
        raise HTTPException(status_code=404, detail="未找到该订单")
    return {"deleted": True, "order_id": order_id}


@app.get("/api/store/products")
def api_store_list_products(
    locale: str = "en",
    q: str = "",
    page: int | None = None,
    page_size: int = 24,
) -> dict[str, Any]:
    """C 端自研独立站商品列表（单次批量读取库存投影，消除 N+1 写库）。"""
    published = EcomLedger().list_products(status="published")
    erp = ErpService()
    erp.ensure_missing_inventory_batch()
    inv_map = erp.get_inventory_map([p.product_id for p in published])
    items = [
        _serialize_store_product(p, locale=locale, erp=erp, inv=inv_map.get(p.product_id))
        for p in published
    ]
    query = q.strip().lower()
    if query:
        items = [
            it
            for it in items
            if query in (it["title"] or "").lower()
            or any(query in t.lower() for t in (it.get("seo_tags") or []))
        ]
    total = len(items)
    if page is not None:
        ps = max(1, min(int(page_size), 100))
        pg = max(1, int(page))
        start = (pg - 1) * ps
        items = items[start : start + ps]
    norm_loc = locale.strip().lower()
    if norm_loc not in SUPPORTED_LOCALES:
        norm_loc = "en"
    return {
        "locale": norm_loc,
        "locale_meta": SUPPORTED_LOCALES[norm_loc],
        "locales": SUPPORTED_LOCALES,
        "total": total,
        "products": items,
    }


@app.get("/api/store/products/{product_id}")
def api_store_get_product(product_id: str, locale: str = "en") -> dict[str, Any]:
    """C 端自研独立站商品详情（非已上架状态严格返回 404）。"""
    _, ctx = _get_product_or_404(product_id)
    if ctx.status != "published":
        raise HTTPException(status_code=404, detail="该商品尚未上架或已下架")
    return _serialize_store_product(ctx, locale=locale)


@app.post("/api/store/orders")
def api_store_create_order(req: StoreOrderRequest) -> dict[str, Any]:
    """C 端自研独立站模拟结账下单，真实校验上架状态与售价并落盘 SQLite。"""
    ledger, ctx = _get_product_or_404(req.product_id)
    if ctx.status != "published":
        raise HTTPException(status_code=404, detail="该商品已下架，暂无法下单")

    qty = int(req.quantity or 0)
    if qty < 1 or qty > 99:
        raise HTTPException(status_code=400, detail="购买数量需在 1 至 99 件之间")

    customer_name = req.customer_name.strip()
    customer_email = req.customer_email.strip()
    if not customer_name or not customer_email:
        raise HTTPException(status_code=400, detail="请填写完整的收件人姓名与联系邮箱")

    loc = (req.locale or "en").strip().lower()
    if loc not in SUPPORTED_LOCALES:
        loc = "en"

    unit_price = ctx.effective_selling_price_usd
    subtotal_usd = round(unit_price * qty, 2)
    discount_usd = 0.0
    coupon_code = (req.coupon_code or "").strip().upper()
    if coupon_code:
        v = validate_coupon(coupon_code, subtotal_usd)
        if not v.get("valid"):
            raise HTTPException(status_code=400, detail=str(v.get("reason") or "优惠券无效"))
        discount_usd = float(v["discount_usd"])
    total_usd = round(max(0.5, subtotal_usd - discount_usd), 2)

    loc_copy = ctx.localized_listings.get(loc) if loc != "en" else None
    product_title = (loc_copy.title if loc_copy else "") or ctx.listing.title or ctx.raw_title

    order = StoreOrder(
        order_id=f"ord_{uuid.uuid4().hex[:8]}",
        product_id=ctx.product_id,
        product_title=product_title,
        locale=loc,
        currency=SUPPORTED_LOCALES[loc]["currency"],
        quantity=qty,
        unit_price_usd=unit_price,
        total_usd=total_usd,
        customer_name=customer_name,
        customer_email=customer_email,
        shipping_country=(req.shipping_country or "United States").strip() or "United States",
    )
    try:
        res = ErpService().place_order_with_erp(
            ctx,
            order,
            coupon_code=coupon_code,
            discount_usd=discount_usd,
            subtotal_usd=subtotal_usd,
            campaign_id=req.campaign_id,
            channel=req.channel or "direct",
            session_id=req.session_id,
        )
        publish_event(
            "order.created",
            {"order_id": res["order_id"], "product_id": ctx.product_id, "total_usd": total_usd},
        )
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ============================================================
# ERP 业财一体与组织中枢接口（含 X-ERP-Role 后端 RBAC 真鉴权）
# ============================================================
@app.get("/api/erp/overview")
def api_erp_overview(
    inventory_limit: int | None = None,
    finance_limit: int = 120,
    po_limit: int = 200,
) -> dict[str, Any]:
    """返回供应链库存、采购补货单、业财流水 P&L 与 HR 人效提成视图（全量 SQL 聚合）。"""
    return ErpService().get_erp_overview(
        inventory_limit=inventory_limit,
        finance_limit=finance_limit,
        po_limit=po_limit,
    )


@app.post("/api/erp/inventory/{product_id}")
def api_erp_update_inventory(
    product_id: str,
    req: ErpInventoryUpdateRequest,
    x_erp_role: str | None = Header(default="admin", alias="X-ERP-Role"),
) -> dict[str, Any]:
    """更新 SKU 库存、安全线或负责人归属。"""
    try:
        assert_role(x_erp_role, {"admin", "ops", "supply_chain"}, "调整库存或负责人归属")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    _, ctx = _get_product_or_404(product_id)
    erp = ErpService()
    erp.ensure_inventory_for_product(ctx)
    return erp.update_inventory_settings(
        product_id=product_id,
        stock_qty=req.stock_qty,
        safety_stock=req.safety_stock,
        owner_id=req.owner_id,
        warehouse=req.warehouse,
    )


@app.post("/api/erp/purchase-orders")
def api_erp_create_po(
    req: ErpPurchaseOrderCreateRequest,
    x_erp_role: str | None = Header(default="admin", alias="X-ERP-Role"),
) -> dict[str, Any]:
    """手动创建供应链采购补货单。"""
    try:
        role = assert_role(x_erp_role, {"admin", "supply_chain"}, "发起采购补货单")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    _, ctx = _get_product_or_404(req.product_id)
    creator = "周明（供应链）" if role == "supply_chain" else "系统管理员"
    return ErpService().create_purchase_order(
        ctx=ctx,
        qty=req.qty,
        supplier_name=req.supplier_name,
        created_by=creator,
    )


@app.post("/api/erp/purchase-orders/{po_id}/receive")
def api_erp_receive_po(
    po_id: str,
    x_erp_role: str | None = Header(default="admin", alias="X-ERP-Role"),
) -> dict[str, Any]:
    """确认采购单验收入库：回补可用库存并记入采购现金流。"""
    try:
        role = assert_role(x_erp_role, {"admin", "supply_chain"}, "确认采购单入库")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    receiver = "周明（供应链）" if role == "supply_chain" else "管理员"
    try:
        return ErpService().receive_purchase_order(po_id=po_id, received_by=receiver)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/erp/finance/export.csv")
def api_erp_export_finance_csv(
    x_erp_role: str | None = Header(default="admin", alias="X-ERP-Role"),
) -> Response:
    """导出带 UTF-8 BOM 的业财对账单 CSV（限管理员与财务视角）。"""
    try:
        assert_role(x_erp_role, {"admin", "finance"}, "导出财务对账单")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    csv_bytes = ErpService().export_finance_csv_bytes()
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="erp_finance_ledger.csv"'},
    )


@app.post("/api/erp/employees")
def api_erp_create_employee(
    req: ErpEmployeeCreateRequest,
    x_erp_role: str | None = Header(default="admin", alias="X-ERP-Role"),
) -> dict[str, Any]:
    """新增跨境团队组织成员（限管理员与运营负责人）。"""
    try:
        assert_role(x_erp_role, {"admin", "ops"}, "新增组织成员")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    try:
        return ErpService().create_employee(
            name=req.name,
            department=req.department,
            role=req.role,
            commission_pct=req.commission_pct,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/erp/employees/{emp_id}")
def api_erp_delete_employee(emp_id: str) -> dict[str, Any]:
    """删除指定测试成员记录。"""
    if not ErpService().delete_employee(emp_id):
        raise HTTPException(status_code=404, detail="未找到该成员")
    return {"deleted": True, "emp_id": emp_id}


@app.get("/api/products/{product_id}/suppliers")
def api_get_product_suppliers(product_id: str) -> dict[str, Any]:
    """获取指定商品的产业带候选工厂阶梯报价、打样进度与主/备锁定状态。"""
    _, ctx = _get_product_or_404(product_id)
    return get_product_supply_chain(product_id, ctx_or_none=ctx)


@app.post("/api/products/{product_id}/suppliers/confirm")
def api_confirm_product_supplier(product_id: str, req: SupplierConfirmRequest) -> dict[str, Any]:
    """确认并锁定主供应商或备用供应商（锁定主厂将实时反写采购单价与 ERP 库存成本）。"""
    _get_product_or_404(product_id)
    try:
        sc = confirm_product_supplier(product_id, quote_id=req.quote_id, role=req.role)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _, fresh = _get_product_or_404(product_id)
    return {"supply_chain": sc, "product": _serialize_product(fresh)}


@app.post("/api/products/{product_id}/suppliers/{quote_id}/sample")
def api_update_supplier_sample(
    product_id: str,
    quote_id: str,
    req: SupplierSampleRequest,
) -> dict[str, Any]:
    """流转候选供应商的寄样/质检核验状态。"""
    _get_product_or_404(product_id)
    try:
        sc = update_sample_status(
            product_id,
            quote_id=quote_id,
            sample_status=req.sample_status,
            sample_note=req.sample_note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _, fresh = _get_product_or_404(product_id)
    return {"supply_chain": sc, "product": _serialize_product(fresh)}


@app.post("/api/products/{product_id}/suppliers/custom")
def api_add_custom_supplier_quote(product_id: str, req: CustomSupplierQuoteRequest) -> dict[str, Any]:
    """针对审核商品人工录入新工厂报价，并可选直接设为主供应商。"""
    _get_product_or_404(product_id)
    try:
        sc = add_custom_supplier_quote(
            product_id,
            name=req.name,
            region=req.region,
            unit_cost_usd=req.unit_cost_usd,
            moq=req.moq,
            lead_time_days=req.lead_time_days,
            certifications=req.certifications,
            contact_channel=req.contact_channel,
            set_primary=req.set_primary,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _, fresh = _get_product_or_404(product_id)
    return {"supply_chain": sc, "product": _serialize_product(fresh)}


@app.get("/api/erp/suppliers")
def api_erp_list_suppliers() -> dict[str, Any]:
    """查询合作工厂名录、主供 SKU 数量与历史 ERP 采购单实绩汇总。"""
    return list_suppliers_directory()


@app.post("/api/erp/suppliers")
def api_erp_create_supplier(
    req: ErpSupplierCreateRequest,
    x_erp_role: str | None = Header(default="admin", alias="X-ERP-Role"),
) -> dict[str, Any]:
    """在 ERP 合作工厂名录中新增一家源头供应商（限管理员或供应链视角）。"""
    try:
        assert_role(x_erp_role, {"admin", "supply_chain"}, "新增合作供应商")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    try:
        created = create_supplier(
            name=req.name,
            region=req.region,
            specialty_category=req.specialty_category,
            certifications=req.certifications,
            lead_time_days=req.lead_time_days,
            moq=req.moq,
            contact_channel=req.contact_channel,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"supplier": created, **list_suppliers_directory()}


@app.post("/api/jobs/pipeline")
def api_submit_pipeline_job(req: NewTaskRequest) -> dict[str, Any]:
    """非阻塞提交新品全链路后台任务，立刻返回 JobState。"""
    return submit_pipeline_job(
        source_input=req.source_input,
        estimated_cost_usd=req.estimated_cost_usd,
        image_count=req.image_count,
        generate_video=req.generate_video,
        custom_image_prompt=req.custom_image_prompt,
        custom_video_prompt=req.custom_video_prompt,
        video_size=req.video_size,
        video_ratio=req.video_ratio,
    )


@app.post("/api/jobs/autopilot")
def api_submit_autopilot_job(req: AutopilotJobRequest | None = Body(default=None)) -> dict[str, Any]:
    """非阻塞提交 AI 全自动选品开跑流水线（含 6 步轨道与实时证据事件流）。"""
    cfg = req or AutopilotJobRequest()
    return submit_autopilot_job(
        niche=cfg.niche,
        count=cfg.count,
        image_count=cfg.image_count,
        video_policy=cfg.video_policy,
        budget_limit_cny=cfg.budget_limit_cny,
        auto_localize=cfg.auto_localize,
    )


@app.post("/api/jobs/products/{product_id}/rework")
def api_submit_rework_job(product_id: str, req: ReworkJobRequest) -> dict[str, Any]:
    """审核官打回返工：提交文字意见与/或参考图，由 AI 定向重跑并自动回到待审核。"""
    try:
        return submit_rework_job(
            product_id=product_id,
            feedback_text=req.feedback_text,
            reference_image_url=req.reference_image_url,
            targets=req.targets,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="未找到该商品") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/jobs/products/{product_id}/redraw")
def api_submit_redraw_job(product_id: str, req: RedrawRequest) -> dict[str, Any]:
    """非阻塞提交按提示词或参考图生成/微调图片后台任务，立刻返回 JobState。"""
    if not req.feedback_prompt.strip() and not req.reference_image_url.strip():
        raise HTTPException(status_code=400, detail="请输入生图提示词或上传参考效果图")
    try:
        return submit_redraw_job(
            product_id=product_id,
            feedback_prompt=req.feedback_prompt,
            mode=req.mode,
            count=req.count,
            reference_image_url=req.reference_image_url,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="未找到该商品") from exc


@app.post("/api/jobs/products/{product_id}/video")
def api_submit_video_job(
    product_id: str,
    req: VideoGenerateRequest | None = Body(default=None),
) -> dict[str, Any]:
    """非阻塞提交短视频后台任务（默认首帧图生视频 I2V，支持指定主图与参数覆盖）。"""
    try:
        return submit_video_job(
            product_id=product_id,
            custom_prompt=req.prompt if req else "",
            video_size=req.size if req else None,
            video_ratio=req.ratio if req else None,
            source_image_asset_id=req.source_image_asset_id if req else "",
            reference_image_url=req.reference_image_url if req else "",
            use_first_frame=bool(req.use_first_frame) if req else True,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="未找到该商品") from exc


@app.get("/api/jobs")
def api_list_jobs() -> list[dict[str, Any]]:
    """查询运行中及近期后台任务实时进度。"""
    return list_jobs(limit=20)


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    """查询单个后台任务状态快照。"""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="未找到该后台任务")
    return job


@app.get("/api/memory")
def api_get_memory() -> dict[str, Any]:
    """查询店群 AI 记忆总览（已入库去重集合与精选偏好规则）。"""
    return StoreMemoryService().get_memory_overview()


@app.post("/api/memory/rules")
def api_add_memory_rule(req: MemoryRuleCreateRequest) -> dict[str, Any]:
    """新增店群偏好规则，支持默认置顶长期生效。"""
    text = (req.content or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="记忆规则内容不能为空")
    svc = StoreMemoryService()
    rule = svc.add_rule(content=text, rule_type=req.rule_type, source="manual", pinned=req.pinned)
    return {"rule": rule, "overview": svc.get_memory_overview()}


@app.post("/api/memory/rules/{rule_id}/pin")
def api_pin_memory_rule(rule_id: str, req: MemoryPinRequest | None = None) -> dict[str, Any]:
    """切换店群偏好规则置顶状态。"""
    svc = StoreMemoryService()
    pinned = req.pinned if req is not None else True
    updated = svc.toggle_pin(rule_id, pinned=pinned)
    if not updated:
        raise HTTPException(status_code=404, detail="未找到指定记忆规则")
    return {"rule": updated, "overview": svc.get_memory_overview()}


@app.delete("/api/memory/rules/{rule_id}")
def api_delete_memory_rule(rule_id: str) -> dict[str, Any]:
    """删除单条店群偏好规则。"""
    svc = StoreMemoryService()
    ok = svc.delete_rule(rule_id)
    if not ok:
        raise HTTPException(status_code=404, detail="未找到指定记忆规则")
    return {"deleted": True, "overview": svc.get_memory_overview()}


@app.post("/api/memory/distill")
def api_distill_memory() -> dict[str, Any]:
    """从历史已上架与已淘汰商品提炼轻量店群规则。"""
    return StoreMemoryService().distill_from_history()


@app.post("/api/memory/clear")
def api_clear_memory(req: MemoryClearRequest | None = None) -> dict[str, Any]:
    """清空自动提炼的记忆规则（默认保留置顶规则）。"""
    svc = StoreMemoryService()
    include_pinned = req.include_pinned if req is not None else False
    removed = svc.clear_rules(include_pinned=include_pinned)
    return {"removed": removed, "overview": svc.get_memory_overview()}


# ============================================================
# Phase 2：混合选品、5 渠道增长推流、CRM 漏斗、6 段履约、沙盘时钟与 SSE 流
# ============================================================
@app.post("/api/sourcing/fetch-public")
def api_fetch_public_sourcing(req: HybridFetchRequest | None = Body(default=None)) -> dict[str, Any]:
    """混合双模选品：优先查缓存与免登公开跨境商品，不足时自动参数化仿真补齐。"""
    cfg = req or HybridFetchRequest()
    return fetch_hybrid_sourcing_candidates(
        niche=cfg.niche,
        count=cfg.count,
        allow_live=cfg.allow_live,
    )


@app.post("/api/sourcing/batch-generate")
def api_batch_generate_products(req: BatchGenerateRequest | None = Body(default=None)) -> dict[str, Any]:
    """批量生成高保真 SKU 并可选直接上架+铺开多渠道广告。"""
    cfg = req or BatchGenerateRequest()
    return batch_generate_products(
        count=cfg.count,
        niche=cfg.niche,
        auto_publish=cfg.auto_publish,
        auto_campaign=cfg.auto_campaign,
    )


@app.post("/api/sourcing/import-public-dataset")
def api_import_public_dataset(req: PublicDatasetImportRequest | None = Body(default=None)) -> dict[str, Any]:
    """将 Kaggle/UCI + DummyJSON + FakeStore + Fellow 清洗公开数据集幂等导入系统。"""
    cfg = req or PublicDatasetImportRequest()
    return import_public_crossborder_dataset(
        product_count=cfg.product_count,
        days=cfg.days,
    )


@app.get("/api/growth/overview")
def api_growth_overview(limit: int = 24) -> dict[str, Any]:
    """查询多渠道广告投放汇总、A/B 创意赛马与计划列表。"""
    return get_growth_overview(limit=limit)


@app.post("/api/growth/campaigns")
def api_growth_create_campaigns(req: CampaignCreateRequest) -> dict[str, Any]:
    """为指定商品开启多渠道投放计划。"""
    try:
        items = launch_campaigns_for_product(
            product_id=req.product_id,
            channels=req.channels,
            daily_budget_usd=req.daily_budget_usd,
            target_roas=req.target_roas,
        )
        return {"created": len(items), "campaigns": items}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/growth/campaigns/{campaign_id}/toggle")
def api_growth_toggle_campaign(campaign_id: str, req: CampaignStatusRequest) -> dict[str, Any]:
    """手动切换广告计划状态。"""
    try:
        return update_campaign_status(campaign_id, req.status)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/growth/campaigns/{campaign_id}/budget")
def api_growth_update_budget(campaign_id: str, req: CampaignBudgetRequest) -> dict[str, Any]:
    """调整广告计划日预算。"""
    try:
        return update_campaign_budget(campaign_id, req.daily_budget_usd)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/growth/apply-rules")
def api_growth_apply_rules() -> dict[str, Any]:
    """手动立即触发一次 ROAS 自动放量与熔断规则扫描。"""
    return apply_roas_guardrails()


@app.get("/api/crm/overview")
def api_crm_overview(limit: int = 20) -> dict[str, Any]:
    """查询 6 级转化漏斗、客户分层 (CAC/LTV)、弃购召回与优惠券台账。"""
    return get_crm_overview(limit=limit)


@app.post("/api/coupons")
def api_create_coupon(req: CouponCreateRequest) -> dict[str, Any]:
    """创建独立站营销折扣券。"""
    try:
        return create_coupon(
            code=req.code,
            discount_type=req.discount_type,
            discount_value=req.discount_value,
            min_order_usd=req.min_order_usd,
            max_uses=req.max_uses,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/crm/recover-carts")
def api_recover_carts() -> dict[str, Any]:
    """触发弃购单优惠券唤醒任务。"""
    return trigger_abandoned_cart_recovery()


@app.post("/api/store/coupons/validate")
def api_store_validate_coupon(req: CouponValidateRequest) -> dict[str, Any]:
    """独立站 C 端实时校验折扣券减免金额。"""
    return validate_coupon(req.code, req.subtotal_usd)


@app.post("/api/store/events")
def api_store_record_event(req: StoreEventRequest) -> dict[str, Any]:
    """采集独立站真实访客漏斗行为事件。"""
    try:
        return record_traffic_event(
            stage=req.stage,
            product_id=req.product_id,
            session_id=req.session_id,
            campaign_id=req.campaign_id,
            channel=req.channel,
            customer_email=req.customer_email,
            value_usd=req.value_usd,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/fulfillment/shipments")
def api_list_shipments(status: str | None = None, limit: int = 24, offset: int = 0) -> dict[str, Any]:
    """分页返回跨境 6 段履约运单与各阶段统计。"""
    return list_shipments(status=status, limit=limit, offset=offset)


@app.post("/api/fulfillment/shipments/{shipment_id}/advance")
def api_advance_shipment(
    shipment_id: str,
    req: ShipmentAdvanceRequest | None = Body(default=None),
) -> dict[str, Any]:
    """推进运单到下一段履约阶段或模拟异常拦截。"""
    cfg = req or ShipmentAdvanceRequest()
    try:
        res = advance_shipment(
            shipment_id,
            target_status=cfg.target_status,
            trigger_exception=cfg.trigger_exception,
            exception_reason=cfg.exception_reason,
        )
        publish_event("shipment.updated", {"shipment_id": shipment_id, "status": res["status"]})
        return res
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/fulfillment/shipments/{shipment_id}/resolve")
def api_resolve_shipment(
    shipment_id: str,
    req: ShipmentResolveRequest | None = Body(default=None),
) -> dict[str, Any]:
    """人工核验并放行清关异常运单。"""
    cfg = req or ShipmentResolveRequest()
    try:
        return resolve_shipment_exception(shipment_id, memo=cfg.memo)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/fulfillment/orders/{order_id}/refund")
def api_rma_refund_order(order_id: str, req: RmaRefundRequest | None = Body(default=None)) -> dict[str, Any]:
    """执行 RMA 售后退货退款（自动可选回库并向财务流水精确冲账）。"""
    cfg = req or RmaRefundRequest()
    try:
        return process_rma_refund(order_id, reason=cfg.reason, restock=cfg.restock)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/store/track")
def api_store_track(q: str = "") -> dict[str, Any]:
    """C 端独立站买家自助物流追踪查询接口。"""
    res = track_order_or_shipment(q)
    if not res:
        raise HTTPException(status_code=404, detail="未查询到匹配该订单号或运单号的物流信息")
    return res


@app.get("/api/sim/clock")
def api_get_sim_clock() -> dict[str, Any]:
    """查询经营沙盘时钟状态。"""
    return get_clock_state()


@app.post("/api/sim/clock")
def api_set_sim_clock(req: SimClockUpdateRequest) -> dict[str, Any]:
    """切换经营沙盘运行模式（paused / realtime / fast）。"""
    return set_clock_state(mode=req.mode, speed_multiplier=req.speed_multiplier)


@app.post("/api/sim/tick")
def api_trigger_sim_tick() -> dict[str, Any]:
    """手动立即推进 1 个模拟经营小时。"""
    return run_single_tick(intensity=1.5)


@app.post("/api/sim/advance-days")
def api_advance_sim_days(req: SimAdvanceDaysRequest | None = Body(default=None)) -> dict[str, Any]:
    """一键高速推演完整多日经营生命周期（默认 30 天含弃购唤醒、自然退货与 L2 反哺）。"""
    cfg = req or SimAdvanceDaysRequest()
    return run_simulation_days(days=cfg.days, ensure_campaigns=cfg.ensure_campaigns)


@app.post("/api/sim/feedback-memory")
def api_sim_feedback_memory() -> dict[str, Any]:
    """将广告 ROAS 与退货率表现手动反哺至 L2 AI 选品记忆。"""
    return feedback_performance_to_memory()


@app.post("/api/sim/stress-test")
def api_sim_stress_test(req: SimStressRequest | None = Body(default=None)) -> dict[str, Any]:
    """内置 100× 压测台入口：一键运行 8 段全链路百级/千级压测并返回实测吞吐报告。"""
    cfg = req or SimStressRequest()
    return run_full_chain_stress(sku_count=cfg.sku_count, persist_to_live=cfg.persist_to_live)


@app.get("/api/events/stream")
async def api_events_stream() -> StreamingResponse:
    """SSE 实时增量事件流，取代前端高频全量轮询。"""
    sub = subscribe_events()

    async def _gen():
        _, q = sub
        try:
            yield f"event: ready\ndata: {json.dumps({'status': 'connected'})}\n\n"
            while True:
                try:
                    evt = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"event: {evt['type']}\ndata: {json.dumps(evt['data'], ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            unsubscribe_events(sub)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/")
def index() -> HTMLResponse:
    """返回运营工作台单页应用入口（注入静态资源指纹并禁止浏览器强缓存）。"""
    return _render_versioned_html("index.html")


@app.get("/store")
def store_index() -> HTMLResponse:
    """返回 C 端自研独立站单页应用入口（注入静态资源指纹并禁止强缓存）。"""
    return _render_versioned_html("store.html")


@app.get("/store/products/{product_id}")
def store_product_page(product_id: str) -> HTMLResponse:
    """返回 C 端自研独立站商品详情页（前端根据路径拉取对应商品）。"""
    return _render_versioned_html("store.html")
