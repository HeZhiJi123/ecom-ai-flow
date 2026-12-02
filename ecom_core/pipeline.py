"""跨境电商全链路核心业务执行函数（供 Langflow 节点与运营审核台共同复用）。"""

import uuid
from typing import Any, Callable, Literal
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from ecom_core.config import get_settings
from ecom_core.cost_tracker import EcomLedger
from ecom_core.model_gateway import call_llm_json, generate_product_images, generate_product_video
from ecom_core.models import ListingCopy, ProductContext, SourcingReport
from ecom_core.shopify_adapter import ShopifyAdapter


def _fetch_product_from_url(url: str) -> dict[str, Any]:
    """尝试从竞品链接抓取基础商品信息；优先识别 Shopify 公开 JSON 接口。"""
    parsed = urlparse(url)
    # 针对 Shopify 独立站直接请求 /products/<handle>.json，稳定且无反爬
    if "/products/" in parsed.path:
        base_path = parsed.path.split("?")[0].rstrip("/")
        json_url = f"{parsed.scheme}://{parsed.netloc}{base_path}.json"
        try:
            r = httpx.get(json_url, timeout=15, follow_redirects=True)
            if r.status_code == 200 and "product" in r.json():
                prod = r.json()["product"]
                variants = prod.get("variants") or [{}]
                images = [img.get("src") for img in (prod.get("images") or []) if img.get("src")]
                return {
                    "title": prod.get("title", ""),
                    "description": BeautifulSoup(prod.get("body_html") or "", "html.parser").get_text(" ", strip=True),
                    "price": float(variants[0].get("price") or 0.0),
                    "images": images[:3],
                }
        except Exception:
            pass

    # 通用网页回退抓取
    try:
        r = httpx.get(url, timeout=15, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        title = (soup.title.string or "").strip() if soup.title else url
        desc_meta = soup.find("meta", attrs={"name": "description"})
        desc = desc_meta.get("content", "").strip() if desc_meta else ""
        return {"title": title, "description": desc, "price": 0.0, "images": []}
    except Exception:
        return {"title": url, "description": "未能自动抓取详情，请结合人工补充", "price": 0.0, "images": []}


def run_sourcing_step(
    source_input: str,
    estimated_cost_usd: float = 8.0,
    run_id: str | None = None,
) -> ProductContext:
    """环节 1：选品采集与 DeepSeek 选品评估（含毛利、卖点、合规红绿灯与生图 Prompt）。"""
    ledger = EcomLedger()
    rid = run_id or f"run_{uuid.uuid4().hex[:8]}"
    pid = f"prod_{uuid.uuid4().hex[:8]}"

    if source_input.strip().startswith(("http://", "https://")):
        fetched = _fetch_product_from_url(source_input.strip())
        ctx = ProductContext(
            product_id=pid,
            run_id=rid,
            source_url=source_input.strip(),
            raw_title=fetched["title"],
            raw_description=fetched["description"],
            raw_price_usd=fetched["price"],
            original_images=fetched["images"],
        )
    else:
        ctx = ProductContext(
            product_id=pid,
            run_id=rid,
            raw_title=source_input.strip(),
            raw_description=source_input.strip(),
            raw_price_usd=round(estimated_cost_usd * 3.2, 2),
        )

    system_prompt = (
        "你是一位资深跨境电商选品专家。请根据商品信息返回严格 JSON："
        '{"score": 0-100整数, "selling_points": [3条中文卖点], "target_audience": "目标人群", '
        '"suggested_price_usd": 建议售价数字, "compliance_status": "green|yellow|red", '
        '"compliance_reason": "合规/侵权风险简述", '
        '"image_prompt": "用于AI生图的英文摄影级提示词，突出欧美家居/使用场景与主体质感"}'
    )
    user_prompt = (
        f"商品标题：{ctx.raw_title}\n"
        f"商品描述：{ctx.raw_description[:600]}\n"
        f"参考采购成本：${estimated_cost_usd}，竞品参考价：${ctx.raw_price_usd}"
    )
    mock_fallback = {
        "score": 86,
        "selling_points": ["轻量化便携设计，适合欧美居家与户外场景", "高颜值极简外观，溢价空间充足", "无明显大牌外观专利风险"],
        "target_audience": "25-40岁注重生活品质的欧美中产消费群体",
        "suggested_price_usd": round(max(estimated_cost_usd * 3.5, 29.99), 2),
        "compliance_status": "green",
        "compliance_reason": "未检测到知名品牌商标词或高危禁售类目词",
        "image_prompt": (
            f"Commercial product photography of {ctx.raw_title}, placed on a warm minimalist oak table "
            "in a sunlit modern European living room, soft natural shadows, 8k resolution, studio lighting"
        ),
    }

    data, cost = call_llm_json("sourcing", system_prompt, user_prompt, mock_fallback)
    suggested_price = float(data.get("suggested_price_usd") or max(estimated_cost_usd * 3.0, 24.99))
    margin_pct = round(((suggested_price - estimated_cost_usd) / suggested_price) * 100, 1) if suggested_price > 0 else 0.0

    ctx.sourcing = SourcingReport(
        score=int(data.get("score", 80)),
        selling_points=list(data.get("selling_points", [])),
        target_audience=str(data.get("target_audience", "")),
        estimated_cost_usd=estimated_cost_usd,
        suggested_price_usd=suggested_price,
        estimated_margin_pct=margin_pct,
        compliance_status=data.get("compliance_status", "green"),
        compliance_reason=str(data.get("compliance_reason", "")),
        image_prompt=str(data.get("image_prompt", mock_fallback["image_prompt"])),
    )
    ctx.status = "sourcing_done"
    ledger.record_cost(ctx, cost)
    return ctx


def run_creative_step(
    ctx: ProductContext,
    image_count: int = 2,
    custom_image_prompt: str | None = None,
    copy_progress_cb: Callable[[], None] | None = None,
    image_progress_cb: Callable[[int, int], None] | None = None,
) -> ProductContext:
    """环节 2：生成 Shopify 英文 Listing 文案（DeepSeek）与并发多张场景主图。"""
    ledger = EcomLedger()

    # 1. 生成英文 Listing 文案
    if copy_progress_cb:
        copy_progress_cb()
    system_prompt = (
        "你是跨境独立站金牌英文文案写手。请输出严格 JSON："
        '{"title": "高转化英文标题", "bullet_points": ["5条英文卖点"], '
        '"description_html": "包含<h3>与<ul>的Shopify商品详情HTML", '
        '"seo_tags": ["5个英文SEO标签"]}'
    )
    user_prompt = (
        f"原始商品：{ctx.raw_title}\n"
        f"核心卖点：{ctx.sourcing.selling_points}\n"
        f"目标受众：{ctx.sourcing.target_audience}"
    )
    mock_copy = {
        "title": f"Modern Minimalist {ctx.raw_title[:45]} — Everyday Essential",
        "bullet_points": [
            "Crafted for modern daily convenience with durable materials",
            "Minimalist aesthetic that blends seamlessly into any home",
            "Lightweight and travel-ready for effortless portability",
            "Thoughtful gift choice with clean, timeless packaging",
        ],
        "description_html": f"<h3>Why You'll Love It</h3><p>Designed around {ctx.raw_title}, built for comfort and style.</p>",
        "seo_tags": ["minimalist", "home-essential", "gift-idea", "trending", "shopify-find"],
    }
    copy_data, copy_cost = call_llm_json("copy", system_prompt, user_prompt, mock_copy)
    ctx.listing = ListingCopy(
        title=str(copy_data.get("title", mock_copy["title"])),
        bullet_points=list(copy_data.get("bullet_points", [])),
        description_html=str(copy_data.get("description_html", "")),
        seo_tags=list(copy_data.get("seo_tags", [])),
    )
    ledger.record_cost(ctx, copy_cost)

    # 2. 生成商品主图（用户显式填写提示词时原样直传生图模型，并写回上下文方便后续复用）
    cleaned_custom_prompt = (custom_image_prompt or "").strip()
    prompt_to_use = cleaned_custom_prompt or ctx.sourcing.image_prompt or ctx.raw_title
    if cleaned_custom_prompt:
        ctx.sourcing.image_prompt = cleaned_custom_prompt
    assets, img_cost = generate_product_images(
        ctx, prompt_to_use, count=image_count, progress_cb=image_progress_cb
    )
    ctx.generated_assets.extend(assets)
    ctx.status = "pending_review"
    ledger.record_cost(ctx, img_cost)
    return ctx


def run_redraw_step(
    ctx: ProductContext,
    feedback_prompt: str,
    mode: Literal["direct", "append"] = "direct",
    count: int = 1,
    progress_cb: Callable[[int, int], None] | None = None,
) -> ProductContext:
    """按自定义提示词直接生图或在原词基础上微调重绘（1-4 张）并记账。"""
    cleaned = feedback_prompt.strip()
    base_prompt = ctx.sourcing.image_prompt or ctx.raw_title
    if mode == "append":
        prompt_to_use = f"{base_prompt}. Additional adjustment: {cleaned}" if cleaned else base_prompt
    else:
        prompt_to_use = cleaned or base_prompt
    img_count = max(1, min(int(count), 4))
    assets, cost = generate_product_images(ctx, prompt_to_use, count=img_count, progress_cb=progress_cb)
    ctx.generated_assets.extend(assets)
    EcomLedger().record_cost(ctx, cost)
    return ctx


def run_video_step(
    ctx: ProductContext,
    force: bool = False,
    progress_cb: Callable[[int, str], None] | None = None,
    custom_video_prompt: str | None = None,
    video_size: str | None = None,
    video_ratio: str | None = None,
) -> ProductContext:
    """环节 3：短视频生成节点（默认 MiniMax-H3，支持自定义提示词与单次比例/分辨率覆盖）。"""
    settings = get_settings()
    if not force and not settings.enable_video_gen:
        return ctx

    ledger = EcomLedger()
    default_video_prompt = (
        f"Smooth cinematic commercial product showcase of {ctx.raw_title}, "
        "slow camera orbit, soft studio lighting, 4k quality"
    )
    video_prompt = (custom_video_prompt or "").strip() or default_video_prompt
    asset, cost = generate_product_video(
        ctx,
        prompt=video_prompt,
        progress_cb=progress_cb,
        video_size=video_size,
        video_ratio=video_ratio,
    )
    if asset:
        ctx.generated_assets.append(asset)
    ledger.record_cost(ctx, cost)
    return ctx


def run_publish_step(ctx: ProductContext, publish_immediately: bool = False) -> ProductContext:
    """环节 4：通过适配器推送至 Shopify（草稿或立即上架）。"""
    ledger = EcomLedger()
    adapter = ShopifyAdapter()
    try:
        result, cost = adapter.publish_product(ctx, publish_immediately=publish_immediately)
        ctx.shopify_product_id = result["shopify_product_id"]
        ctx.shopify_admin_url = result["admin_url"]
        ctx.shopify_storefront_url = result["storefront_url"]
        ctx.status = "published" if result.get("status") == "active" else "draft"
        ctx.human_error_message = ""
        ledger.record_cost(ctx, cost)
    except Exception as exc:
        ctx.status = "failed"
        ctx.human_error_message = str(exc)
        ledger.save_product(ctx)
        raise
    return ctx
