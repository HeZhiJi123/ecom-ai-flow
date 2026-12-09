"""Phase 2 全链路 8 段闭环单元测试：混合采集、零成本图文/MP4、引流 ROAS、CRM 漏斗、6 段履约、RMA 精确平账、并发防超卖与 SSE。"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
from PIL import Image

from ecom_core.cost_tracker import EcomLedger
from ecom_core.crm_service import get_crm_overview
from ecom_core.data_sources import (
    fetch_hybrid_sourcing_candidates,
    render_kenburns_promo_video,
    render_studio_product_image,
)
from ecom_core.db import close_db_connections, get_conn, reset_schema_cache
from ecom_core.erp_service import ErpService
from ecom_core.growth_engine import apply_roas_guardrails, get_growth_overview, launch_campaigns_for_product
from ecom_core.job_queue import publish_event, subscribe_events, unsubscribe_events
from ecom_core.models import StoreOrder
from ecom_core.pipeline import run_creative_step, run_publish_step, run_sourcing_step, run_video_step
from ecom_core.supplier_service import add_custom_supplier_quote
from ops_dashboard.app import app


def test_hybrid_data_sources_cache_and_fallback() -> None:
    """1. 验证公开独立站抓取写入 TTL 缓存命中 + 断网异常时无缝降级本地仿真。"""
    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "hybrid.db"
        os.environ["ECOM_TEST_DB_PATH"] = str(db_path)
        os.environ["ECOM_FORCE_MOCK"] = "false"

        sample_json = {
            "products": [
                {
                    "title": "Fellow Minimal Pour-Over Electric Kettle",
                    "product_type": "Coffee Gear",
                    "variants": [{"price": "129.00"}],
                    "images": [{"src": "https://cdn.example.invalid/kettle.jpg"}],
                },
                {
                    "title": "Compact Travel Burr Grinder",
                    "product_type": "Coffee Gear",
                    "variants": [{"price": "79.00"}],
                    "images": [{"src": "https://cdn.example.invalid/grinder.jpg"}],
                },
            ]
        }

        class _FakeResp:
            status_code = 200

            @staticmethod
            def json():
                return sample_json

        call_count = [0]

        async def _fake_get(self, url, **kwargs):
            call_count[0] += 1
            return _FakeResp()

        try:
            with patch.object(httpx.AsyncClient, "get", new=_fake_get):
                res1 = fetch_hybrid_sourcing_candidates(niche="便携咖啡", count=5, allow_live=True, db_path=str(db_path))
                assert len(res1["items"]) == 5
                assert res1["source_stats"]["live_count"] >= 2
                assert res1["source_stats"]["sim_count"] >= 1
                assert res1["source_stats"]["live_mode"] == "live_fetched"
                # 确认商标词 Fellow 已合规脱敏
                assert all("fellow" not in it["title"].lower() for it in res1["items"])
                hits_before = call_count[0]

                # 第二次必须命中 SQLite TTL 缓存，不再发网络请求
                res2 = fetch_hybrid_sourcing_candidates(niche="便携咖啡", count=5, allow_live=True, db_path=str(db_path))
                assert res2["source_stats"]["live_mode"] == "live_cached"
                assert call_count[0] == hits_before

            # 模拟断网失败：切换未缓存品类并抛出 ConnectError，系统零报错无缝用仿真补齐
            async def _fail_get(self, url, **kwargs):
                raise httpx.ConnectError("network down")

            with patch.object(httpx.AsyncClient, "get", new=_fail_get):
                res3 = fetch_hybrid_sourcing_candidates(niche="户外露营", count=4, allow_live=True, db_path=str(db_path))
                assert len(res3["items"]) == 4
                assert res3["source_stats"]["sim_count"] == 4
        finally:
            close_db_connections(db_path)
            reset_schema_cache(db_path)
            if prev_force is None:
                os.environ.pop("ECOM_FORCE_MOCK", None)
            else:
                os.environ["ECOM_FORCE_MOCK"] = prev_force
            if prev_db is None:
                os.environ.pop("ECOM_TEST_DB_PATH", None)
            else:
                os.environ["ECOM_TEST_DB_PATH"] = prev_db


def test_zero_cost_studio_image_and_mp4_video() -> None:
    """2. 验证零费用高清影棚主图 PNG 与 Ken Burns H.264 MP4 视频合成质量。"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        png_path = tmp / "studio.png"
        render_studio_product_image(png_path, title="极简磁吸台灯", category="智能家居", price_usd=49.99, variant_idx=0)
        assert png_path.is_file() and png_path.stat().st_size > 10_000
        with Image.open(png_path) as im:
            assert im.size == (800, 800)

        if shutil.which("ffmpeg"):
            mp4_path = tmp / "promo.mp4"
            ok = render_kenburns_promo_video(png_path, mp4_path, title="极简磁吸台灯", ratio="16:9", duration_sec=1.2, fps=10)
            assert ok is True
            raw = mp4_path.read_bytes()
            assert len(raw) > 5_000 and b"ftyp" in raw[:32]


