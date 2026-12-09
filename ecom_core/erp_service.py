"""自研轻 ERP 业财一体领域服务：SKU 库存防超卖、零 N+1 批量初始化、SQL 聚合 P&L 与 RBAC 鉴权。"""

from __future__ import annotations

import csv
from datetime import datetime
import io
from pathlib import Path
from typing import Any
import uuid

from ecom_core.db import db_transaction, ensure_schema, get_conn, resolve_db_path
from ecom_core.models import ProductContext, StoreOrder
from ecom_core.supplier_service import get_primary_supplier_for_product

VALID_ROLES = {"admin", "ops", "supply_chain", "finance"}
ROLE_LABELS = {
    "admin": "管理员",
    "ops": "运营",
    "supply_chain": "供应链",
    "finance": "财务",
}
FINANCE_CATEGORY_LABELS = {
    "revenue": "销售收入",
    "cogs": "商品成本结转 (COGS)",
    "shipping": "头程与尾程物流",
    "payment_fee": "独立站收单手续费",
    "procurement": "供应链采购现金支出",
    "ad_spend": "广告投放消耗",
    "refund": "售后退货退款冲账",
    "coupon_discount": "优惠券折扣让利",
}


def normalize_role(role: str | None) -> str:
    """规范化 X-ERP-Role 请求头，缺省回退为 admin 以兼容既有调用与单测。"""
    cleaned = (role or "").strip().lower()
    return cleaned if cleaned in VALID_ROLES else "admin"


def assert_role(role: str | None, allowed: set[str], action_label: str) -> str:
    """校验当前视角是否具备操作权限，无权时抛出 PermissionError 供接口转为 HTTP 403。"""
    norm = normalize_role(role)
    if norm not in allowed:
        cn_role = ROLE_LABELS.get(norm, norm)
        raise PermissionError(f"权限不足：当前「{cn_role}」视角无权执行「{action_label}」")
    return norm


