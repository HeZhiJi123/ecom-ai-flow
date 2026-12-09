"""独立 SQLite 业务账本：基于冷热分离投影与持久连接池的 O(1)/O(logN) 账本服务。"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ecom_core.data_sources import load_public_crossborder_dataset
from ecom_core.db import (
    db_transaction,
    ensure_schema,
    extract_product_projection,
    get_conn,
    resolve_db_path,
)
from ecom_core.models import CostItem, ProductContext, StoreOrder


class EcomLedger:
    """电商业务状态与成本账本（热读投影表 + product_blobs 按需读取）。"""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path: Path = resolve_db_path(db_path)
        ensure_schema(self.db_path)

    @staticmethod
    def _upsert_product_sql() -> str:
        return """
            INSERT INTO products (
                product_id, run_id, raw_title, status, total_cost_usd, context_json, created_at, updated_at,
                category, brand, listing_title, selling_price_usd, cost_usd, gross_margin_pct,
                hero_image_url, video_url, has_video, source_type, compliance_status, sourcing_score,
                assets_count, adopted_count, publish_channel, seo_tags_json
            ) VALUES (
                :product_id, :run_id, :raw_title, :status, :total_cost_usd, '', :created_at, :updated_at,
                :category, :brand, :listing_title, :selling_price_usd, :cost_usd, :gross_margin_pct,
                :hero_image_url, :video_url, :has_video, :source_type, :compliance_status, :sourcing_score,
                :assets_count, :adopted_count, :publish_channel, :seo_tags_json
            )
            ON CONFLICT(product_id) DO UPDATE SET
                run_id=excluded.run_id,
                raw_title=excluded.raw_title,
                status=excluded.status,
                total_cost_usd=excluded.total_cost_usd,
                context_json='',
                updated_at=excluded.updated_at,
                category=excluded.category,
                brand=excluded.brand,
                listing_title=excluded.listing_title,
                selling_price_usd=excluded.selling_price_usd,
                cost_usd=excluded.cost_usd,
                gross_margin_pct=excluded.gross_margin_pct,
                hero_image_url=excluded.hero_image_url,
                video_url=excluded.video_url,
                has_video=excluded.has_video,
                source_type=excluded.source_type,
                compliance_status=excluded.compliance_status,
                sourcing_score=excluded.sourcing_score,
                assets_count=excluded.assets_count,
                adopted_count=excluded.adopted_count,
                publish_channel=excluded.publish_channel,
                seo_tags_json=excluded.seo_tags_json
        """

    def save_product(self, ctx: ProductContext) -> None:
        """单事务更新商品热读投影列与冷表大 JSON Blob。"""
        ctx.updated_at = datetime.now().isoformat(timespec="seconds")
        proj = extract_product_projection(ctx)
        blob_json = ctx.model_dump_json()
        with db_transaction(self.db_path) as conn:
            conn.execute(self._upsert_product_sql(), proj)
            conn.execute(
                """
                INSERT INTO product_blobs (product_id, context_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    context_json=excluded.context_json,
                    updated_at=excluded.updated_at
                """,
                (ctx.product_id, blob_json, ctx.updated_at),
            )

    def save_products_batch(self, ctxs: list[ProductContext]) -> int:
        """单事务批量写入商品投影与大字段，支撑百级/千级 SKU 秒级入库。"""
        if not ctxs:
            return 0
        now = datetime.now().isoformat(timespec="seconds")
        proj_rows: list[dict[str, Any]] = []
        blob_rows: list[tuple[str, str, str]] = []
        for ctx in ctxs:
            ctx.updated_at = now
            proj_rows.append(extract_product_projection(ctx))
            blob_rows.append((ctx.product_id, ctx.model_dump_json(), now))

        with db_transaction(self.db_path) as conn:
            conn.executemany(self._upsert_product_sql(), proj_rows)
            conn.executemany(
                """
                INSERT INTO product_blobs (product_id, context_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    context_json=excluded.context_json,
                    updated_at=excluded.updated_at
                """,
                blob_rows,
            )
        return len(ctxs)

    def record_cost(self, ctx: ProductContext, item: CostItem) -> None:
        """追加单次调用成本记录，更新商品总成本并同步归档至 ai_cost_events。"""
        ctx.costs.append(item)
        ctx.updated_at = datetime.now().isoformat(timespec="seconds")
        proj = extract_product_projection(ctx)
        blob_json = ctx.model_dump_json()
        with db_transaction(self.db_path) as conn:
            conn.execute(self._upsert_product_sql(), proj)
            conn.execute(
                """
                INSERT INTO product_blobs (product_id, context_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    context_json=excluded.context_json,
                    updated_at=excluded.updated_at
                """,
                (ctx.product_id, blob_json, ctx.updated_at),
            )
            conn.execute(
                """
                INSERT INTO ai_cost_events (
                    product_id, run_id, stage, provider, model,
                    input_tokens, output_tokens, cost_usd, duration_ms, is_mock, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ctx.product_id,
                    ctx.run_id,
                    item.stage,
                    item.provider,
                    item.model,
                    int(item.input_tokens),
                    int(item.output_tokens),
                    float(item.cost_usd),
                    int(item.duration_ms),
                    1 if item.is_mock else 0,
                    item.created_at,
                ),
            )

    def get_product(self, product_id: str) -> ProductContext | None:
        """按 ID 精准从冷表按需加载完整 ProductContext（列表页不触发此查询）。"""
        conn = get_conn(self.db_path)
        row = conn.execute(
            """
            SELECT COALESCE(NULLIF(b.context_json, ''), p.context_json) AS ctx_json
            FROM products p
            LEFT JOIN product_blobs b ON p.product_id = b.product_id
            WHERE p.product_id = ?
            """,
            (product_id,),
        ).fetchone()
        if not row or not row["ctx_json"]:
            return None
        return ProductContext.model_validate_json(row["ctx_json"])

    def list_products(
        self,
        status: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[ProductContext]:
        """按更新时间倒序返回完整商品列表（保持向后兼容）。"""
        conn = get_conn(self.db_path)
        params: list[Any] = []
        sql = """
            SELECT COALESCE(NULLIF(b.context_json, ''), p.context_json) AS ctx_json
            FROM products p
            LEFT JOIN product_blobs b ON p.product_id = b.product_id
        """
        if status:
            sql += " WHERE p.status = ?"
            params.append(status)
        sql += " ORDER BY p.updated_at DESC"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([max(1, int(limit)), max(0, int(offset))])
        rows = conn.execute(sql, params).fetchall()
        return [ProductContext.model_validate_json(r["ctx_json"]) for r in rows if r["ctx_json"]]

    def list_product_summaries(
        self,
        status: str | None = None,
        q: str = "",
        category: str = "",
        page: int = 1,
        page_size: int = 24,
    ) -> dict[str, Any]:
        """纯 SQL 关系投影分页查询（0 次 JSON 解析、0 次接触 product_blobs）。"""
        conn = get_conn(self.db_path)
        where_clauses: list[str] = []
        params: list[Any] = []
        if status:
            where_clauses.append("p.status = ?")
            params.append(status.strip())
        if category:
            where_clauses.append("p.category = ?")
            params.append(category.strip())
        query = (q or "").strip()
        if query:
            like = f"%{query}%"
            where_clauses.append("(p.raw_title LIKE ? OR p.listing_title LIKE ? OR p.product_id LIKE ?)")
            params.extend([like, like, like])

        where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        total_row = conn.execute(f"SELECT COUNT(*) AS c FROM products p{where_sql}", params).fetchone()
        total = int(total_row["c"]) if total_row else 0

        ps = max(1, min(int(page_size), 200))
        pg = max(1, int(page))
        offset = (pg - 1) * ps

        rows = conn.execute(
            f"""
            SELECT p.product_id,
                   COALESCE(NULLIF(p.raw_title, ''), p.listing_title) AS raw_title,
                   COALESCE(NULLIF(p.raw_title, ''), p.listing_title) AS title,
                   p.status, p.category, p.total_cost_usd, p.selling_price_usd, p.cost_usd,
                   p.gross_margin_pct, p.hero_image_url, p.has_video,
                   p.compliance_status, p.sourcing_score,
                   p.assets_count, p.adopted_count,
                   p.roas, p.sold_qty, p.gmv_usd,
                   p.supplier_status, p.primary_supplier_name,
                   p.updated_at,
                   COALESCE(i.stock_qty, 20) AS stock_qty,
                   COALESCE(i.sku, '') AS sku
            FROM products p
            LEFT JOIN erp_inventory i ON p.product_id = i.product_id
            {where_sql}
            ORDER BY p.updated_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, ps, offset],
        ).fetchall()

        items: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            sell = float(d["selling_price_usd"] or 0.0)
            cost = float(d["cost_usd"] or 8.0)
            d["raw_title"] = str(d.get("raw_title") or d.get("title") or "")
            d["effective_selling_price_usd"] = round(sell, 2)
            d["has_video"] = bool(d["has_video"])
            est_fee = round(sell * 0.229 + 4.8, 2)
            d["net_profit_usd"] = round(sell - cost - est_fee, 2)
            if d.get("supplier_status") != "confirmed":
                d.pop("supplier_status", None)
            if not d.get("primary_supplier_name"):
                d.pop("primary_supplier_name", None)
            items.append(d)

        return {
            "items": items,
            "total": total,
            "page": pg,
            "page_size": ps,
            "has_more": (offset + len(items)) < total,
        }

    def delete_product(self, product_id: str) -> bool:
        """单事务级联删除指定商品及其关联投影、Blob、订单、成本事件、投放漏斗与履约 ERP 台账。"""
        with db_transaction(self.db_path) as conn:
            conn.execute("DELETE FROM orders WHERE product_id = ?", (product_id,))
            for tbl in (
                "product_supplier_quotes",
                "erp_finance_ledger",
                "erp_purchase_orders",
                "erp_inventory",
                "ai_cost_events",
                "product_blobs",
                "ad_metrics_hourly",
                "ad_creatives",
                "ad_campaigns",
                "traffic_events",
                "abandoned_carts",
                "rma_refunds",
                "shipments",
            ):
                try:
                    conn.execute(f"DELETE FROM {tbl} WHERE product_id = ?", (product_id,))
                except Exception:
                    pass
            cur = conn.execute("DELETE FROM products WHERE product_id = ?", (product_id,))
            return cur.rowcount > 0

    def create_order(self, order: StoreOrder) -> StoreOrder:
        """写入一笔来自自研独立站前台的真实订单。"""
        with db_transaction(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO orders (
                    order_id, product_id, product_title, locale, currency,
                    quantity, unit_price_usd, total_usd, customer_name,
                    customer_email, shipping_country, status, fulfillment_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    order.status,
                    order.created_at,
                ),
            )
        return order

    def list_orders(
        self,
        limit: int = 100,
        offset: int = 0,
        status: str | None = None,
    ) -> list[StoreOrder]:
        """按创建时间倒序分页查询独立站订单。"""
        conn = get_conn(self.db_path)
        params: list[Any] = []
        sql = "SELECT * FROM orders"
        if status:
            sql += " WHERE status = ?"
            params.append(status.strip())
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?"
        params.extend([max(1, int(limit)), max(0, int(offset))])
        rows = conn.execute(sql, params).fetchall()
        return [StoreOrder.model_validate(dict(r)) for r in rows]

    def list_orders_enriched(
        self,
        limit: int = 100,
        offset: int = 0,
        status: str | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """分页返回含单笔净利拆解、SKU、中文商品原名与全库经营摘要的订单列表（亚毫秒级 SQL 聚合）。"""
        conn = get_conn(self.db_path)
        params: list[Any] = []
        sql = """
            SELECT order_id, product_id, product_title, locale, quantity,
                   unit_price_usd, total_usd, customer_name, shipping_country,
                   status, fulfillment_status, coupon_code, discount_usd,
                   shipping_cost_usd, tracking_no, created_at
            FROM orders
        """
        if status:
            sql += " WHERE status = ?"
            params.append(status.strip())
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?"
        params.extend([max(1, int(limit)), max(0, int(offset))])
        orders = [dict(r) for r in conn.execute(sql, params).fetchall()]

        ord_agg = conn.execute(
            """
            SELECT COUNT(*) AS total_orders,
                   COALESCE(SUM(CASE WHEN status = 'paid' THEN total_usd ELSE 0.0 END), 0.0) AS total_revenue_usd
            FROM orders
            """
        ).fetchone()
        fin_agg = conn.execute(
            """
            SELECT category, COALESCE(SUM(amount_usd), 0.0) AS amt
            FROM erp_finance_ledger
            GROUP BY category
            """
        ).fetchall()
        fmap = {str(r["category"] or ""): float(r["amt"] or 0.0) for r in fin_agg}
        total_orders = int(ord_agg["total_orders"] or 0) if ord_agg else 0
        total_revenue = round(float(ord_agg["total_revenue_usd"] or 0.0), 2) if ord_agg else 0.0
        if fmap:
            rev_gross = fmap.get("revenue", total_revenue) or total_revenue
            total_net_profit = round(
                rev_gross
                - fmap.get("coupon_discount", 0.0)
                - fmap.get("refund", 0.0)
                - fmap.get("cogs", 0.0)
                - fmap.get("shipping", 0.0)
                - fmap.get("payment_fee", 0.0)
                - fmap.get("ad_spend", 0.0)
                - fmap.get("ai_cost", 0.0),
                2,
            )
        else:
            total_net_profit = round(total_revenue * 0.42 - total_orders * 4.8, 2) if total_orders > 0 else 0.0

        summary = {
            "total_orders": total_orders,
            "total_revenue_usd": total_revenue,
            "total_net_profit_usd": total_net_profit,
            "avg_margin_pct": round((total_net_profit / total_revenue) * 100.0, 1) if total_revenue > 0 else 0.0,
        }

        if not orders:
            return [], summary

        oids = [str(o["order_id"]) for o in orders]
        pids = list({str(o.get("product_id") or "") for o in orders if o.get("product_id")})
        o_marks = ",".join("?" for _ in oids)
        ledger_rows = conn.execute(
            f"""
            SELECT ref_id, category, COALESCE(SUM(amount_usd), 0.0) AS amt
            FROM erp_finance_ledger
            WHERE ref_type = 'order' AND ref_id IN ({o_marks})
            GROUP BY ref_id, category
            """,
            oids,
        ).fetchall()
        order_fin: dict[str, dict[str, float]] = {}
        for r in ledger_rows:
            order_fin.setdefault(str(r["ref_id"]), {})[str(r["category"] or "")] = float(r["amt"] or 0.0)

        prod_map: dict[str, dict[str, Any]] = {}
        if pids:
            p_marks = ",".join("?" for _ in pids)
            p_rows = conn.execute(
                f"""
                SELECT p.product_id, p.raw_title, p.cost_usd, p.hero_image_url,
                       COALESCE(e.sku, '') AS sku
                FROM products p
                LEFT JOIN erp_inventory e ON p.product_id = e.product_id
                WHERE p.product_id IN ({p_marks})
                """,
                pids,
            ).fetchall()
            for r in p_rows:
                prod_map[str(r["product_id"])] = dict(r)

        enriched: list[dict[str, Any]] = []
        for d in orders:
            oid = str(d["order_id"])
            pid = str(d.get("product_id") or "")
            pinfo = prod_map.get(pid) or {}
            ofin = order_fin.get(oid) or {}
            qty = max(1, int(d.get("quantity") or 1))
            paid = float(d.get("total_usd") or 0.0)
            ship_fallback = float(d.pop("shipping_cost_usd", 4.5) or 4.5)
            if d.get("status") == "refunded":
                ship_c = round(ship_fallback, 2)
                pay_fee = round(ofin.get("payment_fee", 0.0), 2)
                cogs = 0.0
                rev_eff = 0.0
                net_p = round(-(ship_c + pay_fee), 2)
            elif ofin:
                rev_eff = round(ofin.get("revenue", paid) - ofin.get("coupon_discount", 0.0), 2)
                cogs = round(ofin.get("cogs", float(pinfo.get("cost_usd") or round(paid * 0.27, 2))), 2)
                ship_c = round(ofin.get("shipping", ship_fallback), 2)
                pay_fee = round(ofin.get("payment_fee", round(paid * 0.029 + 0.3, 2)), 2)
                net_p = round(rev_eff - cogs - ship_c - pay_fee, 2)
            else:
                rev_eff = round(paid, 2)
                unit_c = float(pinfo.get("cost_usd") or round(float(d.get("unit_price_usd") or 0.0) * 0.27, 2))
                cogs = round(unit_c * qty, 2)
                ship_c = round(ship_fallback, 2)
                pay_fee = round(paid * 0.029 + 0.3, 2) if paid > 0 else 0.0
                net_p = round(rev_eff - cogs - ship_c - pay_fee, 2)

            raw_t = str(pinfo.get("raw_title") or d.get("product_title") or pid)
            if raw_t != str(d.get("product_title") or ""):
                d["raw_title"] = raw_t
            sku_v = str(pinfo.get("sku") or "")
            if sku_v:
                d["sku"] = sku_v
            hero_v = str(pinfo.get("hero_image_url") or "")
            if hero_v:
                d["hero_image_url"] = hero_v
            if not d.get("coupon_code"):
                d.pop("coupon_code", None)
            if not float(d.get("discount_usd") or 0.0):
                d.pop("discount_usd", None)
            if not d.get("tracking_no"):
                d.pop("tracking_no", None)
            if str(d.get("locale") or "") == "en":
                d.pop("locale", None)
            if str(d.get("fulfillment_status") or "") == str(d.get("status") or ""):
                d.pop("fulfillment_status", None)
            if qty == 1 and abs(float(d.get("unit_price_usd") or 0.0) - paid) < 0.01:
                d.pop("unit_price_usd", None)
            d["net_profit_usd"] = net_p
            d["profit_breakdown"] = {
                "cogs_usd": round(cogs, 2),
                "shipping_usd": round(ship_c, 2),
                "payment_fee_usd": round(pay_fee, 2),
            }
            enriched.append(d)

        return enriched, summary

    def delete_order(self, order_id: str) -> bool:
        """删除指定订单记录并清理关联履约/退货子记录（用于清理测试数据）。"""
        with db_transaction(self.db_path) as conn:
            for tbl in ("fulfillment_events", "shipments", "rma_refunds"):
                try:
                    conn.execute(f"DELETE FROM {tbl} WHERE order_id = ?", (order_id,))
                except Exception:
                    pass
            cur = conn.execute("DELETE FROM orders WHERE order_id = ?", (order_id,))
            return cur.rowcount > 0

    def get_ops_metrics(self) -> dict[str, Any]:
        """纯 SQL 聚合运营看板核心指标（0 次 JSON 解析、O(1)/亚毫秒级响应）。"""
        conn = get_conn(self.db_path)
        prod_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_products,
                COALESCE(SUM(CASE WHEN status = 'published' THEN 1 ELSE 0 END), 0) AS published_count,
                COALESCE(SUM(CASE WHEN status = 'draft' THEN 1 ELSE 0 END), 0) AS draft_count,
                COALESCE(SUM(CASE WHEN status = 'pending_review' THEN 1 ELSE 0 END), 0) AS pending_review_count,
                COALESCE(SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 0) AS failed_count,
                COALESCE(SUM(total_cost_usd), 0.0) AS total_cost_usd,
                COALESCE(SUM(assets_count), 0) AS total_assets,
                COALESCE(SUM(adopted_count), 0) AS adopted_assets
            FROM products
            """
        ).fetchone()
        ord_row = conn.execute(
            """
            SELECT
                COUNT(*) AS orders_count,
                COALESCE(SUM(total_usd), 0.0) AS total_revenue_usd
            FROM orders
            WHERE status = 'paid'
            """
        ).fetchone()

        total = int(prod_row["total_products"]) if prod_row else 0
        published = int(prod_row["published_count"]) if prod_row else 0
        draft_count = int(prod_row["draft_count"]) if prod_row else 0
        pending_review = int(prod_row["pending_review_count"]) if prod_row else 0
        failed = int(prod_row["failed_count"]) if prod_row else 0
        total_cost = round(float(prod_row["total_cost_usd"] or 0.0), 4) if prod_row else 0.0
        avg_cost = round(total_cost / total, 4) if total else 0.0
        total_assets = int(prod_row["total_assets"]) if prod_row else 0
        adopted_assets = int(prod_row["adopted_assets"]) if prod_row else 0
        adoption_rate_pct = round((adopted_assets / total_assets) * 100.0, 1) if total_assets else 0.0

        orders_count = int(ord_row["orders_count"]) if ord_row else 0
        total_revenue = round(float(ord_row["total_revenue_usd"] or 0.0), 2) if ord_row else 0.0
        roi_multiple = round(total_revenue / total_cost, 1) if total_cost > 0 else 0.0

        return {
            "total_products": total,
            "published_count": published,
            "draft_count": draft_count,
            "pending_review_count": pending_review,
            "failed_count": failed,
            "total_cost_usd": total_cost,
            "avg_cost_per_product_usd": avg_cost,
            "total_assets": total_assets,
            "adopted_assets": adopted_assets,
            "asset_adoption_rate_pct": adoption_rate_pct,
            "orders_count": orders_count,
            "total_revenue_usd": total_revenue,
            "roi_multiple": roi_multiple,
        }

    @staticmethod
    def _normalize_breakdown_shares(rows: list[dict[str, Any]], max_items: int = 5) -> list[dict[str, Any]]:
        """将明细拆解归并为至多 N 项（多余并入其他），并保证 share_pct 总和严格等于 100.0%。"""
        valid = [r for r in rows if float(r.get("revenue_usd") or 0.0) > 0]
        if not valid:
            return []
        valid.sort(key=lambda x: float(x["revenue_usd"]), reverse=True)
        head = [dict(x) for x in valid[:max_items]]
        tail = valid[max_items:]
        if tail:
            head.append(
                {
                    "key": "others",
                    "label": "其他",
                    "revenue_usd": round(sum(float(x["revenue_usd"]) for x in tail), 2),
                    "orders_count": sum(int(x.get("orders_count") or 0) for x in tail),
                }
            )
        total_rev = sum(float(x["revenue_usd"]) for x in head)
        if total_rev <= 0:
            return []
        running = 0.0
        for idx, item in enumerate(head):
            item["revenue_usd"] = round(float(item["revenue_usd"]), 2)
            if idx < len(head) - 1:
                pct = round((item["revenue_usd"] / total_rev) * 100.0, 1)
                running = round(running + pct, 1)
            else:
                pct = round(max(0.0, 100.0 - running), 1)
            item["share_pct"] = pct
        return head

    def get_overview_analytics(self, days: int = 30) -> dict[str, Any]:
        """纯 SQL 聚合概览页近 N 日趋势曲线、环比涨幅与品类/渠道收入构成。"""
        win_days = days if days in {7, 14, 30} else 30
        conn = get_conn(self.db_path)

        today = datetime.now().date()
        start_date = today - timedelta(days=win_days - 1)
        start_iso = start_date.isoformat()
        dates = [(start_date + timedelta(days=i)).isoformat() for i in range(win_days)]

        ord_rows = conn.execute(
            """
            SELECT substr(created_at, 1, 10) AS d,
                   COUNT(*) AS orders_count,
                   ROUND(COALESCE(SUM(total_usd), 0.0), 2) AS gmv_usd
            FROM orders
            WHERE status = 'paid' AND substr(created_at, 1, 10) >= ?
            GROUP BY substr(created_at, 1, 10)
            """,
            (start_iso,),
        ).fetchall()
        ord_map = {str(r["d"]): {"orders": int(r["orders_count"] or 0), "gmv": float(r["gmv_usd"] or 0.0)} for r in ord_rows}

        fin_rows = conn.execute(
            """
            SELECT substr(created_at, 1, 10) AS d,
                   category,
                   ROUND(COALESCE(SUM(amount_usd), 0.0), 2) AS amt
            FROM erp_finance_ledger
            WHERE substr(created_at, 1, 10) >= ?
            GROUP BY substr(created_at, 1, 10), category
            """,
            (start_iso,),
        ).fetchall()
        fin_by_day: dict[str, dict[str, float]] = {}
        for r in fin_rows:
            d_key = str(r["d"])
            cat_key = str(r["category"] or "")
            fin_by_day.setdefault(d_key, {})[cat_key] = float(r["amt"] or 0.0)

        series: list[dict[str, Any]] = []
        active_days = 0
        for d_iso in dates:
            om = ord_map.get(d_iso, {"orders": 0, "gmv": 0.0})
            fm = fin_by_day.get(d_iso, {})
            gmv_val = round(om["gmv"], 2)
            ord_cnt = int(om["orders"])
            if gmv_val > 0 or ord_cnt > 0 or fm:
                active_days += 1
            ad_spend = round(fm.get("ad_spend", 0.0), 2)
            if fm:
                rev_gross = fm.get("revenue", gmv_val)
                net_profit = round(
                    rev_gross
                    - fm.get("coupon_discount", 0.0)
                    - fm.get("refund", 0.0)
                    - fm.get("cogs", 0.0)
                    - fm.get("shipping", 0.0)
                    - fm.get("payment_fee", 0.0)
                    - ad_spend
                    - fm.get("ai_cost", 0.0),
                    2,
                )
            else:
                # 当仅有旧订单未关联财务流水时按毛利估算兜底，确保图线不失真断零
                net_profit = round(gmv_val * 0.42 - ord_cnt * 4.8, 2) if ord_cnt > 0 else 0.0

            series.append(
                {
                    "date": d_iso,
                    "label": d_iso[5:],
                    "gmv_usd": gmv_val,
                    "orders_count": ord_cnt,
                    "net_profit_usd": net_profit,
                    "ad_spend_usd": ad_spend,
                }
            )

        half = max(1, win_days // 2)
        prev_slice = series[:half]
        curr_slice = series[half:]

        def _delta_pct(key: str) -> float | None:
            if active_days < 2:
                return None
            prev_val = sum(float(x[key]) for x in prev_slice)
            curr_val = sum(float(x[key]) for x in curr_slice)
            if prev_val <= 0:
                return None
            return round(((curr_val - prev_val) / abs(prev_val)) * 100.0, 1)

        total_gmv = round(sum(x["gmv_usd"] for x in series), 2)
        total_orders = sum(int(x["orders_count"]) for x in series)
        total_net_profit = round(sum(x["net_profit_usd"] for x in series), 2)
        total_ad_spend = round(sum(x["ad_spend_usd"] for x in series), 2)
        sku_row = conn.execute(
            """
            SELECT COUNT(DISTINCT product_id) AS active_sku_count,
                   COALESCE(SUM(quantity), 0) AS units_sold
            FROM orders
            WHERE status = 'paid' AND substr(created_at, 1, 10) >= ?
            """,
            (start_iso,),
        ).fetchone()
        active_sku_count = int(sku_row["active_sku_count"] or 0) if sku_row else 0
        units_sold = int(sku_row["units_sold"] or 0) if sku_row else 0
        net_margin_pct = round((total_net_profit / total_gmv) * 100.0, 1) if total_gmv > 0 else 0.0
        period_roas = round(total_gmv / total_ad_spend, 1) if total_ad_spend > 0 else 0.0

        # 按商品品类与投放渠道拆解收入构成（1/3 图卡使用）
        cat_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(p.category, ''), '通用精品') AS cat,
                   COUNT(*) AS orders_count,
                   ROUND(COALESCE(SUM(o.total_usd), 0.0), 2) AS revenue_usd
            FROM orders o
            LEFT JOIN products p ON o.product_id = p.product_id
            WHERE o.status = 'paid' AND substr(o.created_at, 1, 10) >= ?
            GROUP BY COALESCE(NULLIF(p.category, ''), '通用精品')
            """,
            (start_iso,),
        ).fetchall()
        by_category = self._normalize_breakdown_shares(
            [
                {
                    "key": str(r["cat"]),
                    "label": str(r["cat"]),
                    "revenue_usd": float(r["revenue_usd"] or 0.0),
                    "orders_count": int(r["orders_count"] or 0),
                }
                for r in cat_rows
            ],
            max_items=4,
        )

        ch_label_map = {
            "tiktok": "TikTok 信息流",
            "meta": "Meta 广告",
            "google_shopping": "Google 购物",
            "pinterest": "Pinterest 种草",
            "seo": "自然搜索 SEO",
            "direct": "独立站直访",
        }
        ch_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(o.channel, ''), 'direct') AS ch,
                   COUNT(*) AS orders_count,
                   ROUND(COALESCE(SUM(o.total_usd), 0.0), 2) AS revenue_usd
            FROM orders o
            WHERE o.status = 'paid' AND substr(o.created_at, 1, 10) >= ?
            GROUP BY COALESCE(NULLIF(o.channel, ''), 'direct')
            """,
            (start_iso,),
        ).fetchall()
        by_channel = self._normalize_breakdown_shares(
            [
                {
                    "key": str(r["ch"]),
                    "label": ch_label_map.get(str(r["ch"]), str(r["ch"])),
                    "revenue_usd": float(r["revenue_usd"] or 0.0),
                    "orders_count": int(r["orders_count"] or 0),
                }
                for r in ch_rows
            ],
            max_items=4,
        )

        pub_src_cnt_row = conn.execute(
            "SELECT COUNT(*) AS c FROM products WHERE source_type IN ('kaggle_uci', 'dummyjson', 'fakestore', 'shopify_public', 'live_web')"
        ).fetchone()
        pub_src_cnt = int(pub_src_cnt_row["c"]) if pub_src_cnt_row else 0
        ds_meta = load_public_crossborder_dataset()

        return {
            "days": win_days,
            "active_days": active_days,
            "summary": {
                "gmv_usd": total_gmv,
                "orders_count": total_orders,
                "net_profit_usd": total_net_profit,
                "ad_spend_usd": total_ad_spend,
                "gmv_delta_pct": _delta_pct("gmv_usd"),
                "orders_delta_pct": _delta_pct("orders_count"),
                "net_profit_delta_pct": _delta_pct("net_profit_usd"),
                "net_margin_pct": net_margin_pct,
                "period_roas": period_roas,
                "active_sku_count": active_sku_count,
                "units_sold": units_sold,
            },
            "series": series,
            "breakdown": {
                "by_category": by_category,
                "by_channel": by_channel,
                "total_revenue_usd": total_gmv,
            },
            "dataset_summary": {
                "public_products_count": pub_src_cnt,
                "snapshot_products_count": len(ds_meta.get("products") or []),
                "sources": ds_meta.get("sources") or [],
            },
        }
