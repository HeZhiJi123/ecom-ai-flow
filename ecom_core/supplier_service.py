"""供应链寻源比价、样品核验与主/备供应商锁定服务（单一成本与采购真相源）。"""

from __future__ import annotations

from datetime import datetime
import json
from typing import Any
from urllib.parse import quote
import uuid

from ecom_core.db import db_transaction, ensure_schema, extract_product_projection, get_conn, resolve_db_path
from ecom_core.models import ProductContext

SAMPLE_STATUS_LABELS: dict[str, str] = {
    "unrequested": "未寄样",
    "sampling": "寄样核验中",
    "passed": "样品合格",
    "failed": "打样未通过",
}

ROLE_LABELS: dict[str, str] = {
    "primary": "主供应商",
    "backup": "备用供应商",
    "candidate": "候选比价",
}


def build_1688_search_url(title_zh: str) -> str:
    """生成 1688 同款货源关键词直达比价链接。"""
    kw = (title_zh or "跨境精品").strip()[:32]
    return f"https://s.1688.com/selloffer/offer_search.htm?keywords={quote(kw)}"


def _build_tiers(unit_cost_usd: float, moq: int) -> list[dict[str, Any]]:
    base = max(1.0, round(float(unit_cost_usd), 2))
    m = max(10, int(moq))
    return [
        {"min_qty": m, "unit_cost_usd": base},
        {"min_qty": m * 4, "unit_cost_usd": max(0.8, round(base * 0.93, 2))},
        {"min_qty": m * 10, "unit_cost_usd": max(0.7, round(base * 0.87, 2))},
    ]


