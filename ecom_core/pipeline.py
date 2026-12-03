"""跨境电商全链路核心业务执行函数（供 Langflow 节点与运营审核台共同复用）。"""

from datetime import datetime
import inspect
from pathlib import Path
import re
import uuid
from typing import Any, Callable, Literal

from ecom_core.commerce_rules import evaluate_product_compliance
from ecom_core.config import get_settings
from ecom_core.cost_tracker import EcomLedger
from ecom_core.market_research import decide_video_plan, scrape_competitor_url, search_market_trends
from ecom_core.memory_service import (
    StoreMemoryService,
    append_review_constraint,
    format_visual_brief_text,
    record_handoff,
)
from ecom_core.model_gateway import (
    VideoTaskPendingError,
    call_llm_json,
    download_video_to_asset,
    generate_product_images,
    generate_product_video,
    query_video_task_remote,
)
from ecom_core.models import (
    CostItem,
    GeneratedAsset,
    ListingCopy,
    LocalizedListing,
    MarketEvidence,
    PendingVideoTask,
    ProductContext,
    ReworkRecord,
    SourcingReport,
    VisualBrief,
)
from ecom_core.shopify_adapter import ShopifyAdapter

_ORIG_QUERY_VIDEO_TASK_REMOTE = query_video_task_remote


def _collect_compliance_texts(ctx: ProductContext) -> list[str]:
    """收集用于合规检查的文本（进入审核后聚焦即将对外发布的 Listing 与多语种文案）。"""
    has_listing = bool((ctx.listing.title or "").strip() or ctx.listing.bullet_points)
    if has_listing:
        texts: list[str] = [
            ctx.listing.title,
            *ctx.listing.bullet_points,
            ctx.listing.description_html,
        ]
        for loc_item in ctx.localized_listings.values():
            texts.append(loc_item.title)
            texts.extend(loc_item.bullet_points)
            texts.append(loc_item.description_html)
        return texts
    return [ctx.raw_title, ctx.raw_description]


def refresh_product_compliance(
    ctx: ProductContext,
    llm_status: str | None = None,
    llm_reason: str | None = None,
) -> ProductContext:
    """执行确定性词库 + AI 语义双层合规体检，实时更新红绿灯与命中词清单。"""
    status, hits, reason = evaluate_product_compliance(
        _collect_compliance_texts(ctx),
        prev_status=ctx.sourcing.compliance_status,
        prev_hits=ctx.sourcing.compliance_hits,
        prev_reason=ctx.sourcing.compliance_reason,
        llm_status=llm_status,
        llm_reason=llm_reason,
    )
    ctx.sourcing.compliance_status = status
    ctx.sourcing.compliance_hits = hits
    ctx.sourcing.compliance_reason = reason
    if status != "red" and ctx.human_error_message.startswith("合规拦截："):
        ctx.human_error_message = ""
    return ctx


def _fetch_product_from_url(url: str) -> dict[str, Any]:
    """委托 market_research 统一抓取竞品 Shopify JSON 或 OpenGraph 元数据。"""
    return scrape_competitor_url(url)


def _build_visual_brief_from_data(
    raw_brief: Any,
    raw_title: str,
    image_prompt: str = "",
    video_prompt: str = "",
) -> VisualBrief:
    """将候选或 LLM 输出解析为完整 VisualBrief，缺省字段按商品词作确定性兜底。"""
    src = raw_brief if isinstance(raw_brief, dict) else {}
    form = str(src.get("product_form") or "").strip() or raw_title
    materials = str(src.get("materials") or "").strip() or (image_prompt[:64].strip() if image_prompt else "refined matte metal and natural tactile surface")
    palette = str(src.get("color_palette") or "").strip() or "warm neutral wood, travertine beige and soft tungsten glow"
    scene = str(src.get("scene_style") or "").strip() or "sunlit modern European minimalist tabletop with soft shadows"
    motion = str(src.get("motion_cue") or "").strip() or (video_prompt[:80].strip() if video_prompt else "gentle ambient light drift and slow cinematic orbit")
    forbidden_raw = src.get("forbidden_elements")
    if isinstance(forbidden_raw, list) and forbidden_raw:
        forbidden = [str(x).strip() for x in forbidden_raw if str(x).strip()][:6]
    else:
        forbidden = ["watermark", "logo", "text", "clutter"]
    return VisualBrief(
        product_form=form,
        materials=materials,
        color_palette=palette,
        scene_style=scene,
        motion_cue=motion,
        forbidden_elements=forbidden,
    )


def run_sourcing_step(
    source_input: str,
    estimated_cost_usd: float = 8.0,
    run_id: str | None = None,
    market_evidences: list[MarketEvidence] | None = None,
    research_mode: Literal["live_web", "url_scrape", "offline_fallback"] | None = None,
    prefilled_candidate: dict[str, Any] | None = None,
    use_store_memory: bool = True,
) -> ProductContext:
    """环节 1：选品采集与 DeepSeek 选品评估（含联网调研依据、毛利、卖点、合规红绿灯与图/视频 Prompt）。"""
    ledger = EcomLedger()
    rid = run_id or f"run_{uuid.uuid4().hex[:8]}"
    pid = f"prod_{uuid.uuid4().hex[:8]}"

    evidences: list[MarketEvidence] = list(market_evidences or [])
    r_mode: Literal["live_web", "url_scrape", "offline_fallback"] = research_mode or "offline_fallback"

    if source_input.strip().startswith(("http://", "https://")):
        fetched = _fetch_product_from_url(source_input.strip())
        if isinstance(fetched.get("evidence"), MarketEvidence):
            evidences = [fetched["evidence"], *evidences]
        r_mode = research_mode or "url_scrape"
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
        raw_desc = (
            str((prefilled_candidate or {}).get("trend_reason") or "").strip()
            or source_input.strip()
        )
        raw_price = float((prefilled_candidate or {}).get("suggested_price_usd") or round(estimated_cost_usd * 3.2, 2))
        ctx = ProductContext(
            product_id=pid,
            run_id=rid,
            raw_title=source_input.strip(),
            raw_description=raw_desc,
            raw_price_usd=raw_price,
        )

    takeaways = [f"{e.title[:48]}：{e.snippet[:64]}" if e.snippet else e.title[:72] for e in evidences[:3]]
    mem_svc = StoreMemoryService()
    mem_ctx_str, applied_rules = mem_svc.build_prompt_context("sourcing") if use_store_memory else ("", [])

    if prefilled_candidate:
        cost_usd_val = float(prefilled_candidate.get("estimated_cost_usd") or estimated_cost_usd)
        suggested_price = float(prefilled_candidate.get("suggested_price_usd") or max(cost_usd_val * 3.5, 29.99))
        margin_pct = round(((suggested_price - cost_usd_val) / suggested_price) * 100, 1) if suggested_price > 0 else 0.0
        reason_txt = str(prefilled_candidate.get("trend_reason") or "兼具视觉差异化与独立站高溢价潜力")
        selling_pts = list(prefilled_candidate.get("selling_points") or [
            reason_txt,
            "高颜值极简外观，适配欧美桌面及家居生活美学场景",
            "轻小件低运费结构，独立站测试转化与复购空间充足",
        ])
        img_p = str(prefilled_candidate.get("image_prompt") or f"Editorial commercial photography of {ctx.raw_title}, 8k, no text")
        vid_p = str(prefilled_candidate.get("video_prompt") or f"Slow cinematic camera push-in around {ctx.raw_title}, no text")
        ctx.sourcing = SourcingReport(
            score=int(prefilled_candidate.get("score") or 88),
            selling_points=selling_pts[:3],
            target_audience=str(prefilled_candidate.get("target_audience") or "25-40岁注重生活质感的欧美独立站消费群体"),
            estimated_cost_usd=cost_usd_val,
            suggested_price_usd=suggested_price,
            estimated_margin_pct=margin_pct,
            compliance_status="green",
            compliance_reason="已完成初始合规筛查",
            image_prompt=img_p,
            video_prompt=vid_p,
            market_evidences=evidences,
            research_mode=r_mode,
        )
        ctx.workflow_memory.visual_brief = _build_visual_brief_from_data(
            prefilled_candidate.get("visual_brief"),
            ctx.raw_title,
            img_p,
            vid_p,
        )
        ctx.workflow_memory.research_takeaways = takeaways
        ctx.workflow_memory.applied_store_rules = list(applied_rules)
        record_handoff(
            ctx,
            "sourcing",
            f"自动选品评分 {ctx.sourcing.score}（{r_mode}）· 沉淀 {len(takeaways)} 条调研洞察与视觉身份证",
            refs=[e.url for e in evidences[:2]],
        )
        refresh_product_compliance(ctx, llm_status="green", llm_reason="全自动选品初筛通过")
        ctx.status = "sourcing_done"
        ledger.save_product(ctx)
        return ctx

    evidence_brief = "\n".join(f"- {ev.title} ({ev.url})" for ev in evidences[:3])
    system_prompt = (
        "你是一位资深跨境电商选品专家与商业视觉导演。请根据商品信息返回严格 JSON："
        '{"score": 0-100整数, "selling_points": [3条中文卖点], "target_audience": "目标人群", '
        '"suggested_price_usd": 建议售价数字, "compliance_status": "green|yellow|red", '
        '"compliance_reason": "合规/侵权风险简述", '
        '"visual_brief": {"product_form": "英文或中英双语外观造型", "materials": "材质工艺", '
        '"color_palette": "配色方案", "scene_style": "场景光影", "motion_cue": "适合5秒视频的物理动态", "forbidden_elements": ["watermark","text"]}, '
        '"image_prompt": "用于AI生图的英文摄影级提示词，突出欧美家居/使用场景、材质细节与自然光影，严禁出现任何文字、logo或水印", '
        '"video_prompt": "用于5秒商业短视频的英文电影运镜提示词，描述缓慢推近/环绕运镜、主体物理光影微动态与高定质感，画面干净无文字"}'
    )
    user_prompt = (
        f"商品标题：{ctx.raw_title}\n"
        f"商品描述：{ctx.raw_description[:600]}\n"
        f"参考采购成本：${estimated_cost_usd}，竞品参考价：${ctx.raw_price_usd}"
        + (f"\n市场调研来源：\n{evidence_brief}" if evidence_brief else "")
        + (f"\n{mem_ctx_str}" if mem_ctx_str else "")
    )
    mock_fallback = {
        "score": 86,
        "selling_points": ["轻量化便携设计，适合欧美居家与户外场景", "高颜值极简外观，溢价空间充足", "无明显大牌外观专利风险"],
        "target_audience": "25-40岁注重生活品质的欧美中产消费群体",
        "suggested_price_usd": round(max(estimated_cost_usd * 3.5, 29.99), 2),
        "compliance_status": "green",
        "compliance_reason": "未检测到知名品牌商标词或高危禁售类目词",
        "visual_brief": {
            "product_form": ctx.raw_title,
            "materials": "matte brushed aluminum and warm natural oak accents",
            "color_palette": "warm oak, soft charcoal and neutral travertine beige",
            "scene_style": "sunlit minimalist European living room tabletop",
            "motion_cue": "slow push-in with natural morning light gliding across matte surfaces",
            "forbidden_elements": ["watermark", "logo", "text", "clutter"],
        },
        "image_prompt": (
            f"Editorial commercial product photography of {ctx.raw_title}, placed on a warm minimalist oak table "
            "in a sunlit modern European living room, crisp material texture, soft natural shadows, 8k, no text, no watermark"
        ),
        "video_prompt": (
            f"Slow cinematic camera push-in and subtle 30-degree orbit around {ctx.raw_title} on a warm oak tabletop, "
            "golden hour sunlight drifting across fine surface textures, shallow depth of field, clean commercial showcase, no text"
        ),
    }

    data, cost = call_llm_json("sourcing", system_prompt, user_prompt, mock_fallback)
    suggested_price = float(data.get("suggested_price_usd") or max(estimated_cost_usd * 3.0, 24.99))
    margin_pct = round(((suggested_price - estimated_cost_usd) / suggested_price) * 100, 1) if suggested_price > 0 else 0.0
    img_p = str(data.get("image_prompt", mock_fallback["image_prompt"]))
    vid_p = str(data.get("video_prompt", mock_fallback["video_prompt"]))

    ctx.sourcing = SourcingReport(
        score=int(data.get("score", 80)),
        selling_points=list(data.get("selling_points", [])),
        target_audience=str(data.get("target_audience", "")),
        estimated_cost_usd=estimated_cost_usd,
        suggested_price_usd=suggested_price,
        estimated_margin_pct=margin_pct,
        compliance_status=data.get("compliance_status", "green"),
        compliance_reason=str(data.get("compliance_reason", "")),
        image_prompt=img_p,
        video_prompt=vid_p,
        market_evidences=evidences,
        research_mode=r_mode,
    )
    ctx.workflow_memory.visual_brief = _build_visual_brief_from_data(
        data.get("visual_brief"),
        ctx.raw_title,
        img_p,
        vid_p,
    )
    ctx.workflow_memory.research_takeaways = takeaways
    ctx.workflow_memory.applied_store_rules = list(applied_rules)
    record_handoff(
        ctx,
        "sourcing",
        f"选品评分 {ctx.sourcing.score}（{r_mode}）· 已生成统一视觉身份证",
        refs=[e.url for e in evidences[:2]],
    )
    refresh_product_compliance(
        ctx,
        llm_status=str(data.get("compliance_status", "green")),
        llm_reason=str(data.get("compliance_reason", "")),
    )
    ctx.status = "sourcing_done"
    ledger.record_cost(ctx, cost)
    return ctx


