"""自研轻 ERP 业财一体领域服务：SKU 库存防超卖、低库存自动补货、事件自动记账 P&L、人效提成与 RBAC 鉴权。"""

import csv
from datetime import datetime
import io
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from ecom_core.config import get_settings
from ecom_core.cost_tracker import EcomLedger
from ecom_core.models import ProductContext, StoreOrder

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
}

_DEFAULT_EMPLOYEES = [
    ("emp_ops_01", "陈悦", "运营部", "ops", 8.0),
    ("emp_prod_01", "林晨", "产品部", "ops", 5.0),
    ("emp_sc_01", "周明", "供应链部", "supply_chain", 2.0),
    ("emp_fin_01", "许静", "财务部", "finance", 0.0),
]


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
    """自研 ERP 核心服务（共享业务 SQLite，保持业财数据单一真相源）。"""

    def __init__(self, db_path: str | None = None) -> None:
        settings = get_settings()
        self.db_path = Path(db_path or settings.ecom_db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # 确保基础 products / orders 表已就绪
        EcomLedger(str(self.db_path))
        self._init_tables()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_tables(self) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS erp_employees (
                    emp_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    department TEXT NOT NULL,
                    role TEXT NOT NULL,
                    commission_pct REAL NOT NULL DEFAULT 8.0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS erp_inventory (
                    product_id TEXT PRIMARY KEY,
                    sku TEXT UNIQUE NOT NULL,
                    stock_qty INTEGER NOT NULL DEFAULT 20,
                    safety_stock INTEGER NOT NULL DEFAULT 5,
                    unit_cost_usd REAL NOT NULL DEFAULT 8.0,
                    warehouse TEXT NOT NULL DEFAULT '深圳总仓',
                    owner_id TEXT NOT NULL DEFAULT 'emp_ops_01',
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS erp_purchase_orders (
                    po_id TEXT PRIMARY KEY,
                    product_id TEXT NOT NULL,
                    sku TEXT NOT NULL,
                    product_title TEXT NOT NULL,
                    supplier_name TEXT NOT NULL,
                    qty INTEGER NOT NULL,
                    unit_cost_usd REAL NOT NULL,
                    total_cost_usd REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    trigger_type TEXT NOT NULL DEFAULT 'manual',
                    created_by TEXT NOT NULL DEFAULT '系统预警',
                    received_by TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    received_at TEXT DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS erp_finance_ledger (
                    entry_id TEXT PRIMARY KEY,
                    ref_type TEXT NOT NULL,
                    ref_id TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    amount_usd REAL NOT NULL,
                    memo TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

            cnt_row = conn.execute("SELECT COUNT(*) AS c FROM erp_employees").fetchone()
            if cnt_row and int(cnt_row["c"]) == 0:
                for emp_id, name, dept, role, pct in _DEFAULT_EMPLOYEES:
                    conn.execute(
                        """
                        INSERT INTO erp_employees (emp_id, name, department, role, commission_pct, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (emp_id, name, dept, role, pct, now),
                    )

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
        """幂等初始化或同步商品的 SKU 与采购成本记录。"""
        now = datetime.now().isoformat(timespec="seconds")
        unit_cost = round(float(ctx.sourcing.estimated_cost_usd or 8.0), 2)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM erp_inventory WHERE product_id = ?",
                (ctx.product_id,),
            ).fetchone()
            if row:
                if abs(float(row["unit_cost_usd"]) - unit_cost) > 1e-4:
                    conn.execute(
                        "UPDATE erp_inventory SET unit_cost_usd = ?, updated_at = ? WHERE product_id = ?",
                        (unit_cost, now, ctx.product_id),
                    )
                    row = conn.execute(
                        "SELECT * FROM erp_inventory WHERE product_id = ?",
                        (ctx.product_id,),
                    ).fetchone()
                return dict(row)

            sku = (custom_sku or f"SKU-{ctx.product_id[-6:].upper()}").strip()
            conn.execute(
                """
                INSERT INTO erp_inventory (
                    product_id, sku, stock_qty, safety_stock, unit_cost_usd, warehouse, owner_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ctx.product_id, sku, int(default_qty), int(safety_stock), unit_cost, "深圳总仓", owner_id, now),
            )
            created = conn.execute(
                "SELECT * FROM erp_inventory WHERE product_id = ?",
                (ctx.product_id,),
            ).fetchone()
            return dict(created)

    def get_inventory(self, product_id: str) -> dict[str, Any] | None:
        """读取单品实时库存行。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM erp_inventory WHERE product_id = ?",
                (product_id,),
            ).fetchone()
        return dict(row) if row else None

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
        with self._connect() as conn:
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
        """级联清理商品关联的 ERP 库存、采购单与财务流水。"""
        with self._connect() as conn:
            conn.execute("DELETE FROM erp_finance_ledger WHERE product_id = ?", (product_id,))
            conn.execute("DELETE FROM erp_purchase_orders WHERE product_id = ?", (product_id,))
            conn.execute("DELETE FROM erp_inventory WHERE product_id = ?", (product_id,))

    def place_order_with_erp(self, ctx: ProductContext, order: StoreOrder) -> dict[str, Any]:
        """同一事务完成：原子扣库存防超卖 -> 写订单 -> 写 4 笔业财流水 -> 跌破安全线幂等建采购单。"""
        inv = self.ensure_inventory_for_product(ctx)
        now = datetime.now().isoformat(timespec="seconds")
        qty = max(1, int(order.quantity))
        splits = self._calc_order_split(ctx, order)
        auto_po_id = ""

        with self._connect() as conn:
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
                    qty,
                    float(order.unit_price_usd),
                    float(order.total_usd),
                    order.customer_name,
                    order.customer_email,
                    order.shipping_country,
                    order.status,
                    order.created_at,
                ),
            )

            for category, direction, amount, memo in splits:
                conn.execute(
                    """
                    INSERT INTO erp_finance_ledger (
                        entry_id, ref_type, ref_id, product_id, category, direction, amount_usd, memo, created_at
                    ) VALUES (?, 'order', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"fin_{uuid.uuid4().hex[:8]}",
                        order.order_id,
                        ctx.product_id,
                        category,
                        direction,
                        float(amount),
                        memo,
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
                    po_qty = max(20, safety * 4)
                    u_cost = round(float(after_row["unit_cost_usd"]), 2)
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
                            "深圳智造优选供应链",
                            po_qty,
                            u_cost,
                            round(u_cost * po_qty, 2),
                            now,
                        ),
                    )

        return {
            **order.model_dump(),
            "remaining_stock": new_stock,
            "auto_po_id": auto_po_id,
        }

    def backfill_order_finance_entries(self, ctx: ProductContext, order: StoreOrder) -> int:
        """幂等为已存在的历史订单补齐 4 条财务分录（避免重复记账）。"""
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM erp_finance_ledger WHERE ref_type = 'order' AND ref_id = ? LIMIT 1",
                (order.order_id,),
            ).fetchone()
            if exists:
                return 0
            splits = self._calc_order_split(ctx, order)
            for category, direction, amount, memo in splits:
                conn.execute(
                    """
                    INSERT INTO erp_finance_ledger (
                        entry_id, ref_type, ref_id, product_id, category, direction, amount_usd, memo, created_at
                    ) VALUES (?, 'order', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"fin_{uuid.uuid4().hex[:8]}",
                        order.order_id,
                        ctx.product_id,
                        category,
                        direction,
                        float(amount),
                        memo,
                        order.created_at,
                    ),
                )
            return len(splits)

    def create_purchase_order(
        self,
        ctx: ProductContext,
        qty: int = 20,
        supplier_name: str = "深圳智造优选供应链",
        created_by: str = "周明",
    ) -> dict[str, Any]:
        """手动创建供应链采购补货单。"""
        po_qty = max(1, int(qty))
        inv = self.ensure_inventory_for_product(ctx)
        now = datetime.now().isoformat(timespec="seconds")
        u_cost = round(float(inv["unit_cost_usd"]), 2)
        po_id = f"po_{uuid.uuid4().hex[:8]}"
        with self._connect() as conn:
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
                    supplier_name.strip() or "深圳智造优选供应链",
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
        with self._connect() as conn:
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
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM erp_purchase_orders
                ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, created_at DESC, rowid DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_inventory_with_products(self) -> list[dict[str, Any]]:
        """联合商品主数据、负责人与待入库采购单，生成供应链实时库存台账。"""
        products = EcomLedger(str(self.db_path)).list_products()
        for p in products:
            self.ensure_inventory_for_product(p)

        with self._connect() as conn:
            inv_rows = conn.execute("SELECT * FROM erp_inventory").fetchall()
            emp_rows = conn.execute("SELECT emp_id, name FROM erp_employees").fetchall()
            po_rows = conn.execute(
                "SELECT product_id, COUNT(*) AS cnt, SUM(qty) AS pending_qty FROM erp_purchase_orders WHERE status = 'pending' GROUP BY product_id"
            ).fetchall()

        inv_map = {r["product_id"]: dict(r) for r in inv_rows}
        emp_map = {r["emp_id"]: r["name"] for r in emp_rows}
        po_map = {r["product_id"]: dict(r) for r in po_rows}

        result: list[dict[str, Any]] = []
        for p in products:
            inv = inv_map.get(p.product_id)
            if not inv:
                continue
            po_info = po_map.get(p.product_id, {})
            stock = int(inv["stock_qty"])
            safety = int(inv["safety_stock"])
            result.append(
                {
                    **inv,
                    "raw_title": p.raw_title,
                    "product_status": p.status,
                    "selling_price_usd": p.effective_selling_price_usd,
                    "owner_name": emp_map.get(inv["owner_id"], "未分配"),
                    "is_low_stock": stock <= safety,
                    "is_out_of_stock": stock <= 0,
                    "pending_po_count": int(po_info.get("cnt") or 0),
                    "pending_po_qty": int(po_info.get("pending_qty") or 0),
                }
            )
        return result

    def get_finance_summary(self, limit: int = 120) -> dict[str, Any]:
        """汇总经营损益（P&L）与采购现金流，返回聚合指标与流水明细。"""
        products = EcomLedger(str(self.db_path)).list_products()
        ai_cost_usd = round(sum(p.total_cost_usd for p in products), 2)

        with self._connect() as conn:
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

        gross_profit_usd = round(revenue_usd - cogs_usd, 2)
        operating_net_profit_usd = round(
            revenue_usd - cogs_usd - shipping_usd - payment_fee_usd - ai_cost_usd,
            2,
        )
        net_cash_flow_usd = round(
            revenue_usd - shipping_usd - payment_fee_usd - procurement_cash_usd - ai_cost_usd,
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
        """核算每位组织成员归属商品的实时订单贡献与绩效提成。"""
        with self._connect() as conn:
            emps = [dict(r) for r in conn.execute("SELECT * FROM erp_employees ORDER BY rowid ASC").fetchall()]
            inv_rows = conn.execute("SELECT product_id, owner_id FROM erp_inventory").fetchall()
            order_rows = conn.execute("SELECT order_id, product_id, total_usd FROM orders WHERE status = 'paid'").fetchall()
            fin_rows = conn.execute(
                "SELECT ref_id, category, amount_usd FROM erp_finance_ledger WHERE ref_type = 'order'"
            ).fetchall()

        owner_by_prod = {r["product_id"]: r["owner_id"] for r in inv_rows}
        fin_by_order: dict[str, dict[str, float]] = {}
        for fr in fin_rows:
            oid = fr["ref_id"]
            fin_by_order.setdefault(oid, {})[fr["category"]] = float(fr["amount_usd"] or 0.0)

        perf_map: dict[str, dict[str, Any]] = {
            e["emp_id"]: {"sku_count": 0, "orders_count": 0, "revenue_usd": 0.0, "net_profit_usd": 0.0}
            for e in emps
        }
        for _, owner_id in owner_by_prod.items():
            if owner_id in perf_map:
                perf_map[owner_id]["sku_count"] += 1

        for o in order_rows:
            oid = o["order_id"]
            owner_id = owner_by_prod.get(o["product_id"])
            if not owner_id or owner_id not in perf_map:
                continue
            bucket = perf_map[owner_id]
            bucket["orders_count"] += 1
            f_map = fin_by_order.get(oid)
            if f_map:
                rev = f_map.get("revenue", float(o["total_usd"]))
                order_profit = rev - f_map.get("cogs", 0.0) - f_map.get("shipping", 0.0) - f_map.get("payment_fee", 0.0)
            else:
                rev = float(o["total_usd"])
                order_profit = rev * 0.45
            bucket["revenue_usd"] += rev
            bucket["net_profit_usd"] += order_profit

        out: list[dict[str, Any]] = []
        for e in emps:
            stats = perf_map[e["emp_id"]]
            rev_rounded = round(stats["revenue_usd"], 2)
            net_rounded = round(stats["net_profit_usd"], 2)
            pct = float(e["commission_pct"] or 0.0)
            commission = round(max(0.0, net_rounded) * pct / 100.0, 2)
            out.append(
                {
                    **e,
                    "role_label": ROLE_LABELS.get(e["role"], e["role"]),
                    "sku_count": stats["sku_count"],
                    "orders_count": stats["orders_count"],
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
        with self._connect() as conn:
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
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM erp_employees WHERE emp_id = ?", (emp_id,))
            return cur.rowcount > 0

    def get_erp_overview(self) -> dict[str, Any]:
        """聚合返回 ERP 中枢全量视图快照。"""
        inventory = self.list_inventory_with_products()
        purchase_orders = self.list_purchase_orders()
        finance = self.get_finance_summary()
        employees = self.list_employees_with_performance()

        pending_po_count = sum(1 for po in purchase_orders if po["status"] == "pending")
        low_stock_count = sum(1 for item in inventory if item["is_low_stock"])
        total_stock_units = sum(int(item["stock_qty"]) for item in inventory)

        return {
            "inventory": inventory,
            "purchase_orders": purchase_orders,
            "finance": finance,
            "employees": employees,
            "pending_po_count": pending_po_count,
            "low_stock_count": low_stock_count,
            "total_stock_units": total_stock_units,
            "sku_count": len(inventory),
        }
