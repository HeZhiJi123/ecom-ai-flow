"""Langflow 节点 5：双渠道合规上架与自研 ERP 库存/SKU 同步。"""

from typing import Literal

from langflow.custom import Component
from langflow.io import BoolInput, DataInput, DropdownInput, Output
from langflow.schema import Data

from ecom_core.erp_service import ErpService
from ecom_core.models import ProductContext
from ecom_core.pipeline import run_publish_step


class EcomShopifyPublishComponent(Component):
    """支持自研独立站(self_hosted)与 Shopify 双渠道合规上架，并同步初始化自研 ERP 库存 SKU。"""

    display_name = "5. 双渠道合规上架与 ERP 同步 (Publish & ERP)"
    description = "校验人工放行门禁与合规红灯，发布至自研独立站或 Shopify 并写入 ERP 实时库存。"
    icon = "shopping-bag"
    name = "EcomShopifyPublish"

    inputs = [
        DataInput(name="in_product_ctx", display_name="ProductContext"),
        DropdownInput(
            name="channel",
            display_name="发布渠道",
            options=["self_hosted", "shopify"],
            value="self_hosted",
        ),
        BoolInput(
            name="publish_immediately",
            display_name="是否立即正式上架（否则存为草稿）",
            value=False,
        ),
        BoolInput(
            name="require_review_approval",
            display_name="正式上架前强制校验人工放行",
            value=True,
            advanced=True,
        ),
        BoolInput(
            name="sync_erp_inventory",
            display_name="同步初始化自研 ERP SKU 与库存",
            value=True,
        ),
    ]

    outputs = [
        Output(display_name="ProductContext", name="out_product_ctx", method="run_node"),
    ]

    def run_node(self) -> Data:
        raw_in = dict(self.in_product_ctx.data or {})
        approved_flag = raw_in.get("_review_approved", True)
        ctx = ProductContext.model_validate(raw_in)

        pub_now = bool(self.publish_immediately)
        if bool(self.require_review_approval) and approved_flag is False:
            erp_tag = ""
            if bool(self.sync_erp_inventory):
                inv = ErpService().ensure_inventory_for_product(ctx)
                erp_tag = f" | 预生成 ERP SKU: {inv['sku']}"
            self.status = f"等待审核台裁决（保持 {ctx.status}）{erp_tag}"
            return Data(data=ctx.model_dump())

        ch_raw = str(self.channel or "self_hosted").strip()
        channel_val: Literal["self_hosted", "shopify"] = "shopify" if ch_raw == "shopify" else "self_hosted"
        ctx = run_publish_step(ctx, publish_immediately=pub_now, channel=channel_val)

        erp_tag = ""
        if bool(self.sync_erp_inventory):
            inv = ErpService().ensure_inventory_for_product(ctx)
            erp_tag = f" | ERP SKU: {inv['sku']} (库存 {inv['stock_qty']})"

        label = "正式上架" if ctx.status == "published" else "已存草稿"
        self.status = f"{label} ({channel_val}) | {ctx.shopify_storefront_url or ctx.shopify_product_id}{erp_tag}"
        return Data(data=ctx.model_dump())
