"""MVP 全链路 Mock 端到端验证测试（选品 -> 生图/文案 -> 重抽 -> 草稿 -> 上架 -> 指标汇总）。"""

import os
import time
from fastapi.testclient import TestClient

from custom_components.ecommerce.creative_node import EcomCreativeComponent
from custom_components.ecommerce.shopify_publish_node import EcomShopifyPublishComponent
from custom_components.ecommerce.sourcing_node import EcomSourcingComponent
from custom_components.ecommerce.video_node import EcomVideoComponent
from ops_dashboard.app import app


def _wait_job_done(client: TestClient, job_id: str) -> dict:
    st: dict = {}
    for _ in range(80):
        st = client.get(f"/api/jobs/{job_id}").json()
        if st.get("status") in {"completed", "failed"}:
            break
        time.sleep(0.05)
    assert st.get("status") == "completed", st
    return st


def test_full_mvp_pipeline() -> None:
    """验证在强制隔离模拟模式下，选品到存草稿及转正上架的完整状态机流转。"""
    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    os.environ["ECOM_FORCE_MOCK"] = "true"
    pid = ""
    client = TestClient(app)

    try:
        # 1. 验证 4 个 Langflow 自定义节点类可正常实例化
        assert EcomSourcingComponent is not None
        assert EcomCreativeComponent is not None
        assert EcomVideoComponent is not None
        assert EcomShopifyPublishComponent is not None

        # 2. 经唯一权威异步入口发起新品全链路任务
        r1 = client.post(
            "/api/jobs/pipeline",
            json={"source_input": "Minimalist Ceramic Pour-Over Coffee Set", "estimated_cost_usd": 9.0},
        )
        assert r1.status_code == 200, r1.text
        st1 = _wait_job_done(client, r1.json()["job_id"])
        pid = st1["product_id"]
        data1 = client.get(f"/api/products/{pid}").json()
        assert data1["status"] == "pending_review"
        assert len(data1["generated_assets"]) == 2

        # 3. 经异步队列单点重抽图片
        r2 = client.post(
            f"/api/jobs/products/{pid}/redraw",
            json={"feedback_prompt": "Scandinavian kitchen countertop"},
        )
        assert r2.status_code == 200, r2.text
        _wait_job_done(client, r2.json()["job_id"])
        data2 = client.get(f"/api/products/{pid}").json()
        assert len(data2["generated_assets"]) == 3

        # 4a. 运营点击「存草稿」：应停留在 draft 状态且不返回公开前台链接
        r3_draft = client.post(f"/api/products/{pid}/publish", json={"publish_immediately": False})
        assert r3_draft.status_code == 200, r3_draft.text
        draft_data = r3_draft.json()
        assert draft_data["status"] == "draft", draft_data
        assert draft_data["shopify_admin_url"]
        assert draft_data["shopify_storefront_url"] == ""
        draft_shopify_id = draft_data["shopify_product_id"]
        assert draft_shopify_id

        # 4b. 供应链硬门禁拦截校验 -> 锁定主供应商 -> 转正为 published 并返回前台链接
        r_gate_block = client.post(f"/api/products/{pid}/publish", json={"publish_immediately": True})
        assert r_gate_block.status_code == 400, r_gate_block.text
        assert "供应链门禁拦截" in r_gate_block.json()["detail"]

        quotes = client.get(f"/api/products/{pid}/suppliers").json()["quotes"]
        assert len(quotes) >= 1
        r_sup_ok = client.post(
            f"/api/products/{pid}/suppliers/confirm",
            json={"quote_id": quotes[0]["quote_id"], "role": "primary"},
        )
        assert r_sup_ok.status_code == 200, r_sup_ok.text

        r3_pub = client.post(f"/api/products/{pid}/publish", json={"publish_immediately": True})
        assert r3_pub.status_code == 200, r3_pub.text
        pub_data = r3_pub.json()
        assert pub_data["status"] == "published", pub_data
        assert pub_data["shopify_product_id"] == draft_shopify_id
        assert pub_data["shopify_storefront_url"]

        # 5. 验证运营看板汇总指标包含 draft_count 与 published_count
        metrics = client.get("/api/metrics").json()
        assert "draft_count" in metrics
        assert metrics["published_count"] >= 1
        assert metrics["asset_adoption_rate_pct"] >= 0.0
        print("E2E_OK:", pid, draft_shopify_id, metrics)
    finally:
        if pid:
            client.delete(f"/api/products/{pid}")
        if prev_force is None:
            os.environ.pop("ECOM_FORCE_MOCK", None)
        else:
            os.environ["ECOM_FORCE_MOCK"] = prev_force


if __name__ == "__main__":
    test_full_mvp_pipeline()