def test_eight_stage_closed_loop_and_pnl_exact_balance() -> None:
    """3. 验证完整 8 段全链路（含用券下单、6 段履约、异常放行、RMA 退货回库冲账、0.00 会计精确平账与 L2 反哺）。"""
    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")
    prev_vid = os.environ.get("ECOM_SIM_VIDEO_MP4")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        db_path = tmp / "eight_stage.db"
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(db_path)
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "media")
        # 若有 ffmpeg 自动真实合成 MP4，全链路一并覆盖视频素材上线投放赛马
        os.environ["ECOM_SIM_VIDEO_MP4"] = "1"

        client = TestClient(app)
        try:
            # ① 选品 -> ② 生图 -> ③ 生视频 -> ④ 上架独立站
            ctx = run_sourcing_step("智能香薰台灯 Pro", estimated_cost_usd=10.0, use_store_memory=False)
            ctx.pricing.selling_price_usd = 50.0
            ctx = run_creative_step(ctx, image_count=1, use_store_memory=False)
            ctx = run_video_step(ctx, force=True, video_size="768P")
            add_custom_supplier_quote(
                ctx.product_id,
                name="测试源头直供厂",
                region="广东·深圳",
                unit_cost_usd=10.0,
                moq=20,
                lead_time_days=5,
                set_primary=True,
                db_path=str(db_path),
            )
            ctx = run_publish_step(ctx, publish_immediately=True, channel="self_hosted")
            pid = ctx.product_id
            erp = ErpService(str(db_path))
            erp.ensure_inventory_for_product(ctx, default_qty=10, safety_stock=2)

            # ⑤ 开启多渠道投放并验证创意赛马包含图+视频（如有 ffmpeg）
            r_cmp = client.post("/api/growth/campaigns", json={"product_id": pid, "channels": ["tiktok", "meta"], "daily_budget_usd": 80.0})
            assert r_cmp.status_code == 200 and r_cmp.json()["created"] == 2

            # ⑥ 记录访客点击与加购弃购 -> 使用 WELCOME10 优惠券下单 2 笔
            r_evt = client.post("/api/store/events", json={"stage": "add_to_cart", "product_id": pid, "session_id": "s_vip_1", "value_usd": 50.0, "channel": "tiktok"})
            assert r_evt.status_code == 200

            r_val = client.post("/api/store/coupons/validate", json={"code": "WELCOME10", "subtotal_usd": 50.0})
            assert r_val.status_code == 200 and r_val.json()["valid"] is True and r_val.json()["discount_usd"] == 5.0

            o1 = client.post(
                "/api/store/orders",
                json={
                    "product_id": pid,
                    "quantity": 1,
                    "customer_name": "Alice",
                    "customer_email": "alice@test.com",
                    "coupon_code": "WELCOME10",
                    "channel": "tiktok",
                    "session_id": "s_vip_1",
                },
            ).json()
            assert o1["total_usd"] == 45.0 and o1["discount_usd"] == 5.0 and o1["tracking_no"].startswith("YT")
            o2 = client.post(
                "/api/store/orders",
                json={
                    "product_id": pid,
                    "quantity": 1,
                    "customer_name": "Alice",
                    "customer_email": "alice@test.com",
                    "channel": "meta",
                },
            ).json()
            assert o2["total_usd"] == 50.0

            # 验证弃购已被同一 session 闭环成 recovered，客户累计 2 单自动晋升 repeat
            crm_ov = get_crm_overview(db_path=str(db_path))
            alice = next(c for c in crm_ov["customers"] if c["email"] == "alice@test.com")
            assert alice["orders_count"] == 2 and alice["tier"] == "repeat" and alice["ltv_usd"] == 95.0
            assert crm_ov["summary"]["recovered_carts"] == 1

            # ⑦ 订单 1 完整推进 6 段到达 delivered；订单 2 触发清关异常再人工放行
            s1, s2 = o1["shipment_id"], o2["shipment_id"]
            for st in ("allocated", "packed", "customs", "in_transit", "delivered"):
                r_adv = client.post(f"/api/fulfillment/shipments/{s1}/advance", json={"target_status": st})
                assert r_adv.status_code == 200 and r_adv.json()["status"] == st

            r_trk = client.get(f"/api/store/track?q={o1['tracking_no']}")
            assert r_trk.status_code == 200
            assert r_trk.json()["status"] == "delivered" and len(r_trk.json()["events"]) == 6

            r_exc = client.post(f"/api/fulfillment/shipments/{s2}/advance", json={"trigger_exception": True, "exception_reason": "海关抽检"})
            assert r_exc.status_code == 200 and r_exc.json()["status"] == "exception"
            r_res = client.post(f"/api/fulfillment/shipments/{s2}/resolve", json={"memo": "核验放行"})
            assert r_res.status_code == 200 and r_res.json()["status"] == "in_transit"

            # 订单 2 执行 RMA 退货退款 + 完好回库，并严格校验库存回补与 P&L 绝对精确平衡
            stock_before_rma = erp.get_inventory(pid)["stock_qty"]
            assert stock_before_rma == 8
            r_rma = client.post(f"/api/fulfillment/orders/{o2['order_id']}/refund", json={"reason": "尺寸不合适", "restock": True})
            assert r_rma.status_code == 200 and r_rma.json()["restock_qty"] == 1
            assert erp.get_inventory(pid)["stock_qty"] == 9

            # 幂等防重复退款
            assert client.post(f"/api/fulfillment/orders/{o2['order_id']}/refund").status_code == 400

            # ⑧ 对账审计：核对利润表汇总值与 erp_finance_ledger 逐条聚合完全相等（0.00 误差）
            fin = erp.get_finance_summary()
            conn = get_conn(db_path)
            raw_sums = {
                str(r["category"]): round(float(r["s"] or 0.0), 2)
                for r in conn.execute("SELECT category, SUM(amount_usd) AS s FROM erp_finance_ledger GROUP BY category").fetchall()
            }
            expected_net = round(
                raw_sums.get("revenue", 0.0)
                - raw_sums.get("cogs", 0.0)
                - raw_sums.get("shipping", 0.0)
                - raw_sums.get("payment_fee", 0.0)
                - raw_sums.get("ad_spend", 0.0)
                - raw_sums.get("refund", 0.0)
                - raw_sums.get("coupon_discount", 0.0)
                - fin["ai_cost_usd"],
                2,
            )
            assert fin["operating_net_profit_usd"] == expected_net
            # 一单正常成交($50 - $5券 - $10成本 - $4.5物流 - $1.61手续费) + 一单退货沉没($4.5物流 + $1.75手续费)
            assert fin["coupon_discount_usd"] == 5.0
            assert fin["refund_usd"] == 50.0
            assert fin["cogs_usd"] == 10.0  # 仅保留未退货的第 1 单成本

            # 一键 30 天推演 + ROAS/退货反哺 L2 选品记忆
            r_days = client.post("/api/sim/advance-days", json={"days": 10})
            assert r_days.status_code == 200 and r_days.json()["days_simulated"] == 10
            assert client.get("/api/memory").json()["rule_count"] >= 1
        finally:
            close_db_connections(db_path)
            reset_schema_cache(db_path)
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
            if prev_vid is None:
                os.environ.pop("ECOM_SIM_VIDEO_MP4", None)
            else:
                os.environ["ECOM_SIM_VIDEO_MP4"] = prev_vid


