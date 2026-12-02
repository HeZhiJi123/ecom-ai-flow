"""Langflow 节点 2：AI 生图与英文 Listing 文案生成。"""

from langflow.custom import Component
from langflow.io import DataInput, IntInput, MessageTextInput, Output
from langflow.schema import Data

from ecom_core.models import ProductContext
from ecom_core.pipeline import run_creative_step


class EcomCreativeComponent(Component):
    """基于选品上下文，生成英文 Listing 文案与多张商品场景图。"""

    display_name = "2. AI 生图与文案 (Creative)"
    description = "调用 DeepSeek 生成英文 Listing，并调用生图模型输出候选场景图。"
    icon = "image"
    name = "EcomCreative"

    inputs = [
        DataInput(name="in_product_ctx", display_name="ProductContext"),
        IntInput(name="image_count", display_name="生成候选图数量", value=2),
        MessageTextInput(
            name="custom_image_prompt",
            display_name="自定义生图提示词（可选）",
            value="",
            advanced=True,
        ),
    ]

    outputs = [
        Output(display_name="ProductContext", name="out_product_ctx", method="run_node"),
    ]

    def run_node(self) -> Data:
        ctx = ProductContext.model_validate(self.in_product_ctx.data)
        custom_prompt = self.custom_image_prompt.strip() or None
        ctx = run_creative_step(ctx, image_count=int(self.image_count), custom_image_prompt=custom_prompt)
        self.status = f"生成 {len(ctx.generated_assets)} 张素材 | 累计成本: ${ctx.total_cost_usd}"
        return Data(data=ctx.model_dump())
