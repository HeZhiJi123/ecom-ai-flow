"""供应链选厂比价、打样状态机、上架硬门禁与 ERP 采购成本闭环测试。"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time

from fastapi.testclient import TestClient

from ecom_core.cost_tracker import EcomLedger
from ecom_core.db import close_db_connections, get_conn, reset_schema_cache
from ops_dashboard.app import app


def _restore_env(prev: dict[str, str | None]) -> None:
    for key, val in prev.items():
        if val is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = val


def test_supply_chain_sourcing_sample_gate_and_erp_linkage() -> None:
    """验证 3 候选厂匹配、未锁主厂上架硬拦截、打样流转、锁厂成本反写及 PO/名录联动。"""
    prev = {
        "ECOM_FORCE_MOCK": os.environ.get("ECOM_FORCE_MOCK"),
        "ECOM_TEST_DB_PATH": os.environ.get("ECOM_TEST_DB_PATH"),
        "ECOM_TEST_MEDIA_DIR": os.environ.get("ECOM_TEST_MEDIA_DIR"),
    }
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        db_path = tmp / "supply_gate.db"
        media_dir = tmp / "media"
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(db_path)
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(media_dir)

        try:
            with TestClient(app) as client:
                # 1. 选品 -> 自动匹配 3 家产业带候选厂并生成 1688 比价外链
                r_job = client.post(
                    "/api/jobs/pipeline",
                    json={"source_input": "黑胡桃木桌面磁吸无线充底座", "estimated_cost_usd": 9.0, "image_count": 1},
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

                r_sup = client.get(f"/api/products/{pid}/suppliers")
                assert r_sup.status_code == 200, r_sup.text
                sup_data = r_sup.json()
                assert sup_data["supplier_status"] == "unconfirmed"
                assert "s.1688.com" in sup_data["sourcing_1688_url"]
                quotes = sup_data["quotes"]
                assert len(quotes) == 3
                assert all("s.1688.com" in str(q.get("sourcing_url") or "") for q in quotes)

                # 2. 硬门禁：未确认主供应商不可正式上架（400），但允许存草稿（200 -> draft）
                r_block = client.post(
                    f"/api/products/{pid}/publish",
                    json={"publish_immediately": True, "channel": "self_hosted"},
                )
                assert r_block.status_code == 400, r_block.text
                assert "供应链门禁拦截" in r_block.json()["detail"]

                r_draft = client.post(
                    f"/api/products/{pid}/publish",
                    json={"publish_immediately": False, "channel": "self_hosted"},
                )
                assert r_draft.status_code == 200, r_draft.text
                assert r_draft.json()["status"] == "draft"

                # 3. 寄样/质检状态机流转：sampling -> passed，并校验持久化
                q_pri = quotes[0]
                q_bkp = quotes[1]
                r_smp1 = client.post(
                    f"/api/products/{pid}/suppliers/{q_pri['quote_id']}/sample",
                    json={"sample_status": "sampling", "sample_note": "已发顺丰打样"},
                )
                assert r_smp1.status_code == 200, r_smp1.text
                r_smp2 = client.post(
                    f"/api/products/{pid}/suppliers/{q_pri['quote_id']}/sample",
                    json={"sample_status": "passed", "sample_note": "磁吸吸力与外观抽检合格"},
                )
                assert r_smp2.status_code == 200, r_smp2.text
                persisted_q = next(
                    x for x in client.get(f"/api/products/{pid}/suppliers").json()["quotes"] if x["quote_id"] == q_pri["quote_id"]
                )
                assert persisted_q["sample_status"] == "passed"
                assert persisted_q["sample_note"] == "磁吸吸力与外观抽检合格"

                # 先为商品初始化一条 ERP 库存行，以验证锁厂后同步改写 erp_inventory.unit_cost_usd
                r_inv_init = client.post(
                    f"/api/erp/inventory/{pid}",
                    headers={"X-ERP-Role": "supply_chain"},
                    json={"stock_qty": 5, "safety_stock": 4},
                )
                assert r_inv_init.status_code == 200, r_inv_init.text

                # 4. 锁定备用厂与主供应商，校验 DB + Blob + ERP 库存单价原子同步，且正式上架解锁 200
                r_bkp = client.post(
                    f"/api/products/{pid}/suppliers/confirm",
                    json={"quote_id": q_bkp["quote_id"], "role": "backup"},
                )
                assert r_bkp.status_code == 200, r_bkp.text
                assert r_bkp.json()["supply_chain"]["backup_supplier"]["quote_id"] == q_bkp["quote_id"]

                r_pri = client.post(
                    f"/api/products/{pid}/suppliers/confirm",
                    json={"quote_id": q_pri["quote_id"], "role": "primary"},
                )
                assert r_pri.status_code == 200, r_pri.text
                pri_payload = r_pri.json()
                assert pri_payload["supply_chain"]["supplier_status"] == "confirmed"
                pri_name = str(q_pri["supplier_name"])
                pri_cost = float(q_pri["unit_cost_usd"])

                conn = get_conn(db_path)
                prow = conn.execute(
                    "SELECT supplier_status, primary_supplier_name, cost_usd FROM products WHERE product_id = ?",
                    (pid,),
                ).fetchone()
                assert prow is not None
                assert prow["supplier_status"] == "confirmed"
                assert prow["primary_supplier_name"] == pri_name
                assert float(prow["cost_usd"]) == pri_cost

                ctx_fresh = EcomLedger(str(db_path)).get_product(pid)
                assert ctx_fresh is not None
                assert float(ctx_fresh.sourcing.estimated_cost_usd) == pri_cost

                inv_row = conn.execute(
                    "SELECT unit_cost_usd FROM erp_inventory WHERE product_id = ?",
                    (pid,),
                ).fetchone()
                assert inv_row is not None
                assert float(inv_row["unit_cost_usd"]) == pri_cost

                r_pub = client.post(
                    f"/api/products/{pid}/publish",
                    json={"publish_immediately": True, "channel": "self_hosted"},
                )
                assert r_pub.status_code == 200, r_pub.text
                assert r_pub.json()["status"] == "published"

                # 5. 手动采购单与低库存自动采购单均落库真实主供应商名称与单价
                r_po_man = client.post(
                    "/api/erp/purchase-orders",
                    headers={"X-ERP-Role": "supply_chain"},
                    json={"product_id": pid, "qty": 30},
                )
                assert r_po_man.status_code == 200, r_po_man.text
                man_po = r_po_man.json()
                assert man_po["supplier_name"] == pri_name
                assert float(man_po["unit_cost_usd"]) == pri_cost

                # 入库完成后，为验证未完结自动 PO 先将旧单验收并把库存设为 5（安全线 4）再下单 2 件触发自动补货
                client.post(
                    f"/api/erp/purchase-orders/{man_po['po_id']}/receive",
                    headers={"X-ERP-Role": "supply_chain"},
                )
                client.post(
                    f"/api/erp/inventory/{pid}",
                    headers={"X-ERP-Role": "supply_chain"},
                    json={"stock_qty": 5, "safety_stock": 4},
                )
                r_ord = client.post(
                    "/api/store/orders",
                    json={
                        "product_id": pid,
                        "quantity": 2,
                        "customer_name": "Liam",
                        "customer_email": "liam@example.com",
                    },
                )
                assert r_ord.status_code == 200, r_ord.text
                auto_po_id = r_ord.json()["auto_po_id"]
                assert auto_po_id

                ov = client.get("/api/erp/overview").json()
                auto_po = next(po for po in ov["purchase_orders"] if po["po_id"] == auto_po_id)
                assert auto_po["supplier_name"] == pri_name
                assert float(auto_po["unit_cost_usd"]) == pri_cost

                # 6. 人工新增自定义报价设为主厂 + ERP 名录新增工厂 -> 校验名录聚合汇总准确一致
                r_custom = client.post(
                    f"/api/products/{pid}/suppliers/custom",
                    json={
                        "name": "东莞精密声学直供厂",
                        "region": "广东·东莞",
                        "unit_cost_usd": 6.66,
                        "moq": 40,
                        "lead_time_days": 5,
                        "certifications": "CE / FCC",
                        "set_primary": True,
                    },
                )
                assert r_custom.status_code == 200, r_custom.text
                assert r_custom.json()["supply_chain"]["primary_supplier"]["supplier_name"] == "东莞精密声学直供厂"
                inv_after_custom = conn.execute(
                    "SELECT unit_cost_usd FROM erp_inventory WHERE product_id = ?",
                    (pid,),
                ).fetchone()
                assert float(inv_after_custom["unit_cost_usd"]) == 6.66

                r_new_sup = client.post(
                    "/api/erp/suppliers",
                    headers={"X-ERP-Role": "supply_chain"},
                    json={
                        "name": "义乌优品包装外贸厂",
                        "region": "浙江·义乌",
                        "specialty_category": "居家收纳",
                        "certifications": "ISO9001",
                        "moq": 100,
                        "lead_time_days": 4,
                    },
                )
                assert r_new_sup.status_code == 200, r_new_sup.text

                r_dir = client.get("/api/erp/suppliers")
                assert r_dir.status_code == 200, r_dir.text
                dir_data = r_dir.json()
                assert dir_data["summary"]["supplier_count"] == 18
                assert dir_data["summary"]["confirmed_sku_count"] == 1
                dir_names = {s["name"] for s in dir_data["suppliers"]}
                assert {"东莞精密声学直供厂", "义乌优品包装外贸厂"}.issubset(dir_names)
        finally:
            close_db_connections(db_path)
            reset_schema_cache(db_path)
            _restore_env(prev)
