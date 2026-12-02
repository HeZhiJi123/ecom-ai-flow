"""构建开箱即用的 4 节点跨境电商全链路 Langflow 预置工作流 JSON。"""

import json
from pathlib import Path
from typing import Any

from lfx.graph import Graph

from custom_components.ecommerce.creative_node import EcomCreativeComponent
from custom_components.ecommerce.shopify_publish_node import EcomShopifyPublishComponent
from custom_components.ecommerce.sourcing_node import EcomSourcingComponent
from custom_components.ecommerce.video_node import EcomVideoComponent

DEFAULT_FLOW_ID = "e0a1f001-0000-4000-8000-000000000001"
DEFAULT_ENDPOINT_NAME = "ecom-full-pipeline"

_NODE_POSITIONS = {
    "EcomSourcingComponent": {"x": 80, "y": 220},
    "EcomCreativeComponent": {"x": 540, "y": 220},
    "EcomVideoComponent": {"x": 1000, "y": 220},
    "EcomShopifyPublishComponent": {"x": 1460, "y": 220},
}


def _escape_handle(obj: dict[str, Any], *, compact: bool = False) -> str:
    """将句柄 JSON 转为 Langflow 前端 React Flow 约定的 œ 转义字符串。"""
    kwargs: dict[str, Any] = {"ensure_ascii": False}
    if compact:
        kwargs["separators"] = (",", ":")
    return json.dumps(obj, **kwargs).replace('"', "œ")


def build_default_flow() -> Path:
    """生成并保存预置 4 节点全链路工作流至 flows/ecom_full_pipeline.json。"""
    project_root = Path(__file__).resolve().parent.parent
    flows_dir = project_root / "flows"
    flows_dir.mkdir(parents=True, exist_ok=True)
    out_path = flows_dir / "ecom_full_pipeline.json"

    n1 = EcomSourcingComponent()
    n2 = EcomCreativeComponent().set(in_product_ctx=n1.run_node)
    n3 = EcomVideoComponent().set(in_product_ctx=n2.run_node)
    n4 = EcomShopifyPublishComponent().set(in_product_ctx=n3.run_node)

    flow = Graph(start=n1, end=n4).dump(
        name="跨境电商 AI 全链路工作流",
        description="选品评估 -> 英文文案与场景生图 -> 短视频 -> Shopify 上架",
    )

    flow["id"] = DEFAULT_FLOW_ID
    flow["endpoint_name"] = DEFAULT_ENDPOINT_NAME
    flow["is_component"] = False

    # 补齐 React Flow 节点渲染坐标与属性，防止画布节点重叠
    for idx, node in enumerate(flow["data"]["nodes"]):
        node_id = node.get("id", "")
        prefix = node_id.split("-")[0]
        pos = dict(_NODE_POSITIONS.get(prefix, {"x": 80 + idx * 460, "y": 220}))
        node["type"] = "genericNode"
        node["position"] = pos
        node["positionAbsolute"] = dict(pos)
        node["selected"] = False
        node["dragging"] = False
        node["measured"] = {"width": 320, "height": 380}

    # 补齐 React Flow 连线所需的转义 sourceHandle / targetHandle / id
    for edge in flow["data"]["edges"]:
        src_handle = edge["data"]["sourceHandle"]
        tgt_handle = edge["data"]["targetHandle"]
        edge["sourceHandle"] = _escape_handle(src_handle, compact=False)
        edge["targetHandle"] = _escape_handle(tgt_handle, compact=False)
        edge["id"] = (
            f"reactflow__edge-{edge['source']}{_escape_handle(src_handle, compact=True)}"
            f"-{edge['target']}{_escape_handle(tgt_handle, compact=True)}"
        )
        edge["animated"] = False
        edge["selected"] = False
        edge["className"] = ""

    flow["data"]["viewport"] = {"x": 40, "y": 60, "zoom": 0.78}

    out_path.write_text(json.dumps(flow, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


if __name__ == "__main__":
    path = build_default_flow()
    print(f"BUILT_FLOW: {path}")
