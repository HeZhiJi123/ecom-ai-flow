"""独立 SQLite 业务账本：持久化 ProductContext 与运营采纳率统计。"""

import sqlite3
from pathlib import Path
from typing import Any
from datetime import datetime

from ecom_core.config import get_settings
from ecom_core.models import CostItem, ProductContext, StoreOrder


class EcomLedger:
    """电商 MVP 状态与成本账本（与 Langflow 原生库解耦）。"""

    def __init__(self, db_path: str | None = None) -> None:
        settings = get_settings()
        self.db_path = Path(db_path or settings.ecom_db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_tables()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_tables(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS products (
                    product_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    raw_title TEXT,
                    status TEXT NOT NULL,
                    total_cost_usd REAL DEFAULT 0.0,
                    context_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS orders (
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
                )
                """
            )

    def save_product(self, ctx: ProductContext) -> None:
        """保存或更新商品全链路上下文。"""
        ctx.updated_at = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO products (
                    product_id, run_id, raw_title, status, total_cost_usd, context_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    run_id=excluded.run_id,
                    raw_title=excluded.raw_title,
                    status=excluded.status,
                    total_cost_usd=excluded.total_cost_usd,
                    context_json=excluded.context_json,
                    updated_at=excluded.updated_at
                """,
                (
                    ctx.product_id,
                    ctx.run_id,
                    ctx.raw_title,
                    ctx.status,
                    ctx.total_cost_usd,
                    ctx.model_dump_json(),
                    ctx.created_at,
                    ctx.updated_at,
                ),
            )

    def record_cost(self, ctx: ProductContext, item: CostItem) -> None:
        """追加单次调用成本记录并同步更新商品总成本。"""
        ctx.costs.append(item)
        self.save_product(ctx)

    def get_product(self, product_id: str) -> ProductContext | None:
        """按 ID 获取商品上下文。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT context_json FROM products WHERE product_id = ?",
                (product_id,),
            ).fetchone()
        if not row:
            return None
        return ProductContext.model_validate_json(row["context_json"])

    def list_products(self, status: str | None = None) -> list[ProductContext]:
        """按更新时间倒序列出商品队列。"""
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT context_json FROM products WHERE status = ? ORDER BY updated_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT context_json FROM products ORDER BY updated_at DESC"
                ).fetchall()
        return [ProductContext.model_validate_json(r["context_json"]) for r in rows]

    def delete_product(self, product_id: str) -> bool:
        """删除指定商品记录并级联清理其关联订单与 ERP 台账。"""
        with self._connect() as conn:
            conn.execute("DELETE FROM orders WHERE product_id = ?", (product_id,))
            for tbl in ("erp_finance_ledger", "erp_purchase_orders", "erp_inventory"):
                try:
                    conn.execute(f"DELETE FROM {tbl} WHERE product_id = ?", (product_id,))
                except sqlite3.OperationalError:
                    pass
            cur = conn.execute("DELETE FROM products WHERE product_id = ?", (product_id,))
            return cur.rowcount > 0

    def create_order(self, order: StoreOrder) -> StoreOrder:
        """写入一笔来自自研独立站前台的真实订单。"""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO orders (
                    order_id, product_id, product_title, locale, currency,
                    quantity, unit_price_usd, total_usd, customer_name,
                    customer_email, shipping_country, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order.order_id,
                    order.product_id,
                    order.product_title,
                    order.locale,
                    order.currency,
                    int(order.quantity),
                    float(order.unit_price_usd),
                    float(order.total_usd),
                    order.customer_name,
                    order.customer_email,
                    order.shipping_country,
                    order.status,
                    order.created_at,
                ),
            )
        return order

    def list_orders(self, limit: int = 100) -> list[StoreOrder]:
        """按创建时间倒序查询独立站订单。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM orders ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [StoreOrder.model_validate(dict(r)) for r in rows]

    def delete_order(self, order_id: str) -> bool:
        """删除指定订单记录（用于清理测试数据）。"""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM orders WHERE order_id = ?", (order_id,))
            return cur.rowcount > 0

    def get_ops_metrics(self) -> dict[str, Any]:
        """聚合运营看板核心指标：单品成本、各状态数量、素材采纳率与独立站订单 ROI。"""
        products = self.list_products()
        orders = [o for o in self.list_orders(limit=500) if o.status == "paid"]
        total = len(products)
        published = sum(1 for p in products if p.status == "published")
        draft_count = sum(1 for p in products if p.status == "draft")
        pending_review = sum(1 for p in products if p.status == "pending_review")
        failed = sum(1 for p in products if p.status == "failed")

        total_cost = round(sum(p.total_cost_usd for p in products), 4)
        avg_cost = round(total_cost / total, 4) if total else 0.0
        total_revenue = round(sum(o.total_usd for o in orders), 2)
        roi_multiple = round(total_revenue / total_cost, 1) if total_cost > 0 else 0.0

        all_assets = [a for p in products for a in p.generated_assets]
        adopted_assets = sum(1 for a in all_assets if a.adopted)
        adoption_rate_pct = round((adopted_assets / len(all_assets)) * 100, 1) if all_assets else 0.0

        return {
            "total_products": total,
            "published_count": published,
            "draft_count": draft_count,
            "pending_review_count": pending_review,
            "failed_count": failed,
            "total_cost_usd": total_cost,
            "avg_cost_per_product_usd": avg_cost,
            "total_assets": len(all_assets),
            "adopted_assets": adopted_assets,
            "asset_adoption_rate_pct": adoption_rate_pct,
            "orders_count": len(orders),
            "total_revenue_usd": total_revenue,
            "roi_multiple": roi_multiple,
        }
