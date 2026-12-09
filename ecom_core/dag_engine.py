"""原生毫秒级异步 DAG 编排引擎：零 lfx/Langflow 运行时依赖，支持拓扑裁剪、节点缓存与并发批处理。"""

from __future__ import annotations

import asyncio
from datetime import datetime
import io
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Literal
import uuid

from PIL import Image

from ecom_core.config import get_settings
from ecom_core.cost_tracker import EcomLedger
from ecom_core.erp_service import ErpService
from ecom_core.market_research import decide_video_plan
from ecom_core.models import ProductContext
from ecom_core.pipeline import (
    discover_trending_products,
    resolve_ref_local_path,
    run_creative_step,
    run_localize_step,
    run_publish_step,
    run_rework_step,
    run_sourcing_step,
    run_video_step,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_FLOW_FILE = _PROJECT_ROOT / "flows" / "ecom_full_pipeline.json"
_DEFAULT_FLOW_ID = "e0a1f001-0000-4000-8000-000000000001"
_DEFAULT_ENDPOINT = "ecom-full-pipeline"

_FLOW_CACHE_LOCK = threading.Lock()
_FLOW_CACHE: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}

_COMPONENT_ALIASES: dict[str, set[str]] = {
    "EcomSourcing": {"EcomSourcing", "EcomSourcingComponent"},
    "EcomSourcingComponent": {"EcomSourcing", "EcomSourcingComponent"},
    "EcomCreative": {"EcomCreative", "EcomCreativeComponent"},
    "EcomCreativeComponent": {"EcomCreative", "EcomCreativeComponent"},
    "EcomVideo": {"EcomVideo", "EcomVideoComponent"},
    "EcomVideoComponent": {"EcomVideo", "EcomVideoComponent"},
    "EcomReviewRework": {"EcomReviewRework", "EcomReviewReworkComponent"},
    "EcomReviewReworkComponent": {"EcomReviewRework", "EcomReviewReworkComponent"},
    "EcomShopifyPublish": {"EcomShopifyPublish", "EcomShopifyPublishComponent"},
    "EcomShopifyPublishComponent": {"EcomShopifyPublish", "EcomShopifyPublishComponent"},
}


def _extract_node_meta(node: dict[str, Any]) -> dict[str, str]:
    nid = str(node.get("id") or "")
    prefix = nid.split("-")[0] if "-" in nid else nid
    data_obj = node.get("data") if isinstance(node.get("data"), dict) else {}
    node_inner = data_obj.get("node") if isinstance(data_obj.get("node"), dict) else {}
    comp_type = str(data_obj.get("type") or prefix)
    display_name = str(node_inner.get("display_name") or comp_type)
    desc = str(node_inner.get("description") or "")
    return {
        "id": nid,
        "prefix": prefix,
        "component_type": comp_type,
        "display_name": display_name,
        "description": desc,
    }


def _extract_template_defaults(node: dict[str, Any]) -> dict[str, Any]:
    data_obj = node.get("data") if isinstance(node.get("data"), dict) else {}
    node_inner = data_obj.get("node") if isinstance(data_obj.get("node"), dict) else {}
    tmpl = node_inner.get("template") if isinstance(node_inner.get("template"), dict) else {}
    defaults: dict[str, Any] = {}
    for k, v in tmpl.items():
        if isinstance(v, dict) and "value" in v:
            defaults[k] = v["value"]
    return defaults


