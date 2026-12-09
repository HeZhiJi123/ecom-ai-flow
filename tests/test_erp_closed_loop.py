"""第 4 套 TDD 验证：生图网关 gpt-image-2.6-sunburst 适配与自研 ERP 业财一体闭环。"""

import base64
import os
from pathlib import Path
import re
import time
from fastapi.testclient import TestClient

from ecom_core.config import Settings
from ecom_core.model_gateway import (
    _decode_image_b64,
    _extract_image_from_responses,
    _get_video_unit_price_usd,
    _parse_extra_headers,
)
from ops_dashboard.app import app


def test_sunburst_gateway_helpers() -> None:
    """校验 gpt-image-2.6-sunburst 默认配置、扩展头解析、Responses API 提取与视频单价计算。"""
    default_cfg = Settings()
    assert default_cfg.image_model == "gpt-image-2.6-sunburst"
    assert default_cfg.image_base_url == "https://stariver.top/v1"
    assert _get_video_unit_price_usd("MiniMax-H3", "768P") == 0.0125
    assert _get_video_unit_price_usd("MiniMax-H3", "2K") == 0.030569

    h1 = _parse_extra_headers("", "https://stariver.top/v1")
    assert h1.get("x-openai-actor-authorization") == "local-image-extension"

    h2 = _parse_extra_headers('{"X-Custom":"1","x-openai-actor-authorization":"override"}', "https://stariver.top/v1")
    assert h2 == {"X-Custom": "1", "x-openai-actor-authorization": "override"}

    raw_bytes = b"PNG_FAKE_BYTES"
    b64_str = base64.b64encode(raw_bytes).decode("ascii")
    assert _decode_image_b64(f"data:image/png;base64,{b64_str}") == raw_bytes

    img_bytes, img_url = _extract_image_from_responses({
        "output": [{"type": "image_generation_call", "result": b64_str}]
    })
    assert img_bytes == raw_bytes and img_url is None

    img_bytes2, img_url2 = _extract_image_from_responses({
        "output": [{"content": [{"type": "output_image", "image_url": {"url": "https://cdn.example.com/a.png"}}]}]
    })
    assert img_bytes2 is None and img_url2 == "https://cdn.example.com/a.png"


