"""真实公开跨境数据集快照、连续多日时间轴、幂等导入与概览分析聚合测试。"""

from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
import time

from fastapi.testclient import TestClient

from ecom_core.cost_tracker import EcomLedger
from ecom_core.data_sources import PUBLIC_DATASET_PATH, load_public_crossborder_dataset
from ecom_core.db import close_db_connections, reset_schema_cache
from ecom_core.sim_engine import import_public_crossborder_dataset, run_simulation_days
from ops_dashboard.app import app


def _restore_env(prev: dict[str, str | None]) -> None:
    for key, val in prev.items():
        if val is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = val


def test_public_dataset_snapshot_and_idempotent_import() -> None:
    """校验本地公开跨境快照（UCI/Kaggle + DummyJSON + FakeStore + Fellow）完整性与幂等导入。"""
    assert PUBLIC_DATASET_PATH.is_file(), f"Missing dataset snapshot: {PUBLIC_DATASET_PATH}"
    ds = load_public_crossborder_dataset()
    products = ds.get("products") or []
    assert len(products) >= 20
    assert len(ds.get("daily_weights") or []) >= 14
    assert len(ds.get("country_weights") or {}) >= 4
    source_types = {str(p.get("source_type") or "") for p in products}
    assert {"dummyjson", "fakestore", "shopify_public"}.issubset(source_types)
    assert any(s.get("type") == "kaggle_uci_weights" and int(s.get("count") or 0) > 0 for s in (ds.get("sources") or []))
    assert all(str(p.get("local_image_path") or "") for p in products)

    prev = {
        "ECOM_FORCE_MOCK": os.environ.get("ECOM_FORCE_MOCK"),
        "ECOM_TEST_DB_PATH": os.environ.get("ECOM_TEST_DB_PATH"),
        "ECOM_TEST_MEDIA_DIR": os.environ.get("ECOM_TEST_MEDIA_DIR"),
    }
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "dataset_import.db"
        media_dir = Path(tmpdir) / "media"
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(db_path)
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(media_dir)
        try:
            res1 = import_public_crossborder_dataset(product_count=12, days=30)
            assert res1["imported_products"] == 12
            assert res1["orders_created"] >= 30
            assert res1["already_synced"] is False

            # 二次导入必须严格幂等（不重复插 SKU 与历史订单）
            res2 = import_public_crossborder_dataset(product_count=12, days=30)
            assert res2["imported_products"] == 0
            assert res2["orders_created"] == 0
            assert res2["already_synced"] is True

            # 校验后台纯中文 + 海外商城纯英文 + 真实本地图片落盘
            ledger = EcomLedger(str(db_path))
            prods = ledger.list_products(limit=20)
            assert len(prods) == 12
            for pctx in prods:
                assert re.search(r"[\u4e00-\u9fff]", pctx.raw_title), f"raw_title not Chinese: {pctx.raw_title}"
                assert not re.search(r"[A-Za-z]{4,}", pctx.raw_title), f"English leaked in raw_title: {pctx.raw_title}"
                en_t = pctx.listing.title if pctx.listing else ""
                assert en_t and not re.search(r"[\u4e00-\u9fff]", en_t), f"Chinese leaked in listing.title: {en_t}"
                assert all(not re.search(r"[\u4e00-\u9fff]", bp) for bp in (pctx.listing.bullet_points if pctx.listing else []))
                assert (media_dir / pctx.product_id / "hero.jpg").is_file()

            with TestClient(app) as client:
                ord_res = client.get("/api/orders?limit=20&include_metrics=false")
                assert ord_res.status_code == 200
                ord_json = ord_res.json()
                assert ord_json["summary"]["total_net_profit_usd"] > 0
                assert ord_json["orders"][0]["net_profit_usd"] != 0
                assert "cogs_usd" in ord_json["orders"][0]["profit_breakdown"]

                shp_res = client.get("/api/fulfillment/shipments?limit=24")
                assert shp_res.status_code == 200
                counts = shp_res.json()["counts"]
                active_stages = [k for k, v in counts.items() if int(v or 0) > 0]
                assert len(active_stages) >= 4, f"Expected multi-stage shipments, got {counts}"
                assert counts.get("delivered", 0) > 0

                summaries = {}
                for win in (7, 14, 30):
                    t0 = time.perf_counter()
                    r = client.get(f"/api/analytics/overview?days={win}")
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    assert r.status_code == 200
                    assert elapsed_ms < 80.0, f"Overview analytics too slow: {elapsed_ms:.2f}ms"
                    body = r.json()
                    assert body["days"] == win
                    assert len(body["series"]) == win
                    assert body["active_days"] >= win - 1
                    s = body["summary"]
                    assert isinstance(s["net_margin_pct"], (int, float))
                    assert isinstance(s["period_roas"], (int, float)) and s["period_roas"] >= 0
                    assert isinstance(s["active_sku_count"], int) and s["active_sku_count"] >= 0
                    assert isinstance(s["units_sold"], int) and s["units_sold"] >= 0
                    summaries[win] = s
                    cat_shares = [x["share_pct"] for x in body["breakdown"]["by_category"]]
                    ch_shares = [x["share_pct"] for x in body["breakdown"]["by_channel"]]
                    assert abs(sum(cat_shares) - 100.0) <= 0.2
                    assert abs(sum(ch_shares) - 100.0) <= 0.2
                assert summaries[30]["active_sku_count"] > 0 and summaries[30]["units_sold"] > 0
                assert summaries[7]["gmv_usd"] < summaries[14]["gmv_usd"] < summaries[30]["gmv_usd"]
                assert summaries[7]["orders_count"] < summaries[14]["orders_count"] < summaries[30]["orders_count"]
                assert summaries[7]["units_sold"] < summaries[14]["units_sold"] < summaries[30]["units_sold"]
        finally:
            close_db_connections(db_path)
            reset_schema_cache(db_path)
            _restore_env(prev)


def test_simulation_days_produces_multi_day_timeline() -> None:
    """校验一键推演 N 天后，订单与财务流水分布于多个连续自然日而非堆在同一天。"""
    prev = {
        "ECOM_FORCE_MOCK": os.environ.get("ECOM_FORCE_MOCK"),
        "ECOM_TEST_DB_PATH": os.environ.get("ECOM_TEST_DB_PATH"),
        "ECOM_TEST_MEDIA_DIR": os.environ.get("ECOM_TEST_MEDIA_DIR"),
    }
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "sim_days.db"
        media_dir = Path(tmpdir) / "media"
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(db_path)
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(media_dir)
        try:
            sim_res = run_simulation_days(days=10, ensure_campaigns=True, db_path=str(db_path))
            assert sim_res["days_simulated"] == 10
            assert sim_res["orders_created"] >= 5

            an = EcomLedger(str(db_path)).get_overview_analytics(days=14)
            assert an["active_days"] >= 5, f"Expected multi-day distribution, got active_days={an['active_days']}"
        finally:
            close_db_connections(db_path)
            reset_schema_cache(db_path)
            _restore_env(prev)