_SERIES_CAMERA_VARIATIONS = (
    "45-degree close-up detail shot highlighting tactile material craftsmanship and soft warm edge lighting, keep the exact same product design and color from the reference image",
    "wide Scandinavian interior tabletop lifestyle scene showing scale and calm ambience, keep the exact same product shape and finish from the reference image",
    "minimalist studio side-lit editorial composition with crisp clean shadow, keep the exact same product unchanged from the reference image",
)


def run_creative_step(
    ctx: ProductContext,
    image_count: int = 2,
    custom_image_prompt: str | None = None,
    copy_progress_cb: Callable[[], None] | None = None,
    image_progress_cb: Callable[[int, int], None] | None = None,
    reference_image_path: str | None = None,
    consistent_series_from_first_image: bool = True,
    use_store_memory: bool = True,
) -> ProductContext:
    """环节 2：结合 L1 调研+视觉身份证+L2 规则生成 Listing，并以图 #1 为母版锚点串出同款多视角主图。"""
    ledger = EcomLedger()
    mem_svc = StoreMemoryService()

    # 1. 上下文注入生成英文 Listing 文案
    if copy_progress_cb:
        copy_progress_cb()
    copy_mem_ctx, copy_rules = mem_svc.build_prompt_context("copy") if use_store_memory else ("", [])
    vis_brief_txt = format_visual_brief_text(ctx.workflow_memory.visual_brief)
    takeaways_txt = " | ".join(ctx.workflow_memory.research_takeaways[:3])
    constraints_txt = "；".join(ctx.workflow_memory.review_constraints)

    system_prompt = (
        "你是跨境独立站金牌英文文案写手。请严格依据视觉身份证与市场洞察撰写一致的真实材质与卖点文案，"
        "严禁在标题、卖点或正文中提及任何第三方注册品牌或机型名称（如 Apple、iPhone、Nike、Dyson 等），"
        "涉及兼容性统一用 iOS and Android devices 或 Qi-enabled smartphones 表述。请输出严格 JSON："
        '{"title": "高转化英文标题", "bullet_points": ["5条英文卖点"], '
        '"description_html": "包含<h3>与<ul>的Shopify商品详情HTML", '
        '"seo_tags": ["5个英文SEO标签"]}'
    )
    user_prompt = (
        f"原始商品：{ctx.raw_title}\n"
        f"核心卖点：{ctx.sourcing.selling_points}\n"
        f"目标受众：{ctx.sourcing.target_audience}"
        + (f"\n视觉身份证（文案材质须与之吻合）：{vis_brief_txt}" if vis_brief_txt else "")
        + (f"\n市场调研洞察：{takeaways_txt}" if takeaways_txt else "")
        + (f"\n历史审稿红线：{constraints_txt}" if constraints_txt else "")
        + (f"\n{copy_mem_ctx}" if copy_mem_ctx else "")
    )
    mock_copy = {
        "title": f"Modern Minimalist {ctx.raw_title[:45]} — Everyday Essential",
        "bullet_points": [
            "Crafted for modern daily convenience with durable materials",
            "Minimalist aesthetic that blends seamlessly into any home",
            "Lightweight and travel-ready for effortless portability",
            "Thoughtful gift choice with clean, timeless packaging",
        ],
        "description_html": "<h3>Why You'll Love It</h3><p>Engineered for everyday reliability, refined minimalist style, and lasting comfort.</p>",
        "seo_tags": ["minimalist", "home-essential", "gift-idea", "trending", "shopify-find"],
    }
    copy_data, copy_cost = call_llm_json("copy", system_prompt, user_prompt, mock_copy)
    ctx.listing = ListingCopy(
        title=str(copy_data.get("title", mock_copy["title"])),
        bullet_points=list(copy_data.get("bullet_points", [])),
        description_html=str(copy_data.get("description_html", "")),
        seo_tags=list(copy_data.get("seo_tags", [])),
    )
    for r_txt in copy_rules:
        if r_txt not in ctx.workflow_memory.applied_store_rules:
            ctx.workflow_memory.applied_store_rules.append(r_txt)
    ledger.record_cost(ctx, copy_cost)

    # 2. 生成商品主图：用户显式传 custom_image_prompt 时原样直出；否则默认启用『图 #1 定母版 + 图 #2~N 锚点套图』
    cleaned_custom_prompt = (custom_image_prompt or "").strip()
    img_mem_ctx, img_rules = mem_svc.build_prompt_context("image") if use_store_memory else ("", [])
    for r_txt in img_rules:
        if r_txt not in ctx.workflow_memory.applied_store_rules:
            ctx.workflow_memory.applied_store_rules.append(r_txt)

    if cleaned_custom_prompt:
        ctx.sourcing.image_prompt = cleaned_custom_prompt
        assets, img_cost = generate_product_images(
            ctx,
            cleaned_custom_prompt,
            count=image_count,
            progress_cb=image_progress_cb,
            reference_image_path=reference_image_path,
        )
        for idx, item in enumerate(assets):
            item.generation_mode = "img2img_ref" if reference_image_path else ("t2i_anchor" if idx == 0 else "t2i_concurrent")
        if assets and not ctx.workflow_memory.anchor_image_asset_id:
            ctx.workflow_memory.anchor_image_asset_id = assets[0].asset_id
        ctx.generated_assets.extend(assets)
        record_handoff(
            ctx,
            "creative",
            f"按指定提示词产出文案与主图 {len(assets)} 张（锚点 {ctx.workflow_memory.anchor_image_asset_id}）",
            refs=[a.asset_id for a in assets[:2]],
        )
        ctx.status = "pending_review"
        refresh_product_compliance(ctx)
        ledger.record_cost(ctx, img_cost)
        return ctx

    base_prompt = ctx.sourcing.image_prompt or ctx.raw_title
    anchor_prompt = base_prompt
    extra_cues: list[str] = []
    if ctx.workflow_memory.visual_brief.forbidden_elements:
        extra_cues.append("avoid " + ", ".join(ctx.workflow_memory.visual_brief.forbidden_elements[:4]))
    if ctx.workflow_memory.review_constraints:
        extra_cues.append("adhere strictly to editorial requirements: " + "; ".join(ctx.workflow_memory.review_constraints[-2:]))
    if img_rules:
        extra_cues.append("store style guideline: " + "; ".join(img_rules[:3]))
    elif img_mem_ctx:
        extra_cues.append("clean aesthetic consistency")
    if extra_cues:
        anchor_prompt = f"{base_prompt}. {'. '.join(extra_cues)}"

    effective_init_ref = reference_image_path
    if not effective_init_ref and ctx.original_images:
        for orig in ctx.original_images:
            resolved = _resolve_existing_asset_path(orig, orig)
            if resolved:
                effective_init_ref = resolved
                break

    total_cnt = max(1, min(int(image_count), 4))
    if consistent_series_from_first_image and total_cnt >= 2:
        anchor_list, cost_first = generate_product_images(
            ctx,
            anchor_prompt,
            count=1,
            progress_cb=(lambda _d, _t: image_progress_cb(1, total_cnt)) if image_progress_cb else None,
            reference_image_path=effective_init_ref,
        )
        anchor_asset = anchor_list[0]
        anchor_asset.generation_mode = "img2img_ref" if effective_init_ref else "t2i_anchor"
        ctx.workflow_memory.anchor_image_asset_id = anchor_asset.asset_id
        all_assets: list[GeneratedAsset] = [anchor_asset]
        total_cost_usd = cost_first.cost_usd
        total_dur_ms = cost_first.duration_ms
        all_mock = cost_first.is_mock

        anchor_local_ref = _resolve_existing_asset_path(anchor_asset.local_path, anchor_asset.preview_url)
        for v_idx in range(1, total_cnt):
            angle_cue = _SERIES_CAMERA_VARIATIONS[(v_idx - 1) % len(_SERIES_CAMERA_VARIATIONS)]
            var_prompt = f"{base_prompt}. {angle_cue}"
            cur_done = v_idx + 1
            var_list, cost_var = generate_product_images(
                ctx,
                var_prompt,
                count=1,
                progress_cb=(lambda _d, _t, cur=cur_done: image_progress_cb(cur, total_cnt)) if image_progress_cb else None,
                reference_image_path=anchor_local_ref,
            )
            var_asset = var_list[0]
            if anchor_local_ref:
                var_asset.source_asset_id = anchor_asset.asset_id
                var_asset.source_image_url = anchor_asset.preview_url
                var_asset.generation_mode = "img2img_series"
            else:
                var_asset.generation_mode = "t2i_concurrent"
            all_assets.append(var_asset)
            total_cost_usd += cost_var.cost_usd
            total_dur_ms += cost_var.duration_ms
            all_mock = all_mock and cost_var.is_mock

        img_cost = CostItem(
            stage="image",
            provider=cost_first.provider,
            model=cost_first.model,
            cost_usd=round(total_cost_usd, 4),
            duration_ms=total_dur_ms,
            is_mock=all_mock,
        )
        ctx.generated_assets.extend(all_assets)
        record_handoff(
            ctx,
            "creative",
            f"产出文案与同款锚点套图 {len(all_assets)} 张（以 {anchor_asset.asset_id} 为母版以图生图串联）",
            refs=[a.asset_id for a in all_assets[:3]],
        )
    else:
        assets, img_cost = generate_product_images(
            ctx,
            anchor_prompt,
            count=total_cnt,
            progress_cb=image_progress_cb,
            reference_image_path=effective_init_ref,
        )
        for idx, item in enumerate(assets):
            item.generation_mode = "img2img_ref" if effective_init_ref else ("t2i_anchor" if idx == 0 else "t2i_concurrent")
        if assets:
            ctx.workflow_memory.anchor_image_asset_id = assets[0].asset_id
        ctx.generated_assets.extend(assets)
        record_handoff(
            ctx,
            "creative",
            f"产出文案与主图 {len(assets)} 张（锚点 {ctx.workflow_memory.anchor_image_asset_id or '无'}）",
            refs=[a.asset_id for a in assets[:2]],
        )

    ctx.status = "pending_review"
    refresh_product_compliance(ctx)
    ledger.record_cost(ctx, img_cost)
    return ctx