def ensure_quotes_for_product(
    product_id: str,
    raw_title: str = "",
    category: str = "",
    estimated_cost_usd: float = 8.0,
    *,
    auto_confirm_primary: bool = False,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """为选品自动匹配 3 家国内产业带候选工厂与阶梯报价；已存在报价时幂等返回。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)

    existing = conn.execute(
        "SELECT COUNT(*) AS c FROM product_supplier_quotes WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    if existing and int(existing["c"] or 0) > 0:
        return get_product_supply_chain(product_id, db_path=str(resolved))["quotes"]

    cat = (category or "").strip() or "居家收纳"
    matched_sups = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM suppliers WHERE specialty_category = ? ORDER BY rating DESC, on_time_rate_pct DESC LIMIT 2",
            (cat,),
        ).fetchall()
    ]
    used_ids = {s["supplier_id"] for s in matched_sups}
    extra_sups = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM suppliers WHERE supplier_id NOT IN ({}) ORDER BY rating DESC, on_time_rate_pct DESC LIMIT 3".format(
                ",".join("?" for _ in used_ids) if used_ids else "''"
            ),
            tuple(used_ids),
        ).fetchall()
    ]
    pool = (matched_sups + extra_sups)[:3]
    if not pool:
        return []

    base_cost = max(2.5, round(float(estimated_cost_usd or 8.0), 2))
    sourcing_url = build_1688_search_url(raw_title or cat)
    now = datetime.now().isoformat(timespec="seconds")

    # 3 家差异化报价档位：主推性价比款、精品快反款、起订极低备用款
    variants = [
        {"mult": 1.00, "moq_scale": 1.0, "lead_delta": 0},
        {"mult": 1.07, "moq_scale": 0.6, "lead_delta": -1},
        {"mult": 0.94, "moq_scale": 2.0, "lead_delta": 2},
    ]

    quote_rows: list[tuple[Any, ...]] = []
    primary_sup_name = ""
    primary_cost = base_cost

    for idx, sup in enumerate(pool):
        v = variants[idx % len(variants)]
        u_cost = max(1.8, round(base_cost * v["mult"], 2))
        moq = max(10, int(round(int(sup.get("moq") or 50) * v["moq_scale"] / 5.0)) * 5)
        lead = max(3, int(sup.get("lead_time_days") or 7) + v["lead_delta"])
        tiers = _build_tiers(u_cost, moq)

        role = "candidate"
        sample_st = "unrequested"
        sample_note = ""
        if auto_confirm_primary and idx == 0:
            role = "primary"
            sample_st = "passed"
            sample_note = "质检及格，尺寸工艺符合选品母版"
            primary_sup_name = str(sup["name"])
            primary_cost = u_cost
        elif auto_confirm_primary and idx == 1:
            role = "backup"
            sample_st = "sampling"
            sample_note = "备选留样评估中"

        qid = f"qt_{uuid.uuid4().hex[:10]}"
        quote_rows.append(
            (
                qid,
                product_id,
                str(sup["supplier_id"]),
                role,
                u_cost,
                json.dumps(tiers, ensure_ascii=False),
                moq,
                lead,
                sample_st,
                sample_note,
                sourcing_url,
                now,
            )
        )

    with db_transaction(resolved) as tx:
        tx.executemany(
            """
            INSERT INTO product_supplier_quotes (
                quote_id, product_id, supplier_id, role, unit_cost_usd, tier_price_json,
                moq, lead_time_days, sample_status, sample_note, sourcing_url, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            quote_rows,
        )
        if auto_confirm_primary and primary_sup_name:
            tx.execute(
                """
                UPDATE products
                SET supplier_status = 'confirmed',
                    primary_supplier_name = ?,
                    cost_usd = ?
                WHERE product_id = ?
                """,
                (primary_sup_name, primary_cost, product_id),
            )

    return get_product_supply_chain(product_id, db_path=str(resolved))["quotes"]


def get_primary_supplier_for_product(product_id: str, db_path: str | None = None) -> dict[str, Any] | None:
    """极速查询单品已确认的主供应商档案及锁定拿货单价（供上架门禁与 ERP 采购使用）。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    row = get_conn(resolved).execute(
        """
        SELECT q.quote_id, q.product_id, q.supplier_id, q.unit_cost_usd, q.moq,
               q.lead_time_days, q.sample_status, s.name AS supplier_name, s.region, s.certifications
        FROM product_supplier_quotes q
        JOIN suppliers s ON q.supplier_id = s.supplier_id
        WHERE q.product_id = ? AND q.role = 'primary'
        LIMIT 1
        """,
        (product_id,),
    ).fetchone()
    return dict(row) if row else None


def get_product_supply_chain(
    product_id: str,
    ctx_or_none: ProductContext | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """返回单品完整供应链寻源比价信息、1688 链接与主/备工厂锁定状态。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)

    prod_row = conn.execute(
        "SELECT raw_title, category, cost_usd, status, supplier_status, primary_supplier_name FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()

    raw_title = (ctx_or_none.raw_title if ctx_or_none else "") or (str(prod_row["raw_title"] or "") if prod_row else "")
    category = (ctx_or_none.category if ctx_or_none else "") or (str(prod_row["category"] or "") if prod_row else "")
    est_cost = (
        float(ctx_or_none.sourcing.estimated_cost_usd or 8.0)
        if ctx_or_none
        else float(prod_row["cost_usd"] or 8.0)
        if prod_row
        else 8.0
    )

    rows = conn.execute(
        """
        SELECT q.*, s.name AS supplier_name, s.region, s.specialty_category,
               s.certifications, s.on_time_rate_pct, s.defect_rate_pct, s.rating, s.contact_channel
        FROM product_supplier_quotes q
        JOIN suppliers s ON q.supplier_id = s.supplier_id
        WHERE q.product_id = ?
        ORDER BY CASE q.role WHEN 'primary' THEN 0 WHEN 'backup' THEN 1 ELSE 2 END, q.unit_cost_usd ASC
        """,
        (product_id,),
    ).fetchall()

    if not rows and prod_row is not None:
        ensure_quotes_for_product(
            product_id,
            raw_title=raw_title,
            category=category,
            estimated_cost_usd=est_cost,
            auto_confirm_primary=(str(prod_row["status"] or "") == "published"),
            db_path=str(resolved),
        )
        rows = conn.execute(
            """
            SELECT q.*, s.name AS supplier_name, s.region, s.specialty_category,
                   s.certifications, s.on_time_rate_pct, s.defect_rate_pct, s.rating, s.contact_channel
            FROM product_supplier_quotes q
            JOIN suppliers s ON q.supplier_id = s.supplier_id
            WHERE q.product_id = ?
            ORDER BY CASE q.role WHEN 'primary' THEN 0 WHEN 'backup' THEN 1 ELSE 2 END, q.unit_cost_usd ASC
            """,
            (product_id,),
        ).fetchall()

    quotes: list[dict[str, Any]] = []
    primary_sup: dict[str, Any] | None = None
    backup_sup: dict[str, Any] | None = None

    for r in rows:
        item = dict(r)
        try:
            item["tiers"] = json.loads(item.pop("tier_price_json", "[]") or "[]")
        except Exception:
            item["tiers"] = _build_tiers(float(item["unit_cost_usd"]), int(item["moq"]))
        item["sample_status_label"] = SAMPLE_STATUS_LABELS.get(str(item["sample_status"]), str(item["sample_status"]))
        item["role_label"] = ROLE_LABELS.get(str(item["role"]), str(item["role"]))
        quotes.append(item)
        if item["role"] == "primary" and primary_sup is None:
            primary_sup = item
        elif item["role"] == "backup" and backup_sup is None:
            backup_sup = item

    sup_status = "confirmed" if primary_sup else "unconfirmed"
    return {
        "product_id": product_id,
        "supplier_status": sup_status,
        "supplier_status_label": "已确认主供应商" if sup_status == "confirmed" else "待确认主供应商",
        "primary_supplier": primary_sup,
        "backup_supplier": backup_sup,
        "sourcing_1688_url": build_1688_search_url(raw_title or category),
        "quotes": quotes,
    }


def _sync_blob_cost_in_tx(tx: Any, product_id: str, new_cost: float) -> float:
    """在单事务内同步刷新 product_blobs 里的采购成本与预估毛利率，返回新毛利率。"""
    blob_row = tx.execute(
        "SELECT context_json FROM product_blobs WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    margin_pct = 70.0
    if blob_row and blob_row["context_json"]:
        ctx = ProductContext.model_validate_json(blob_row["context_json"])
        ctx.sourcing.estimated_cost_usd = round(float(new_cost), 2)
        eff_p = float(ctx.effective_selling_price_usd or ctx.sourcing.suggested_price_usd or 39.99)
        margin_pct = round(((eff_p - new_cost) / eff_p) * 100.0, 1) if eff_p > 0 else 0.0
        ctx.sourcing.estimated_margin_pct = margin_pct
        if "供应链门禁" in (ctx.human_error_message or ""):
            ctx.human_error_message = ""
        ctx.updated_at = datetime.now().isoformat(timespec="seconds")
        proj = extract_product_projection(ctx)
        tx.execute(
            """
            UPDATE products
            SET cost_usd = ?, gross_margin_pct = ?, updated_at = ?
            WHERE product_id = ?
            """,
            (proj["cost_usd"], proj["gross_margin_pct"], proj["updated_at"], product_id),
        )
        tx.execute(
            "UPDATE product_blobs SET context_json = ?, updated_at = ? WHERE product_id = ?",
            (ctx.model_dump_json(), proj["updated_at"], product_id),
        )
    return margin_pct


def confirm_product_supplier(
    product_id: str,
    quote_id: str,
    role: str = "primary",
    db_path: str | None = None,
) -> dict[str, Any]:
    """设为主供应商或备用供应商；若设为主厂，原子反写商品成本、毛利率与 ERP 库存单价。"""
    norm_role = "backup" if role == "backup" else "primary"
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = datetime.now().isoformat(timespec="seconds")

    with db_transaction(resolved) as tx:
        qrow = tx.execute(
            """
            SELECT q.*, s.name AS supplier_name
            FROM product_supplier_quotes q
            JOIN suppliers s ON q.supplier_id = s.supplier_id
            WHERE q.quote_id = ? AND q.product_id = ?
            """,
            (quote_id, product_id),
        ).fetchone()
        if not qrow:
            raise KeyError("未找到该供应商报价记录")

        if norm_role == "primary":
            tx.execute(
                "UPDATE product_supplier_quotes SET role = 'candidate', updated_at = ? WHERE product_id = ? AND role = 'primary'",
                (now, product_id),
            )
            tx.execute(
                "UPDATE product_supplier_quotes SET role = 'primary', updated_at = ? WHERE quote_id = ?",
                (now, quote_id),
            )
            new_cost = round(float(qrow["unit_cost_usd"]), 2)
            sup_name = str(qrow["supplier_name"])
            _sync_blob_cost_in_tx(tx, product_id, new_cost)
            tx.execute(
                """
                UPDATE products
                SET supplier_status = 'confirmed',
                    primary_supplier_name = ?,
                    cost_usd = ?,
                    updated_at = ?
                WHERE product_id = ?
                """,
                (sup_name, new_cost, now, product_id),
            )
            tx.execute(
                "UPDATE erp_inventory SET unit_cost_usd = ?, updated_at = ? WHERE product_id = ?",
                (new_cost, now, product_id),
            )
        else:
            if str(qrow["role"]) == "primary":
                raise ValueError("当前主供应商不可直接降为备用，请先改选其他主供应商")
            tx.execute(
                "UPDATE product_supplier_quotes SET role = 'candidate', updated_at = ? WHERE product_id = ? AND role = 'backup'",
                (now, product_id),
            )
            tx.execute(
                "UPDATE product_supplier_quotes SET role = 'backup', updated_at = ? WHERE quote_id = ?",
                (now, quote_id),
            )

    return get_product_supply_chain(product_id, db_path=str(resolved))


def update_sample_status(
    product_id: str,
    quote_id: str,
    sample_status: str,
    sample_note: str = "",
    db_path: str | None = None,
) -> dict[str, Any]:
    """更新候选工厂的打样/质检核验状态与评语。"""
    if sample_status not in SAMPLE_STATUS_LABELS:
        raise ValueError(f"非法样品状态: {sample_status}")
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = datetime.now().isoformat(timespec="seconds")
    with db_transaction(resolved) as tx:
        cur = tx.execute(
            """
            UPDATE product_supplier_quotes
            SET sample_status = ?, sample_note = ?, updated_at = ?
            WHERE quote_id = ? AND product_id = ?
            """,
            (sample_status, (sample_note or "").strip()[:160], now, quote_id, product_id),
        )
        if cur.rowcount == 0:
            raise KeyError("未找到该供应商报价记录")
    return get_product_supply_chain(product_id, db_path=str(resolved))


def create_supplier(
    name: str,
    region: str,
    specialty_category: str = "居家收纳",
    *,
    certifications: str = "ISO9001",
    lead_time_days: int = 7,
    moq: int = 50,
    contact_channel: str = "",
    db_path: str | None = None,
) -> dict[str, Any]:
    """在 ERP 合作工厂名录中新增一家源头供应商档案。"""
    clean_name = (name or "").strip()
    clean_region = (region or "").strip()
    if len(clean_name) < 2 or len(clean_region) < 2:
        raise ValueError("供应商名称和产业带地区至少各需 2 个字符")
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)
    exists = conn.execute("SELECT * FROM suppliers WHERE name = ? LIMIT 1", (clean_name,)).fetchone()
    if exists:
        return dict(exists)

    sid = f"sup_{uuid.uuid4().hex[:8]}"
    now = datetime.now().isoformat(timespec="seconds")
    with db_transaction(resolved) as tx:
        tx.execute(
            """
            INSERT INTO suppliers (
                supplier_id, name, region, specialty_category, certifications,
                lead_time_days, moq, on_time_rate_pct, defect_rate_pct, rating, contact_channel, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 96.5, 0.6, 4.8, ?, ?)
            """,
            (
                sid,
                clean_name[:48],
                clean_region[:28],
                (specialty_category or "居家收纳").strip()[:24],
                (certifications or "ISO9001").strip()[:48],
                max(1, min(int(lead_time_days), 60)),
                max(1, min(int(moq), 5000)),
                (contact_channel or "人工录入直联").strip()[:48],
                now,
            ),
        )
        fresh = tx.execute("SELECT * FROM suppliers WHERE supplier_id = ?", (sid,)).fetchone()
    return dict(fresh)


def add_custom_supplier_quote(
    product_id: str,
    *,
    name: str,
    region: str,
    unit_cost_usd: float,
    moq: int = 50,
    lead_time_days: int = 7,
    certifications: str = "CE / RoHS",
    contact_channel: str = "",
    set_primary: bool = True,
    db_path: str | None = None,
) -> dict[str, Any]:
    """针对当前审核商品人工录入一家新工厂报价，可选立即锁定为主供应商。"""
    u_cost = round(float(unit_cost_usd), 2)
    if u_cost <= 0:
        raise ValueError("采购报价单价必须大于 0")

    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    prod = get_conn(resolved).execute(
        "SELECT raw_title, category FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    if not prod:
        raise KeyError("未找到该商品")

    sup = create_supplier(
        name=name,
        region=region,
        specialty_category=str(prod["category"] or "居家收纳"),
        certifications=certifications,
        lead_time_days=lead_time_days,
        moq=moq,
        contact_channel=contact_channel,
        db_path=str(resolved),
    )

    eff_moq = max(1, int(moq))
    eff_lead = max(1, int(lead_time_days))
    qid = f"qt_{uuid.uuid4().hex[:10]}"
    now = datetime.now().isoformat(timespec="seconds")
    tiers = _build_tiers(u_cost, eff_moq)
    url = build_1688_search_url(str(prod["raw_title"] or ""))

    with db_transaction(resolved) as tx:
        tx.execute(
            """
            INSERT INTO product_supplier_quotes (
                quote_id, product_id, supplier_id, role, unit_cost_usd, tier_price_json,
                moq, lead_time_days, sample_status, sample_note, sourcing_url, updated_at
            ) VALUES (?, ?, ?, 'candidate', ?, ?, ?, ?, 'sampling', '人工录入报价核验中', ?, ?)
            """,
            (qid, product_id, sup["supplier_id"], u_cost, json.dumps(tiers, ensure_ascii=False), eff_moq, eff_lead, url, now),
        )

    if set_primary:
        return confirm_product_supplier(product_id, qid, role="primary", db_path=str(resolved))
    return get_product_supply_chain(product_id, db_path=str(resolved))


def list_suppliers_directory(db_path: str | None = None) -> dict[str, Any]:
    """汇总全部合作工厂名录、主供 SKU 数量与历史 ERP 采购单实绩（纯 SQL 聚合）。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)

    rows = conn.execute(
        """
        SELECT s.*,
               COALESCE(qagg.primary_sku_count, 0) AS primary_sku_count,
               COALESCE(qagg.quoted_sku_count, 0) AS quoted_sku_count,
               COALESCE(poagg.po_count, 0) AS po_count,
               ROUND(COALESCE(poagg.po_total_usd, 0.0), 2) AS po_total_usd
        FROM suppliers s
        LEFT JOIN (
            SELECT supplier_id,
                   SUM(CASE WHEN role = 'primary' THEN 1 ELSE 0 END) AS primary_sku_count,
                   COUNT(DISTINCT product_id) AS quoted_sku_count
            FROM product_supplier_quotes
            GROUP BY supplier_id
        ) qagg ON s.supplier_id = qagg.supplier_id
        LEFT JOIN (
            SELECT supplier_name,
                   COUNT(*) AS po_count,
                   SUM(total_cost_usd) AS po_total_usd
            FROM erp_purchase_orders
            GROUP BY supplier_name
        ) poagg ON s.name = poagg.supplier_name
        ORDER BY primary_sku_count DESC, s.rating DESC, s.on_time_rate_pct DESC
        """
    ).fetchall()

    suppliers = [dict(r) for r in rows]
    total_cnt = len(suppliers)
    avg_on_time = round(sum(float(x["on_time_rate_pct"]) for x in suppliers) / total_cnt, 1) if total_cnt else 0.0
    bound_skus_row = conn.execute("SELECT COUNT(*) AS c FROM products WHERE supplier_status = 'confirmed'").fetchone()
    bound_skus = int(bound_skus_row["c"] or 0) if bound_skus_row else 0
    total_po_usd = round(sum(float(x["po_total_usd"] or 0.0) for x in suppliers), 2)

    return {
        "summary": {
            "supplier_count": total_cnt,
            "avg_on_time_rate_pct": avg_on_time,
            "confirmed_sku_count": bound_skus,
            "total_po_usd": total_po_usd,
        },
        "suppliers": suppliers,
    }
