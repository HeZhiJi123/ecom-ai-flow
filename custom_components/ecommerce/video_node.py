"""Langflow 节点 3：AI 图生视频（支持开关跳过）与人工审核卡点说明。"""

from langflow.custom import Component
from langflow.io import DataInput, Output
from langflow.schema import Data

from ecom_core.models import ProductContext
from ecom_core.pipeline import run_video_step


class EcomVideoComponent(Component):
    """按配置决定是否生成商品展示短视频，并将商品推入待人工审核队列。"""

    display_name = "3. AI 短视频 (Video)"
    description = "根据 ENABLE_VIDEO_GEN 开关生成短视频，默认低成本跳过。"
    icon = "video"
    name = "EcomVideo"

    inputs = [
        DataInput(name="in_product_ctx", display_name="ProductContext"),
    ]

    outputs = [
        Output(display_name="ProductContext", name="out_product_ctx", method="run_node"),
    ]

    def run_node(self) -> Data:
        ctx = ProductContext.model_validate(self.in_product_ctx.data)
        ctx = run_video_step(ctx)
        self.status = f"状态: {ctx.status} | 累计成本: ${ctx.total_cost_usd}"
        return Data(data=ctx.model_dump())