def run_redraw_step(
    ctx: ProductContext,
    feedback_prompt: str,
    mode: Literal["direct", "append"] = "direct",
    count: int = 1,
    progress_cb: Callable[[int, int], None] | None = None,
    reference_image_path: str | None = None,
) -> ProductContext:
    """按自定义提示词或参考效果图直接生图/微调重绘（1-4 张）并记账。"""
    cleaned = feedback_prompt.strip()
    base_prompt = ctx.sourcing.image_prompt or ctx.raw_title
    if reference_image_path and not cleaned:
        prompt_to_use = ""
    elif mode == "append":
        prompt_to_use = f"{base_prompt}. Additional adjustment: {cleaned}" if cleaned else base_prompt
    else:
        prompt_to_use = cleaned or base_prompt
    img_count = max(1, min(int(count), 4))
    assets, cost = generate_product_images(
        ctx,
        prompt_to_use,
        count=img_count,
        progress_cb=progress_cb,
        reference_image_path=reference_image_path,
    )
    ctx.generated_assets.extend(assets)
    EcomLedger().record_cost(ctx, cost)
    return ctx


def _resolve_existing_asset_path(local_path: str, preview_url: str = "") -> str | None:
    """解析资产对应的有效本地磁盘路径（兼容数据库迁移或相对 /media URL）。"""
    raw_local = (local_path or "").strip()
    if raw_local:
        p = Path(raw_local)
        if p.is_file():
            return str(p.resolve())
    if preview_url:
        resolved = resolve_ref_local_path(preview_url)
        if resolved:
            return str(Path(resolved).resolve())
    return None


def select_anchor_image_for_video(
    ctx: ProductContext,
    preferred_asset_id: str | None = None,
    reference_image_path: str | None = None,
) -> tuple[str | None, str, str]:
    """按商业主图一致性优先级甄选图生视频首帧锚点，返回 (本地路径, asset_id, preview_url)。"""
    raw_ref = (reference_image_path or "").strip()
    if raw_ref:
        if raw_ref.startswith("/media/"):
            resolved = resolve_ref_local_path(raw_ref)
            if resolved:
                return str(Path(resolved).resolve()), "", raw_ref
        elif Path(raw_ref).is_file():
            resolved = str(Path(raw_ref).resolve())
            return resolved, "", ""

    img_assets = [a for a in ctx.generated_assets if a.asset_type == "image"]

    pref_id = (preferred_asset_id or "").strip()
    if pref_id:
        for a in img_assets:
            if a.asset_id == pref_id:
                path = _resolve_existing_asset_path(a.local_path, a.preview_url)
                if path:
                    return path, a.asset_id, a.preview_url

    for a in img_assets:
        if a.adopted:
            path = _resolve_existing_asset_path(a.local_path, a.preview_url)
            if path:
                return path, a.asset_id, a.preview_url

    for a in img_assets:
        path = _resolve_existing_asset_path(a.local_path, a.preview_url)
        if path:
            return path, a.asset_id, a.preview_url

    for orig in ctx.original_images:
        resolved = _resolve_existing_asset_path(orig, orig)
        if resolved:
            return resolved, "", orig if orig.startswith("/media/") else ""

    return None, "", ""


def refine_video_prompt_from_context(
    ctx: ProductContext,
    anchor_asset_id: str = "",
    use_store_memory: bool = True,
) -> str:
    """节点 3 上下文导演：融合调研洞察、视觉身份证、Listing 卖点、审稿约束与锁定主图，精修 I2V 运镜词。"""
    base_vp = (
        (ctx.sourcing.video_prompt or "").strip()
        or f"Smooth cinematic commercial product showcase of {ctx.raw_title}, slow camera orbit, soft studio lighting, no text"
    )
    brief = ctx.workflow_memory.visual_brief
    vis_summary = format_visual_brief_text(brief)
    takeaways = " | ".join(ctx.workflow_memory.research_takeaways[:3])
    top_bullets = " ; ".join(ctx.listing.bullet_points[:2]) if ctx.listing.bullet_points else ""
    constraints = " ; ".join(ctx.workflow_memory.review_constraints)
    vid_mem_ctx, vid_rules = StoreMemoryService().build_prompt_context("video") if use_store_memory else ("", [])
    for r_txt in vid_rules:
        if r_txt not in ctx.workflow_memory.applied_store_rules:
            ctx.workflow_memory.applied_store_rules.append(r_txt)

    if brief.materials or brief.motion_cue:
        fallback_prompt = (
            f"Slow smooth cinematic camera push-in around {brief.product_form or ctx.raw_title} "
            f"({brief.materials or 'refined craft finish'}) matching the first frame, {brief.motion_cue or 'gentle ambient lighting sweep'}, "
            "ultra-clean 5s commercial showcase, no text, no watermark"
        )
    else:
        fallback_prompt = base_vp

    sys_p = (
        "你是跨境电商 AI 商业视频导演（图生视频 I2V）。工作流已把上一步生成的商品主图锁为视频首帧，"
        "商品造型完全由首帧决定。请结合产品视觉身份证、核心卖点、历史审稿要求与店群视频偏好，"
        "精修出一条纯净的英文 5 秒首帧运镜提示词（严禁含中文与文字水印），返回严格 JSON："
        '{"video_prompt": "英文5秒I2V运镜提示词"}'
    )
    usr_p = (
        f"商品标题：{ctx.raw_title}\n"
        f"锁定首帧资产ID：{anchor_asset_id or 'auto_adopted'}\n"
        f"视觉身份证：{vis_summary or '沿用首帧主图'}\n"
        f"Listing标题：{ctx.listing.title}\n"
        f"核心卖点：{top_bullets}\n"
        f"调研痛点：{takeaways}\n"
        f"初始运镜稿：{base_vp}"
        + (f"\n累计审稿约束：{constraints}" if constraints else "")
        + (f"\n{vid_mem_ctx}" if vid_mem_ctx else "")
    )
    data, _ = call_llm_json("video_director", sys_p, usr_p, {"video_prompt": fallback_prompt})
    refined = str((data or {}).get("video_prompt") or fallback_prompt).strip()
    if any("\u4e00" <= ch <= "\u9fff" for ch in refined):
        return fallback_prompt
    return refined