def test_concurrent_orders_zero_oversell() -> None:
    """4. 验证 8 线程并发抢购库存仅剩 3 件商品时，严格成交 3 笔、失败 5 笔且最终库存精确为 0。"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "concurrent_stock.db"
        ledger = EcomLedger(str(db_path))
        erp = ErpService(str(db_path))
        from tests.test_phase1_v2_foundation import _make_sample_ctx

        test_ctx = _make_sample_ctx(77, status="published")
        ledger.save_product(test_ctx)
        erp.ensure_inventory_for_product(test_ctx, default_qty=3, safety_stock=1)

        def _try_buy(idx: int) -> bool:
            try:
                ErpService(str(db_path)).place_order_with_erp(
                    test_ctx,
                    StoreOrder(
                        order_id=f"ord_conc_{idx}",
                        product_id=test_ctx.product_id,
                        product_title=test_ctx.raw_title,
                        unit_price_usd=49.9,
                        total_usd=49.9,
                        customer_name=f"Buyer{idx}",
                        customer_email=f"b{idx}@example.com",
                    ),
                )
                return True
            except ValueError:
                return False

        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                outcomes = list(pool.map(_try_buy, range(8)))
            assert sum(1 for ok in outcomes if ok) == 3
            assert sum(1 for ok in outcomes if not ok) == 5
            assert ErpService(str(db_path)).get_inventory(test_ctx.product_id)["stock_qty"] == 0
        finally:
            close_db_connections(db_path)
            reset_schema_cache(db_path)


def test_roas_guardrails_and_stress_500() -> None:
    """5. 验证 ROAS >= 2.8 自动提预算放量 scaling、ROAS < 1.0 熔断 paused_roas 及 500 SKU 全链路隔离压测。"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "roas_rules.db"
        ledger = EcomLedger(str(db_path))
        from tests.test_phase1_v2_foundation import _make_sample_ctx

        p_good = _make_sample_ctx(10, status="published")
        p_bad = _make_sample_ctx(11, status="published")
        ledger.save_products_batch([p_good, p_bad])

        c_good = launch_campaigns_for_product(p_good.product_id, channels=["tiktok"], daily_budget_usd=60.0, db_path=str(db_path))[0]
        c_bad = launch_campaigns_for_product(p_bad.product_id, channels=["meta"], daily_budget_usd=80.0, db_path=str(db_path))[0]

        conn = get_conn(db_path)
        conn.execute("UPDATE ad_campaigns SET total_spend_usd = 40.0, gmv_usd = 160.0, roas = 4.0 WHERE campaign_id = ?", (c_good["campaign_id"],))
        conn.execute("UPDATE ad_campaigns SET total_spend_usd = 50.0, gmv_usd = 20.0, roas = 0.4 WHERE campaign_id = ?", (c_bad["campaign_id"],))

        try:
            res = apply_roas_guardrails(db_path=str(db_path))
            assert res["scaled_count"] == 1 and res["paused_count"] == 1
            ov = get_growth_overview(db_path=str(db_path))
            by_id = {c["campaign_id"]: c for c in ov["campaigns"]}
            assert by_id[c_good["campaign_id"]]["status"] == "scaling"
            assert by_id[c_good["campaign_id"]]["daily_budget_usd"] == 78.0
            assert by_id[c_bad["campaign_id"]]["status"] == "paused_roas"
        finally:
            close_db_connections(db_path)
            reset_schema_cache(db_path)

    # 校验 /api/sim/stress-test 500 SKU 全链路隔离压测接口
    client = TestClient(app)
    r_stress = client.post("/api/sim/stress-test", json={"sku_count": 500, "persist_to_live": False})
    assert r_stress.status_code == 200, r_stress.text
    sdata = r_stress.json()
    assert sdata["isolated"] is True and sdata["sku_count"] == 500
    assert sdata["campaigns_count"] == 1000
    assert sdata["v2_summary_total"] == 500 and sdata["erp_sku_count"] == 500
    assert sdata["timings_ms"]["dashboard_full_query"] < 60.0


def test_sse_event_bus_delivery() -> None:
    """6. 验证进程内实时事件总线可精准推送增量消息至 SSE 订阅协程。"""

    async def _run():
        sub = subscribe_events()
        _, q = sub
        try:
            publish_event("sim.tick", {"sim_day": 3, "orders": 12})
            evt = await asyncio.wait_for(q.get(), timeout=1.0)
            assert evt["type"] == "sim.tick" and evt["data"]["orders"] == 12
        finally:
            unsubscribe_events(sub)

    asyncio.run(_run())
