"""独立 SQLite 业务账本：持久化 ProductContext 与运营采纳率统计。"""

import sqlite3
from pathlib import Path
from typing import Any
from datetime import datetime

from ecom_core.config import get_settings
from ecom_core.models import CostItem, ProductContext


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
        """删除指定商品记录。"""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM products WHERE product_id = ?", (product_id,))
            return cur.rowcount > 0

    def get_ops_metrics(self) -> dict[str, Any]:
        """聚合运营看板核心指标：单品成本、各状态数量、素材采纳率。"""
        products = self.list_products()
        total = len(products)
        published = sum(1 for p in products if p.status == "published")
        draft_count = sum(1 for p in products if p.status == "draft")
        pending_review = sum(1 for p in products if p.status == "pending_review")
        failed = sum(1 for p in products if p.status == "failed")

        total_cost = round(sum(p.total_cost_usd for p in products), 4)
        avg_cost = round(total_cost / total, 4) if total else 0.0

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
        }
