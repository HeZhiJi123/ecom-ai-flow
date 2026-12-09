"""第二轮迭代选择性 TDD 验证：合规拦截、净利润试算、C 端自研商城隔离、下单 ROI 与多语种。"""

import os
from pathlib import Path
import re
import subprocess
import time
from fastapi.testclient import TestClient

from ecom_core.commerce_rules import calculate_profit_metrics, scan_compliance_hits
from ecom_core.config import set_offline_demo_mode
from ops_dashboard.app import app


def test_pure_commerce_rules() -> None:
    """校验确定性合规词库扫描与跨境净利润/ROAS 纯函数计算。"""
    st_red, hits_red, _ = scan_compliance_hits(["Nike-style wireless patch FDA approved cure for pain"])
    assert st_red == "red"
    assert "Nike" in hits_red and "FDA approved" in hits_red and "cure" in hits_red

    st_yel, hits_yel, _ = scan_compliance_hits(["100% guaranteed waterproof forever lamp"])
    assert st_yel == "yellow"
    assert len(hits_yel) >= 1

    st_ok, hits_ok, _ = scan_compliance_hits(["Nordic Cordless Aroma Ambient Lamp"])
    assert st_ok == "green" and hits_ok == []

    pm = calculate_profit_metrics(
        selling_price_usd=49.99,
        sourcing_cost_usd=10.0,
        shipping_cost_usd=4.5,
        payment_fee_pct=2.9,
        payment_fixed_usd=0.3,
        ad_spend_pct=20.0,
    )
    assert pm["payment_fee_usd"] == 1.75
    assert pm["ad_spend_usd"] == 10.0
    assert pm["total_cost_usd"] == 26.25
    assert pm["net_profit_usd"] == 23.74
    assert pm["net_margin_pct"] == 47.5
    assert pm["breakeven_roas"] == 1.48


