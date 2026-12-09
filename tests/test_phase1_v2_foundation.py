"""Phase 1 架构地基单元测试：V1->V2 无损迁移、零连接泄漏、持久化任务队列、原生异步 DAG 与 500 品门禁。"""

from __future__ import annotations

import asyncio
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import uuid

from fastapi.testclient import TestClient

from ecom_core.cost_tracker import EcomLedger
from ecom_core.dag_engine import run_native_dag_batch_async
from ecom_core.db import close_db_connections, ensure_schema, get_conn, reset_schema_cache
from ecom_core.erp_service import ErpService
from ecom_core.job_queue import _JOBS, create_job, get_job, list_jobs, recover_interrupted_jobs, update_job
from ecom_core.memory_service import StoreMemoryService
from ecom_core.models import GeneratedAsset, ListingCopy, PricingConfig, ProductContext, SourcingReport, StoreOrder
from ecom_core.workflow_runner import load_active_flow
from ops_dashboard.app import app


def _make_sample_ctx(idx: int, status: str = "published") -> ProductContext:
    pid = f"prod_{idx:04d}_{uuid.uuid4().hex[:4]}"
    return ProductContext(
        product_id=pid,
        run_id=f"run_{idx:04d}",
        raw_title=f"Minimalist Warm Camp Lamp #{idx}",
        status=status,  # type: ignore[arg-type]
        sourcing=SourcingReport(
            score=88,
            estimated_cost_usd=9.5,
            suggested_price_usd=49.9,
            estimated_margin_pct=81.0,
            compliance_status="green",
        ),
        listing=ListingCopy(
            title=f"Minimalist Warm Camp Lamp #{idx}",
            bullet_points=["Warm dimming", "USB-C fast charge"],
            seo_tags=["camp", "lantern", "minimalist"],
        ),
        pricing=PricingConfig(selling_price_usd=49.9),
        generated_assets=[
            GeneratedAsset(
                asset_id=f"img_{idx}_1",
                asset_type="image",
                local_path=f"/tmp/img_{idx}.png",
                preview_url=f"/media/p/img_{idx}.png",
                adopted=True,
                model_used="mock-img",
            ),
            GeneratedAsset(
                asset_id=f"vid_{idx}_1",
                asset_type="video",
                local_path=f"/tmp/vid_{idx}.mp4",
                preview_url=f"/media/p/vid_{idx}.mp4",
                adopted=(idx % 2 == 0),
                model_used="mock-vid",
            ),
        ],
    )