def test_erp_closed_loop() -> None:
    """校验原子扣库存防超卖、低库存自动建采购单、RBAC 403 真鉴权、财务 P&L、CSV BOM 与人效提成。"""
    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    os.environ["ECOM_FORCE_MOCK"] = "true"
    client = TestClient(app)
    pid = ""
    emp_id = ""

    try:
        before_fin = client.get("/api/erp/overview").json()["finance"]

        # 1. 创建并上架测试商品（售价 $50.00，采购成本 $10.00）并校验 AI 自动选品与填词
        r_disc = client.post("/api/sourcing/discover", json={"niche": "家居美学", "count": 3})
        assert r_disc.status_code == 200 and len(r_disc.json()["items"]) == 3
        for item in r_disc.json()["items"]:
            assert item["title"] and item["image_prompt"] and item["video_prompt"]

        r_sug = client.post("/api/sourcing/suggest-prompts", json={"source_input": "智能香薰台灯"})
        assert r_sug.status_code == 200
        assert r_sug.json()["image_prompt"] and r_sug.json()["video_prompt"]

        r_job = client.post(
            "/api/jobs/pipeline",
            json={"source_input": "ERP Test Espresso Tamper", "estimated_cost_usd": 10.0, "image_count": 1},
        )
        assert r_job.status_code == 200, r_job.text
        jid = r_job.json()["job_id"]
        st: dict = {}
        for _ in range(80):
            st = client.get(f"/api/jobs/{jid}").json()
            if st.get("status") in {"completed", "failed"}:
                break
            time.sleep(0.05)
        assert st.get("status") == "completed" and st.get("product_id"), st
        pid = st["product_id"]
        r_run = client.get(f"/api/products/{pid}")
        assert r_run.status_code == 200, r_run.text
        assert r_run.json()["sourcing"]["video_prompt"], "Sourcing must populate video_prompt"

        client.post(
            f"/api/products/{pid}/review",
            json={
                "pricing": {
                    "selling_price_usd": 50.0,
                    "shipping_cost_usd": 4.5,
                    "payment_fee_pct": 3.0,
                    "payment_fixed_usd": 0.3,
                    "ad_spend_pct": 20.0,
                    "platform_fee_pct": 0.0,
                }
            },
        )
        r_custom_sup = client.post(
            f"/api/products/{pid}/suppliers/custom",
            json={
                "name": "测试直供精密厂",
                "region": "广东·深圳",
                "unit_cost_usd": 10.0,
                "moq": 20,
                "lead_time_days": 5,
                "set_primary": True,
            },
        )
        assert r_custom_sup.status_code == 200, r_custom_sup.text
        r_pub = client.post(
            f"/api/products/{pid}/publish",
            json={"publish_immediately": True, "channel": "self_hosted"},
        )
        assert r_pub.status_code == 200, r_pub.text

        # 2. 创建测试成员（ops 角色，10% 提成）并归属该商品，设置库存 5、安全线 4
        r_emp_deny = client.post(
            "/api/erp/employees",
            headers={"X-ERP-Role": "supply_chain"},
            json={"name": "测试专员", "department": "运营部", "role": "ops", "commission_pct": 10.0},
        )
        assert r_emp_deny.status_code == 403

        r_emp = client.post(
            "/api/erp/employees",
            headers={"X-ERP-Role": "ops"},
            json={"name": "测试专员", "department": "运营部", "role": "ops", "commission_pct": 10.0},
        )
        assert r_emp.status_code == 200, r_emp.text
        emp_id = r_emp.json()["emp_id"]

        r_inv = client.post(
            f"/api/erp/inventory/{pid}",
            headers={"X-ERP-Role": "supply_chain"},
            json={"stock_qty": 5, "safety_stock": 4, "owner_id": emp_id},
        )
        assert r_inv.status_code == 200 and r_inv.json()["stock_qty"] == 5

        # 3. 防超卖原子拦截：尝试购买 6 件应返回 400 且库存保持 5
        r_over = client.post(
            "/api/store/orders",
            json={
                "product_id": pid,
                "quantity": 6,
                "customer_name": "Alice",
                "customer_email": "alice@example.com",
            },
        )
        assert r_over.status_code == 400
        assert "库存不足" in r_over.json()["detail"]
        assert client.get(f"/api/store/products/{pid}").json()["stock_qty"] == 5

        # 4. 下单 2 件成功 -> 库存原子扣至 3（跌破安全线 4）且自动生成 1 条采购单
        r_ord1 = client.post(
            "/api/store/orders",
            json={
                "product_id": pid,
                "quantity": 2,
                "customer_name": "Bob",
                "customer_email": "bob@example.com",
            },
        )
        assert r_ord1.status_code == 200, r_ord1.text
        ord1 = r_ord1.json()
        assert ord1["remaining_stock"] == 3
        po_id = ord1["auto_po_id"]
        assert po_id

        # 再下单 1 件 -> 库存减至 2，但不重复生成第 2 张待入库采购单（幂等）
        r_ord2 = client.post(
            "/api/store/orders",
            json={
                "product_id": pid,
                "quantity": 1,
                "customer_name": "Carol",
                "customer_email": "carol@example.com",
            },
        )
        assert r_ord2.status_code == 200
        assert r_ord2.json()["remaining_stock"] == 2
        assert r_ord2.json()["auto_po_id"] == ""

        # 5. RBAC 403 真鉴权与供应链入库回补（防重复入库）
        assert client.post(
            f"/api/erp/purchase-orders/{po_id}/receive",
            headers={"X-ERP-Role": "ops"},
        ).status_code == 403
        assert client.get(
            "/api/erp/finance/export.csv",
            headers={"X-ERP-Role": "ops"},
        ).status_code == 403

        r_recv = client.post(
            f"/api/erp/purchase-orders/{po_id}/receive",
            headers={"X-ERP-Role": "supply_chain"},
        )
        assert r_recv.status_code == 200, r_recv.text
        assert r_recv.json()["status"] == "received"
        po_qty = int(r_recv.json()["qty"])
        assert client.get(f"/api/store/products/{pid}").json()["stock_qty"] == 2 + po_qty

        # 幂等防重复入库
        assert client.post(
            f"/api/erp/purchase-orders/{po_id}/receive",
            headers={"X-ERP-Role": "supply_chain"},
        ).status_code == 400

        # 6. 财务 P&L 精确增量与 HR 提成校验
        # 订单1: $100 (COGS=$20, 物流=$9, 收单=100*3%+0.3=$3.3) -> 净贡献 = 67.7
        # 订单2: $50  (COGS=$10, 物流=$4.5, 收单=50*3%+0.3=$1.8) -> 净贡献 = 33.7
        # 合计营收增量=$150.0, COGS增量=$30.0, 物流增量=$13.5, 收单增量=$5.1, 采购现金=10*po_qty
        ov = client.get("/api/erp/overview").json()
        auto_po = next(po for po in ov["purchase_orders"] if po["po_id"] == po_id)
        assert auto_po["supplier_name"] == "测试直供精密厂"
        after_fin = ov["finance"]
        assert round(after_fin["revenue_usd"] - before_fin["revenue_usd"], 2) == 150.0
        assert round(after_fin["cogs_usd"] - before_fin["cogs_usd"], 2) == 30.0
        assert round(after_fin["shipping_usd"] - before_fin["shipping_usd"], 2) == 13.5
        assert round(after_fin["payment_fee_usd"] - before_fin["payment_fee_usd"], 2) == 5.1
        assert round(after_fin["procurement_cash_usd"] - before_fin["procurement_cash_usd"], 2) == round(10.0 * po_qty, 2)

        emp_row = next(e for e in ov["employees"] if e["emp_id"] == emp_id)
        assert emp_row["sku_count"] == 1
        assert emp_row["orders_count"] == 2
        assert emp_row["revenue_usd"] == 150.0
        assert emp_row["net_profit_usd"] == 101.4
        assert emp_row["estimated_commission_usd"] == 10.14

        # 7. UTF-8 BOM CSV 导出校验
        r_csv = client.get("/api/erp/finance/export.csv", headers={"X-ERP-Role": "finance"})
        assert r_csv.status_code == 200
        assert r_csv.content.startswith(b"\xef\xbb\xbf")
        csv_text = r_csv.content.decode("utf-8-sig")
        assert ord1["order_id"] in csv_text and po_id in csv_text

        # 8. 防回潮断言：点击订单行应打开订单业财详情弹窗，禁止把 renderOrdersPage 跳转审核页
        static_root = Path(__file__).resolve().parent.parent / "ops_dashboard" / "static"
        app_js = "\n".join(
            (static_root / "js" / f"{m}.js").read_text(encoding="utf-8")
            for m in ("core", "overview", "sourcing", "growth", "fulfillment", "erp", "system")
        )
        assert "function openOrderModal(" in app_js
        m_ord_fn = re.search(r"function renderOrdersPage\(\) \{.*?\n\}", app_js, re.S)
        assert m_ord_fn, "renderOrdersPage missing"
        assert "goPage('review'" not in m_ord_fn.group(0), "Order row click must not jump to review page"
        assert "openOrderModal(" in m_ord_fn.group(0)

        # 9. 防回潮断言：审核台视频需走大屏灯箱播放且禁止卡片内裸放被窄容器折叠的 controls，关窗必须 pause 释放
        index_html = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        assert 'id="lightboxVideo"' in index_html
        assert "function openVideoLightbox(" in app_js
        assert "asset-video-box" in app_js
        assert 'controls class="asset-video"' not in app_js
        m_reset_close = re.search(r"function resetLightboxVideo\(\) \{.*?\nfunction closeLightbox\(\) \{.*?\n\}", app_js, re.S)
        assert m_reset_close, "resetLightboxVideo/closeLightbox missing"
        assert ".pause()" in m_reset_close.group(0) and "resetLightboxVideo()" in m_reset_close.group(0)

        print("ERP_CLOSED_LOOP_OK:", pid, po_id, emp_row["estimated_commission_usd"])
    finally:
        if pid:
            client.delete(f"/api/products/{pid}")
        if emp_id:
            client.delete(f"/api/erp/employees/{emp_id}")
        if prev_force is None:
            os.environ.pop("ECOM_FORCE_MOCK", None)
        else:
            os.environ["ECOM_FORCE_MOCK"] = prev_force


if __name__ == "__main__":
    test_sunburst_gateway_helpers()
    test_erp_closed_loop()
