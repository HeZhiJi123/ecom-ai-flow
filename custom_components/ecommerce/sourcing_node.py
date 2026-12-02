"""Langflow 节点 1：AI 选品采集与评估。"""

from langflow.custom import Component
from langflow.io import FloatInput, MessageTextInput, Output
from langflow.schema import Data

from ecom_core.pipeline import run_sourcing_step


class EcomSourcingComponent(Component):
    """输入竞品链接或商品描述，输出结构化 ProductContext 选品评估报告。"""

    display_name = "1. AI 选品评估 (Sourcing)"
    description = "抓取商品信息并由 DeepSeek 评估卖点、预估毛利与侵权风险。"
    icon = "search"
    name = "EcomSourcing"

    inputs = [
        MessageTextInput(
            name="source_input",
            display_name="竞品链接或商品描述",
            info="支持输入 Shopify 竞品 URL 或中文/英文商品关键词描述",
            value="Minimalist Portable Espresso Maker for Camping",
        ),
        FloatInput(
            name="estimated_cost_usd",
            display_name="预估采购成本 (USD)",
            value=8.5,
        ),
    ]

    outputs = [
        Output(display_name="ProductContext", name="out_product_ctx", method="run_node"),
    ]

    def run_node(self) -> Data:
        ctx = run_sourcing_step(
            source_input=self.source_input,
            estimated_cost_usd=float(self.estimated_cost_usd),
        )
        self.status = f"选品完成 | 评分: {ctx.sourcing.score} | 毛利: {ctx.sourcing.estimated_margin_pct}% | 成本: ${ctx.total_cost_usd}"
        return Data(data=ctx.model_dump())
