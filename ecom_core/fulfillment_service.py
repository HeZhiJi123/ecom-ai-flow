"""⑦ 跨境多段履约状态机与 RMA 售后冲账服务（支持 6 段追踪、异常处置、退货回库冲账与 C 端查件）。"""

from __future__ import annotations

from datetime import datetime
import sqlite3
from typing import Any
import uuid

from ecom_core.db import db_transaction, ensure_schema, get_conn, resolve_db_path

FULFILLMENT_STATES: tuple[str, ...] = (
    "paid",
    "allocated",
    "packed",
    "customs",
    "in_transit",
    "delivered",
)

FULFILLMENT_LABELS: dict[str, str] = {
    "paid": "已支付待分仓",
    "allocated": "海外/总仓已锁库",
    "packed": "打包装箱出库",
    "customs": "出口报关清关中",
    "in_transit": "国际干线运输中",
    "delivered": "买家已签收妥投",
    "exception": "物流清关异常拦截",
    "refunded": "售后退货已退款",
}

_STATE_PROGRESS: dict[str, int] = {
    "paid": 10,
    "allocated": 25,
    "packed": 45,
    "customs": 65,
    "in_transit": 82,
    "delivered": 100,
    "exception": 60,
    "refunded": 100,
}

_NEXT_STATE: dict[str, str] = {
    "paid": "allocated",
    "allocated": "packed",
    "packed": "customs",
    "customs": "in_transit",
    "in_transit": "delivered",
}

_DEFAULT_MILESTONE_META: dict[str, tuple[str, str]] = {
    "paid": ("订单中心", "买家付款成功，等待仓库自动分单"),
    "allocated": ("深圳宝安分拣仓", "已完成分仓锁定库存并分配拣货波次"),
    "packed": ("深圳宝安分拣仓", "包裹称重贴单完毕，交接国际专线揽收"),
    "customs": ("深圳蛇口/机场口岸", "跨境电商清单已申报，进入出口清关查验通道"),
    "in_transit": ("国际航空干线 / 目的国清关后", "干线航班已落地目的港，交由当地尾程派送商"),
    "delivered": ("买家收件地址", "包裹已完成本人或前台签收妥投"),
}


def generate_tracking_no(order_id: str) -> str:
    """生成 48-bit 防碰撞跨境专线运单号（支撑千万级压测零冲突）。"""
    day_part = datetime.now().strftime("%Y%m%d")
    clean_oid = order_id.replace("ord_", "").upper()[:6]
    rand_tail = uuid.uuid4().hex[:6].upper()
    return f"YT{day_part}{clean_oid}{rand_tail}"