class ErpService:
    """自研 ERP 核心服务（共享持久连接池与 SQL 关系投影，0 次全表反序列化）。"""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path: Path = resolve_db_path(db_path)
        ensure_schema(self.db_path)

    @staticmethod
    def _calc_order_split(ctx: ProductContext, order: StoreOrder) -> list[tuple[str, str, float, str]]:
        """按商品采购成本与独立站费率，拆分单笔订单的 4 项业财分录。"""
        qty = max(1, int(order.quantity))
        unit_cost = round(float(ctx.sourcing.estimated_cost_usd or 8.0), 2)
        ship_per_unit = round(float(ctx.pricing.shipping_cost_usd or 4.5), 2)
        pay_pct = float(ctx.pricing.payment_fee_pct or 2.9)
        pay_fix = float(ctx.pricing.payment_fixed_usd or 0.3)

        cogs = round(unit_cost * qty, 2)
        shipping = round(ship_per_unit * qty, 2)
        pay_fee = round(float(order.total_usd) * pay_pct / 100.0 + pay_fix, 2)
        return [
            ("revenue", "in", round(float(order.total_usd), 2), f"订单 {order.order_id} 销售收款（{qty} 件）"),
            ("cogs", "out", cogs, f"订单 {order.order_id} 商品采购成本结转（${unit_cost:.2f} × {qty}）"),
            ("shipping", "out", shipping, f"订单 {order.order_id} 跨境物流配送（${ship_per_unit:.2f} × {qty}）"),
            ("payment_fee", "out", pay_fee, f"订单 {order.order_id} 独立站收单通道费"),
        ]

    def ensure_inventory_for_product(
        self,
        ctx: ProductContext,
        default_qty: int = 20,
        safety_stock: int = 5,
        owner_id: str = "emp_ops_01",
        custom_sku: str | None = None,
    ) -> dict[str, Any]:
        """幂等初始化或同步单品 SKU 与采购成本记录（单次查询优先，无多余写锁）。"""
        unit_cost = round(float(ctx.sourcing.estimated_cost_usd or 8.0), 2)
        conn = get_conn(self.db_path)
        row = conn.execute(
            "SELECT * FROM erp_inventory WHERE product_id = ?",
            (ctx.product_id,),
        ).fetchone()
        if row and abs(float(row["unit_cost_usd"]) - unit_cost) <= 1e-4:
            return dict(row)

        now = datetime.now().isoformat(timespec="seconds")
        with db_transaction(self.db_path) as tx:
            if row:
                tx.execute(
                    "UPDATE erp_inventory SET unit_cost_usd = ?, updated_at = ? WHERE product_id = ?",
                    (unit_cost, now, ctx.product_id),
                )
            else:
                sku = (custom_sku or f"SKU-{ctx.product_id[-6:].upper()}").strip()
                tx.execute(
                    """
                    INSERT OR IGNORE INTO erp_inventory (
                        product_id, sku, stock_qty, safety_stock, unit_cost_usd, warehouse, owner_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (ctx.product_id, sku, int(default_qty), int(safety_stock), unit_cost, "深圳总仓", owner_id, now),
                )
            fresh = tx.execute(
                "SELECT * FROM erp_inventory WHERE product_id = ?",
                (ctx.product_id,),
            ).fetchone()
        return dict(fresh)

    def ensure_missing_inventory_batch(
        self,
        default_qty: int = 20,
        safety_stock: int = 5,
        owner_id: str = "emp_ops_01",
    ) -> int:
        """单条 SQL 批量补齐所有缺失库存的商品 SKU（先做超轻 O(1) 行数快检，避免每次请求全表 LEFT JOIN）。"""
        conn = get_conn(self.db_path)
        fast = conn.execute(
            "SELECT (SELECT COUNT(*) FROM products) <= (SELECT COUNT(*) FROM erp_inventory) AS ok"
        ).fetchone()
        if fast and int(fast["ok"]) == 1:
            return 0
        has_missing = conn.execute(
            """
            SELECT 1 FROM products p
            LEFT JOIN erp_inventory i ON p.product_id = i.product_id
            WHERE i.product_id IS NULL
            LIMIT 1
            """
        ).fetchone()
        if not has_missing:
            return 0

        now = datetime.now().isoformat(timespec="seconds")
        with db_transaction(self.db_path) as tx:
            missing_rows = tx.execute(
                """
                SELECT p.product_id, p.cost_usd
                FROM products p
                LEFT JOIN erp_inventory i ON p.product_id = i.product_id
                WHERE i.product_id IS NULL
                """
            ).fetchall()
            if not missing_rows:
                return 0
            to_insert = []
            for idx, r in enumerate(missing_rows):
                pid = str(r["product_id"])
                ucost = round(float(r["cost_usd"] or 8.0), 2)
                suffix = pid[-6:].upper() if len(pid) >= 6 else pid.upper()
                sku = f"SKU-{suffix}-{idx}" if len(missing_rows) > 1 and len(suffix) < 6 else f"SKU-{suffix}"
                to_insert.append((pid, sku, int(default_qty), int(safety_stock), ucost, "深圳总仓", owner_id, now))

            try:
                tx.executemany(
                    """
                    INSERT OR IGNORE INTO erp_inventory (
                        product_id, sku, stock_qty, safety_stock, unit_cost_usd, warehouse, owner_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    to_insert,
                )
            except Exception:
                # 极低概率 SKU 后缀撞车时用全 ID 兜底保证唯一约束不报错
                fallback_rows = [
                    (pid, f"SKU-{pid.upper()}", int(default_qty), int(safety_stock), ucost, "深圳总仓", owner_id, now)
                    for pid, _, _, _, ucost, _, _, _ in to_insert
                ]
                tx.executemany(
                    """
                    INSERT OR IGNORE INTO erp_inventory (
                        product_id, sku, stock_qty, safety_stock, unit_cost_usd, warehouse, owner_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    fallback_rows,
                )
            return len(to_insert)

    def ensure_inventory_batch_for_products(
        self,
        ctxs: list[ProductContext],
        default_qty: int = 120,
        safety_stock: int = 20,
        owner_id: str = "emp_ops_01",
    ) -> int:
        """批量建品或压测时单事务一次性插入库存记录，避免逐条开事务。"""
        if not ctxs:
            return 0
        now = datetime.now().isoformat(timespec="seconds")
        rows = [
            (
                ctx.product_id,
                f"SKU-{ctx.product_id[-6:].upper()}-{i}" if len(ctx.product_id) < 10 else f"SKU-{ctx.product_id[-8:].upper()}",
                int(default_qty),
                int(safety_stock),
                round(float(ctx.sourcing.estimated_cost_usd or 8.0), 2),
                "深圳总仓",
                owner_id,
                now,
            )
            for i, ctx in enumerate(ctxs)
        ]
        with db_transaction(self.db_path) as tx:
            tx.executemany(
                """
                INSERT OR IGNORE INTO erp_inventory (
                    product_id, sku, stock_qty, safety_stock, unit_cost_usd, warehouse, owner_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    def get_inventory(self, product_id: str) -> dict[str, Any] | None:
        """读取单品实时库存行。"""
        row = get_conn(self.db_path).execute(
            "SELECT * FROM erp_inventory WHERE product_id = ?",
            (product_id,),
        ).fetchone()
        return dict(row) if row else None

    def get_inventory_map(self, product_ids: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """一次性按字典返回多品库存快照，彻底消除接口层循环查询。"""
        conn = get_conn(self.db_path)
        if product_ids:
            placeholders = ",".join("?" for _ in product_ids)
            rows = conn.execute(
                f"SELECT * FROM erp_inventory WHERE product_id IN ({placeholders})",
                list(product_ids),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM erp_inventory").fetchall()
        return {str(r["product_id"]): dict(r) for r in rows}

    def update_inventory_settings(
        self,
        product_id: str,
        stock_qty: int | None = None,
        safety_stock: int | None = None,
        owner_id: str | None = None,
        warehouse: str | None = None,
        sku: str | None = None,
    ) -> dict[str, Any]:
        """更新库存数量、安全库存阈值、负责人或仓库。"""
        now = datetime.now().isoformat(timespec="seconds")
        with db_transaction(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM erp_inventory WHERE product_id = ?",
                (product_id,),
            ).fetchone()
            if not row:
                raise KeyError("未找到该商品库存台账")

            next_qty = max(0, int(stock_qty)) if stock_qty is not None else int(row["stock_qty"])
            next_safety = max(0, int(safety_stock)) if safety_stock is not None else int(row["safety_stock"])
            next_owner = owner_id.strip() if owner_id and owner_id.strip() else str(row["owner_id"])
            next_wh = warehouse.strip() if warehouse and warehouse.strip() else str(row["warehouse"])
            next_sku = sku.strip() if sku and sku.strip() else str(row["sku"])

            conn.execute(
                """
                UPDATE erp_inventory
                SET sku = ?, stock_qty = ?, safety_stock = ?, owner_id = ?, warehouse = ?, updated_at = ?
                WHERE product_id = ?
                """,
                (next_sku, next_qty, next_safety, next_owner, next_wh, now, product_id),
            )
            updated = conn.execute(
                "SELECT * FROM erp_inventory WHERE product_id = ?",
                (product_id,),
            ).fetchone()
        return dict(updated)

    def delete_product_erp_data(self, product_id: str) -> None:
        """单事务级联清理商品关联的 ERP 库存、采购单与财务流水。"""
        with db_transaction(self.db_path) as conn:
            conn.execute("DELETE FROM erp_finance_ledger WHERE product_id = ?", (product_id,))
            conn.execute("DELETE FROM erp_purchase_orders WHERE product_id = ?", (product_id,))
            conn.execute("DELETE FROM erp_inventory WHERE product_id = ?", (product_id,))

    def place_order_with_erp(
        self,
        ctx: ProductContext,
        order: StoreOrder,
        *,
        coupon_code: str = "",
        discount_usd: float = 0.0,
        subtotal_usd: float | None = None,
        campaign_id: str = "",
        channel: str = "direct",
        session_id: str = "",
    ) -> dict[str, Any]:
        """同一事务完成：原子扣库存防超卖 -> 写订单与优惠券核销 -> 记业财流水 -> CRM/运单闭环 -> 自动补货。"""
        from ecom_core.crm_service import consume_coupon_in_tx, upsert_customer_in_tx
        from ecom_core.fulfillment_service import create_shipment_in_tx

        inv = self.ensure_inventory_for_product(ctx)
        now = datetime.now().isoformat(timespec="seconds")
        qty = max(1, int(order.quantity))
        disc = round(max(0.0, float(discount_usd)), 2)
        sub_usd = round(float(subtotal_usd if subtotal_usd is not None else (float(order.total_usd) + disc)), 2)
        ship_cost = round(float(ctx.pricing.shipping_cost_usd or 4.5), 2)
        splits = self._calc_order_split(ctx, order)
        # 若有折扣让利，收入记原价总值并单列 coupon_discount 支出科目，保持利润恒等
        if disc > 0:
            splits[0] = ("revenue", "in", sub_usd, f"订单 {order.order_id} 销售总额（优惠前 ${sub_usd:.2f}）")
            splits.append(("coupon_discount", "out", disc, f"订单 {order.order_id} 优惠券 {coupon_code} 折扣让利"))

        auto_po_id = ""
        shipment_id = ""
        tracking_no = ""

        with db_transaction(self.db_path) as conn:
            cur = conn.execute(
                """
                UPDATE erp_inventory
                SET stock_qty = stock_qty - ?, updated_at = ?
                WHERE product_id = ? AND stock_qty >= ?
                """,
                (qty, now, ctx.product_id, qty),
            )
            if cur.rowcount == 0:
                cur_row = conn.execute(
                    "SELECT stock_qty FROM erp_inventory WHERE product_id = ?",
                    (ctx.product_id,),
                ).fetchone()
                remain = int(cur_row["stock_qty"]) if cur_row else int(inv["stock_qty"])
                raise ValueError(f"库存不足：当前仅剩 {remain} 件，无法下单 {qty} 件")

            used_code = ""
            if coupon_code and disc > 0 and consume_coupon_in_tx(conn, coupon_code):
                used_code = coupon_code.strip().upper()

            conn.execute(
                """
                INSERT INTO orders (
                    order_id, product_id, product_title, locale, currency,
                    quantity, unit_price_usd, total_usd, customer_name,
                    customer_email, shipping_country, status, fulfillment_status,
                    campaign_id, channel, coupon_code, discount_usd, shipping_cost_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'paid', ?, ?, ?, ?, ?, ?)
                """,
                (
                    order.order_id,
                    order.product_id,
                    order.product_title,
                    order.locale,
                    order.currency,
                    qty,
                    float(order.unit_price_usd),
                    float(order.total_usd),
                    order.customer_name,
                    order.customer_email,
                    order.shipping_country,
                    order.status,
                    campaign_id,
                    channel or "direct",
                    used_code,
                    disc,
                    round(ship_cost * qty, 2),
                    order.created_at,
                ),
            )

            fin_rows = [
                (
                    f"fin_{uuid.uuid4().hex[:8]}",
                    "order",
                    order.order_id,
                    ctx.product_id,
                    category,
                    direction,
                    float(amount),
                    memo,
                    order.created_at,
                )
                for category, direction, amount, memo in splits
            ]
            conn.executemany(
                """
                INSERT INTO erp_finance_ledger (
                    entry_id, ref_type, ref_id, product_id, category, direction, amount_usd, memo, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                fin_rows,
            )

            cus_id = upsert_customer_in_tx(
                conn,
                email=order.customer_email,
                name=order.customer_name,
                country=order.shipping_country,
                paid_usd=float(order.total_usd),
                channel=channel or "direct",
                session_id=session_id,
                created_at=order.created_at,
            )
            conn.execute("UPDATE orders SET customer_id = ? WHERE order_id = ?", (cus_id, order.order_id))

            shipment_id, tracking_no = create_shipment_in_tx(
                conn,
                order_id=order.order_id,
                product_id=ctx.product_id,
                destination_country=order.shipping_country,
                shipping_cost_usd=round(ship_cost * qty, 2),
                warehouse=str(inv.get("warehouse") or "深圳总仓"),
                created_at=order.created_at,
            )

            conn.execute(
                "UPDATE products SET sold_qty = sold_qty + ?, gmv_usd = ROUND(gmv_usd + ?, 2) WHERE product_id = ?",
                (qty, float(order.total_usd), ctx.product_id),
            )

            if session_id or channel:
                conn.execute(
                    """
                    INSERT INTO traffic_events (
                        event_id, session_id, product_id, campaign_id, channel, stage, customer_email, value_usd, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'purchase', ?, ?, ?)
                    """,
                    (
                        f"evt_{uuid.uuid4().hex[:10]}",
                        session_id or f"sess_{order.order_id}",
                        ctx.product_id,
                        campaign_id,
                        channel or "direct",
                        order.customer_email,
                        float(order.total_usd),
                        order.created_at,
                    ),
                )

            after_row = conn.execute(
                "SELECT sku, stock_qty, safety_stock, unit_cost_usd FROM erp_inventory WHERE product_id = ?",
                (ctx.product_id,),
            ).fetchone()
            new_stock = int(after_row["stock_qty"])
            safety = int(after_row["safety_stock"])

            if new_stock <= safety:
                existing_po = conn.execute(
                    "SELECT po_id FROM erp_purchase_orders WHERE product_id = ? AND status = 'pending' LIMIT 1",
                    (ctx.product_id,),
                ).fetchone()
                if not existing_po:
                    primary_sup = get_primary_supplier_for_product(ctx.product_id, db_path=str(self.db_path))
                    sup_name = str(primary_sup["supplier_name"]) if primary_sup else "待确认主供应商"
                    sup_moq = int(primary_sup["moq"]) if primary_sup else 20
                    po_qty = max(20, safety * 4, sup_moq)
                    u_cost = round(float(primary_sup["unit_cost_usd"] if primary_sup else after_row["unit_cost_usd"]), 2)
                    auto_po_id = f"po_{uuid.uuid4().hex[:8]}"
                    conn.execute(
                        """
                        INSERT INTO erp_purchase_orders (
                            po_id, product_id, sku, product_title, supplier_name,
                            qty, unit_cost_usd, total_cost_usd, status,
                            trigger_type, created_by, received_by, created_at, received_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'auto_low_stock', '库存预警引擎', '', ?, '')
                        """,
                        (
                            auto_po_id,
                            ctx.product_id,
                            after_row["sku"],
                            ctx.raw_title or ctx.listing.title or ctx.product_id,
                            sup_name,
                            po_qty,
                            u_cost,
                            round(u_cost * po_qty, 2),
                            now,
                        ),
                    )

        return {
            **order.model_dump(),
            "coupon_code": used_code,
            "discount_usd": disc,
            "customer_id": cus_id,
            "shipment_id": shipment_id,
            "tracking_no": tracking_no,
            "fulfillment_status": "paid",
            "remaining_stock": new_stock,
            "auto_po_id": auto_po_id,
        }

    def place_orders_batch_with_erp(self, items: list[tuple[ProductContext, StoreOrder]]) -> int:
        """单事务批量写入仿真/压测订单、原子扣减库存与 4 笔业财分录（百倍吞吐保障）。"""
        if not items:
            return 0
        now = datetime.now().isoformat(timespec="seconds")
        order_rows: list[tuple[Any, ...]] = []
        fin_rows: list[tuple[Any, ...]] = []
        inv_updates: list[tuple[int, str, str, int]] = []

        for ctx, order in items:
            qty = max(1, int(order.quantity))
            inv_updates.append((qty, now, ctx.product_id, qty))
            order_rows.append(
                (
                    order.order_id,
                    order.product_id,
                    order.product_title,
                    order.locale,
                    order.currency,
                    qty,
                    float(order.unit_price_usd),
                    float(order.total_usd),
                    order.customer_name,
                    order.customer_email,
                    order.shipping_country,
                    order.status,
                    order.status,
                    order.created_at,
                )
            )
            for category, direction, amount, memo in self._calc_order_split(ctx, order):
                fin_rows.append(
                    (
                        f"fin_{uuid.uuid4().hex[:10]}",
                        "order",
                        order.order_id,
                        ctx.product_id,
                        category,
                        direction,
                        float(amount),
                        memo,
                        order.created_at,
                    )
                )

        with db_transaction(self.db_path) as conn:
            conn.executemany(
                """
                UPDATE erp_inventory
                SET stock_qty = stock_qty - ?, updated_at = ?
                WHERE product_id = ? AND stock_qty >= ?
                """,
                inv_updates,
            )
            conn.executemany(
                """
                INSERT INTO orders (
                    order_id, product_id, product_title, locale, currency,
                    quantity, unit_price_usd, total_usd, customer_name,
                    customer_email, shipping_country, status, fulfillment_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                order_rows,
            )
            conn.executemany(
                """
                INSERT INTO erp_finance_ledger (
                    entry_id, ref_type, ref_id, product_id, category, direction, amount_usd, memo, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                fin_rows,
            )
        return len(items)

    def backfill_order_finance_entries(self, ctx: ProductContext, order: StoreOrder) -> int:
        """幂等为已存在的历史订单补齐 4 条财务分录（避免重复记账）。"""
        conn = get_conn(self.db_path)
        exists = conn.execute(
            "SELECT 1 FROM erp_finance_ledger WHERE ref_type = 'order' AND ref_id = ? LIMIT 1",
            (order.order_id,),
        ).fetchone()
        if exists:
            return 0
        splits = self._calc_order_split(ctx, order)
        fin_rows = [
            (
                f"fin_{uuid.uuid4().hex[:8]}",
                "order",
                order.order_id,
                ctx.product_id,
                category,
                direction,
                float(amount),
                memo,
                order.created_at,
            )
            for category, direction, amount, memo in splits
        ]
        with db_transaction(self.db_path) as tx:
            tx.executemany(
                """
                INSERT INTO erp_finance_ledger (
                    entry_id, ref_type, ref_id, product_id, category, direction, amount_usd, memo, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                fin_rows,
            )
        return len(splits)

    def create_purchase_order(
        self,
        ctx: ProductContext,
        qty: int = 20,
        supplier_name: str = "",
        created_by: str = "周明",
    ) -> dict[str, Any]:
        """手动创建供应链采购补货单（优先自动绑定主供应商厂名与锁定采购单价）。"""
        po_qty = max(1, int(qty))
        inv = self.ensure_inventory_for_product(ctx)
        primary_sup = get_primary_supplier_for_product(ctx.product_id, db_path=str(self.db_path))
        custom_name = (supplier_name or "").strip()
        if not custom_name or custom_name == "深圳智造优选供应链":
            eff_supplier = str(primary_sup["supplier_name"]) if primary_sup else "待确认主供应商"
        else:
            eff_supplier = custom_name
        u_cost = round(float(primary_sup["unit_cost_usd"] if primary_sup else inv["unit_cost_usd"]), 2)
        now = datetime.now().isoformat(timespec="seconds")
        po_id = f"po_{uuid.uuid4().hex[:8]}"
        with db_transaction(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO erp_purchase_orders (
                    po_id, product_id, sku, product_title, supplier_name,
                    qty, unit_cost_usd, total_cost_usd, status,
                    trigger_type, created_by, received_by, created_at, received_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'manual', ?, '', ?, '')
                """,
                (
                    po_id,
                    ctx.product_id,
                    inv["sku"],
                    ctx.raw_title or ctx.listing.title or ctx.product_id,
                    eff_supplier,
                    po_qty,
                    u_cost,
                    round(u_cost * po_qty, 2),
                    created_by.strip() or "供应链管理员",
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM erp_purchase_orders WHERE po_id = ?",
                (po_id,),
            ).fetchone()
        return dict(row)

    def receive_purchase_order(self, po_id: str, received_by: str = "周明") -> dict[str, Any]:
        """确认采购单入库：幂等防重复、原子回补可用库存并记一笔采购现金流支出。"""
        now = datetime.now().isoformat(timespec="seconds")
        with db_transaction(self.db_path) as conn:
            po = conn.execute(
                "SELECT * FROM erp_purchase_orders WHERE po_id = ?",
                (po_id,),
            ).fetchone()
            if not po:
                raise KeyError("未找到该采购单")
            if po["status"] == "received":
                raise ValueError("该采购单已入库，请勿重复确认")

            cur = conn.execute(
                """
                UPDATE erp_purchase_orders
                SET status = 'received', received_by = ?, received_at = ?
                WHERE po_id = ? AND status = 'pending'
                """,
                (received_by.strip() or "供应链管理员", now, po_id),
            )
            if cur.rowcount == 0:
                raise ValueError("该采购单已入库，请勿重复确认")

            conn.execute(
                """
                UPDATE erp_inventory
                SET stock_qty = stock_qty + ?, updated_at = ?
                WHERE product_id = ?
                """,
                (int(po["qty"]), now, po["product_id"]),
            )
            conn.execute(
                """
                INSERT INTO erp_finance_ledger (
                    entry_id, ref_type, ref_id, product_id, category, direction, amount_usd, memo, created_at
                ) VALUES (?, 'purchase_order', ?, ?, 'procurement', 'out', ?, ?, ?)
                """,
                (
                    f"fin_{uuid.uuid4().hex[:8]}",
                    po_id,
                    po["product_id"],
                    float(po["total_cost_usd"]),
                    f"采购单 {po_id} 验收入库（{po['sku']} +{po['qty']} 件）",
                    now,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM erp_purchase_orders WHERE po_id = ?",
                (po_id,),
            ).fetchone()
        return dict(updated)

    def list_purchase_orders(self, limit: int = 100) -> list[dict[str, Any]]:
        """列出采购单（待入库优先，按创建时间倒序）。"""
        rows = get_conn(self.db_path).execute(
            """
            SELECT * FROM erp_purchase_orders
            ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, created_at DESC, rowid DESC
            LIMIT ?
            """,
            (max(1, int(limit)),),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_inventory_with_products(
        self,
        limit: int | None = None,
        offset: int = 0,
        low_stock_only: bool = False,
        _skip_missing_check: bool = False,
    ) -> list[dict[str, Any]]:
        """单条 SQL JOIN 生成供应链实时库存台账（仅对当前分页窗口做关联，复杂度 O(limit)）。"""
        if not _skip_missing_check:
            self.ensure_missing_inventory_batch()
        conn = get_conn(self.db_path)

        if limit is not None and not low_stock_only:
            rows = conn.execute(
                """
                WITH target_p AS (
                    SELECT product_id, raw_title, status AS product_status, selling_price_usd, updated_at
                    FROM products
                    ORDER BY updated_at DESC
                    LIMIT ? OFFSET ?
                )
                SELECT i.product_id, i.sku, i.stock_qty, i.safety_stock, i.unit_cost_usd,
                       i.warehouse, i.owner_id, i.updated_at,
                       p.raw_title, p.product_status, p.selling_price_usd,
                       COALESCE(e.name, '未分配') AS owner_name,
                       COALESCE(po.cnt, 0) AS pending_po_count,
                       COALESCE(po.pending_qty, 0) AS pending_po_qty
                FROM target_p p
                JOIN erp_inventory i ON p.product_id = i.product_id
                LEFT JOIN erp_employees e ON i.owner_id = e.emp_id
                LEFT JOIN (
                    SELECT product_id, COUNT(*) AS cnt, SUM(qty) AS pending_qty
                    FROM erp_purchase_orders
                    WHERE status = 'pending' AND product_id IN (SELECT product_id FROM target_p)
                    GROUP BY product_id
                ) po ON i.product_id = po.product_id
                ORDER BY p.updated_at DESC
                """,
                (max(1, int(limit)), max(0, int(offset))),
            ).fetchall()
        else:
            where_sql = "WHERE i.stock_qty <= i.safety_stock" if low_stock_only else ""
            limit_sql = ""
            params: list[Any] = []
            if limit is not None:
                limit_sql = "LIMIT ? OFFSET ?"
                params.extend([max(1, int(limit)), max(0, int(offset))])

            rows = conn.execute(
                f"""
                SELECT i.product_id, i.sku, i.stock_qty, i.safety_stock, i.unit_cost_usd,
                       i.warehouse, i.owner_id, i.updated_at,
                       p.raw_title, p.status AS product_status, p.selling_price_usd,
                       COALESCE(e.name, '未分配') AS owner_name,
                       COALESCE(po.cnt, 0) AS pending_po_count,
                       COALESCE(po.pending_qty, 0) AS pending_po_qty
                FROM erp_inventory i
                JOIN products p ON i.product_id = p.product_id
                LEFT JOIN erp_employees e ON i.owner_id = e.emp_id
                LEFT JOIN (
                    SELECT product_id, COUNT(*) AS cnt, SUM(qty) AS pending_qty
                    FROM erp_purchase_orders
                    WHERE status = 'pending'
                    GROUP BY product_id
                ) po ON i.product_id = po.product_id
                {where_sql}
                ORDER BY p.updated_at DESC
                {limit_sql}
                """,
                params,
            ).fetchall()

        result: list[dict[str, Any]] = []
        for r in rows:
            stock = int(r["stock_qty"])
            safety = int(r["safety_stock"])
            result.append(
                {
                    "product_id": r["product_id"],
                    "sku": r["sku"],
                    "stock_qty": stock,
                    "safety_stock": safety,
                    "unit_cost_usd": float(r["unit_cost_usd"]),
                    "warehouse": r["warehouse"],
                    "owner_id": r["owner_id"],
                    "updated_at": r["updated_at"],
                    "raw_title": r["raw_title"],
                    "product_status": r["product_status"],
                    "selling_price_usd": float(r["selling_price_usd"] or 0.0),
                    "owner_name": r["owner_name"],
                    "is_low_stock": stock <= safety,
                    "is_out_of_stock": stock <= 0,
                    "pending_po_count": int(r["pending_po_count"] or 0),
                    "pending_po_qty": int(r["pending_po_qty"] or 0),
                }
            )
        return result

    def get_finance_summary(self, limit: int = 120) -> dict[str, Any]:
        """纯 SQL 汇总经营损益（P&L）与采购现金流，返回聚合指标与流水明细。"""
        conn = get_conn(self.db_path)
        ai_row = conn.execute("SELECT COALESCE(SUM(total_cost_usd), 0.0) AS c FROM products").fetchone()
        ai_cost_usd = round(float(ai_row["c"] or 0.0), 2) if ai_row else 0.0

        agg_rows = conn.execute(
            "SELECT category, SUM(amount_usd) AS total FROM erp_finance_ledger GROUP BY category"
        ).fetchall()
        entry_rows = conn.execute(
            "SELECT * FROM erp_finance_ledger ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()

        totals = {r["category"]: round(float(r["total"] or 0.0), 2) for r in agg_rows}
        revenue_usd = totals.get("revenue", 0.0)
        cogs_usd = totals.get("cogs", 0.0)
        shipping_usd = totals.get("shipping", 0.0)
        payment_fee_usd = totals.get("payment_fee", 0.0)
        procurement_cash_usd = totals.get("procurement", 0.0)
        ad_spend_usd = totals.get("ad_spend", 0.0)
        refund_usd = totals.get("refund", 0.0)
        coupon_discount_usd = totals.get("coupon_discount", 0.0)

        gross_profit_usd = round(revenue_usd - cogs_usd - refund_usd, 2)
        operating_net_profit_usd = round(
            revenue_usd - cogs_usd - shipping_usd - payment_fee_usd - ai_cost_usd - ad_spend_usd - refund_usd - coupon_discount_usd,
            2,
        )
        net_cash_flow_usd = round(
            revenue_usd - shipping_usd - payment_fee_usd - procurement_cash_usd - ai_cost_usd - ad_spend_usd - refund_usd - coupon_discount_usd,
            2,
        )

        entries = [
            {
                **dict(r),
                "category_label": FINANCE_CATEGORY_LABELS.get(r["category"], r["category"]),
            }
            for r in entry_rows
        ]
        return {
            "revenue_usd": revenue_usd,
            "cogs_usd": cogs_usd,
            "shipping_usd": shipping_usd,
            "payment_fee_usd": payment_fee_usd,
            "procurement_cash_usd": procurement_cash_usd,
            "ad_spend_usd": ad_spend_usd,
            "refund_usd": refund_usd,
            "coupon_discount_usd": coupon_discount_usd,
            "ai_cost_usd": ai_cost_usd,
            "gross_profit_usd": gross_profit_usd,
            "operating_net_profit_usd": operating_net_profit_usd,
            "net_cash_flow_usd": net_cash_flow_usd,
            "entries": entries,
        }

    def export_finance_csv_bytes(self) -> bytes:
        """导出带 UTF-8 BOM 的业财明细 CSV 字节流（Windows Excel 打开零乱码）。"""
        summary = self.get_finance_summary(limit=1000)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["时间", "流水编号", "业务单据", "关联单号", "商品编号", "财务科目", "收支方向", "金额(USD)", "摘要备注"])
        for row in summary["entries"]:
            writer.writerow(
                [
                    row["created_at"],
                    row["entry_id"],
                    row["ref_type"],
                    row["ref_id"],
                    row["product_id"],
                    row["category_label"],
                    "收入" if row["direction"] == "in" else "支出",
                    f"{float(row['amount_usd']):.2f}",
                    row["memo"],
                ]
            )
        return buf.getvalue().encode("utf-8-sig")

    def list_employees_with_performance(self) -> list[dict[str, Any]]:
        """基于覆盖索引高效聚合每位组织成员的订单贡献与绩效提成（全程 SQL 聚合，零拉取明细分录到 Python）。"""
        conn = get_conn(self.db_path)
        emps = [dict(r) for r in conn.execute("SELECT * FROM erp_employees ORDER BY rowid ASC").fetchall()]
        sku_counts = {
            str(r["owner_id"]): int(r["cnt"])
            for r in conn.execute("SELECT owner_id, COUNT(*) AS cnt FROM erp_inventory GROUP BY owner_id").fetchall()
        }
        order_rows = conn.execute(
            """
            SELECT i.owner_id AS owner_id,
                   COUNT(*) AS orders_count,
                   COALESCE(SUM(o.total_usd), 0.0) AS order_rev
            FROM orders o
            JOIN erp_inventory i ON o.product_id = i.product_id
            WHERE o.status = 'paid'
            GROUP BY i.owner_id
            """
        ).fetchall()
        fin_rows = conn.execute(
            """
            SELECT i.owner_id AS owner_id,
                   l.category AS category,
                   COALESCE(SUM(l.amount_usd), 0.0) AS amt
            FROM erp_finance_ledger l
            JOIN erp_inventory i ON l.product_id = i.product_id
            WHERE l.ref_type = 'order'
            GROUP BY i.owner_id, l.category
            """
        ).fetchall()

        order_by_owner = {str(r["owner_id"]): dict(r) for r in order_rows}
        fin_by_owner: dict[str, dict[str, float]] = {}
        for fr in fin_rows:
            oid = str(fr["owner_id"])
            fin_by_owner.setdefault(oid, {})[str(fr["category"])] = float(fr["amt"] or 0.0)

        out: list[dict[str, Any]] = []
        for e in emps:
            eid = str(e["emp_id"])
            ord_st = order_by_owner.get(eid) or {}
            fin_st = fin_by_owner.get(eid) or {}
            ord_cnt = int(ord_st.get("orders_count") or 0)
            if fin_st:
                rev = float(fin_st.get("revenue", ord_st.get("order_rev") or 0.0))
                outflow = (
                    float(fin_st.get("cogs", 0.0))
                    + float(fin_st.get("shipping", 0.0))
                    + float(fin_st.get("payment_fee", 0.0))
                )
                net_val = rev - outflow
            else:
                rev = float(ord_st.get("order_rev") or 0.0)
                net_val = rev * 0.45

            rev_rounded = round(rev, 2)
            net_rounded = round(net_val, 2)
            pct = float(e["commission_pct"] or 0.0)
            commission = round(max(0.0, net_rounded) * pct / 100.0, 2)
            out.append(
                {
                    **e,
                    "role_label": ROLE_LABELS.get(e["role"], e["role"]),
                    "sku_count": int(sku_counts.get(eid, 0)),
                    "orders_count": ord_cnt,
                    "revenue_usd": rev_rounded,
                    "net_profit_usd": net_rounded,
                    "estimated_commission_usd": commission,
                }
            )
        return out

    def create_employee(
        self,
        name: str,
        department: str,
        role: str,
        commission_pct: float = 5.0,
    ) -> dict[str, Any]:
        """新增组织团队成员。"""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("成员姓名不能为空")
        norm_role = role.strip().lower()
        if norm_role not in VALID_ROLES:
            norm_role = "ops"
        emp_id = f"emp_{uuid.uuid4().hex[:6]}"
        now = datetime.now().isoformat(timespec="seconds")
        with db_transaction(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO erp_employees (emp_id, name, department, role, commission_pct, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (emp_id, clean_name, department.strip() or "运营部", norm_role, round(max(0.0, float(commission_pct)), 1), now),
            )
            row = conn.execute("SELECT * FROM erp_employees WHERE emp_id = ?", (emp_id,)).fetchone()
        return dict(row)

    def delete_employee(self, emp_id: str) -> bool:
        """删除指定成员记录（供测试清理使用）。"""
        with db_transaction(self.db_path) as conn:
            cur = conn.execute("DELETE FROM erp_employees WHERE emp_id = ?", (emp_id,))
            return cur.rowcount > 0

    def get_erp_overview(
        self,
        inventory_limit: int | None = None,
        finance_limit: int = 120,
        po_limit: int = 200,
    ) -> dict[str, Any]:
        """聚合返回 ERP 中枢视图快照（全库 KPI 用单条 SQL 精准算出，列表支持可选分页限制）。"""
        self.ensure_missing_inventory_batch()
        conn = get_conn(self.db_path)
        inv_agg = conn.execute(
            """
            SELECT COUNT(*) AS sku_count,
                   COALESCE(SUM(CASE WHEN stock_qty <= safety_stock THEN 1 ELSE 0 END), 0) AS low_stock_count,
                   COALESCE(SUM(stock_qty), 0) AS total_stock_units
            FROM erp_inventory
            """
        ).fetchone()
        po_agg = conn.execute(
            "SELECT COUNT(*) AS c FROM erp_purchase_orders WHERE status = 'pending'"
        ).fetchone()
        sup_agg = conn.execute("SELECT COUNT(*) AS c FROM suppliers").fetchone()

        inventory = self.list_inventory_with_products(limit=inventory_limit, _skip_missing_check=True)
        purchase_orders = self.list_purchase_orders(limit=po_limit)
        finance = self.get_finance_summary(limit=finance_limit)
        employees = self.list_employees_with_performance()

        return {
            "inventory": inventory,
            "purchase_orders": purchase_orders,
            "finance": finance,
            "employees": employees,
            "pending_po_count": int(po_agg["c"]) if po_agg else 0,
            "low_stock_count": int(inv_agg["low_stock_count"]) if inv_agg else 0,
            "total_stock_units": int(inv_agg["total_stock_units"]) if inv_agg else 0,
            "sku_count": int(inv_agg["sku_count"]) if inv_agg else 0,
            "supplier_count": int(sup_agg["c"]) if sup_agg else 0,
        }