def test_v1_lossless_migration_and_backup() -> None:
    """1. 验证纯 V1 真实结构库（含僵尸 cost_logs）无损迁入 V2、生成 .v1.bak、建全 15+ 索引。"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "legacy_v1.db"
        conn = sqlite3.connect(db_path)
        now = datetime.now().isoformat(timespec="seconds")
        c1 = _make_sample_ctx(0, status="published")
        c2 = _make_sample_ctx(1, status="pending_review")

        conn.executescript(
            """
            CREATE TABLE products (
                product_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                raw_title TEXT,
                status TEXT NOT NULL,
                total_cost_usd REAL DEFAULT 0.0,
                context_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE orders (
                order_id TEXT PRIMARY KEY,
                product_id TEXT NOT NULL,
                product_title TEXT NOT NULL,
                locale TEXT NOT NULL DEFAULT 'en',
                currency TEXT NOT NULL DEFAULT 'USD',
                quantity INTEGER NOT NULL DEFAULT 1,
                unit_price_usd REAL NOT NULL,
                total_usd REAL NOT NULL,
                customer_name TEXT NOT NULL,
                customer_email TEXT NOT NULL,
                shipping_country TEXT NOT NULL DEFAULT 'United States',
                status TEXT NOT NULL DEFAULT 'paid',
                created_at TEXT NOT NULL
            );
            CREATE TABLE cost_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id TEXT,
                run_id TEXT,
                stage TEXT,
                provider TEXT,
                model TEXT,
                input_tokens INTEGER,
                output_tokens INTEGER,
                cost_usd REAL,
                duration_ms INTEGER,
                is_mock INTEGER,
                created_at TEXT
            );
            CREATE TABLE erp_employees (
                emp_id TEXT PRIMARY KEY, name TEXT, department TEXT, role TEXT, commission_pct REAL, created_at TEXT
            );
            CREATE TABLE erp_inventory (
                product_id TEXT PRIMARY KEY, sku TEXT UNIQUE, stock_qty INTEGER, safety_stock INTEGER,
                unit_cost_usd REAL, warehouse TEXT, owner_id TEXT, updated_at TEXT
            );
            CREATE TABLE erp_purchase_orders (
                po_id TEXT PRIMARY KEY, product_id TEXT, sku TEXT, product_title TEXT, supplier_name TEXT,
                qty INTEGER, unit_cost_usd REAL, total_cost_usd REAL, status TEXT, trigger_type TEXT,
                created_by TEXT, received_by TEXT, created_at TEXT, received_at TEXT
            );
            CREATE TABLE erp_finance_ledger (
                entry_id TEXT PRIMARY KEY, ref_type TEXT, ref_id TEXT, product_id TEXT,
                category TEXT, direction TEXT, amount_usd REAL, memo TEXT, created_at TEXT
            );
            CREATE TABLE store_memories (
                rule_id TEXT PRIMARY KEY, rule_type TEXT, content TEXT, source TEXT,
                pinned INTEGER, enabled INTEGER, created_at TEXT, updated_at TEXT
            );
            """
        )
        conn.execute(
            "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (c1.product_id, c1.run_id, c1.raw_title, c1.status, 0.15, c1.model_dump_json(), now, now),
        )
        conn.execute(
            "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (c2.product_id, c2.run_id, c2.raw_title, c2.status, 0.08, c2.model_dump_json(), now, now),
        )
        conn.execute(
            "INSERT INTO orders VALUES (?, ?, ?, 'en', 'USD', 2, 49.9, 99.8, 'Bob', 'b@example.com', 'US', 'paid', ?)",
            ("ord_v1_01", c1.product_id, c1.raw_title, now),
        )
        conn.execute(
            "INSERT INTO cost_logs (product_id, run_id, stage, provider, model, input_tokens, output_tokens, cost_usd, duration_ms, is_mock, created_at) VALUES (?, ?, 'sourcing', 'deepseek', 'deepseek-chat', 100, 150, 0.01, 420, 0, ?)",
            (c1.product_id, c1.run_id, now),
        )
        conn.execute(
            "INSERT INTO erp_finance_ledger VALUES ('fin_v1_1', 'order', 'ord_v1_01', ?, 'revenue', 'in', 99.8, 'v1 order', ?)",
            (c1.product_id, now),
        )
        conn.execute(
            "INSERT INTO store_memories VALUES ('mem_v1_1', 'visual', '柔和漫反射自然光影', 'manual', 1, 1, ?, ?)",
            (now, now),
        )
        conn.commit()
        conn.close()

        ensure_schema(db_path)

        # 验证备份文件、僵尸表销毁与迁入、冷热分离以及索引完整性
        assert Path(f"{db_path}.v1.bak").is_file()
        c_v2 = get_conn(db_path)
        has_cost_logs = c_v2.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cost_logs'").fetchone()
        assert has_cost_logs is None
        ai_cnt = c_v2.execute("SELECT COUNT(*) FROM ai_cost_events").fetchone()[0]
        assert ai_cnt == 1

        idx_cnt = c_v2.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'").fetchone()[0]
        assert idx_cnt >= 15

        hot_row = c_v2.execute(
            "SELECT context_json, hero_image_url, selling_price_usd, assets_count, adopted_count FROM products WHERE product_id = ?",
            (c1.product_id,),
        ).fetchone()
        assert hot_row["context_json"] == ""
        assert hot_row["hero_image_url"] == c1.generated_assets[0].preview_url
        assert abs(float(hot_row["selling_price_usd"]) - 49.9) < 1e-4
        assert int(hot_row["assets_count"]) == 2 and int(hot_row["adopted_count"]) == 2

        ledger = EcomLedger(str(db_path))
        erp = ErpService(str(db_path))
        mem = StoreMemoryService(str(db_path))
        metrics = ledger.get_ops_metrics()
        assert metrics["total_products"] == 2
        assert metrics["published_count"] == 1
        assert metrics["orders_count"] == 1
        assert abs(metrics["total_revenue_usd"] - 99.8) < 1e-4
        assert abs(metrics["total_cost_usd"] - 0.23) < 1e-4
        assert abs(erp.get_finance_summary()["revenue_usd"] - 99.8) < 1e-4
        assert len(mem.list_rules()) == 1
        assert ledger.get_product(c1.product_id) is not None
        close_db_connections(db_path)


def test_windows_sqlite_zero_handle_leak() -> None:
    """2. 验证显式关闭连接池后可立即删除 SQLite 文件（零 WinError 32 锁库残留）。"""
    tmp = Path(tempfile.mkdtemp(prefix="ecom_leak_"))
    db_path = tmp / "leak_check.db"
    try:
        ledger = EcomLedger(str(db_path))
        erp = ErpService(str(db_path))
        ctx = _make_sample_ctx(9, status="published")
        ledger.save_product(ctx)
        erp.ensure_inventory_for_product(ctx)
        _ = ledger.get_ops_metrics()
        _ = erp.get_erp_overview()

        close_db_connections(db_path)
        os.remove(db_path)
        assert not db_path.exists()
    finally:
        close_db_connections(db_path)
        for p in tmp.glob("*"):
            try:
                p.unlink()
            except OSError:
                pass
        try:
            tmp.rmdir()
        except OSError:
            pass


def test_persistent_job_queue_and_recovery() -> None:
    """3. 验证任务队列写入 SQLite 后清理内存仍可查回，且重启恢复自动标为 interrupted。"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = str(Path(tmpdir) / "jobs.db")
        j1 = create_job("pipeline", title="Persist Job A", db_path=db_path)
        j2 = create_job("autopilot", title="Persist Job B", db_path=db_path)
        update_job(j1.job_id, db_path=db_path, status="running", progress=42, stage="生图中")
        update_job(j2.job_id, db_path=db_path, status="completed", progress=100, stage="已完成")

        # 模拟进程重启后清空内存字典
        _JOBS.pop(j1.job_id, None)
        _JOBS.pop(j2.job_id, None)

        recovered_cnt = recover_interrupted_jobs(db_path=db_path)
        assert recovered_cnt >= 1
        snap1 = get_job(j1.job_id, db_path=db_path)
        snap2 = get_job(j2.job_id, db_path=db_path)
        assert snap1 is not None and snap1["status"] == "interrupted"
        assert snap2 is not None and snap2["status"] == "completed"
        assert len(list_jobs(limit=10, db_path=db_path)) >= 2
        close_db_connections(db_path)