def _upsert_pending_video_task(ctx: ProductContext, task_data: dict[str, Any]) -> PendingVideoTask:
    """按 task_id 幂等写入或更新商品待同步的云端视频任务凭证。"""
    tid = str(task_data.get("task_id") or "").strip()
    now = datetime.now().isoformat(timespec="seconds")
    for existing in ctx.pending_video_tasks:
        if existing.task_id == tid:
            for key in (
                "model_used",
                "provider",
                "video_size",
                "video_ratio",
                "prompt_used",
                "source_asset_id",
                "source_image_url",
                "generation_mode",
                "status",
                "delivery_status",
                "last_message",
            ):
                val = task_data.get(key)
                if val is not None and str(val).strip() != "":
                    setattr(existing, key, val)
            if task_data.get("progress") is not None:
                existing.progress = max(0, min(100, int(task_data["progress"])))
            if task_data.get("rework_round_no") is not None:
                existing.rework_round_no = task_data["rework_round_no"]
            existing.updated_at = now
            return existing

    item = PendingVideoTask(
        task_id=tid,
        model_used=str(task_data.get("model_used") or ""),
        provider=str(task_data.get("provider") or ""),
        video_size=str(task_data.get("video_size") or "768P"),
        video_ratio=str(task_data.get("video_ratio") or ""),
        prompt_used=str(task_data.get("prompt_used") or ""),
        source_asset_id=str(task_data.get("source_asset_id") or ""),
        source_image_url=str(task_data.get("source_image_url") or ""),
        generation_mode=str(task_data.get("generation_mode") or ""),
        status=str(task_data.get("status") or "submitted"),
        delivery_status=str(task_data.get("delivery_status") or ""),
        progress=max(0, min(100, int(task_data.get("progress") or 0))),
        last_message=str(task_data.get("last_message") or ""),
        rework_round_no=task_data.get("rework_round_no"),
        created_at=now,
        updated_at=now,
    )
    ctx.pending_video_tasks.append(item)
    if len(ctx.pending_video_tasks) > 12:
        ctx.pending_video_tasks = ctx.pending_video_tasks[-12:]
    return item


def run_video_step(
    ctx: ProductContext,
    force: bool = False,
    progress_cb: Callable[[int, str], None] | None = None,
    custom_video_prompt: str | None = None,
    video_size: str | None = None,
    video_ratio: str | None = None,
    source_image_asset_id: str | None = None,
    reference_image_path: str | None = None,
    use_first_frame: bool = True,
    refine_prompt_with_brain: bool = True,
    use_store_memory: bool = True,
    rework_round_no: int | None = None,
) -> ProductContext:
    """环节 3：短视频生成节点（默认锁定首帧图生视频，提交即持久化 task_id，超时可零费用取回）。"""
    settings = get_settings()
    if not force and not settings.enable_video_gen:
        return ctx

    ledger = EcomLedger()
    src_path: str | None = None
    src_aid = ""
    src_url = ""
    if use_first_frame:
        src_path, src_aid, src_url = select_anchor_image_for_video(
            ctx,
            preferred_asset_id=source_image_asset_id,
            reference_image_path=reference_image_path,
        )

    cleaned_custom = (custom_video_prompt or "").strip()
    if cleaned_custom:
        video_prompt = cleaned_custom
    elif refine_prompt_with_brain and src_path:
        video_prompt = refine_video_prompt_from_context(
            ctx,
            anchor_asset_id=src_aid,
            use_store_memory=use_store_memory,
        )
        ctx.sourcing.video_prompt = video_prompt
    else:
        video_prompt = (
            ctx.sourcing.video_prompt.strip()
            or f"Smooth cinematic commercial product showcase of {ctx.raw_title}, slow camera orbit, soft studio lighting, no text"
        )

    def _on_submitted(meta: dict[str, Any]) -> None:
        enriched = dict(meta)
        enriched["rework_round_no"] = rework_round_no
        _upsert_pending_video_task(ctx, enriched)
        ledger.save_product(ctx)

    inspect_target = getattr(generate_product_video, "side_effect", None)
    sig_source = inspect_target if callable(inspect_target) else generate_product_video
    sig_params = inspect.signature(sig_source).parameters
    accepts_i2v = ("source_image_path" in sig_params) or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values()
    )
    accepts_cb = ("on_task_submitted" in sig_params) or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values()
    )
    call_kwargs: dict[str, Any] = {
        "prompt": video_prompt,
        "progress_cb": progress_cb,
        "video_size": video_size,
        "video_ratio": video_ratio,
    }
    if accepts_i2v:
        call_kwargs.update(
            {
                "source_image_path": src_path,
                "source_asset_id": src_aid,
                "source_image_url": src_url,
                "use_first_frame": use_first_frame,
            }
        )
    if accepts_cb:
        call_kwargs["on_task_submitted"] = _on_submitted

    try:
        asset, cost = generate_product_video(ctx, **call_kwargs)
    except VideoTaskPendingError as pend_err:
        if pend_err.task_id:
            _upsert_pending_video_task(
                ctx,
                {
                    "task_id": pend_err.task_id,
                    "model_used": pend_err.model_name,
                    "status": "transferring" if pend_err.delivery_status == "transferring" else "in_progress",
                    "delivery_status": pend_err.delivery_status,
                    "progress": pend_err.progress,
                    "last_message": str(pend_err),
                    "rework_round_no": rework_round_no,
                },
            )
        ctx.human_error_message = str(pend_err)
        ledger.save_product(ctx)
        raise

    if asset:
        if asset.remote_task_id:
            _upsert_pending_video_task(
                ctx,
                {
                    "task_id": asset.remote_task_id,
                    "status": "completed",
                    "delivery_status": "ready",
                    "progress": 100,
                    "last_message": "已完成下载",
                    "rework_round_no": rework_round_no,
                },
            )
        if ctx.human_error_message and "task_id=" in ctx.human_error_message:
            ctx.human_error_message = ""
        ctx.generated_assets.append(asset)

    mode_tag = f"图生视频（锁定首帧 {src_aid or '外部参考图'}）" if (use_first_frame and src_path) else "文生视频"
    director_tag = " · 大脑已融合上下文精修运镜" if (not cleaned_custom and refine_prompt_with_brain and src_path) else ""
    record_handoff(
        ctx,
        "video",
        f"{mode_tag}{director_tag}",
        refs=[r for r in (src_aid, asset.asset_id if asset else "") if r],
    )
    ledger.record_cost(ctx, cost)
    return ctx