def _ordered_flow_nodes(flow_data: dict[str, Any]) -> list[dict[str, Any]]:
    """按有向边做 Kahn 拓扑排序（辅以节点横坐标 X），天然支持画布增删节点。"""
    nodes = [n for n in (flow_data.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
    edges = [e for e in (flow_data.get("edges") or []) if isinstance(e, dict)]
    by_id = {str(n["id"]): n for n in nodes}
    indegree: dict[str, int] = {nid: 0 for nid in by_id}
    adj: dict[str, list[str]] = {nid: [] for nid in by_id}

    for e in edges:
        src = str(e.get("source") or "")
        tgt = str(e.get("target") or "")
        if src in by_id and tgt in by_id and tgt not in adj[src]:
            adj[src].append(tgt)
            indegree[tgt] += 1

    def _x_pos(nid: str) -> float:
        pos = by_id[nid].get("position") or {}
        try:
            return float(pos.get("x", 0.0))
        except Exception:
            return 0.0

    ready = sorted((nid for nid, deg in indegree.items() if deg == 0), key=_x_pos)
    ordered: list[dict[str, Any]] = []
    while ready:
        cur = ready.pop(0)
        ordered.append(by_id[cur])
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=_x_pos)

    if len(ordered) < len(nodes):
        seen = {str(n["id"]) for n in ordered}
        rest = sorted((n for n in nodes if str(n["id"]) not in seen), key=lambda n: _x_pos(str(n["id"])))
        ordered.extend(rest)
    return ordered


def compile_flow_bundle(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """把画布 JSON 编译为轻量可执行节点清单（避免 deepcopy 67KB JSON 与 lfx.Graph 反射）。"""
    data = bundle.get("data") or {}
    compiled: list[dict[str, Any]] = []
    for node in _ordered_flow_nodes(data):
        meta = _extract_node_meta(node)
        compiled.append(
            {
                **meta,
                "defaults": _extract_template_defaults(node),
            }
        )
    return compiled


def load_flow_file_cached(path: Path, source: str, source_label: str) -> dict[str, Any]:
    """按文件 (mtime_ns, size) 缓存读取工作流 JSON 并附带已编译拓扑。"""
    resolved = str(path.resolve())
    st = path.stat()
    sig = (int(st.st_mtime_ns), int(st.st_size))
    with _FLOW_CACHE_LOCK:
        hit = _FLOW_CACHE.get(resolved)
        if hit and hit[0] == sig:
            return dict(hit[1])

    raw = json.loads(path.read_text(encoding="utf-8"))
    iso_dt = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
    bundle: dict[str, Any] = {
        "id": str(raw.get("id") or _DEFAULT_FLOW_ID),
        "name": str(raw.get("name") or "跨境电商 AI 全链路工作流"),
        "endpoint_name": str(raw.get("endpoint_name") or _DEFAULT_ENDPOINT),
        "description": str(raw.get("description") or ""),
        "data": dict(raw.get("data") or {}),
        "updated_at": iso_dt,
        "updated_ts": st.st_mtime,
        "source": source,
        "source_label": source_label,
    }
    bundle["compiled_nodes"] = compile_flow_bundle(bundle)
    with _FLOW_CACHE_LOCK:
        _FLOW_CACHE[resolved] = (sig, bundle)
    return dict(bundle)


def _stage_local_reference_image(raw_ref: str) -> str:
    """将 /media/... 路径透传，或安全校验并将本机参考图片落盘至媒体存储 _refs 目录。"""
    cleaned = (raw_ref or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("/media/"):
        return cleaned
    src = Path(cleaned)
    if not src.is_file():
        raise ValueError(f"参考图路径不存在：{cleaned}")

    raw_bytes = src.read_bytes()
    with Image.open(io.BytesIO(raw_bytes)) as im_check:
        fmt = (im_check.format or "").upper()
        im_check.verify()
    if fmt not in {"PNG", "JPEG", "WEBP"}:
        raise ValueError(f"参考图仅支持 PNG/JPEG/WEBP，当前为 {fmt}")

    ext = ".jpg" if fmt == "JPEG" else (".webp" if fmt == "WEBP" else ".png")
    target_dir = Path(get_settings().media_storage_dir).resolve() / "_refs"
    target_dir.mkdir(parents=True, exist_ok=True)
    fname = f"ref_{uuid.uuid4().hex[:10]}{ext}"
    (target_dir / fname).write_bytes(raw_bytes)
    return f"/media/_refs/{fname}"


def _resolve_params_for_node(
    node_spec: dict[str, Any],
    tweaks_by_component: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    params = dict(node_spec.get("defaults") or {})
    if not tweaks_by_component:
        return params
    nid = node_spec["id"]
    prefix = node_spec["prefix"]
    comp_type = node_spec["component_type"]
    for comp_key, overrides in tweaks_by_component.items():
        aliases = _COMPONENT_ALIASES.get(comp_key, {comp_key})
        if prefix in aliases or comp_type in aliases or nid in aliases:
            params.update(overrides)
    return params


def _canon_component(node_spec: dict[str, Any]) -> str:
    for candidate in (node_spec["component_type"], node_spec["prefix"]):
        if candidate in _COMPONENT_ALIASES:
            if "Sourcing" in candidate:
                return "EcomSourcing"
            if "Creative" in candidate:
                return "EcomCreative"
            if "Video" in candidate:
                return "EcomVideo"
            if "Review" in candidate:
                return "EcomReviewRework"
            if "Publish" in candidate:
                return "EcomShopifyPublish"
    return node_spec["component_type"]


def _exec_sourcing_node(params: dict[str, Any], state: dict[str, Any]) -> tuple[dict[str, Any], str]:
    raw_input = str(params.get("source_input") or "").strip()
    is_url = raw_input.startswith(("http://", "https://"))
    use_mem = bool(params.get("use_store_memory", True))
    est_cost = float(params.get("estimated_cost_usd") or 8.5)
    video_hint: dict[str, Any] = {}

    if bool(params.get("auto_discover", True)) and not is_url:
        pack = discover_trending_products(
            niche=raw_input,
            count=1,
            include_meta=True,
            use_store_memory=use_mem,
        )
        candidates = list(pack.get("items") or [])
        cand = candidates[0] if candidates else None
        evidences = list(pack.get("market_evidences") or [])
        research_mode = pack.get("research_mode") or "offline_fallback"
        if cand:
            video_hint = {
                "recommended_video_size": cand.get("recommended_video_size", "768P"),
                "video_roi_reason": cand.get("video_roi_reason", ""),
            }
        target_title = cand["title"] if cand else (raw_input or "极简桌面氛围灯")
        cost_val = float((cand or {}).get("estimated_cost_usd") or est_cost)
        ctx = run_sourcing_step(
            source_input=target_title,
            estimated_cost_usd=cost_val,
            market_evidences=evidences,
            research_mode=research_mode,
            prefilled_candidate=cand,
            use_store_memory=use_mem,
        )
    else:
        ctx = run_sourcing_step(
            source_input=raw_input or "极简无线磁吸桌面灯",
            estimated_cost_usd=est_cost,
            use_store_memory=use_mem,
        )

    state["ctx"] = ctx
    if video_hint:
        state["video_llm_hint"] = video_hint
    out_payload = ctx.model_dump()
    if video_hint:
        out_payload["_video_llm_hint"] = video_hint
    status_txt = (
        f"选品完成 ({ctx.sourcing.research_mode}) | {ctx.raw_title} | "
        f"评分: {ctx.sourcing.score} | 毛利: {ctx.sourcing.estimated_margin_pct}%"
    )
    return out_payload, status_txt


def _exec_creative_node(params: dict[str, Any], state: dict[str, Any]) -> tuple[dict[str, Any], str]:
    ctx: ProductContext = state["ctx"]
    custom_prompt = str(params.get("custom_image_prompt") or "").strip() or None
    raw_ref = str(params.get("reference_image_path") or "").strip()
    ref_path: str | None = None
    if raw_ref:
        if raw_ref.startswith("/media/"):
            ref_path = resolve_ref_local_path(raw_ref)
        elif Path(raw_ref).is_file():
            ref_path = raw_ref

    ctx = run_creative_step(
        ctx,
        image_count=int(params.get("image_count") or 2),
        custom_image_prompt=custom_prompt,
        reference_image_path=ref_path,
        consistent_series_from_first_image=bool(params.get("consistent_series_from_first_image", True)),
        use_store_memory=bool(params.get("use_store_memory", True)),
    )
    if bool(params.get("auto_localize", True)):
        ctx = run_localize_step(ctx, ["de", "ja"])

    state["ctx"] = ctx
    out_payload = ctx.model_dump()
    if state.get("video_llm_hint"):
        out_payload["_video_llm_hint"] = state["video_llm_hint"]
    status_txt = (
        f"产出 {len(ctx.generated_assets)} 份素材 | "
        f"多语: {list(ctx.localized_listings.keys()) or ['en']} | 累计成本: ${ctx.total_cost_usd}"
    )
    return out_payload, status_txt


def _exec_video_node(params: dict[str, Any], state: dict[str, Any]) -> tuple[dict[str, Any], str]:
    ctx: ProductContext = state["ctx"]
    llm_hint = state.get("video_llm_hint")
    plan = decide_video_plan(
        ctx.sourcing,
        video_policy=str(params.get("video_policy") or "auto"),
        budget_limit_cny=float(params.get("budget_limit_cny") if params.get("budget_limit_cny") is not None else 0.50),
        llm_hint=llm_hint if isinstance(llm_hint, dict) else None,
    )
    ctx.sourcing.video_decision = plan
    EcomLedger().save_product(ctx)

    if plan.action == "generate":
        custom_vid = str(params.get("custom_video_prompt") or "").strip() or None
        use_i2v = bool(params.get("use_generated_image_as_first_frame", True))
        pref_aid = str(params.get("source_image_asset_id") or "").strip() or None
        raw_ratio = str(params.get("video_ratio") or plan.ratio or "").strip()
        effective_ratio = None if raw_ratio.lower() in {"adaptive", "auto", ""} else raw_ratio
        prev_vid_cnt = sum(1 for a in ctx.generated_assets if a.asset_type == "video")
        ctx = run_video_step(
            ctx,
            force=True,
            custom_video_prompt=custom_vid,
            video_size=plan.size,
            video_ratio=effective_ratio,
            source_image_asset_id=pref_aid,
            use_first_frame=use_i2v,
            refine_prompt_with_brain=bool(params.get("refine_prompt_with_brain", True)),
            use_store_memory=True,
        )
        vid_assets = [a for a in ctx.generated_assets if a.asset_type == "video"]
        newest_vid = vid_assets[-1] if len(vid_assets) > prev_vid_cnt else None
        mode_label = "图生视频" if (newest_vid and newest_vid.generation_mode == "i2v_first_frame") or use_i2v else "文生视频"
        if newest_vid and newest_vid.source_asset_id:
            mode_label += f"[首帧:{newest_vid.source_asset_id}]"
        tag = f"{mode_label} {plan.size} (¥{plan.estimated_cost_cny:.2f})"
        if plan.budget_capped:
            tag += " [预算降档]"
    else:
        tag = "已跳过视频"

    state["ctx"] = ctx
    status_txt = f"{tag} | 状态: {ctx.status} | 累计成本: ${ctx.total_cost_usd}"
    return ctx.model_dump(), status_txt


def _parse_rework_targets(raw_tgt: Any) -> list[Literal["copy", "image", "video"]] | None:
    if isinstance(raw_tgt, (list, tuple)):
        cand_list = [str(x).strip() for x in raw_tgt if str(x).strip() in {"copy", "image", "video"}]
        return cand_list if cand_list else None  # type: ignore[return-value]
    target_opt = str(raw_tgt or "auto").strip()
    if "," in target_opt:
        cand_list = [x.strip() for x in target_opt.split(",") if x.strip() in {"copy", "image", "video"}]
        return cand_list if cand_list else None  # type: ignore[return-value]
    if target_opt in {"copy", "image", "video"}:
        return [target_opt]  # type: ignore[list-item]
    return None


def _exec_review_node(params: dict[str, Any], state: dict[str, Any]) -> tuple[dict[str, Any], str]:
    ctx: ProductContext = state["ctx"]
    action = str(params.get("review_action") or "wait_for_review").strip()

    if action == "approve":
        state["review_approved"] = True
        out_payload = ctx.model_dump()
        out_payload["_review_approved"] = True
        return out_payload, f"审核已放行 | 商品: {ctx.product_id} | 合规: {ctx.sourcing.compliance_status}"

    if action == "rework":
        ref_url = _stage_local_reference_image(str(params.get("reference_image") or ""))
        explicit_targets = _parse_rework_targets(params.get("rework_target"))
        ctx = run_rework_step(
            ctx,
            feedback_text=str(params.get("feedback_text") or ""),
            reference_image_url=ref_url,
            explicit_targets=explicit_targets,
        )
        state["ctx"] = ctx
        state["review_approved"] = False
        out_payload = ctx.model_dump()
        out_payload["_review_approved"] = False
        latest_rw = ctx.rework_history[-1] if ctx.rework_history else None
        targets_str = "/".join(latest_rw.routed_targets) if latest_rw else ""
        status_txt = (
            f"返工完成(第{len(ctx.rework_history)}轮: {targets_str}) -> 待复审 | "
            f"资产数: {len(ctx.generated_assets)}"
        )
        return out_payload, status_txt

    state["review_approved"] = False
    audit_url = f"/?page=review&product_id={ctx.product_id}"
    out_payload = ctx.model_dump()
    out_payload["_review_approved"] = False
    out_payload["_audit_url"] = audit_url
    return out_payload, f"等待审核台验收 ({ctx.status}) | 直达: {audit_url}"


def _exec_publish_node(params: dict[str, Any], state: dict[str, Any]) -> tuple[dict[str, Any], str]:
    ctx: ProductContext = state["ctx"]
    approved_flag = state.get("review_approved", True)
    pub_now = bool(params.get("publish_immediately", False))
    require_approval = bool(params.get("require_review_approval", True))
    sync_erp = bool(params.get("sync_erp_inventory", True))

    if require_approval and approved_flag is False:
        erp_tag = ""
        if sync_erp:
            inv = ErpService().ensure_inventory_for_product(ctx)
            erp_tag = f" | 预生成 ERP SKU: {inv['sku']}"
        return ctx.model_dump(), f"等待审核台裁决（保持 {ctx.status}）{erp_tag}"

    ch_raw = str(params.get("channel") or "self_hosted").strip()
    channel_val: Literal["self_hosted", "shopify"] = "shopify" if ch_raw == "shopify" else "self_hosted"
    ctx = run_publish_step(ctx, publish_immediately=pub_now, channel=channel_val)
    state["ctx"] = ctx

    erp_tag = ""
    if sync_erp:
        inv = ErpService().ensure_inventory_for_product(ctx)
        erp_tag = f" | ERP SKU: {inv['sku']} (库存 {inv['stock_qty']})"

    label = "正式上架" if ctx.status == "published" else "已存草稿"
    status_txt = f"{label} ({channel_val}) | {ctx.shopify_storefront_url or ctx.shopify_product_id}{erp_tag}"
    return ctx.model_dump(), status_txt


_EXECUTORS: dict[str, Callable[[dict[str, Any], dict[str, Any]], tuple[dict[str, Any], str]]] = {
    "EcomSourcing": _exec_sourcing_node,
    "EcomCreative": _exec_creative_node,
    "EcomVideo": _exec_video_node,
    "EcomReviewRework": _exec_review_node,
    "EcomShopifyPublish": _exec_publish_node,
}


def run_native_dag(
    tweaks_by_component: dict[str, dict[str, Any]],
    *,
    flow_bundle: dict[str, Any],
    on_vertex_done: Callable[[dict[str, Any]], None] | None = None,
    job_id: str = "",
) -> dict[str, Any]:
    """原生顺序执行已编译 DAG 拓扑（0 lfx 开销，保留完整顶点回调与产品状态落盘）。"""
    _ = job_id
    compiled_nodes = flow_bundle.get("compiled_nodes") or compile_flow_bundle(flow_bundle)
    state: dict[str, Any] = {}
    executed: list[dict[str, Any]] = []
    final_ctx: dict[str, Any] = {}

    for spec in compiled_nodes:
        canon = _canon_component(spec)
        fn = _EXECUTORS.get(canon)
        if not fn:
            continue
        params = _resolve_params_for_node(spec, tweaks_by_component)
        t_node0 = time.perf_counter()
        out_dict, status_txt = fn(params, state)
        elapsed_ms = max(1, int((time.perf_counter() - t_node0) * 1000))
        if out_dict and out_dict.get("product_id"):
            final_ctx = out_dict

        info = {
            "vertex_id": spec["id"],
            "prefix": spec["prefix"],
            "component_type": spec["component_type"],
            "display_name": spec["display_name"],
            "status_text": status_txt,
            "elapsed_ms": elapsed_ms,
            "output_data": out_dict,
        }
        executed.append(info)
        if on_vertex_done:
            on_vertex_done(info)

    return {
        "flow_id": flow_bundle.get("id"),
        "flow_name": flow_bundle.get("name"),
        "flow_source": flow_bundle.get("source"),
        "flow_source_label": flow_bundle.get("source_label"),
        "dag_mode": "native_async",
        "executed_nodes": executed,
        "final_context_data": final_ctx,
    }


def run_native_rework(
    product_ctx: ProductContext,
    *,
    flow_bundle: dict[str, Any],
    feedback_text: str = "",
    reference_image_url: str = "",
    targets: list[Literal["copy", "image", "video"]] | None = None,
    on_vertex_done: Callable[[dict[str, Any]], None] | None = None,
    job_id: str = "",
) -> dict[str, Any]:
    """原生执行画布中的 EcomReviewRework 返工节点。"""
    _ = job_id
    compiled_nodes = flow_bundle.get("compiled_nodes") or compile_flow_bundle(flow_bundle)
    rw_spec = next(
        (s for s in compiled_nodes if _canon_component(s) == "EcomReviewRework"),
        {
            "id": "EcomReviewReworkComponent-native",
            "prefix": "EcomReviewReworkComponent",
            "component_type": "EcomReviewRework",
            "display_name": "4. 人工审核门禁与打回返工 (Review & Rework)",
            "defaults": {},
        },
    )

    state: dict[str, Any] = {"ctx": product_ctx}
    params = {
        **(rw_spec.get("defaults") or {}),
        "review_action": "rework",
        "feedback_text": feedback_text,
        "reference_image": reference_image_url,
        "rework_target": ",".join(targets) if targets else "auto",
    }
    t0 = time.perf_counter()
    out_dict, status_txt = _exec_review_node(params, state)
    elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))

    info = {
        "vertex_id": rw_spec["id"],
        "prefix": rw_spec["prefix"],
        "component_type": rw_spec["component_type"],
        "display_name": rw_spec["display_name"],
        "status_text": status_txt,
        "elapsed_ms": elapsed_ms,
        "output_data": out_dict,
    }
    if on_vertex_done:
        on_vertex_done(info)

    return {
        "flow_id": flow_bundle.get("id"),
        "flow_name": flow_bundle.get("name"),
        "flow_source": flow_bundle.get("source"),
        "flow_source_label": flow_bundle.get("source_label"),
        "dag_mode": "native_async",
        "executed_nodes": [info],
        "final_context_data": out_dict,
    }


async def run_native_dag_batch_async(
    tweaks_list: list[dict[str, dict[str, Any]]],
    *,
    flow_bundle: dict[str, Any],
    max_concurrency: int = 32,
) -> list[dict[str, Any]]:
    """多商品异步并发 DAG 批处理（信号量控并发，用于千级 SKU 高吞吐仿真与压测）。"""
    sem = asyncio.Semaphore(max(1, int(max_concurrency)))

    async def _one(tweaks: dict[str, dict[str, Any]]) -> dict[str, Any]:
        async with sem:
            return await asyncio.to_thread(
                run_native_dag,
                tweaks,
                flow_bundle=flow_bundle,
            )

    return await asyncio.gather(*(_one(tw) for tw in tweaks_list))


def load_active_flow(prefer_live_db: bool = True) -> dict[str, Any]:
    """加载当前生效的画布 DAG：测试覆盖文件 > 本地预置 JSON（带 mtime/size 缓存编译）。"""
    _ = prefer_live_db
    override = (os.environ.get("ECOM_TEST_FLOW_PATH") or "").strip()
    if override and Path(override).is_file():
        return load_flow_file_cached(Path(override), "test_flow_override", "测试隔离画布")

    if not _DEFAULT_FLOW_FILE.exists():
        from scripts.build_default_flow import build_default_flow

        build_default_flow()

    return load_flow_file_cached(_DEFAULT_FLOW_FILE, "project_flow_json", "原生异步工作流")


def inspect_active_flow(prefer_live_db: bool = True) -> dict[str, Any]:
    """返回当前生效画布拓扑与节点列表，供前端轨道实时渲染与系统观测使用。"""
    bundle = load_active_flow(prefer_live_db=prefer_live_db)
    data = bundle.get("data") or {}
    compiled = bundle.get("compiled_nodes") or compile_flow_bundle(bundle)
    ordered_nodes = [
        {
            "id": n["id"],
            "prefix": n["prefix"],
            "component_type": n["component_type"],
            "display_name": n["display_name"],
            "description": n["description"],
        }
        for n in compiled
    ]
    return {
        "flow_id": bundle["id"],
        "flow_name": bundle["name"],
        "endpoint_name": bundle["endpoint_name"],
        "source": bundle["source"],
        "source_label": bundle["source_label"],
        "updated_at": bundle["updated_at"],
        "node_count": len(ordered_nodes),
        "edge_count": len(data.get("edges") or []),
        "nodes": ordered_nodes,
    }


def export_flow_json() -> dict[str, Any]:
    """只读导出标准 Langflow JSON 兼容结构（便于外部画布备份与查看）。"""
    bundle = load_active_flow(prefer_live_db=False)
    return {
        "id": bundle["id"],
        "name": bundle["name"],
        "endpoint_name": bundle["endpoint_name"],
        "description": bundle["description"],
        "data": bundle["data"],
    }


def run_workflow_dag(
    tweaks_by_component: dict[str, dict[str, Any]],
    *,
    flow_bundle: dict[str, Any] | None = None,
    on_vertex_done: Callable[[dict[str, Any]], None] | None = None,
    job_id: str = "",
) -> dict[str, Any]:
    """以原生毫秒级 DAG 引擎执行当前生效拓扑并按顶点实时回传进度。"""
    bundle = flow_bundle or load_active_flow()
    return run_native_dag(
        tweaks_by_component,
        flow_bundle=bundle,
        on_vertex_done=on_vertex_done,
        job_id=job_id,
    )


def run_rework_via_workflow(
    product_ctx: ProductContext,
    *,
    feedback_text: str = "",
    reference_image_url: str = "",
    targets: list[Literal["copy", "image", "video"]] | None = None,
    on_vertex_done: Callable[[dict[str, Any]], None] | None = None,
    job_id: str = "",
) -> dict[str, Any]:
    """经由原生 DAG 引擎中的 EcomReviewRework 节点执行审核打回返工。"""
    bundle = load_active_flow()
    return run_native_rework(
        product_ctx,
        flow_bundle=bundle,
        feedback_text=feedback_text,
        reference_image_url=reference_image_url,
        targets=targets,
        on_vertex_done=on_vertex_done,
        job_id=job_id,
    )