def create_shipment_in_tx(
    conn: sqlite3.Connection,
    *,
    order_id: str,
    product_id: str,
    destination_country: str = "United States",
    shipping_cost_usd: float = 4.5,
    warehouse: str = "深圳总仓",
    tracking_no: str = "",
    created_at: str = "",
) -> tuple[str, str]:
    """在订单写入同一事务内幂等创建履约运单与首条物流事件。"""
    now = created_at or datetime.now().isoformat(timespec="seconds")
    existing = conn.execute(
        "SELECT shipment_id, tracking_no FROM shipments WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if existing:
        return str(existing["shipment_id"]), str(existing["tracking_no"])

    sid = f"shp_{uuid.uuid4().hex[:8]}"
    trk = tracking_no.strip() or generate_tracking_no(order_id)
    conn.execute(
        """
        INSERT INTO shipments (
            shipment_id, order_id, product_id, warehouse, carrier, tracking_no,
            status, shipping_cost_usd, sla_days, destination_country, exception_reason,
            created_at, updated_at, delivered_at
        ) VALUES (?, ?, ?, ?, '云途专线 YunExpress', ?, 'paid', ?, 7, ?, '', ?, ?, '')
        """,
        (sid, order_id, product_id, warehouse or "深圳总仓", trk, float(shipping_cost_usd), destination_country or "United States", now, now),
    )
    conn.execute(
        """
        INSERT INTO fulfillment_events (shipment_id, order_id, status, location, memo, created_at)
        VALUES (?, ?, 'paid', '订单中心', '买家付款成功，生成跨境专线运单号', ?)
        """,
        (sid, order_id, now),
    )
    conn.execute("UPDATE orders SET tracking_no = ?, fulfillment_status = 'paid' WHERE order_id = ?", (trk, order_id))
    return sid, trk


def advance_shipment(
    shipment_id: str,
    *,
    target_status: str | None = None,
    trigger_exception: bool = False,
    exception_reason: str = "申报品名核验补充资料",
    db_path: str | None = None,
) -> dict[str, Any]:
    """单包裹推进下一段履约状态或模拟异常拦截。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = datetime.now().isoformat(timespec="seconds")

    with db_transaction(resolved) as tx:
        shp = tx.execute("SELECT * FROM shipments WHERE shipment_id = ?", (shipment_id,)).fetchone()
        if not shp:
            raise KeyError("未找到该履约运单")
        cur_status = str(shp["status"])
        if cur_status in {"delivered", "refunded"}:
            raise ValueError(f"当前状态为「{FULFILLMENT_LABELS.get(cur_status, cur_status)}」，不可再推进")

        if trigger_exception:
            next_st = "exception"
            loc = "目的港清关口岸"
            memo = exception_reason.strip() or "清关单证需补充核验"
            exc_reason = memo
            deliv_at = ""
        else:
            if cur_status == "exception":
                next_st = target_status if target_status in _NEXT_STATE.values() else "in_transit"
            elif target_status:
                if target_status not in FULFILLMENT_STATES:
                    raise ValueError(f"非法履约目标状态: {target_status}")
                next_st = target_status
            else:
                next_st = _NEXT_STATE.get(cur_status, "delivered")
            loc, memo = _DEFAULT_MILESTONE_META.get(next_st, ("转运中心", f"状态更新至 {next_st}"))
            exc_reason = ""
            deliv_at = now if next_st == "delivered" else ""

        tx.execute(
            """
            UPDATE shipments
            SET status = ?, exception_reason = ?, updated_at = ?, delivered_at = CASE WHEN ? != '' THEN ? ELSE delivered_at END
            WHERE shipment_id = ?
            """,
            (next_st, exc_reason, now, deliv_at, deliv_at, shipment_id),
        )
        tx.execute(
            "UPDATE orders SET fulfillment_status = ? WHERE order_id = ?",
            (next_st, shp["order_id"]),
        )
        tx.execute(
            """
            INSERT INTO fulfillment_events (shipment_id, order_id, status, location, memo, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (shipment_id, shp["order_id"], next_st, loc, memo, now),
        )
        updated = tx.execute("SELECT * FROM shipments WHERE shipment_id = ?", (shipment_id,)).fetchone()
    return {**dict(updated), "status_label": FULFILLMENT_LABELS.get(str(updated["status"]), str(updated["status"]))}


def resolve_shipment_exception(
    shipment_id: str,
    memo: str = "已完成商业发票补充申报，海关放行转入干线派送",
    db_path: str | None = None,
) -> dict[str, Any]:
    """运营人工放行异常拦截包裹并继续进入干线运输。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = datetime.now().isoformat(timespec="seconds")
    with db_transaction(resolved) as tx:
        shp = tx.execute("SELECT * FROM shipments WHERE shipment_id = ?", (shipment_id,)).fetchone()
        if not shp:
            raise KeyError("未找到该履约运单")
        if str(shp["status"]) != "exception":
            raise ValueError("该运单当前不处于异常拦截状态")
        tx.execute(
            "UPDATE shipments SET status = 'in_transit', exception_reason = '', updated_at = ? WHERE shipment_id = ?",
            (now, shipment_id),
        )
        tx.execute("UPDATE orders SET fulfillment_status = 'in_transit' WHERE order_id = ?", (shp["order_id"],))
        tx.execute(
            """
            INSERT INTO fulfillment_events (shipment_id, order_id, status, location, memo, created_at)
            VALUES (?, ?, 'in_transit', '口岸放行通道', ?, ?)
            """,
            (shipment_id, shp["order_id"], memo, now),
        )
        updated = tx.execute("SELECT * FROM shipments WHERE shipment_id = ?", (shipment_id,)).fetchone()
    return {**dict(updated), "status_label": FULFILLMENT_LABELS["in_transit"]}


def advance_shipments_batch(
    max_count: int = 500,
    exception_every: int = 0,
    db_path: str | None = None,
) -> dict[str, int]:
    """单事务批量推进在途包裹履约状态（用于经营沙盘高速演进与千级批处理）。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)
    rows = conn.execute(
        """
        SELECT shipment_id, order_id, status
        FROM shipments
        WHERE status IN ('paid', 'allocated', 'packed', 'customs', 'in_transit')
        ORDER BY updated_at ASC
        LIMIT ?
        """,
        (max(1, int(max_count)),),
    ).fetchall()
    if not rows:
        return {"advanced": 0, "delivered": 0, "exceptions": 0}

    now = datetime.now().isoformat(timespec="seconds")
    shp_updates: list[tuple[Any, ...]] = []
    ord_updates: list[tuple[Any, ...]] = []
    evt_inserts: list[tuple[Any, ...]] = []
    delivered_cnt = 0
    exc_cnt = 0

    for idx, r in enumerate(rows):
        sid = str(r["shipment_id"])
        oid = str(r["order_id"])
        cur_st = str(r["status"])
        if exception_every > 0 and cur_st == "customs" and ((idx + 1) % exception_every == 0):
            next_st = "exception"
            loc = "目的港清关口岸"
            memo = "随机海关抽检，待运营核验商品申报材质"
            exc_reason = memo
            deliv_at = ""
            exc_cnt += 1
        else:
            next_st = _NEXT_STATE.get(cur_st, "delivered")
            loc, memo = _DEFAULT_MILESTONE_META.get(next_st, ("转运中心", "节点正常推进"))
            exc_reason = ""
            deliv_at = now if next_st == "delivered" else ""
            if next_st == "delivered":
                delivered_cnt += 1

        shp_updates.append((next_st, exc_reason, now, deliv_at, deliv_at, sid))
        ord_updates.append((next_st, oid))
        evt_inserts.append((sid, oid, next_st, loc, memo, now))

    with db_transaction(resolved) as tx:
        tx.executemany(
            """
            UPDATE shipments
            SET status = ?, exception_reason = ?, updated_at = ?,
                delivered_at = CASE WHEN ? != '' THEN ? ELSE delivered_at END
            WHERE shipment_id = ?
            """,
            shp_updates,
        )
        tx.executemany("UPDATE orders SET fulfillment_status = ? WHERE order_id = ?", ord_updates)
        tx.executemany(
            "INSERT INTO fulfillment_events (shipment_id, order_id, status, location, memo, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            evt_inserts,
        )
    return {"advanced": len(rows), "delivered": delivered_cnt, "exceptions": exc_cnt}