def sync_pending_video_tasks(
    ctx: ProductContext,
    task_id: str | None = None,
) -> dict[str, Any]:
    """零费用只读同步云端待取回或历史超时遗留的视频任务，已出片则下载落盘并恢复返工/素材状态。"""
    settings = get_settings()
    ledger = EcomLedger()
    now = datetime.now().isoformat(timespec="seconds")
    requested_tid = str(task_id or "").strip()

    already_downloaded_tids = {
        a.remote_task_id for a in ctx.generated_assets if a.asset_type == "video" and a.remote_task_id
    }
    known_tids = {t.task_id for t in ctx.pending_video_tasks}

    # 兼容历史遗留报错或显式传入 task_id 的零费用补录恢复
    extra_tids: list[str] = []
    if requested_tid:
        extra_tids.append(requested_tid)
    err_match = re.search(r"task_id=([A-Za-z0-9_\-]+)", ctx.human_error_message or "")
    if err_match:
        extra_tids.append(err_match.group(1).strip())

    for cand_tid in extra_tids:
        if not cand_tid or cand_tid in known_tids or cand_tid in already_downloaded_tids:
            continue
        _, src_aid, src_url = select_anchor_image_for_video(ctx)
        if not src_aid and ctx.workflow_memory.anchor_image_asset_id:
            src_aid = ctx.workflow_memory.anchor_image_asset_id
        vid_dec = ctx.sourcing.video_decision
        rel_round: int | None = None
        for rw in reversed(ctx.rework_history):
            if "video" in (rw.routed_targets or []) and rw.status in {"failed", "running"}:
                rel_round = rw.round_no
                break
        _upsert_pending_video_task(
            ctx,
            {
                "task_id": cand_tid,
                "model_used": settings.video_model or "MiniMax-H3",
                "video_size": vid_dec.size if vid_dec else settings.video_size,
                "video_ratio": vid_dec.ratio if vid_dec else "",
                "prompt_used": ctx.sourcing.video_prompt or "",
                "source_asset_id": src_aid,
                "source_image_url": src_url,
                "generation_mode": "i2v_first_frame" if src_aid else "t2v",
                "status": "in_progress",
                "last_message": "从异常日志自动恢复任务凭证",
                "rework_round_no": rel_round,
            },
        )
        known_tids.add(cand_tid)

    candidates = [
        t
        for t in ctx.pending_video_tasks
        if t.status not in {"completed", "failed"} and (not requested_tid or t.task_id == requested_tid)
    ]
    if not candidates:
        return {
            "checked": 0,
            "completed": 0,
            "still_pending": 0,
            "failed": 0,
            "synced_asset_ids": [],
            "messages": ["暂无待同步的云端视频任务"],
        }

    is_default_query = query_video_task_remote is _ORIG_QUERY_VIDEO_TASK_REMOTE
    if not settings.is_video_live and is_default_query:
        return {
            "checked": len(candidates),
            "completed": 0,
            "still_pending": len(candidates),
            "failed": 0,
            "synced_asset_ids": [],
            "messages": ["当前处于模拟或未配置视频密钥模式，已保留任务凭证"],
        }

    completed = 0
    still_pending = 0
    failed = 0
    synced_asset_ids: list[str] = []
    messages: list[str] = []
    dirty = False

    for t in candidates:
        existing_asset = next(
            (a for a in ctx.generated_assets if a.asset_type == "video" and a.remote_task_id == t.task_id),
            None,
        )
        if existing_asset is not None:
            t.status = "completed"
            t.delivery_status = "ready"
            t.progress = 100
            t.last_message = "该云端任务此前已同步入库（幂等跳过重复下载）"
            t.updated_at = now
            completed += 1
            synced_asset_ids.append(existing_asset.asset_id)
            messages.append(f"{t.task_id} 已存在于素材库（{existing_asset.asset_id}）")
            dirty = True
            continue

        remote = query_video_task_remote(t.task_id)
        v_url = str(remote.get("video_url") or "").strip()
        r_status = str(remote.get("status") or "").strip().lower()
        r_delivery = str(remote.get("delivery_status") or "").strip().lower()
        r_prog = remote.get("progress")
        r_fail = str(remote.get("fail_reason") or "").strip()

        if v_url:
            try:
                created_dt = datetime.fromisoformat(t.created_at)
                dur_ms = max(0, int((datetime.now() - created_dt).total_seconds() * 1000))
            except Exception:
                dur_ms = 0

            model_used = t.model_used or settings.video_model or "MiniMax-H3"
            provider_name = t.provider or (
                "token01-minimax-h3"
                if ("minimax" in model_used.lower() or "h3" in model_used.lower())
                else "token01-video"
            )
            vid_size = t.video_size or (
                ctx.sourcing.video_decision.size if ctx.sourcing.video_decision else settings.video_size
            )
            eff_mode = t.generation_mode or ("i2v_first_frame" if t.source_asset_id else "t2v")
            eff_prompt = (
                t.prompt_used
                or ctx.sourcing.video_prompt
                or f"Smooth cinematic commercial product showcase of {ctx.raw_title}, no text"
            )

            new_asset, cost = download_video_to_asset(
                ctx,
                v_url,
                prompt=eff_prompt,
                model_name=model_used,
                provider_name=provider_name,
                video_size=vid_size,
                duration_ms=dur_ms,
                source_asset_id=t.source_asset_id,
                source_image_url=t.source_image_url,
                generation_mode=eff_mode,
                remote_task_id=t.task_id,
            )
            for old_a in ctx.generated_assets:
                if old_a.asset_type == "video":
                    old_a.adopted = False
            new_asset.adopted = True
            ctx.generated_assets.append(new_asset)
            ledger.record_cost(ctx, cost)
            record_handoff(
                ctx,
                "video",
                f"云端零费用同步取回成品视频（task_id={t.task_id}）",
                refs=[r for r in (t.source_asset_id, new_asset.asset_id) if r],
            )
            t.status = "completed"
            t.delivery_status = "ready"
            t.progress = 100
            t.last_message = f"已同步下载成品 {new_asset.asset_id}"
            t.updated_at = now

            # 同步更新对应的返工轮次状态
            target_rw = None
            if t.rework_round_no is not None:
                target_rw = next((r for r in ctx.rework_history if r.round_no == t.rework_round_no), None)
            if target_rw is None:
                for rw in reversed(ctx.rework_history):
                    if "video" in (rw.routed_targets or []) and rw.status in {"failed", "running"}:
                        target_rw = rw
                        break
            if target_rw is not None and target_rw.status in {"failed", "running"}:
                target_rw.status = "completed"
                target_rw.finished_at = now
                if "云端同步" not in (target_rw.routing_reason or ""):
                    target_rw.routing_reason = f"{target_rw.routing_reason}；云端异步成品已零费用取回".strip("；")

            completed += 1
            synced_asset_ids.append(new_asset.asset_id)
            messages.append(f"已取回视频 {new_asset.asset_id}（task_id={t.task_id}）")
            dirty = True
            continue

        if r_status in {"failed", "failure", "error", "canceled", "cancelled"}:
            t.status = "failed"
            t.delivery_status = r_delivery or t.delivery_status
            t.last_message = r_fail or "云端视频任务失败"
            t.updated_at = now
            ctx.human_error_message = f"云端视频任务已失败：{t.last_message}（task_id={t.task_id}）"
            failed += 1
            messages.append(f"{t.task_id} 云端已失败：{t.last_message}")
            dirty = True
            continue

        t.status = "transferring" if r_delivery == "transferring" else "in_progress"
        if r_delivery:
            t.delivery_status = r_delivery
        if r_prog is not None:
            t.progress = int(r_prog)
        pct_txt = f" {t.progress}%" if t.progress else ""
        stage_txt = "云端正在转存成品" if t.status == "transferring" else "云端仍在渲染中"
        t.last_message = f"{stage_txt}{pct_txt}"
        t.updated_at = now
        ctx.human_error_message = (
            f"{t.model_used or settings.video_model} {stage_txt}{pct_txt}，"
            f"请稍后再点击「同步云端视频」零费用取回（task_id={t.task_id}）"
        )
        still_pending += 1
        messages.append(f"{t.task_id}：{t.last_message}")
        dirty = True

    if completed > 0:
        if not any(x.status not in {"completed", "failed"} for x in ctx.pending_video_tasks):
            ctx.human_error_message = ""
        if ctx.status in {"failed", "reworking"}:
            ctx.status = "pending_review"
    if dirty:
        ledger.save_product(ctx)

    return {
        "checked": len(candidates),
        "completed": completed,
        "still_pending": still_pending,
        "failed": failed,
        "synced_asset_ids": synced_asset_ids,
        "messages": messages,
    }


def run_localize_step(
    ctx: ProductContext,
    locales: list[str] | None = None,
) -> ProductContext:
    """生成面向自研独立站的多语种本地化 Listing（默认德语 DE 与日语 JA）。"""
    target_locales = [loc.lower().strip() for loc in (locales or ["de", "ja"]) if loc.lower().strip() in {"de", "ja"}]
    if not target_locales:
        target_locales = ["de", "ja"]

    ledger = EcomLedger()
    lang_desc = {
        "de": ("德语（Deutsch）", "德国消费电子/家居独立站本地化文案专家"),
        "ja": ("日语（日本語）", "日本乐天/独立站高转化文案本地化专家"),
    }
    en_title = ctx.listing.title or ctx.raw_title
    en_bullets = ctx.listing.bullet_points or ctx.sourcing.selling_points

    for loc in target_locales:
        lang_name, role = lang_desc[loc]
        system_prompt = (
            f"你是资深{role}。请将跨境电商英文商品文案地道地本地化为{lang_name}，"
            "严禁引入或保留任何第三方品牌/机型侵权词（如 Apple、iPhone、Samsung 等，统一用兼容智能手机表述），输出严格 JSON："
            '{"title": "本地化商品标题", "bullet_points": ["4-5条本地化核心卖点"], '
            '"description_html": "包含<h3>与<p><ul>的本地化商品详情HTML"}'
        )
        user_prompt = (
            f"目标语言：{lang_name}\n"
            f"商品标题：{en_title}\n"
            f"英文卖点：{en_bullets}\n"
            f"详情正文：{ctx.listing.description_html[:600]}"
        )
        if loc == "de":
            mock_fallback = {
                "title": f"{en_title} — Minimalistisches Design",
                "bullet_points": [
                    "Hochwertige Verarbeitung für den täglichen Einsatz im modernen Haushalt",
                    "Durchdachtes, platzsparendes Design mit angenehmer Haptik",
                    "Schnelle Einsatzbereitschaft und unkomplizierte Reinigung",
                    "Ideal als geschmackvolles Geschenk für Freunde und Familie",
                ],
                "description_html": (
                    f"<h3>Produktbeschreibung</h3>"
                    f"<p>{en_title} verbindet klare Formensprache mit zuverlässiger Alltagstauglichkeit.</p>"
                ),
            }
        else:
            mock_fallback = {
                "title": f"{en_title}｜ミニマルデザイン・日常モデル",
                "bullet_points": [
                    "毎日使いたくなる洗練されたミニマルデザインと高い耐久性",
                    "コンパクトで持ち運びやすく、ご自宅でもアウトドアでも活躍",
                    "細部まで丁寧に仕上げた使い心地と直感的な操作性",
                    "大切な方へのギフトにも最適な上品なパッケージ仕様",
                ],
                "description_html": (
                    f"<h3>製品の特徴</h3>"
                    f"<p>{en_title} はデザイン性と実用性を両立し、日々の暮らしを快適にします。</p>"
                ),
            }

        loc_data, loc_cost = call_llm_json("localize", system_prompt, user_prompt, mock_fallback)
        ctx.localized_listings[loc] = LocalizedListing(
            locale=loc,
            title=str(loc_data.get("title") or mock_fallback["title"]),
            bullet_points=[str(x) for x in (loc_data.get("bullet_points") or mock_fallback["bullet_points"])],
            description_html=str(loc_data.get("description_html") or mock_fallback["description_html"]),
        )
        ledger.record_cost(ctx, loc_cost)

    refresh_product_compliance(ctx)
    ledger.save_product(ctx)
    return ctx


def run_publish_step(
    ctx: ProductContext,
    publish_immediately: bool = False,
    channel: Literal["self_hosted", "shopify"] = "self_hosted",
) -> ProductContext:
    """环节 4：发布至自研独立站或 Shopify（正式上架前强制执行合规拦截门禁）。"""
    ledger = EcomLedger()

    if publish_immediately:
        refresh_product_compliance(ctx)
        if ctx.sourcing.compliance_status == "red":
            hits = "、".join(ctx.sourcing.compliance_hits) if ctx.sourcing.compliance_hits else "高危风险词"
            msg = f"合规拦截：检测到侵权或医疗违禁词（{hits}），已禁止上架。请修正标题或卖点后重试。"
            ctx.human_error_message = msg
            ledger.save_product(ctx)
            raise ValueError(msg)

    if channel == "self_hosted":
        self_id = ctx.shopify_product_id or f"self_{ctx.product_id}"
        ctx.publish_channel = "self_hosted"
        ctx.shopify_product_id = self_id
        ctx.shopify_admin_url = f"/?page=review&product_id={ctx.product_id}"
        ctx.shopify_storefront_url = f"/store/products/{ctx.product_id}" if publish_immediately else ""
        ctx.status = "published" if publish_immediately else "draft"
        ctx.human_error_message = ""
        cost = CostItem(
            stage="publish",
            provider="self-hosted-store",
            model="storefront-v1",
            duration_ms=12,
            cost_usd=0.0,
            is_mock=False,
        )
        ledger.record_cost(ctx, cost)
        return ctx

    adapter = ShopifyAdapter()
    try:
        result, cost = adapter.publish_product(ctx, publish_immediately=publish_immediately)
        ctx.publish_channel = "shopify"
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


