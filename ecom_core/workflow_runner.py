"""统一工作流执行引擎（V2 原生异步 DAG 驱动，零 Langflow/lfx 运行时反射开销，保留 JSON 画布兼容）。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Callable, Literal

from ecom_core.dag_engine import (
    _DEFAULT_ENDPOINT,
    _DEFAULT_FLOW_FILE,
    _DEFAULT_FLOW_ID,
    compile_flow_bundle,
    load_flow_file_cached,
    run_native_dag,
    run_native_rework,
)
from ecom_core.models import ProductContext


def _parse_iso_utc_ts(raw_dt: Any) -> float:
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
    """仅当外部用户显式安装了 Langflow 且本地存在更新鲜画布库时做只读兼容读取，不强制依赖 lfx。"""
    if os.environ.get("ECOM_ENABLE_LANGFLOW_LIVE", "").strip().lower() not in {"1", "true", "yes"}:
        return None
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
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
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

    bundle = {
        "id": str(row["id"] or _DEFAULT_FLOW_ID),
        "name": str(row["name"] or "跨境电商 AI 全链路工作流"),
        "endpoint_name": str(row["endpoint_name"] or _DEFAULT_ENDPOINT),
        "description": str(row["description"] or ""),
        "data": data_obj,
        "updated_at": str(row["updated_at"] or ""),
        "updated_ts": _parse_iso_utc_ts(row["updated_at"]),
        "source": "langflow_live_db",
        "source_label": "外部画布同步",
    }
    bundle["compiled_nodes"] = compile_flow_bundle(bundle)
    return bundle


def load_active_flow(prefer_live_db: bool = True) -> dict[str, Any]:
    """加载当前生效的画布 DAG：测试覆盖文件 > 本地预置 JSON（带 mtime/size 缓存编译）。"""
    override = (os.environ.get("ECOM_TEST_FLOW_PATH") or "").strip()
    if override and Path(override).is_file():
        return load_flow_file_cached(Path(override), "test_flow_override", "测试隔离画布")

    if not _DEFAULT_FLOW_FILE.exists():
        from scripts.build_default_flow import build_default_flow

        build_default_flow()

    file_bundle = load_flow_file_cached(_DEFAULT_FLOW_FILE, "project_flow_json", "原生异步工作流")
    if not prefer_live_db:
        return file_bundle

    live_bundle = _read_langflow_live_flow()
    if live_bundle and float(live_bundle.get("updated_ts") or 0.0) > float(file_bundle["updated_ts"]) + 1.0:
        return live_bundle
    return file_bundle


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