def process_rma_refund(
    order_id: str,
    *,
    reason: str = "买家七天无理由退货",
    restock: bool = True,
    db_path: str | None = None,
) -> dict[str, Any]:
    """处理售后 RMA 退货退款：幂等防重复、更新订单/运单状态、可选回库并向财务流水精确红字冲账。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = datetime.now().isoformat(timespec="seconds")
    rma_id = f"rma_{uuid.uuid4().hex[:8]}"

    with db_transaction(resolved) as tx:
        ord_row = tx.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not ord_row:
            raise KeyError("未找到该订单")
        if str(ord_row["status"]) == "refunded":
            raise ValueError("该订单已完成退货退款，请勿重复操作")

        exists_rma = tx.execute("SELECT 1 FROM rma_refunds WHERE order_id = ? LIMIT 1", (order_id,)).fetchone()
        if exists_rma:
            raise ValueError("该订单已完成退货退款，请勿重复操作")

        pid = str(ord_row["product_id"])
        qty = max(1, int(ord_row["quantity"] or 1))
        refund_amt = round(float(ord_row["total_usd"] or 0.0), 2)
        restock_qty = qty if restock else 0

        tx.execute(
            "UPDATE orders SET status = 'refunded', fulfillment_status = 'refunded' WHERE order_id = ?",
            (order_id,),
        )
        tx.execute(
            "UPDATE shipments SET status = 'refunded', updated_at = ? WHERE order_id = ?",
            (now, order_id),
        )
        shp_row = tx.execute("SELECT shipment_id FROM shipments WHERE order_id = ?", (order_id,)).fetchone()
        if shp_row:
            tx.execute(
                """
                INSERT INTO fulfillment_events (shipment_id, order_id, status, location, memo, created_at)
                VALUES (?, ?, 'refunded', '售后服务中心', ?, ?)
                """,
                (shp_row["shipment_id"], order_id, f"售后退货退款已完成（${refund_amt:.2f}，{'回库' if restock else '报损'}）", now),
            )

        if restock:
            tx.execute(
                "UPDATE erp_inventory SET stock_qty = stock_qty + ?, updated_at = ? WHERE product_id = ?",
                (qty, now, pid),
            )
            # 查询原订单记账的采购成本 COGS，完好回库则红字冲回（避免利润表资产账实不符）
            cogs_row = tx.execute(
                "SELECT COALESCE(SUM(amount_usd), 0.0) AS c FROM erp_finance_ledger WHERE ref_type = 'order' AND ref_id = ? AND category = 'cogs'",
                (order_id,),
            ).fetchone()
            orig_cogs = round(float(cogs_row["c"] or 0.0), 2) if cogs_row else 0.0
            if orig_cogs > 0:
                tx.execute(
                    """
                    INSERT INTO erp_finance_ledger (
                        entry_id, ref_type, ref_id, product_id, category, direction, amount_usd, memo, created_at
                    ) VALUES (?, 'rma', ?, ?, 'cogs', 'in', ?, ?, ?)
                    """,
                    (
                        f"fin_{uuid.uuid4().hex[:10]}",
                        order_id,
                        pid,
                        -orig_cogs,
                        f"RMA {rma_id} 完好回库冲回商品成本（+{qty} 件）",
                        now,
                    ),
                )

        # 写入退款支出流水（与 get_finance_summary 中 -refund_usd 精确平衡）
        tx.execute(
            """
            INSERT INTO erp_finance_ledger (
                entry_id, ref_type, ref_id, product_id, category, direction, amount_usd, memo, created_at
            ) VALUES (?, 'rma', ?, ?, 'refund', 'out', ?, ?, ?)
            """,
            (
                f"fin_{uuid.uuid4().hex[:10]}",
                order_id,
                pid,
                refund_amt,
                f"RMA {rma_id} 订单 {order_id} 售后退款（{reason}）",
                now,
            ),
        )

        tx.execute(
            """
            INSERT INTO rma_refunds (rma_id, order_id, product_id, reason, refund_usd, restock_qty, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'refunded', ?)
            """,
            (rma_id, order_id, pid, reason, refund_amt, restock_qty, now),
        )

        # 实时更新商品退货率投影列
        rate_row = tx.execute(
            """
            SELECT COUNT(*) AS total_cnt,
                   COALESCE(SUM(CASE WHEN status = 'refunded' THEN 1 ELSE 0 END), 0) AS ref_cnt
            FROM orders
            WHERE product_id = ?
            """,
            (pid,),
        ).fetchone()
        if rate_row and int(rate_row["total_cnt"] or 0) > 0:
            r_rate = round((int(rate_row["ref_cnt"] or 0) / int(rate_row["total_cnt"])) * 100.0, 2)
            tx.execute("UPDATE products SET return_rate = ? WHERE product_id = ?", (r_rate, pid))

    return {
        "rma_id": rma_id,
        "order_id": order_id,
        "product_id": pid,
        "refund_usd": refund_amt,
        "restock_qty": restock_qty,
        "reason": reason,
        "created_at": now,
    }


def list_shipments(
    status: str | None = None,
    limit: int = 24,
    offset: int = 0,
    db_path: str | None = None,
) -> dict[str, Any]:
    """分页返回跨境履约运单及各阶段计数汇总。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)

    agg_rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM shipments GROUP BY status").fetchall()
    counts = {str(r["status"]): int(r["cnt"] or 0) for r in agg_rows}

    params: list[Any] = []
    where_sql = ""
    if status and status != "all":
        where_sql = "WHERE s.status = ?"
        params.append(status.strip())

    rows = conn.execute(
        f"""
        SELECT s.*, p.raw_title, o.customer_name, o.total_usd, o.quantity
        FROM shipments s
        LEFT JOIN products p ON s.product_id = p.product_id
        LEFT JOIN orders o ON s.order_id = o.order_id
        {where_sql}
        ORDER BY CASE WHEN s.status = 'exception' THEN 0 ELSE 1 END, s.updated_at DESC
        LIMIT ? OFFSET ?
        """,
        [*params, max(1, min(int(limit), 200)), max(0, int(offset))],
    ).fetchall()

    items = [
        {
            **dict(r),
            "status_label": FULFILLMENT_LABELS.get(str(r["status"]), str(r["status"])),
            "progress_pct": _STATE_PROGRESS.get(str(r["status"]), 10),
        }
        for r in rows
    ]
    total = sum(counts.values()) if not (status and status != "all") else counts.get(status.strip(), 0)
    return {
        "counts": counts,
        "total": total,
        "items": items,
        "state_labels": FULFILLMENT_LABELS,
    }


