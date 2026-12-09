"""Ecom-AI-Flow 2.0 性能与吞吐基准验证脚本（隔离临时库运行，零污染生产库）。"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import uuid

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _build_template_context():
    from ecom_core.pipeline import (
        run_creative_step,
        run_localize_step,
        run_publish_step,
        run_sourcing_step,
        run_video_step,
    )

    ctx = run_sourcing_step("Portable Smart Camp Lantern", estimated_cost_usd=8.5, use_store_memory=True)
    ctx = run_creative_step(ctx, image_count=2, use_store_memory=True)
    ctx = run_video_step(ctx, force=False)
    ctx = run_localize_step(ctx, locales=["de", "ja"])
    return run_publish_step(ctx, publish_immediately=False, channel="self_hosted")


def main() -> int:
    tmp_root = Path(tempfile.mkdtemp(prefix="ecom_bench100x_"))
    os.environ["ECOM_FORCE_MOCK"] = "true"
    os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp_root / "media")
    os.environ["ECOM_TEST_DB_PATH"] = str(tmp_root / "warmup.db")

    from fastapi.testclient import TestClient
    from ecom_core.cost_tracker import EcomLedger
    from ecom_core.dag_engine import run_native_dag
    from ecom_core.db import close_db_connections, db_transaction, ensure_schema
    from ecom_core.erp_service import ErpService
    from ecom_core.models import StoreOrder
    from ecom_core.workflow_runner import load_active_flow
    from ops_dashboard.app import app

    try:
        tpl = _build_template_context()
        blob_size = len(tpl.model_dump_json().encode("utf-8"))
        print(f"单品样本 Blob 体量: {blob_size} bytes")

        # 1. 原生 DAG 编排 vs 业务管道纯执行开销对比
        bundle = load_active_flow(prefer_live_db=False)
        tweaks = {
            "EcomSourcingComponent": {"auto_discover": False, "source_input": "Portable Camp Lantern", "estimated_cost_usd": 8.5},
            "EcomCreativeComponent": {"image_count": 2, "auto_localize": True},
            "EcomVideoComponent": {"video_policy": "skip"},
            "EcomReviewReworkComponent": {"review_action": "wait_for_review"},
            "EcomShopifyPublishComponent": {"channel": "self_hosted", "publish_immediately": False, "sync_erp_inventory": True},
        }
        t0 = time.perf_counter()
        run_native_dag(tweaks, flow_bundle=bundle)
        t_dag_cold = (time.perf_counter() - t0) * 1000
        t0 = time.perf_counter()
        for _ in range(5):
            run_native_dag(tweaks, flow_bundle=bundle)
        t_dag_warm = (time.perf_counter() - t0) * 1000 / 5
        print(f"[原生 DAG 单品全链路] 冷启动={t_dag_cold:.1f} ms | 热均值={t_dag_warm:.1f} ms")

        async def _dag_sched_bench(n: int = 500) -> float:
            async def _step8(idx: int) -> int:
                for _ in range(8):
                    await asyncio.sleep(0)
                return idx

            ts = time.perf_counter()
            await asyncio.gather(*(_step8(i) for i in range(n)))
            return (time.perf_counter() - ts) * 1000

        sched_500_ms = asyncio.run(_dag_sched_bench(500))
        print(f"[原生 asyncio 500并发调度] total={sched_500_ms:.2f} ms ({sched_500_ms/500:.4f} ms/品)")

        # 2. V2 数据层与端到端 HTTP 刷新对比 (N=100 / 500 / 2000)
        results: dict[int, dict[str, float]] = {}
        client = TestClient(app)

        for n in (100, 500, 2000):
            db_path = tmp_root / f"v2_bench_{n}.db"
            os.environ["ECOM_TEST_DB_PATH"] = str(db_path)
            ensure_schema(db_path)
            ledger = EcomLedger(str(db_path))
            erp = ErpService(str(db_path))

            prods = []
            order_pairs = []
            for i in range(n):
                c = tpl.model_copy(deep=True)
                c.product_id = f"p_{i:04d}_{uuid.uuid4().hex[:4]}"
                c.run_id = f"r_{i:04d}"
                c.raw_title = f"Portable Camp Lantern #{i}"
                c.status = "published" if i % 2 == 0 else "pending_review"
                prods.append(c)
                if c.status == "published":
                    order_pairs.append(
                        (
                            c,
                            StoreOrder(
                                order_id=f"ord_{i:04d}_{uuid.uuid4().hex[:4]}",
                                product_id=c.product_id,
                                product_title=c.raw_title,
                                locale="en",
                                currency="USD",
                                quantity=1,
                                unit_price_usd=49.9,
                                total_usd=49.9,
                                customer_name="Alex",
                                customer_email="alex@example.com",
                                shipping_country="US",
                                status="paid",
                            ),
                        )
                    )

            t0 = time.perf_counter()
            with db_transaction(db_path):
                ledger.save_products_batch(prods)
                erp.ensure_inventory_batch_for_products(prods, default_qty=120, safety_stock=20)
                erp.place_orders_batch_with_erp(order_pairs)
            write_ms = (time.perf_counter() - t0) * 1000

            # 预热一次连接、路由与分页查询计划
            _ = ledger.get_ops_metrics()
            _ = ledger.list_product_summaries(page=1, page_size=20)
            _ = erp.get_erp_overview(inventory_limit=15, finance_limit=15, po_limit=20)
            client.get("/api/metrics")
            client.get("/api/products?view=summary&page=1&page_size=20")
            client.get("/api/orders?limit=15&include_metrics=false")
            client.get("/api/erp/overview?inventory_limit=15&finance_limit=15&po_limit=20")

            # A. 纯 SQL / 服务层耗时（取 3 次暖读均值抹平瞬时后台调度抖动）
            t0 = time.perf_counter()
            for _ in range(3):
                _ = ledger.get_ops_metrics()
            db_metrics_ms = (time.perf_counter() - t0) * 1000 / 3.0

            t0 = time.perf_counter()
            for _ in range(3):
                _ = ledger.list_product_summaries(page=1, page_size=20)
            db_prods_ms = (time.perf_counter() - t0) * 1000 / 3.0

            t0 = time.perf_counter()
            for _ in range(3):
                _ = erp.get_erp_overview(inventory_limit=15, finance_limit=15, po_limit=20)
            db_erp_ms = (time.perf_counter() - t0) * 1000 / 3.0

            # B. 真实 FastAPI HTTP 端到端耗时与网络字节数
            t0 = time.perf_counter()
            r_m = client.get("/api/metrics")
            r_p = client.get("/api/products?view=summary&page=1&page_size=20")
            r_o = client.get("/api/orders?limit=15&include_metrics=false")
            r_e = client.get("/api/erp/overview?inventory_limit=15&finance_limit=15&po_limit=20")
            http_refresh_ms = (time.perf_counter() - t0) * 1000

            assert r_m.status_code == 200
            assert r_p.status_code == 200
            assert r_o.status_code == 200
            assert r_e.status_code == 200

            payload_kb = (
                len(r_m.content) + len(r_p.content) + len(r_o.content) + len(r_e.content)
            ) / 1024.0

            results[n] = {
                "write_ms": write_ms,
                "db_refresh_ms": db_metrics_ms + db_prods_ms + db_erp_ms,
                "db_metrics_ms": db_metrics_ms,
                "db_prods_ms": db_prods_ms,
                "db_erp_ms": db_erp_ms,
                "http_refresh_ms": http_refresh_ms,
                "payload_kb": payload_kb,
            }
            print(
                f"[V2 N={n:<4}] 批量写入={write_ms:6.2f} ms | "
                f"DB刷新={db_metrics_ms + db_prods_ms + db_erp_ms:5.2f} ms "
                f"(metrics={db_metrics_ms:.2f}, prods={db_prods_ms:.2f}, erp={db_erp_ms:.2f}) | "
                f"HTTP全刷新={http_refresh_ms:5.2f} ms | 载荷={payload_kb:5.1f} KB"
            )

        # 3. 验证连接池释放零句柄泄漏
        close_db_connections()
        test_del = tmp_root / "v2_bench_100.db"
        os.remove(test_del)
        print("[连接零泄漏校验] Windows os.remove 删除 SQLite 库成功，无 WinError 32")

        # 4. 校验 Phase 1 硬门禁 (N=500 & N=2000)
        r500 = results[500]
        r2000 = results[2000]
        checks = [
            ("500品批量写库 < 120 ms", r500["write_ms"] < 120.0, f"{r500['write_ms']:.2f} ms"),
            ("500品DB聚合刷新 < 10 ms", r500["db_refresh_ms"] < 10.0, f"{r500['db_refresh_ms']:.2f} ms"),
            ("500品ERP DB聚合 < 5 ms", r500["db_erp_ms"] < 5.0, f"{r500['db_erp_ms']:.2f} ms"),
            ("500品HTTP全刷新 < 45 ms", r500["http_refresh_ms"] < 45.0, f"{r500['http_refresh_ms']:.2f} ms"),
            ("500品HTTP刷新载荷 < 30 KB", r500["payload_kb"] < 30.0, f"{r500['payload_kb']:.1f} KB"),
            ("2000品DB聚合刷新 < 20 ms", r2000["db_refresh_ms"] < 20.0, f"{r2000['db_refresh_ms']:.2f} ms"),
            ("2000品HTTP全刷新 < 55 ms", r2000["http_refresh_ms"] < 55.0, f"{r2000['http_refresh_ms']:.2f} ms"),
            ("2000品HTTP载荷 < 30 KB", r2000["payload_kb"] < 30.0, f"{r2000['payload_kb']:.1f} KB"),
        ]
        failed = False
        print("\n=== Phase 1 硬门禁验收结果 ===")
        for label, ok, actual in checks:
            mark = "PASS" if ok else "FAIL"
            print(f"  [{mark}] {label} -> 实测 {actual}")
            if not ok:
                failed = True
        return 1 if failed else 0
    finally:
        close_db_connections()
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
