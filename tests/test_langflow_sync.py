"""第 6 套 TDD 验证：Langflow 工作流 5 节点与全平台核心链路（联网选品/多语/ROI视频/返工以图生图/双渠道ERP）完全对齐。"""

import io
import json
import os
from pathlib import Path
import tempfile

from PIL import Image

from ecom_core.config import set_offline_demo_mode
from ecom_core.erp_service import ErpService
from ecom_core.supplier_service import confirm_product_supplier, get_product_supply_chain


def _make_png_file(path: Path, color: tuple[int, int, int] = (225, 210, 190)) -> Path:
    img = Image.new("RGB", (180, 180), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    path.write_bytes(buf.getvalue())
    return path


def test_components_no_overlapping_io_names() -> None:
    """1. 校验全部 5 个组件均无 inputs/outputs 重名（防止 Langflow 静默跳过组件）。"""
    from custom_components.ecommerce.creative_node import EcomCreativeComponent
    from custom_components.ecommerce.review_rework_node import EcomReviewReworkComponent
    from custom_components.ecommerce.shopify_publish_node import EcomShopifyPublishComponent
    from custom_components.ecommerce.sourcing_node import EcomSourcingComponent
    from custom_components.ecommerce.video_node import EcomVideoComponent

    for cls in (
        EcomSourcingComponent,
        EcomCreativeComponent,
        EcomVideoComponent,
        EcomReviewReworkComponent,
        EcomShopifyPublishComponent,
    ):
        in_names = {i.name for i in cls.inputs}
        out_names = {o.name for o in cls.outputs}
        overlap = in_names & out_names
        assert not overlap, f"{cls.__name__} inputs/outputs 存在重名: {overlap}"


def test_five_node_flow_wait_rework_approve_and_erp() -> None:
    """2. 验证 5 节点编排流：联网选品 -> 多语主图 -> 视频 ROI 预算降档 -> 门禁拦截 -> 带图返工 -> 放行上架并同步 ERP。"""
    from custom_components.ecommerce.creative_node import EcomCreativeComponent
    from custom_components.ecommerce.review_rework_node import EcomReviewReworkComponent
    from custom_components.ecommerce.shopify_publish_node import EcomShopifyPublishComponent
    from custom_components.ecommerce.sourcing_node import EcomSourcingComponent
    from custom_components.ecommerce.video_node import EcomVideoComponent

    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "wf_test.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "wf_media")
        set_offline_demo_mode(False)

        try:
            ref_png = _make_png_file(tmp / "local_ref.png", (190, 205, 220))

            # 节点 1：全自动联网选品
            n1 = EcomSourcingComponent().set(
                auto_discover=True,
                source_input="桌面好物",
                estimated_cost_usd=9.5,
            )
            d1 = n1.run_node()
            assert d1.data["sourcing"]["score"] >= 80
            assert len(d1.data["sourcing"]["market_evidences"]) >= 1

            # 节点 2：文案多语（EN + DE/JA）与 2 张主图
            n2 = EcomCreativeComponent().set(
                in_product_ctx=d1,
                image_count=2,
                auto_localize=True,
                custom_image_prompt="",
                reference_image_path="",
            )
            d2 = n2.run_node()
            pid = d2.data["product_id"]
            assert len(d2.data["generated_assets"]) == 2
            assert "de" in d2.data["localized_listings"] and "ja" in d2.data["localized_listings"]
            orig_img_ids = {a["asset_id"] for a in d2.data["generated_assets"] if a["asset_type"] == "image"}

            # 节点 3：视频 ROI 决策 + 预算上限 0.15 强制降档为 768P
            n3 = EcomVideoComponent().set(
                in_product_ctx=d2,
                video_policy="auto",
                budget_limit_cny=0.15,
                video_ratio="16:9",
                custom_video_prompt="",
            )
            d3 = n3.run_node()
            vd = d3.data["sourcing"]["video_decision"]
            assert vd is not None
            assert vd["size"] == "768P" and vd["budget_capped"] is True

            # 节点 4（路线 A）：wait_for_review -> 节点 5 不可越权正式上架
            n4_wait = EcomReviewReworkComponent().set(
                in_product_ctx=d3,
                review_action="wait_for_review",
                feedback_text="",
                reference_image="",
                rework_target="auto",
            )
            d4_wait = n4_wait.run_node()
            assert d4_wait.data["_review_approved"] is False

            n5_blocked = EcomShopifyPublishComponent().set(
                in_product_ctx=d4_wait,
                channel="self_hosted",
                publish_immediately=True,
                require_review_approval=True,
                sync_erp_inventory=True,
            )
            d5_blocked = n5_blocked.run_node()
            assert d5_blocked.data["status"] == "pending_review"

            # 节点 4（路线 B）：rework + 本机参考图路径 -> 转存 /media/_refs/ 且旧图未选/新图已选，回到待审核
            n4_rework = EcomReviewReworkComponent().set(
                in_product_ctx=d4_wait,
                review_action="rework",
                feedback_text="按参考图风格重构桌面场景",
                reference_image=str(ref_png),
                rework_target="auto",
            )
            d4_rework = n4_rework.run_node()
            assert d4_rework.data["status"] == "pending_review"
            assert d4_rework.data["_review_approved"] is False
            assert len(d4_rework.data["rework_history"]) == 1
            rw = d4_rework.data["rework_history"][0]
            assert rw["reference_image_url"].startswith("/media/_refs/")
            assert "image" in rw["routed_targets"]
            img_assets = [a for a in d4_rework.data["generated_assets"] if a["asset_type"] == "image"]
            assert len(img_assets) == 3
            for old_id in orig_img_ids:
                assert next(a for a in img_assets if a["asset_id"] == old_id)["adopted"] is False
            assert any(a["adopted"] is True for a in img_assets if a["asset_id"] not in orig_img_ids)

            # 节点 4（路线 C）：approve -> 节点 5 正式上架自研商城 + 同步创建 ERP 库存 SKU
            n4_approve = EcomReviewReworkComponent().set(
                in_product_ctx=d4_rework,
                review_action="approve",
                feedback_text="",
                reference_image="",
                rework_target="auto",
            )
            d4_ok = n4_approve.run_node()
            assert d4_ok.data["_review_approved"] is True

            # 供应链选厂确认门禁：正式上架前须先锁定主供应商
            sc_info = get_product_supply_chain(pid)
            assert len(sc_info["quotes"]) >= 1
            confirm_product_supplier(pid, sc_info["quotes"][0]["quote_id"], role="primary")

            n5_pub = EcomShopifyPublishComponent().set(
                in_product_ctx=d4_ok,
                channel="self_hosted",
                publish_immediately=True,
                require_review_approval=True,
                sync_erp_inventory=True,
            )
            d5_pub = n5_pub.run_node()
            assert d5_pub.data["status"] == "published"
            assert d5_pub.data["publish_channel"] == "self_hosted"
            assert d5_pub.data["shopify_storefront_url"] == f"/store/products/{pid}"

            inv = ErpService().get_inventory(pid)
            assert inv is not None and inv["sku"].startswith("SKU-") and inv["stock_qty"] >= 1
            print("LANGFLOW_FIVE_NODES_FLOW_OK:", pid, inv["sku"])
        finally:
            if prev_force is None:
                os.environ.pop("ECOM_FORCE_MOCK", None)
            else:
                os.environ["ECOM_FORCE_MOCK"] = prev_force
            if prev_db is None:
                os.environ.pop("ECOM_TEST_DB_PATH", None)
            else:
                os.environ["ECOM_TEST_DB_PATH"] = prev_db
            if prev_media is None:
                os.environ.pop("ECOM_TEST_MEDIA_DIR", None)
            else:
                os.environ["ECOM_TEST_MEDIA_DIR"] = prev_media


def test_build_default_flow_and_langflow_schema_validation() -> None:
    """3. 校验预置 5 节点工作流构建、React Flow œ 句柄连线、非重叠坐标与 Langflow Flow 模型验证。"""
    from langflow.services.database.models.flow.model import Flow
    from scripts.build_default_flow import DEFAULT_FLOW_ID, build_default_flow

    out_path = build_default_flow()
    assert out_path.exists()
    raw = json.loads(out_path.read_text(encoding="utf-8"))
    assert raw["id"] == DEFAULT_FLOW_ID

    nodes = raw["data"]["nodes"]
    edges = raw["data"]["edges"]
    assert len(nodes) == 5, f"期望 5 节点，实际 {len(nodes)}"
    assert len(edges) == 4, f"期望 4 条边，实际 {len(edges)}"

    xs = [float(n["position"]["x"]) for n in nodes]
    assert xs == sorted(xs) and len(set(xs)) == 5, f"节点横向坐标应递增且无重叠: {xs}"
    prefixes = [str(n.get("id", "")).split("-")[0] for n in nodes]
    assert prefixes == [
        "EcomSourcingComponent",
        "EcomCreativeComponent",
        "EcomVideoComponent",
        "EcomReviewReworkComponent",
        "EcomShopifyPublishComponent",
    ], prefixes

    for edge in edges:
        assert "œ" in str(edge.get("sourceHandle", ""))
        assert "œ" in str(edge.get("targetHandle", ""))
        assert "œ" in str(edge.get("id", ""))

    validated = Flow.model_validate({**raw, "user_id": "00000000-0000-0000-0000-000000000001"})
    assert validated.name == "跨境电商 AI 全链路工作流"
    print("LANGFLOW_SCHEMA_VALIDATE_OK:", out_path)


if __name__ == "__main__":
    test_components_no_overlapping_io_names()
    test_five_node_flow_wait_rework_approve_and_erp()
    test_build_default_flow_and_langflow_schema_validation()