def resolve_ref_local_path(reference_image_url: str) -> str | None:
    """将前台传递的 /media/... 参考图 URL 解析为本地安全磁盘路径。"""
    raw = (reference_image_url or "").strip()
    if not raw.startswith("/media/"):
        return None
    rel = raw[len("/media/") :].lstrip("/")
    base = Path(get_settings().media_storage_dir).resolve()
    try:
        target = (base / rel).resolve()
    except Exception:
        return None
    if target.is_relative_to(base) and target.is_file():
        return str(target)
    return None


def discover_trending_products(
    niche: str = "",
    count: int = 3,
    include_meta: bool = False,
    use_store_memory: bool = True,
) -> Any:
    """AI 自动选品发掘：先读取 L2 去重库与店群规则，再联网采集趋势信号并筛选蓝海爆品。"""
    n_items = max(1, min(int(count or 3), 4))
    focus_niche = niche.strip() or "欧美高客单居家美学、户外轻奢与桌面好物"
    evidences, research_mode = search_market_trends(niche=focus_niche, limit=5)
    ev_summary = "\n".join(f"- [{e.source}] {e.title}: {e.snippet[:120]}" for e in evidences[:5])

    mem_svc = StoreMemoryService()
    dedup_titles = mem_svc.get_dedup_titles() if use_store_memory else []
    mem_ctx_txt, _ = mem_svc.build_prompt_context("sourcing") if use_store_memory else ("", [])

    system_prompt = (
        "你是跨境自研独立站选品总监兼视觉导演。请结合提供的真实市场调研信号与店群去重/偏好记忆发掘蓝海选品提案，返回严格 JSON："
        '{"items": [{"title": "中文品名(12字内)", "estimated_cost_usd": 采购美元数字(5-20), '
        '"suggested_price_usd": 建议售价美元(32-79), "score": 82-96整数, '
        '"trend_reason": "一句话中文爆款与高毛利逻辑(28字内)", '
        '"recommended_video_size": "768P或2K", '
        '"video_roi_reason": "一句话说明为何该品选择768P或2K短视频更具ROI", '
        '"visual_brief": {"product_form": "造型结构", "materials": "核心材质", "color_palette": "配色", "scene_style": "场景光影", "motion_cue": "适合5秒视频动态"}, '
        '"image_prompt": "英文高定商业摄影级主图提示词(具体材质、灯光、现代欧美场景、构图、无文字水印)", '
        '"video_prompt": "英文5秒电影级商业短视频运镜提示词(慢推/环绕运镜、光影流动或蒸汽/材质物理动态、无文字无畸变)"}]}。'
        "要求：严禁出现任何大牌商标词（如Nike/Apple/Dyson）或医疗宣称词，严禁推荐已存在商品清单中的同名或同质化商品。"
    )
    user_prompt = (
        f"选品聚焦赛道：{focus_niche}\n需要提案数量：{n_items} 个\n"
        f"实时市场调研依据（{research_mode}）：\n{ev_summary}"
        + (f"\n{mem_ctx_txt}" if mem_ctx_txt else "")
    )

    mock_pool = [
        {
            "title": "极简实木磁吸无线悬浮月光台灯",
            "estimated_cost_usd": 11.5,
            "suggested_price_usd": 49.99,
            "score": 93,
            "trend_reason": "强视觉磁悬浮差异化，欧美客厅氛围灯复购与送礼溢价极高",
            "recommended_video_size": "2K",
            "video_roi_reason": "磁悬浮光影旋转与胡桃木纹属强视觉冲击，2K 超清（¥0.2201）显著提升转化溢价",
            "visual_brief": {
                "product_form": "floating glowing sphere moon lamp hovering over cylindrical walnut base",
                "materials": "matte natural American walnut wood and textured frosted PLA moon globe",
                "color_palette": "warm dark walnut, warm tungsten amber glow, creamy travertine",
                "scene_style": "Nordic modern bedroom twilight bedside tabletop",
                "motion_cue": "slow levitating rotation of moon sphere with warm tungsten light halo",
            },
            "image_prompt": (
                "Editorial luxury product photography of a minimalist walnut wood base magnetic levitating glowing moon lamp "
                "floating gently above a matte travertine bedside table in a warm Nordic modern bedroom at twilight, "
                "soft warm tungsten halo, natural wood grain texture, shallow depth of field, 8k, no text, no watermark"
            ),
            "video_prompt": (
                "Slow cinematic macro camera push-in toward a minimalist walnut levitating moon lamp gently spinning in mid-air "
                "above a stone side table, warm ambient glow reflecting on matte wood grain, smooth 5-second luxury product commercial, no text"
            ),
        },
        {
            "title": "便携黄铜复古手压意式咖啡机",
            "estimated_cost_usd": 12.0,
            "suggested_price_usd": 54.99,
            "score": 91,
            "trend_reason": "精致露营+居家浓缩双场景，金属机械美学极易出爆款短视频",
            "recommended_video_size": "2K",
            "video_roi_reason": "油脂萃取液面反光细节丰富，建议采用 2K 超清呈现高定金属机械质感",
            "visual_brief": {
                "product_form": "compact manual lever portable espresso press with twin-spout portafilter",
                "materials": "anodized matte black aluminum frame with brushed solid brass accents",
                "color_palette": "matte obsidian black, warm brushed brass, golden coffee crema",
                "scene_style": "sunlit rustic oak outdoor camping counter with double-wall glass",
                "motion_cue": "steady golden espresso crema pouring into clear glass with rising steam",
            },
            "image_prompt": (
                "High-end commercial product photography of a compact matte black and brushed brass manual lever espresso maker "
                "pulling rich golden crema shot into a double-wall glass cup on a sunlit rustic oak counter, warm morning sunbeams, "
                "rising delicate steam, crisp metallic reflections, 8k, no text"
            ),
            "video_prompt": (
                "Smooth cinematic close-up orbit around a matte black and brushed brass manual espresso maker as rich golden coffee crema "
                "pours steadily into a clear glass cup with gentle rising steam in warm morning sunlight, ultra-clean commercial shot, no text"
            ),
        },
        {
            "title": "黑胡桃木三合一磁吸桌面充电座",
            "estimated_cost_usd": 9.5,
            "suggested_price_usd": 42.99,
            "score": 89,
            "trend_reason": "欧美居家办公桌搭刚需，轻小件低运费且品牌化视觉高级",
            "recommended_video_size": "768P",
            "video_roi_reason": "静态桌面结构清晰且聚焦快速测品，768P（¥0.09）即可达成高性价比投放",
            "visual_brief": {
                "product_form": "sculptural angled 3-in-1 magnetic wireless charging stand on solid wood pedestal",
                "materials": "oiled dark walnut timber and champagne anodized aluminum arms",
                "color_palette": "rich dark walnut, satin silver-champagne, warm felt grey",
                "scene_style": "minimalist Scandinavian workspace desk mat beside matte ceramic mug",
                "motion_cue": "soft natural window sunbeam gliding over chamfered aluminum edges",
            },
            "image_prompt": (
                "Minimalist Scandinavian desk setup product photography featuring a sculptural dark walnut wood and brushed aluminum "
                "3-in-1 magnetic wireless charging stand on a clean warm felt desk mat beside ceramic coffee cup, soft window side light, 8k, no text"
            ),
            "video_prompt": (
                "Slow gliding cinematic tracking shot across a minimalist dark walnut and anodized aluminum magnetic desk stand "
                "with soft warm window sunlight sweeping over the chamfered metal edges and natural wood grain, calm modern workspace, no text"
            ),
        },
        {
            "title": "极简莫兰迪恒温陶瓷杯垫套装",
            "estimated_cost_usd": 8.0,
            "suggested_price_usd": 36.99,
            "score": 87,
            "trend_reason": "秋冬季桌面送礼高复购单品，陶瓷哑光质感出图稳定",
            "recommended_video_size": "768P",
            "video_roi_reason": "桌面静物+轻缕热气展示简洁明了，768P 即可达成低成本高转化",
            "visual_brief": {
                "product_form": "slim round smart cup warmer pad paired with fluted matte ceramic mug",
                "materials": "frosted stoneware ceramic and anodized satin champagne bezel",
                "color_palette": "warm oatmeal sage, soft cream stone, brushed champagne",
                "scene_style": "bright modern home office oak desk by morning window",
                "motion_cue": "delicate wisps of warm steam curling gently above the ceramic rim",
            },
            "image_prompt": (
                "Minimalist editorial photography of an oatmeal matte ceramic mug resting on an ultra-slim smart warming coaster "
                "on an oak study desk with gentle morning steam rising, soft window shadows, 8k, no text"
            ),
            "video_prompt": (
                "Gentle slow push-in toward a frosted ceramic mug on a slim desk warmer pad as soft steam rises through warm morning sunlight, no text"
            ),
        },
        {
            "title": "黄铜复古玻璃防风户外露营灯",
            "estimated_cost_usd": 10.5,
            "suggested_price_usd": 46.99,
            "score": 90,
            "trend_reason": "北美露营与庭院美学双场景热搜品，暖光玻璃质感强",
            "recommended_video_size": "2K",
            "video_roi_reason": "透明灯罩暖光折射层次细腻，2K 超清显著突出高客单工艺溢价",
            "visual_brief": {
                "product_form": "cylindrical camping lantern with brass top handle and ribbed glass shade",
                "materials": "aged solid brass hardware, matte olive aluminum base, fluted borosilicate glass",
                "color_palette": "vintage brass, deep olive moss, warm Edison amber glow",
                "scene_style": "dusk wooden camp table surrounded by soft blurred pine foliage",
                "motion_cue": "warm Edison filament softly pulsing inside fluted glass as twilight deepens",
            },
            "image_prompt": (
                "Commercial product photography of a vintage brushed brass and olive matte portable camping lantern with glowing ribbed glass "
                "sitting on a weathered cedar camp table at dusk, soft pine bokeh background, 8k, no text"
            ),
            "video_prompt": (
                "Smooth cinematic orbit around a brushed brass outdoor camping lantern glowing warmly at twilight on a timber table, natural depth, no text"
            ),
        },
    ]

    dedup_low = [d.strip().lower() for d in dedup_titles if d.strip()]
    filtered_pool = [
        item for item in mock_pool
        if not any(d == item["title"].strip().lower() or d in item["title"].strip().lower() or item["title"].strip().lower() in d for d in dedup_low)
    ]
    mock_candidates = filtered_pool if len(filtered_pool) >= n_items else [*filtered_pool, *(x for x in mock_pool if x not in filtered_pool)]

    data, _ = call_llm_json("discover", system_prompt, user_prompt, {"items": mock_candidates[:n_items]})
    raw_items = data.get("items") if isinstance(data, dict) else None
    normalized: list[dict[str, Any]] = []
    if isinstance(raw_items, list) and raw_items:
        for idx, it in enumerate(raw_items[:n_items]):
            if not isinstance(it, dict):
                continue
            fallback_it = mock_candidates[idx % len(mock_candidates)]
            cost = round(max(1.0, float(it.get("estimated_cost_usd") or fallback_it["estimated_cost_usd"])), 2)
            price = round(max(cost * 2.2, float(it.get("suggested_price_usd") or round(cost * 3.8, 2))), 2)
            title = str(it.get("title") or fallback_it["title"]).strip()
            if use_store_memory and title.lower() in dedup_low and fallback_it["title"].lower() not in dedup_low:
                title = fallback_it["title"]
            rec_sz = str(it.get("recommended_video_size") or fallback_it["recommended_video_size"]).strip().upper()
            normalized.append(
                {
                    "title": title,
                    "estimated_cost_usd": cost,
                    "suggested_price_usd": price,
                    "score": max(60, min(99, int(it.get("score") or 88))),
                    "trend_reason": str(it.get("trend_reason") or "高毛利轻小件，兼具欧美审美与场景化表现力"),
                    "recommended_video_size": "2K" if rec_sz == "2K" else "768P",
                    "video_roi_reason": str(it.get("video_roi_reason") or fallback_it["video_roi_reason"]),
                    "visual_brief": it.get("visual_brief") if isinstance(it.get("visual_brief"), dict) else fallback_it.get("visual_brief", {}),
                    "image_prompt": str(it.get("image_prompt") or fallback_it["image_prompt"]).strip(),
                    "video_prompt": str(it.get("video_prompt") or fallback_it["video_prompt"]).strip(),
                }
            )
    if not normalized:
        normalized = mock_candidates[:n_items]
    if include_meta:
        return {
            "items": normalized,
            "market_evidences": evidences,
            "research_mode": research_mode,
        }
    return normalized