def test_native_dag_async_batch_and_topology() -> None:
    """4. 验证原生异步 DAG 并发批处理（零 lfx 运行时参与）。"""
    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        db_path = tmp / "batch_dag.db"
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(db_path)
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "media")
        try:
            bundle = load_active_flow(prefer_live_db=False)
            tweaks_list = [
                {
                    "EcomSourcingComponent": {"auto_discover": False, "source_input": f"Nordic Desk Fan #{i}", "estimated_cost_usd": 8.0},
                    "EcomCreativeComponent": {"image_count": 1, "auto_localize": False},
                    "EcomVideoComponent": {"video_policy": "skip"},
                    "EcomReviewReworkComponent": {"review_action": "wait_for_review"},
                    "EcomShopifyPublishComponent": {"channel": "self_hosted", "publish_immediately": False, "sync_erp_inventory": True},
                }
                for i in range(8)
            ]
            outs = asyncio.run(run_native_dag_batch_async(tweaks_list, flow_bundle=bundle, max_concurrency=4))
            assert len(outs) == 8
            assert all(o["dag_mode"] == "native_async" and o["final_context_data"].get("product_id") for o in outs)
            assert EcomLedger(str(db_path)).get_ops_metrics()["total_products"] == 8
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


def test_500_sku_performance_and_payload_gates() -> None:
    """5. 500 SKU 规模批量落盘、关系投影分页刷新、按需详情加载与带宽体积门禁。"""
    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "gate_500.db"
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(db_path)
        try:
            ledger = EcomLedger(str(db_path))
            erp = ErpService(str(db_path))
            prods = [_make_sample_ctx(i, status="published" if i % 2 == 0 else "pending_review") for i in range(500)]
            orders = [
                (
                    p,
                    StoreOrder(
                        order_id=f"ord_500_{i:04d}",
                        product_id=p.product_id,
                        product_title=p.raw_title,
                        unit_price_usd=49.9,
                        total_usd=49.9,
                        customer_name="User",
                        customer_email="u@example.com",
                    ),
                )
                for i, p in enumerate(prods)
                if p.status == "published"
            ]

            t0 = time.perf_counter()
            ledger.save_products_batch(prods)
            erp.ensure_inventory_batch_for_products(prods, default_qty=120, safety_stock=20)
            erp.place_orders_batch_with_erp(orders)
            write_ms = (time.perf_counter() - t0) * 1000
            assert write_ms < 250.0, f"500品批量落盘超限: {write_ms:.2f} ms"

            client = TestClient(app)
            # 预热一次消除首次路由缓存偏差
            client.get("/api/metrics")
            client.get("/api/products?view=summary&page=1&page_size=20")
            client.get("/api/orders?limit=15&include_metrics=false")
            client.get("/api/erp/overview?inventory_limit=15&finance_limit=15&po_limit=20")

            t0 = time.perf_counter()
            rm = client.get("/api/metrics")
            rp = client.get("/api/products?view=summary&page=1&page_size=20")
            ro = client.get("/api/orders?limit=15&include_metrics=false")
            re = client.get("/api/erp/overview?inventory_limit=15&finance_limit=15&po_limit=20")
            refresh_ms = (time.perf_counter() - t0) * 1000

            assert rm.status_code == 200 and rp.status_code == 200 and ro.status_code == 200 and re.status_code == 200
            total_bytes = len(rm.content) + len(rp.content) + len(ro.content) + len(re.content)
            assert total_bytes < 30 * 1024, f"500品刷新净荷超限: {total_bytes} bytes"
            assert refresh_ms < 50.0, f"500品HTTP全刷新超限: {refresh_ms:.2f} ms"

            summary_json = rp.json()
            assert summary_json["total"] == 500 and len(summary_json["items"]) == 20
            assert re.json()["sku_count"] == 500

            # 验证按需单品详情仍能从 product_blobs 完整取回
            target_pid = prods[0].product_id
            r_det = client.get(f"/api/products/{target_pid}")
            assert r_det.status_code == 200
            assert r_det.json()["product_id"] == target_pid
            assert len(r_det.json()["generated_assets"]) == 2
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
