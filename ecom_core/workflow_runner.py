"""统一工作流执行引擎：以 Langflow 画布 DAG 为唯一编排真相源并驱动执行。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable

from lfx.graph import Graph
from lfx.processing.process import process_tweaks
from lfx.schema import Data

from ecom_core.models import ProductContext

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_FLOW_FILE = _PROJECT_ROOT / "flows" / "ecom_full_pipeline.json"
_DEFAULT_FLOW_ID = "e0a1f001-0000-4000-8000-000000000001"
_DEFAULT_ENDPOINT = "ecom-full-pipeline"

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


def _run_coro_sync(coro: Any) -> Any:
    """安全同步执行异步协程（兼容已有事件循环的线程场景）。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _parse_iso_utc_ts(raw_dt: Any) -> float:
    """将 Langflow SQLite 中的时间戳统一解析为 UTC Epoch 秒数。"""
    text = str(raw_dt or "").strip()
    if not text:
        return 0.0
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def _read_langflow_live_flow() -> dict[str, Any] | None:
    """尝试只读读取本机 Langflow 实时画布数据库中的电商全链路 Flow。"""
    try:
        from langflow.services.deps import get_settings_service

        db_url = str(get_settings_service().settings.database_url or "")
    except Exception:
        return None

    if not db_url.startswith("sqlite:///"):
        return None
    db_path = Path(db_url[len("sqlite:///") :])
    if not db_path.exists():
        return None

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3.0)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                """
                SELECT id, name, endpoint_name, description, data, updated_at
                FROM flow
                WHERE is_component = 0
                  AND (endpoint_name = ? OR replace(lower(id), '-', '') = ?)
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (_DEFAULT_ENDPOINT, _DEFAULT_FLOW_ID.replace("-", "").lower()),
            ).fetchone()
        finally:
            conn.close()
    except Exception:
        return None

    if not row or not row["data"]:
        return None
    try:
        data_obj = json.loads(row["data"]) if isinstance(row["data"], str) else dict(row["data"])
    except Exception:
        return None
    if not isinstance(data_obj, dict) or not data_obj.get("nodes"):
        return None

    return {
        "id": str(row["id"] or _DEFAULT_FLOW_ID),
        "name": str(row["name"] or "跨境电商 AI 全链路工作流"),
        "endpoint_name": str(row["endpoint_name"] or _DEFAULT_ENDPOINT),
        "description": str(row["description"] or ""),
        "data": data_obj,
        "updated_at": str(row["updated_at"] or ""),
        "updated_ts": _parse_iso_utc_ts(row["updated_at"]),
        "source": "langflow_live_db",
        "source_label": "7860 实时画布",
    }


def _read_project_flow_file(path: Path, source: str, source_label: str) -> dict[str, Any]:
    """读取本地工作流 JSON 文件并补齐元信息。"""
    raw = json.loads(path.read_text(encoding="utf-8"))
    mtime = path.stat().st_mtime
    iso_dt = datetime.fromtimestamp(mtime).isoformat(timespec="seconds")
    return {
        "id": str(raw.get("id") or _DEFAULT_FLOW_ID),
        "name": str(raw.get("name") or "跨境电商 AI 全链路工作流"),
        "endpoint_name": str(raw.get("endpoint_name") or _DEFAULT_ENDPOINT),
        "description": str(raw.get("description") or ""),
        "data": dict(raw.get("data") or {}),
        "updated_at": iso_dt,
        "updated_ts": mtime,
        "source": source,
        "source_label": source_label,
    }


def load_active_flow(prefer_live_db: bool = True) -> dict[str, Any]:
    """加载当前生效的画布 DAG：测试覆盖文件 > 更新时间较新的 7860 实时画布 > 本地预置 JSON。"""
    override = (os.environ.get("ECOM_TEST_FLOW_PATH") or "").strip()
    if override and Path(override).is_file():
        return _read_project_flow_file(Path(override), "test_flow_override", "测试隔离画布")

    if not _DEFAULT_FLOW_FILE.exists():
        from scripts.build_default_flow import build_default_flow

        build_default_flow()

    file_bundle = _read_project_flow_file(_DEFAULT_FLOW_FILE, "project_flow_json", "项目预置画布")
    if not prefer_live_db:
        return file_bundle

    live_bundle = _read_langflow_live_flow()
    if live_bundle and float(live_bundle.get("updated_ts") or 0.0) > float(file_bundle["updated_ts"]) + 1.0:
        return live_bundle
    return file_bundle


def _extract_node_meta(node: dict[str, Any]) -> dict[str, str]:
    """提取画布节点展示与类型标识。"""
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


def _ordered_flow_nodes(flow_data: dict[str, Any]) -> list[dict[str, Any]]:
    """按有向边拓扑排序（辅以 X 坐标）列出画布节点执行顺序。"""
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


def inspect_active_flow(prefer_live_db: bool = True) -> dict[str, Any]:
    """返回当前生效画布拓扑与节点列表，供前端轨道实时渲染与系统观测使用。"""
    bundle = load_active_flow(prefer_live_db=prefer_live_db)
    data = bundle.get("data") or {}
    ordered_nodes = [_extract_node_meta(n) for n in _ordered_flow_nodes(data)]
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


def _apply_tweaks_by_component(
    flow_data: dict[str, Any],
    tweaks_by_component: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """按组件类型匹配真实画布节点 ID（兼容随机后缀）并注入参数到 lfx payload。"""
    cloned = deepcopy(flow_data)
    if not tweaks_by_component:
        return cloned

    concrete_tweaks: dict[str, dict[str, Any]] = {}
    for node in cloned.get("nodes") or []:
        meta = _extract_node_meta(node)
        nid = meta["id"]
        matched_params: dict[str, Any] = {}
        for comp_key, params in tweaks_by_component.items():
            aliases = _COMPONENT_ALIASES.get(comp_key, {comp_key})
            if meta["prefix"] in aliases or meta["component_type"] in aliases or nid in aliases:
                matched_params.update(params)

        if matched_params:
            concrete_tweaks[nid] = matched_params
            tmpl = (((node.get("data") or {}).get("node") or {}).get("template") or {})
            if isinstance(tmpl, dict):
                for k, v in matched_params.items():
                    if k in tmpl and isinstance(tmpl[k], dict):
                        tmpl[k]["value"] = v

    if concrete_tweaks:
        cloned = process_tweaks(cloned, concrete_tweaks)
    return cloned


def _extract_vertex_output_dict(vertex: Any) -> dict[str, Any]:
    """从 lfx 执行完毕的 Vertex 中提取首个包含 Data/dict 的业务输出字典。"""
    results = getattr(vertex, "results", None)
    if isinstance(results, dict):
        for val in results.values():
            if hasattr(val, "data") and isinstance(val.data, dict):
                return dict(val.data)
            if isinstance(val, dict):
                return dict(val)
    br = getattr(vertex, "built_result", None)
    if hasattr(br, "data") and isinstance(br.data, dict):
        return dict(br.data)
    if isinstance(br, dict):
        return dict(br)
    return {}


async def _execute_graph_async(
    graph: Graph,
    on_vertex_done: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """异步驱动 lfx.graph.Graph 拓扑执行并实时回传每个完成节点信息。"""
    executed: list[dict[str, Any]] = []
    final_ctx: dict[str, Any] = {}
    t_prev = time.perf_counter()

    async for step in graph.async_start(inputs={}, reset_output_values=True):
        if not hasattr(step, "vertex"):
            continue
        v = step.vertex
        now = time.perf_counter()
        elapsed_ms = max(1, int((now - t_prev) * 1000))
        t_prev = now

        comp = getattr(v, "custom_component", None)
        status_text = str(getattr(comp, "status", "") or "")
        out_dict = _extract_vertex_output_dict(v)
        if out_dict and out_dict.get("product_id"):
            final_ctx = out_dict

        vid = str(getattr(v, "id", ""))
        info = {
            "vertex_id": vid,
            "prefix": vid.split("-")[0] if "-" in vid else vid,
            "component_type": str(getattr(v, "vertex_type", "") or ""),
            "display_name": str(getattr(v, "display_name", "") or vid),
            "status_text": status_text,
            "elapsed_ms": elapsed_ms,
            "output_data": out_dict,
        }
        executed.append(info)
        if on_vertex_done:
            on_vertex_done(info)

    return executed, final_ctx


def run_workflow_dag(
    tweaks_by_component: dict[str, dict[str, Any]],
    *,
    flow_bundle: dict[str, Any] | None = None,
    on_vertex_done: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """以当前生效 Langflow 画布 DAG 为引擎完整执行业务工作流。"""
    bundle = flow_bundle or load_active_flow()
    tweaked_data = _apply_tweaks_by_component(bundle["data"], tweaks_by_component)
    graph = Graph.from_payload(
        {"data": tweaked_data},
        flow_id=bundle.get("id"),
        flow_name=bundle.get("name"),
    )
    executed, final_ctx = _run_coro_sync(_execute_graph_async(graph, on_vertex_done=on_vertex_done))
    return {
        "flow_id": bundle.get("id"),
        "flow_name": bundle.get("name"),
        "flow_source": bundle.get("source"),
        "flow_source_label": bundle.get("source_label"),
        "executed_nodes": executed,
        "final_context_data": final_ctx,
    }


def run_rework_via_workflow(
    product_ctx: ProductContext,
    *,
    feedback_text: str = "",
    reference_image_url: str = "",
    targets: list[str] | None = None,
    on_vertex_done: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """通过 lfx.graph.Graph 图引擎执行画布中的 EcomReviewRework 节点完成审核打回返工。"""
    from custom_components.ecommerce.review_rework_node import EcomReviewReworkComponent

    bundle = load_active_flow()
    target_val = ",".join(targets) if targets else "auto"
    rw_node = EcomReviewReworkComponent().set(
        in_product_ctx=Data(data=product_ctx.model_dump()),
        review_action="rework",
        feedback_text=feedback_text,
        reference_image=reference_image_url,
        rework_target=target_val,
    )
    graph = Graph(start=rw_node, end=rw_node)
    executed, final_ctx = _run_coro_sync(_execute_graph_async(graph, on_vertex_done=on_vertex_done))
    return {
        "flow_id": bundle.get("id"),
        "flow_name": bundle.get("name"),
        "flow_source": bundle.get("source"),
        "flow_source_label": bundle.get("source_label"),
        "executed_nodes": executed,
        "final_context_data": final_ctx,
    }