def route_rework_intent(
    feedback_text: str = "",
    reference_image_url: str = "",
    explicit_targets: list[Literal["copy", "image", "video"]] | None = None,
) -> tuple[list[Literal["copy", "image", "video"]], str]:
    """根据审稿文字意见与参考图意图，精准路由需要返工重跑的环节，避免误重跑未出问题的环节。"""
    has_ref = bool((reference_image_url or "").strip())
    text = (feedback_text or "").strip()

    if explicit_targets:
        ordered: list[Literal["copy", "image", "video"]] = []
        for t in explicit_targets:
            if t in ("copy", "image", "video") and t not in ordered:
                ordered.append(t)
        if has_ref and "image" not in ordered:
            ordered.append("image")
        if ordered:
            return ordered, f"按审核官指定环节定向返工：{' / '.join(ordered)}"

    low = text.lower()
    copy_kw = ("文案", "标题", "卖点", "描述", "详情", "德语", "日语", "多语", "夸张", "违规", "侵权", "翻译", "词", "copy", "title", "bullet")
    img_kw = ("图", "背景", "色调", "颜色", "质感", "构图", "重绘", "换景", "模特", "光线", "场景", "photo", "image", "pic")
    vid_kw = ("视频", "运镜", "镜头", "2k", "768p", "节奏", "动态", "video", "motion", "clip")
    mismatch_kw = (
        "不一致", "不是一个", "不是同一", "不一样", "不像", "同款", "参考", "根据",
        "按图", "基于图", "图生视频", "首帧", "货不对板", "match", "consistent",
        "same product", "first frame",
    )
    explicit_redraw_kw = ("重绘", "换背景", "重新生成图", "重新生成主图", "改图", "改主图", "redraw")

    if not has_ref and any(k in low for k in vid_kw) and any(k in low for k in mismatch_kw):
        targets_mismatch: list[Literal["copy", "image", "video"]] = ["video"]
        if any(k in low for k in explicit_redraw_kw):
            targets_mismatch = ["image", "video"]
        if any(k in low for k in copy_kw):
            targets_mismatch.append("copy")
        return targets_mismatch, "识别为视频与商品主图一致性修订反馈，已定向重拍图生视频并锁定当前已采纳主图为首帧"

    heuristic: list[Literal["copy", "image", "video"]] = []
    if any(k in low for k in copy_kw):
        heuristic.append("copy")
    if has_ref or any(k in low for k in img_kw):
        heuristic.append("image")
    if any(k in low for k in vid_kw):
        heuristic.append("video")
    if not heuristic:
        heuristic = ["image"] if has_ref else ["copy", "image"]

    if has_ref and heuristic == ["image"]:
        return heuristic, "收到参考效果图与视觉修订意见，已定向路由至主图以图生图重绘（节省无关链路成本）"

    system_prompt = (
        "你是跨境商品返工路由助手。根据审核官打回意见，判断需重跑哪些环节（只能从 copy, image, video 中选），输出严格 JSON："
        '{"targets": ["copy"|"image"|"video"], "reason": "一句话中文路由原因"}'
    )
    user_prompt = f"打回意见：{text or '(无文字)'}\n是否附带参考效果图：{'是' if has_ref else '否'}"
    heuristic_reason = (
        f"AI 判别反馈指向 {' / '.join(heuristic)} 环节，已精准隔离其余环节避免重复扣费"
    )
    data, _ = call_llm_json(
        "rework_route",
        system_prompt,
        user_prompt,
        {"targets": heuristic, "reason": heuristic_reason},
    )
    raw_targets = data.get("targets") if isinstance(data, dict) else None
    final_targets: list[Literal["copy", "image", "video"]] = []
    if isinstance(raw_targets, list):
        for t in raw_targets:
            if t in ("copy", "image", "video") and t not in final_targets:
                final_targets.append(t)
    if has_ref and "image" not in final_targets:
        final_targets.append("image")
    if not final_targets:
        final_targets = heuristic
    reason = str((data or {}).get("reason") or heuristic_reason).strip()
    return final_targets, reason


def _rewrite_video_prompt_for_rework(ctx: ProductContext, cleaned_feedback: str) -> str:
    """根据打回意见生成纯净英文首帧图生视频运镜提示词（严禁拼接原始中文投诉）。"""
    base_vp = (
        (ctx.sourcing.video_prompt or "").strip()
        or f"Smooth cinematic commercial product showcase of {ctx.raw_title}, slow camera push-in, soft natural studio light, no text, no distortion"
    )
    if not cleaned_feedback:
        return base_vp

    low = cleaned_feedback.lower()
    is_pure_consistency_note = any(
        k in low for k in ("不一致", "不是一个", "不是同一", "不一样", "不像", "货不对板", "same product", "match")
    ) and not any(
        k in low for k in ("慢", "快", "环绕", "推近", "拉远", "暗", "亮", "暖", "冷", "旋转", "orbit", "zoom", "pan", "slow", "fast", "light")
    )
    if is_pure_consistency_note:
        return base_vp

    all_constraints = " ; ".join(ctx.workflow_memory.review_constraints)
    vis_txt = format_visual_brief_text(ctx.workflow_memory.visual_brief)
    sys_p = (
        "你是跨境电商商业短视频导演（图生视频 I2V 专家）。原视频已绑定商品首帧主图，主体外观严格由首帧控制。"
        "请把审稿人的累计修改要求融合成一条纯净的英文 5 秒运镜提示词，仅描述镜头运动、光线呼吸感与主体自然物理动态，"
        "严禁输出中文、严禁出现 'Reviewer refinement' 等元说明、严禁引入文字水印，返回严格 JSON："
        '{"video_prompt": "英文纯运镜与物理动态提示词"}'
    )
    usr_p = (
        f"商品名称：{ctx.raw_title}\n"
        f"视觉身份证：{vis_txt or '沿用首帧'}\n"
        f"原英文视频提示词：{base_vp}\n"
        f"本轮审稿意见：{cleaned_feedback}"
        + (f"\n累计多轮审稿红线（须全部保留）：{all_constraints}" if all_constraints else "")
    )
    data, _ = call_llm_json("rework_video_prompt", sys_p, usr_p, {"video_prompt": base_vp})
    rewritten = str((data or {}).get("video_prompt") or base_vp).strip()
    if any("\u4e00" <= ch <= "\u9fff" for ch in rewritten) or "reviewer refinement" in rewritten.lower():
        return base_vp
    return rewritten


