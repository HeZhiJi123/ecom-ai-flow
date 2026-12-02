"""Langflow 节点 4：Shopify 自动上架适配器。"""

from langflow.custom import Component
from langflow.io import BoolInput, DataInput, Output
from langflow.schema import Data

from ecom_core.models import ProductContext
from ecom_core.pipeline import run_publish_step


class EcomShopifyPublishComponent(Component):
    """将审核通过的商品与素材推送至 Shopify 独立站（草稿或立即上架）。"""

    display_name = "4. Shopify 上架 (Publish)"
    description = "调用 Shopify Admin API 创建商品并返回前后台直达链接。"
    icon = "shopping-bag"
    name = "EcomShopifyPublish"

    inputs = [
        DataInput(name="in_product_ctx", display_name="ProductContext"),
        BoolInput(
            name="publish_immediately",
            display_name="是否立即正式上架（否则存为草稿）",
            value=False,
        ),
    ]

    outputs = [
        Output(display_name="ProductContext", name="out_product_ctx", method="run_node"),
    ]

    def run_node(self) -> Data:
        ctx = ProductContext.model_validate(self.in_product_ctx.data)
        ctx = run_publish_step(ctx, publish_immediately=bool(self.publish_immediately))
        label = "上架成功" if ctx.status == "published" else "已存草稿"
        self.status = f"{label} | ID: {ctx.shopify_product_id} | 总成本: ${ctx.total_cost_usd}"
        return Data(data=ctx.model_dump())
