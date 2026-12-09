"""Phase 3 前端 7 模块化架构、SSE 增量流与独立站 2.0 优惠/查件闭环测试。"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile

from fastapi.testclient import TestClient

from ecom_core.db import close_db_connections, reset_schema_cache
from ecom_core.models import GeneratedAsset, ProductContext
from ops_dashboard.app import _serialize_store_product, app

JS_MODULES = ("core.js", "overview.js", "sourcing.js", "growth.js", "fulfillment.js", "erp.js", "system.js")
FORBIDDEN_EMOJIS = ("📊", "✨", "✅", "⚙️", "🧩", "🔄", "🎬")


def _restore_env(prev: dict[str, str | None]) -> None:
    for key, val in prev.items():
        if val is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = val


def test_modular_frontend_architecture_and_clean_contracts() -> None:
    """1. 校验 7 个前端模块静态可达、零语法错、零旧轮询/硬编码颜色/多余入口。"""
    static_root = Path(__file__).resolve().parent.parent / "ops_dashboard" / "static"
    assert not (static_root / "app.js").exists(), "Legacy monolithic app.js should be removed"

    client = TestClient(app)
    html = client.get("/").text
    css = client.get("/static/style.css").text

    module_texts: list[str] = []
    for mod in JS_MODULES:
        mod_path = static_root / "js" / mod
        assert mod_path.is_file(), f"Missing JS module: {mod_path}"
        chk = subprocess.run(["node", "--check", str(mod_path)], capture_output=True, text=True, encoding="utf-8")
        assert chk.returncode == 0, f"{mod} syntax check failed: {chk.stderr}"

        resp = client.get(f"/static/js/{mod}")
        assert resp.status_code == 200
        assert f"/static/js/{mod}" in html
        text = resp.text
        module_texts.append(text)
        # 禁止在新建模块 JS 逻辑里硬编码十六进制颜色
        assert not re.search(r"#[0-9a-fA-F]{6}\b", text), f"Hardcoded hex color found in {mod}"

    js_bundle = "\n".join(module_texts)
    combined = f"{html}\n{css}\n{js_bundle}"

    # 验证 6 大核心视口与新增功能节点齐全
    for marker in (
        "page-overview",
        "page-review",
        "page-growth",
        "page-fulfillment",
        "page-erp",
        "page-system",
        "simClockCapsule",
        "overviewChainStrip",
        "sysStressWrap",
        "EventSource('/api/events/stream')",
        "stepSimTick",
        "runSimAdvanceDays",
        "runStressBenchmark",
    ):
        assert marker in combined, f"Missing Phase 3 UI marker: {marker}"

    # 彻底告别 1500ms 高频全表轮询
    assert "1500" not in js_bundle, "Legacy 1500ms polling interval should not exist"

    # 单一权威入口防回潮
    assert combined.count("loadAll(true)") == 1
    assert combined.count("goPage('create')") == 1
    assert combined.count("goPage('system')") == 1
    for bad_emoji in FORBIDDEN_EMOJIS:
        assert bad_emoji not in combined, f"Forbidden emoji {bad_emoji} detected"


def test_storefront_v2_funnel_coupon_checkout_and_track() -> None:
    """2. 校验 /store 2.0 静态规范及漏斗埋点 -> 优惠券核销 -> 带运单下单 -> 买家查件闭环。"""
    static_root = Path(__file__).resolve().parent.parent / "ops_dashboard" / "static"
    store_js_path = static_root / "store.js"
    chk = subprocess.run(["node", "--check", str(store_js_path)], capture_output=True, text=True, encoding="utf-8")
    assert chk.returncode == 0, chk.stderr

    prev = {
        "ECOM_FORCE_MOCK": os.environ.get("ECOM_FORCE_MOCK"),
        "ECOM_TEST_DB_PATH": os.environ.get("ECOM_TEST_DB_PATH"),
        "ECOM_TEST_MEDIA_DIR": os.environ.get("ECOM_TEST_MEDIA_DIR"),
    }
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "store_v2.db"
        media_dir = Path(tmpdir) / "media"
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(db_path)
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(media_dir)

        try:
            with TestClient(app) as client:
                r_store_html = client.get("/store").text
                r_store_css = client.get("/static/store.css").text
                r_store_js = client.get("/static/store.js").text
                store_bundle = f"{r_store_html}\n{r_store_css}\n{r_store_js}"

                assert "navigateTrack" in store_bundle
                assert "applyStoreCoupon" in store_bundle
                assert "/api/store/track" in store_bundle
                assert "/api/store/coupons/validate" in store_bundle
                assert "/api/store/events" in store_bundle
                assert not re.search(r"https?://", store_bundle, re.I), "Storefront static files must contain zero external URLs"
                for bad_emoji in FORBIDDEN_EMOJIS:
                    assert bad_emoji not in store_bundle

                # 批量建品并自动上架 1 款验证真实下单查件全闭环
                r_batch = client.post(
                    "/api/sourcing/batch-generate",
                    json={"count": 2, "niche": "家居香薰", "auto_publish": True, "auto_campaign": True},
                )
                assert r_batch.status_code == 200
                pids = r_batch.json()["product_ids"]
                assert len(pids) == 2
                pid = pids[0]

                # 埋点事件上报
                for st in ("click", "view", "add_to_cart", "checkout"):
                    ev_r = client.post(
                        "/api/store/events",
                        json={"stage": st, "product_id": pid, "session_id": "sess-test-v2", "channel": "tiktok_short"},
                    )
                    assert ev_r.status_code == 200

                # 校验默认券码 WELCOME10
                r_val = client.post("/api/store/coupons/validate", json={"code": "WELCOME10", "subtotal_usd": 50.0})
                assert r_val.status_code == 200 and r_val.json()["valid"] is True
                assert r_val.json()["discount_usd"] == 5.0

                # 下单带券并获取运单号
                r_ord = client.post(
                    "/api/store/orders",
                    json={
                        "product_id": pid,
                        "quantity": 1,
                        "locale": "en",
                        "customer_name": "Elena Rostova",
                        "customer_email": "elena@example.com",
                        "shipping_country": "Germany",
                        "coupon_code": "WELCOME10",
                        "session_id": "sess-test-v2",
                        "channel": "tiktok_short",
                    },
                )
                assert r_ord.status_code == 200, r_ord.text
                ord_data = r_ord.json()
                assert ord_data["tracking_no"].startswith("YT")
                assert ord_data["discount_usd"] > 0

                # 按运单号 & 按订单号均可自助查件
                for q in (ord_data["tracking_no"], ord_data["order_id"]):
                    r_tr = client.get(f"/api/store/track?q={q}")
                    assert r_tr.status_code == 200
                    tr = r_tr.json()
                    assert tr["tracking_no"] == ord_data["tracking_no"]
                    assert len(tr["events"]) >= 1

                # 校验：仅采纳视频未采纳主图且无原图时，独立站商品列表依然兜底返回主图不空白
                vid_only_ctx = ProductContext(
                    product_id=pid,
                    run_id="run_test",
                    status="published",
                    raw_title="Video Adopted Only",
                    generated_assets=[
                        GeneratedAsset(
                            asset_id="img_unadopted",
                            asset_type="image",
                            local_path="test/hero.png",
                            preview_url="/media/test/hero.png",
                            adopted=False,
                        ),
                        GeneratedAsset(
                            asset_id="vid_adopted",
                            asset_type="video",
                            local_path="test/vid.mp4",
                            preview_url="/media/test/vid.mp4",
                            adopted=True,
                        ),
                    ],
                )
                ser = _serialize_store_product(vid_only_ctx, inv={"sku": "SKU-TEST", "stock_qty": 10, "safety_stock": 5})
                assert ser["primary_image"] == "/media/test/hero.png"
        finally:
            close_db_connections(db_path)
            reset_schema_cache(db_path)
            _restore_env(prev)