def run_rework_step(
    ctx: ProductContext,
    feedback_text: str = "",
    reference_image_url: str = "",
    explicit_targets: list[Literal["copy", "image", "video"]] | None = None,
    progress_cb: Callable[[str, str], None] | None = None,
) -> ProductContext:
    """执行审稿打回后的定向返工重跑，累计审稿约束避免遗忘，并在完成后沉淀 L2 店群规则。"""
    if ctx.status == "published":
        raise ValueError("商品已正式上架，请先下架后再发起打回返工")
    cleaned_feedback = (feedback_text or "").strip()
    cleaned_ref = (reference_image_url or "").strip()
    if not cleaned_feedback and not cleaned_ref:
        raise ValueError("请至少填写打回修改意见或提供一张参考效果图")

    ledger = EcomLedger()
    targets, routing_reason = route_rework_intent(cleaned_feedback, cleaned_ref, explicit_targets)
    append_review_constraint(ctx, cleaned_feedback)
    all_constraints_str = "；".join(ctx.workflow_memory.review_constraints)
    vis_brief_str = format_visual_brief_text(ctx.workflow_memory.visual_brief)

    rec = ReworkRecord(
        round_no=len(ctx.rework_history) + 1,
        feedback_text=cleaned_feedback,
        reference_image_url=cleaned_ref,
        routed_targets=targets,
        routing_reason=routing_reason,
        status="running",
    )
    ctx.rework_history.append(rec)
    ctx.status = "reworking"
    ctx.human_error_message = ""
    ledger.save_product(ctx)

    try:
        if "copy" in targets:
            if progress_cb:
                progress_cb("copy", "按打回意见重构 Listing 文案与多语合规检查")
            sys_p = (
                "你是跨境独立站合规与高转化英文文案改写专家。请严格依据审核官的累计修改意见与视觉身份证重构商品文案，"
                "彻底移除任何夸张医疗词汇、绝对化承诺与第三方商标，返回严格 JSON："
                '{"title": "优化后英文标题", "bullet_points": ["4-5条更精准真实的英文卖点"], '
                '"description_html": "包含<h3>与<p>的安全商品详情HTML", "seo_tags": ["5个SEO标签"]}'
            )
            usr_p = (
                f"商品原名：{ctx.raw_title}\n"
                f"视觉身份证：{vis_brief_str or '与主图一致'}\n"
                f"原英文标题：{ctx.listing.title}\n"
                f"原卖点：{ctx.listing.bullet_points}\n"
                f"本轮审核意见：{cleaned_feedback}"
                + (f"\n历史累计约束（不可回退）：{all_constraints_str}" if all_constraints_str else "")
            )
            refined_title = f"Refined {ctx.raw_title[:42]} — Verified Everyday Edition"
            mock_copy = {
                "title": refined_title,
                "bullet_points": [
                    f"Updated per review: focused on practical daily performance ({cleaned_feedback[:48]})",
                    "Whisper-quiet engineering with durable minimalist craftsmanship",
                    "Clean compliant phrasing ready for global direct-to-consumer storefront",
                    "Balanced form factor tailored for modern home and workspace use",
                ],
                "description_html": "<h3>Updated Product Overview</h3><p>Refined specification aligned with editorial review standards.</p>",
                "seo_tags": ctx.listing.seo_tags or ["minimalist", "everyday-essential", "compliant-edition"],
            }
            copy_data, copy_cost = call_llm_json("copy", sys_p, usr_p, mock_copy)
            ctx.listing = ListingCopy(
                title=str(copy_data.get("title") or mock_copy["title"]),
                bullet_points=[str(x) for x in (copy_data.get("bullet_points") or mock_copy["bullet_points"])],
                description_html=str(copy_data.get("description_html") or mock_copy["description_html"]),
                seo_tags=[str(x) for x in (copy_data.get("seo_tags") or mock_copy["seo_tags"])],
            )
            ledger.record_cost(ctx, copy_cost)
            if ctx.localized_listings:
                ctx = run_localize_step(ctx, list(ctx.localized_listings.keys()))

        if "image" in targets:
            if progress_cb:
                progress_cb("image", "按参考图与累计约束定向重绘主图")
            old_img_ids = {a.asset_id for a in ctx.generated_assets if a.asset_type == "image"}
            ref_local = resolve_ref_local_path(cleaned_ref)
            prior_constraints = [c for c in ctx.workflow_memory.review_constraints if c != cleaned_feedback]
            extra_history = f" Keep earlier constraints: {'; '.join(prior_constraints[-2:])}." if prior_constraints else ""
            if ref_local:
                img_prompt = (
                    f"{cleaned_feedback}.{extra_history} Follow the subject shape, camera composition and ambient lighting from the reference image, 8k, no text"
                    if cleaned_feedback
                    else ""
                )
                img_mode: Literal["direct", "append"] = "direct"
            else:
                img_prompt = (f"{cleaned_feedback}{extra_history}" if cleaned_feedback else "") or ctx.sourcing.image_prompt or ctx.raw_title
                img_mode = "append" if cleaned_feedback else "direct"
            prev_img_cnt = len(ctx.generated_assets)
            ctx = run_redraw_step(
                ctx,
                feedback_prompt=img_prompt,
                mode=img_mode,
                count=1,
                reference_image_path=ref_local,
            )
            new_imgs = [a for a in ctx.generated_assets[prev_img_cnt:] if a.asset_type == "image"]
            if new_imgs:
                for asset in ctx.generated_assets:
                    if asset.asset_type == "image" and asset.asset_id in old_img_ids:
                        asset.adopted = False
                for n_img in new_imgs:
                    n_img.adopted = True
                newest_img = new_imgs[-1]
                newest_img.generation_mode = "img2img_ref" if ref_local else "t2i_rework"
                ctx.workflow_memory.anchor_image_asset_id = newest_img.asset_id

        if "video" in targets:
            if progress_cb:
                progress_cb("video", "锁定商品主图为首帧重拍商业短视频")
            old_vid_ids = {a.asset_id for a in ctx.generated_assets if a.asset_type == "video"}
            vid_prompt = _rewrite_video_prompt_for_rework(ctx, cleaned_feedback)
            ctx.sourcing.video_prompt = vid_prompt
            vid_size = ctx.sourcing.video_decision.size if ctx.sourcing.video_decision else None
            # 若本轮未重绘主图且审核官上传了参考图，以参考图为首帧；否则自动锁定当前最新已采纳商品主图
            anchor_ref = resolve_ref_local_path(cleaned_ref) if (cleaned_ref and "image" not in targets) else None
            prev_vid_cnt = len(ctx.generated_assets)
            ctx = run_video_step(
                ctx,
                force=True,
                custom_video_prompt=vid_prompt,
                video_size=vid_size,
                reference_image_path=anchor_ref,
                use_first_frame=True,
                refine_prompt_with_brain=False,
                rework_round_no=rec.round_no,
            )
            new_vids = [a for a in ctx.generated_assets[prev_vid_cnt:] if a.asset_type == "video"]
            if new_vids:
                for asset in ctx.generated_assets:
                    if asset.asset_type == "video" and asset.asset_id in old_vid_ids:
                        asset.adopted = False
                for n_vid in new_vids:
                    n_vid.adopted = True

        ctx.rework_history[-1].status = "completed"
        ctx.rework_history[-1].finished_at = datetime.now().isoformat(timespec="seconds")
        ctx.status = "pending_review"
        ctx.human_error_message = ""
        refresh_product_compliance(ctx)
        record_handoff(
            ctx,
            "review",
            f"第 {rec.round_no} 轮返工完成（{'/'.join(targets)}），累计约束 {len(ctx.workflow_memory.review_constraints)} 条",
        )
        ledger.save_product(ctx)
        if cleaned_feedback:
            try:
                StoreMemoryService().distill_from_feedback(cleaned_feedback, targets)
            except Exception:
                pass
        return ctx
    except VideoTaskPendingError as pend_err:
        ctx.rework_history[-1].status = "running"
        ctx.rework_history[-1].routing_reason = (
            f"云端视频任务正在排队或转存中（task_id={pend_err.task_id}），已保留凭证可零费用取回"
        )
        ctx.status = "pending_review"
        ctx.human_error_message = str(pend_err)
        ledger.save_product(ctx)
        raise
    except Exception as exc:
        ctx.rework_history[-1].status = "failed"
        ctx.rework_history[-1].finished_at = datetime.now().isoformat(timespec="seconds")
        ctx.status = "pending_review"
        ctx.human_error_message = f"返工失败：{exc}"
        ledger.save_product(ctx)
        raise


def suggest_media_prompts(source_input: str) -> dict[str, str]:
    """根据用户输入商品名称，由大模型大脑一键生成英文生图与短视频导演词。"""
    cleaned = source_input.strip()
    if not cleaned:
        raise ValueError("请先输入商品名称")

    system_prompt = (
        "你是跨境电商商业摄影与TVC短视频导演。请为指定商品生成可直接用于AI模型的英文生图词与5秒视频运镜词，返回严格 JSON："
        '{"image_prompt": "英文商业主图摄影级提示词，含主体质感、欧美场景、自然布光、景深、8k，严禁文字logo", '
        '"video_prompt": "英文5秒电影感短视频提示词，含镜头缓慢推进或环绕、光线变化或主体细微物理动态，无文字无畸变"}'
    )
    user_prompt = f"目标商品：{cleaned}"
    mock_fallback = {
        "image_prompt": (
            f"Editorial commercial studio photography of {cleaned}, crafted with refined tactile materials "
            "on a warm minimalist travertine surface in sunlit European interior, soft directional lighting, crisp focus, 8k, no text"
        ),
        "video_prompt": (
            f"Slow cinematic camera push-in and smooth 25-degree orbit around {cleaned}, soft natural morning light gliding "
            "across finely crafted surface details, gentle atmospheric depth, commercial showcase, no text, no watermark"
        ),
    }
    data, _ = call_llm_json("suggest_prompts", system_prompt, user_prompt, mock_fallback)
    return {
        "image_prompt": str(data.get("image_prompt") or mock_fallback["image_prompt"]).strip(),
        "video_prompt": str(data.get("video_prompt") or mock_fallback["video_prompt"]).strip(),
    }


def run_unpublish_step(ctx: ProductContext) -> ProductContext:
    """从独立站前台下架，回到草稿状态并立即对 C 端不可见。"""
    ctx.status = "draft"
    ctx.shopify_storefront_url = ""
    ctx.human_error_message = ""
    EcomLedger().save_product(ctx)
    return ctx