def test_self_hosted_commerce_e2e() -> None:
    """校验风控拦截改词放行、C 端草稿隔离、多语种定价联动、真实下单写库与静态零外链。"""
    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    os.environ["ECOM_FORCE_MOCK"] = "true"
    set_offline_demo_mode(False)
    client = TestClient(app)
    pid = ""
    created_order_id = ""

    try:
        before_metrics = client.get("/api/metrics").json()
        before_rev = float(before_metrics.get("total_revenue_usd") or 0.0)

        # 1. 创建含违规词的商品 -> 应命中红灯
        r_job = client.post(
            "/api/jobs/pipeline",
            json={
                "source_input": "Nike-style Mini Massager FDA approved cure",
                "estimated_cost_usd": 12.0,
                "image_count": 2,
            },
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
        prod = r_run.json()
        assert prod["sourcing"]["compliance_status"] == "red", prod["sourcing"]
        assert len(prod["sourcing"]["compliance_hits"]) >= 2

        # 2. 尝试直接上架 -> 必须被后端 400 硬拦截，且 C 端访问严格 404
        r_block = client.post(
            f"/api/products/{pid}/publish",
            json={"publish_immediately": True, "channel": "self_hosted"},
        )
        assert r_block.status_code == 400, r_block.text
        assert "合规拦截" in r_block.json()["detail"]
        assert client.get(f"/api/store/products/{pid}").status_code == 404

        # 3. 运营行内删掉标题/卖点违规词并保存 -> 自动重检变绿放行
        r_fix = client.post(
            f"/api/products/{pid}/review",
            json={
                "title": "Portable Deep Tissue Percussion Massager — Whisper Quiet",
                "bullet_points": [
                    "Lightweight ergonomic design for post-workout muscle recovery",
                    "Whisper-quiet brushless motor with 4 interchangeable heads",
                ],
                "pricing": {
                    "selling_price_usd": 49.99,
                    "shipping_cost_usd": 4.5,
                    "payment_fee_pct": 2.9,
                    "payment_fixed_usd": 0.3,
                    "ad_spend_pct": 20.0,
                    "platform_fee_pct": 0.0,
                },
                "adopted_asset_ids": [prod["generated_assets"][0]["asset_id"]],
            },
        )
        assert r_fix.status_code == 200, r_fix.text
        fixed = r_fix.json()
        assert fixed["sourcing"]["compliance_status"] == "green", fixed["sourcing"]
        assert fixed["sourcing"]["compliance_hits"] == []
        assert fixed["effective_selling_price_usd"] == 49.99

        # 4. 生成德语、日语多语种本地化
        r_loc = client.post(f"/api/products/{pid}/localize", json={"locales": ["de", "ja"]})
        assert r_loc.status_code == 200, r_loc.text
        loc_prod = r_loc.json()
        assert "de" in loc_prod["localized_listings"] and "ja" in loc_prod["localized_listings"]

        # 5. 未锁主供应商前应被供应链门禁 400 拦截 -> 锁定主供应商后成功上架自研商城
        r_sup_gate = client.post(
            f"/api/products/{pid}/publish",
            json={"publish_immediately": True, "channel": "self_hosted"},
        )
        assert r_sup_gate.status_code == 400, r_sup_gate.text
        assert "供应链门禁拦截" in r_sup_gate.json()["detail"]

        quotes = client.get(f"/api/products/{pid}/suppliers").json()["quotes"]
        assert client.post(
            f"/api/products/{pid}/suppliers/confirm",
            json={"quote_id": quotes[0]["quote_id"], "role": "primary"},
        ).status_code == 200

        r_pub = client.post(
            f"/api/products/{pid}/publish",
            json={"publish_immediately": True, "channel": "self_hosted"},
        )
        assert r_pub.status_code == 200, r_pub.text
        pub = r_pub.json()
        assert pub["status"] == "published"
        assert pub["shopify_storefront_url"] == f"/store/products/{pid}"

        # 6. C 端可见性、多语种切换、素材采纳过滤与敏感字段脱敏校验
        r_store_de = client.get(f"/api/store/products/{pid}?locale=de")
        assert r_store_de.status_code == 200, r_store_de.text
        s_de = r_store_de.json()
        assert s_de["locale"] == "de"
        assert s_de["price_usd"] == 49.99
        assert len(s_de["images"]) == 1  # 仅导出了 1 张已采纳素材
        for secret_key in ("total_cost_usd", "estimated_cost_usd", "costs", "compliance_hits", "human_error_message"):
            assert secret_key not in s_de

        r_store_ja = client.get(f"/api/store/products/{pid}?locale=ja")
        assert r_store_ja.status_code == 200
        assert r_store_ja.json()["locale"] == "ja"

        # 7. C 端真实下单 2 件 -> B 端订单接口与 ROI 指标实时入账
        r_bad_qty = client.post(
            "/api/store/orders",
            json={
                "product_id": pid,
                "quantity": 0,
                "locale": "de",
                "customer_name": "Lukas",
                "customer_email": "lukas@example.de",
            },
        )
        assert r_bad_qty.status_code == 400

        r_ord = client.post(
            "/api/store/orders",
            json={
                "product_id": pid,
                "quantity": 2,
                "locale": "de",
                "customer_name": "Lukas Weber",
                "customer_email": "lukas@example.de",
                "shipping_country": "Germany",
            },
        )
        assert r_ord.status_code == 200, r_ord.text
        ord_data = r_ord.json()
        created_order_id = ord_data["order_id"]
        assert ord_data["total_usd"] == 99.98
        assert ord_data["currency"] == "EUR"

        orders_res = client.get("/api/orders").json()
        assert any(o["order_id"] == created_order_id for o in orders_res["orders"])
        after_metrics = orders_res["metrics"]
        assert round(after_metrics["total_revenue_usd"] - before_rev, 2) == 99.98
        assert after_metrics["roi_multiple"] > 0

        # 8. 下架后 C 端立即返回 404 且不能继续下单
        r_unpub = client.post(f"/api/products/{pid}/unpublish")
        assert r_unpub.status_code == 200 and r_unpub.json()["status"] == "draft"
        assert client.get(f"/api/store/products/{pid}").status_code == 404
        r_ord_blocked = client.post(
            "/api/store/orders",
            json={
                "product_id": pid,
                "quantity": 1,
                "customer_name": "Test",
                "customer_email": "t@example.com",
            },
        )
        assert r_ord_blocked.status_code == 404

        # 9. 内存级离线演示开关切换校验
        os.environ.pop("ECOM_FORCE_MOCK", None)
        st_on = client.post("/api/system/offline-demo", json={"enabled": True}).json()
        assert st_on["offline_demo"] is True and st_on["mock_mode"] is True and st_on["mode"] == "offline_demo"
        st_off = client.post("/api/system/offline-demo", json={"enabled": False}).json()
        assert st_off["offline_demo"] is False

        # 10. C 端页面、静态资源、JS 语法与 100% 离线零外链校验
        assert client.get("/store").status_code == 200
        assert client.get(f"/store/products/{pid}").status_code == 200
        r_sc = client.get("/static/store.css")
        r_sj = client.get("/static/store.js")
        r_sh = client.get("/store")
        assert r_sc.status_code == 200 and r_sj.status_code == 200

        static_root = Path(__file__).resolve().parent.parent / "ops_dashboard" / "static"
        for js_path in [static_root / "store.js", *sorted((static_root / "js").glob("*.js"))]:
            chk = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True, encoding="utf-8")
            assert chk.returncode == 0, f"{js_path.name} syntax error: {chk.stderr}"

        store_bundle = f"{r_sh.text}\n{r_sc.text}\n{r_sj.text}"
        assert not re.search(r"https?://", store_bundle, re.I), "Storefront static files must have zero external URLs"
        for bad_emoji in ["📊", "✨", "✅", "⚙️", "🧩", "🔄", "🎬"]:
            assert bad_emoji not in store_bundle

        print("SELF_HOSTED_COMMERCE_OK:", pid, created_order_id)
    finally:
        set_offline_demo_mode(False)
        if created_order_id:
            client.delete(f"/api/orders/{created_order_id}")
        if pid:
            client.delete(f"/api/products/{pid}")
        if prev_force is None:
            os.environ.pop("ECOM_FORCE_MOCK", None)
        else:
            os.environ["ECOM_FORCE_MOCK"] = prev_force


if __name__ == "__main__":
    test_pure_commerce_rules()
    test_self_hosted_commerce_e2e()