def track_order_or_shipment(query: str, db_path: str | None = None) -> dict[str, Any] | None:
    """C 端独立站买家自助物流查件（支持输入订单号 ord_xxx 或运单号 YTxxx）。"""
    q = (query or "").strip()
    if not q:
        return None
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)

    shp = conn.execute(
        """
        SELECT s.*, o.product_title, o.quantity, o.total_usd, o.shipping_country, o.created_at AS order_created_at
        FROM shipments s
        JOIN orders o ON s.order_id = o.order_id
        WHERE lower(s.order_id) = lower(?) OR lower(s.tracking_no) = lower(?)
        LIMIT 1
        """,
        (q, q),
    ).fetchone()
    if not shp:
        return None

    events = [
        {
            **dict(ev),
            "status_label": FULFILLMENT_LABELS.get(str(ev["status"]), str(ev["status"])),
        }
        for ev in conn.execute(
            "SELECT * FROM fulfillment_events WHERE shipment_id = ? ORDER BY id DESC",
            (shp["shipment_id"],),
        ).fetchall()
    ]
    cur_st = str(shp["status"])
    return {
        "shipment_id": shp["shipment_id"],
        "order_id": shp["order_id"],
        "tracking_no": shp["tracking_no"],
        "carrier": shp["carrier"],
        "warehouse": shp["warehouse"],
        "product_title": shp["product_title"],
        "quantity": int(shp["quantity"] or 1),
        "total_usd": float(shp["total_usd"] or 0.0),
        "destination_country": shp["destination_country"],
        "status": cur_st,
        "status_label": FULFILLMENT_LABELS.get(cur_st, cur_st),
        "progress_pct": _STATE_PROGRESS.get(cur_st, 15),
        "exception_reason": shp["exception_reason"] or "",
        "delivered_at": shp["delivered_at"] or "",
        "events": events,
    }
