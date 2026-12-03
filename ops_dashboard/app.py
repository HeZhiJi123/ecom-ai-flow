"""运营审核、自研独立站前台与可观测看板服务（FastAPI + 原生静态双端工作台）。"""

import io
from pathlib import Path
import re
from typing import Any, Literal
import uuid

from fastapi import Body, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from ecom_core.commerce_rules import SUPPORTED_LOCALES, calculate_profit_metrics
from ecom_core.config import get_settings, is_offline_demo_mode, set_offline_demo_mode
from ecom_core.cost_tracker import EcomLedger
from ecom_core.erp_service import ErpService, assert_role
from ecom_core.job_manager import (
    get_job,
    list_jobs,
    submit_autopilot_job,
    submit_pipeline_job,
    submit_redraw_job,
    submit_rework_job,
    submit_video_job,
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
from ecom_core.workflow_runner import inspect_active_flow

app = FastAPI(title="跨境电商 AI 工作台与自研独立站", version="0.5.0")

settings = get_settings()
media_root = Path(settings.media_storage_dir)
media_root.mkdir(parents=True, exist_ok=True)
static_dir = Path(__file__).resolve().parent / "static"

app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

_MAX_REF_UPLOAD_BYTES = 8 * 1024 * 1024


@app.get("/media/{file_path:path}")
def get_media_file(file_path: str) -> FileResponse:
    """按实时配置的媒体目录安全提供图片与视频文件（支持 Range 分段与测试隔离目录）。"""
    base = Path(get_settings().media_storage_dir).resolve()
    target = (base / file_path.lstrip("/")).resolve()
    if not target.is_relative_to(base) or not target.is_file():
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
    supplier_name: str = "深圳智造优选供应链"


class ErpEmployeeCreateRequest(BaseModel):
    name: str
    department: str = "运营部"
    role: str = "ops"
    commission_pct: float = 5.0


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
    }


def _serialize_store_product(
    p: ProductContext,
    locale: str = "en",
    erp: ErpService | None = None,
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
    if not images and p.original_images:
        images = list(p.original_images[:1])
        media.insert(0, {"asset_id": "orig_0", "asset_type": "image", "preview_url": p.original_images[0]})
    videos = [m["preview_url"] for m in media if m["asset_type"] == "video"]

    price_usd = p.effective_selling_price_usd
    compare_at_price_usd = round(price_usd * 1.28, 2)
    available_locales = ["en"] + [k for k in ("de", "ja") if k in p.localized_listings]

    inv = (erp or ErpService()).ensure_inventory_for_product(p)
    stock_qty = int(inv["stock_qty"])
    safety_stock = int(inv["safety_stock"])

    return {
        "product_id": p.product_id,
        "sku": inv["sku"],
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
            "engine": "Langflow DAG",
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
    """返回当前生效的 Langflow 工作流画布拓扑与节点顺序，供前端动态渲染轨道。"""
    cfg = get_settings()
    wf = inspect_active_flow()
    return {
        **wf,
        "engine": "Langflow DAG",
        "langflow_url": f"http://{cfg.langflow_host}:{cfg.langflow_port}/flow/{wf['flow_id']}",
    }


@app.post("/api/system/offline-demo")
def api_toggle_offline_demo(req: OfflineDemoRequest) -> dict[str, Any]:
    """切换内存级离线演示降级模式（不修改 .env，适用于无网演示现场）。"""
    set_offline_demo_mode(req.enabled)
    return api_system_status()


@app.get("/api/metrics")
def api_metrics() -> dict[str, Any]:
    """获取运营看板顶部汇总指标。"""
    return EcomLedger().get_ops_metrics()


@app.get("/api/products")
def api_list_products(status: str | None = None) -> list[dict[str, Any]]:
    """获取商品队列列表（含单品成本与采纳率明细）。"""
    items = EcomLedger().list_products(status=status)
    return [_serialize_product(p) for p in items]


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
def api_list_orders(limit: int = 100) -> dict[str, Any]:
    """返回自研独立站真实订单与 ROI 汇总。"""
    ledger = EcomLedger()
    orders = ledger.list_orders(limit=limit)
    return {
        "orders": [o.model_dump() for o in orders],
        "metrics": ledger.get_ops_metrics(),
    }


@app.delete("/api/orders/{order_id}")
def api_delete_order(order_id: str) -> dict[str, Any]:
    """删除指定测试订单。"""
    if not EcomLedger().delete_order(order_id):
        raise HTTPException(status_code=404, detail="未找到该订单")
    return {"deleted": True, "order_id": order_id}


@app.get("/api/store/products")
def api_store_list_products(locale: str = "en", q: str = "") -> dict[str, Any]:
    """C 端自研独立站商品列表（仅返回 status == 'published' 的商品）。"""
    published = EcomLedger().list_products(status="published")
    erp = ErpService()
    items = [_serialize_store_product(p, locale=locale, erp=erp) for p in published]
    query = q.strip().lower()
    if query:
        items = [
            it
            for it in items
            if query in (it["title"] or "").lower()
            or any(query in t.lower() for t in (it.get("seo_tags") or []))
        ]
    norm_loc = locale.strip().lower()
    if norm_loc not in SUPPORTED_LOCALES:
        norm_loc = "en"
    return {
        "locale": norm_loc,
        "locale_meta": SUPPORTED_LOCALES[norm_loc],
        "locales": SUPPORTED_LOCALES,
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
    total_usd = round(unit_price * qty, 2)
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
        return ErpService().place_order_with_erp(ctx, order)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ============================================================
# ERP 业财一体与组织中枢接口（含 X-ERP-Role 后端 RBAC 真鉴权）
# ============================================================
@app.get("/api/erp/overview")
def api_erp_overview() -> dict[str, Any]:
    """返回供应链库存、采购补货单、业财流水 P&L 与 HR 人效提成全量视图。"""
    return ErpService().get_erp_overview()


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


@app.get("/")
def index() -> FileResponse:
    """返回运营工作台单页应用入口。"""
    return FileResponse(static_dir / "index.html")


@app.get("/store")
def store_index() -> FileResponse:
    """返回 C 端自研独立站单页应用入口。"""
    return FileResponse(static_dir / "store.html")


@app.get("/store/products/{product_id}")
def store_product_page(product_id: str) -> FileResponse:
    """返回 C 端自研独立站商品详情页（前端根据路径拉取对应商品）。"""
    return FileResponse(static_dir / "store.html")
