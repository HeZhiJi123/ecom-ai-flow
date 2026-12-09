"""⑥ 获客与转化引擎：6 级独立站埋点漏斗、优惠券核销、弃购自动召回与 CRM 客户分层 (CAC/LTV)。"""

from __future__ import annotations

from datetime import datetime
import sqlite3
from typing import Any
import uuid

from ecom_core.db import db_transaction, ensure_schema, get_conn, resolve_db_path

FUNNEL_STAGES: tuple[tuple[str, str], ...] = (
    ("impression", "广告曝光"),
    ("click", "点击进店"),
    ("view", "商品浏览"),
    ("add_to_cart", "加入购物袋"),
    ("checkout", "发起结账"),
    ("purchase", "支付成交"),
)
_VALID_STAGES = {s for s, _ in FUNNEL_STAGES}


def record_traffic_event(
    stage: str,
    product_id: str,
    *,
    session_id: str = "",
    campaign_id: str = "",
    channel: str = "direct",
    customer_email: str = "",
    value_usd: float = 0.0,
    db_path: str | None = None,
) -> dict[str, Any]:
    """记录单条独立站或投放转化漏斗行为事件。"""
    norm_stage = stage.strip().lower()
    if norm_stage not in _VALID_STAGES:
        raise ValueError(f"无效漏斗阶段: {stage}")
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    evt_id = f"evt_{uuid.uuid4().hex[:10]}"
    sess = session_id.strip() or f"sess_{uuid.uuid4().hex[:8]}"
    now = datetime.now().isoformat(timespec="seconds")

    with db_transaction(resolved) as tx:
        tx.execute(
            """
            INSERT INTO traffic_events (
                event_id, session_id, product_id, campaign_id, channel, stage, customer_email, value_usd, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (evt_id, sess, product_id, campaign_id, channel or "direct", norm_stage, customer_email, float(value_usd), now),
        )
        if norm_stage == "add_to_cart" and float(value_usd) > 0:
            # 记录或更新潜在弃购车；成单时再转为 recovered
            tx.execute(
                """
                INSERT INTO abandoned_carts (
                    cart_id, session_id, product_id, customer_email, cart_value_usd, coupon_code, status, created_at
                ) VALUES (?, ?, ?, ?, ?, '', 'abandoned', ?)
                """,
                (f"cart_{uuid.uuid4().hex[:8]}", sess, product_id, customer_email, float(value_usd), now),
            )
    return {"event_id": evt_id, "session_id": sess, "stage": norm_stage, "created_at": now}


def record_traffic_events_batch(events: list[tuple[Any, ...]], db_path: str | None = None) -> int:
    """单事务批量落盘多级漏斗埋点事件（支撑百倍模拟与真实高频上报）。"""
    if not events:
        return 0
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    with db_transaction(resolved) as tx:
        tx.executemany(
            """
            INSERT INTO traffic_events (
                event_id, session_id, product_id, campaign_id, channel, stage, customer_email, value_usd, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            events,
        )
    return len(events)


def create_coupon(
    code: str,
    discount_type: str = "pct",
    discount_value: float = 10.0,
    min_order_usd: float = 0.0,
    max_uses: int = 200,
    source: str = "manual",
    db_path: str | None = None,
) -> dict[str, Any]:
    """创建独立站促销/召回折扣券。"""
    clean_code = code.strip().upper()
    if len(clean_code) < 3:
        raise ValueError("折扣券代码至少 3 位字符")
    dtype = "fixed" if discount_type == "fixed" else "pct"
    dval = round(max(1.0, float(discount_value)), 2)
    if dtype == "pct":
        dval = min(80.0, dval)
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = datetime.now().isoformat(timespec="seconds")

    with db_transaction(resolved) as tx:
        tx.execute(
            """
            INSERT INTO coupons (
                code, discount_type, discount_value, min_order_usd, max_uses, used_count, source, active, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, 0, ?, 1, '', ?)
            ON CONFLICT(code) DO UPDATE SET
                discount_type=excluded.discount_type,
                discount_value=excluded.discount_value,
                min_order_usd=excluded.min_order_usd,
                max_uses=excluded.max_uses,
                active=1
            """,
            (clean_code, dtype, dval, round(max(0.0, float(min_order_usd)), 2), max(1, int(max_uses)), source, now),
        )
        row = tx.execute("SELECT * FROM coupons WHERE code = ?", (clean_code,)).fetchone()
    return dict(row)


def validate_coupon(code: str, subtotal_usd: float, db_path: str | None = None) -> dict[str, Any]:
    """校验折扣券可用性并计算折后优惠与实付金额（不扣减使用次数）。"""
    clean_code = (code or "").strip().upper()
    sub = round(max(0.0, float(subtotal_usd)), 2)
    if not clean_code:
        return {"valid": False, "code": "", "discount_usd": 0.0, "final_usd": sub, "reason": "未填写优惠码"}

    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    row = get_conn(resolved).execute("SELECT * FROM coupons WHERE code = ?", (clean_code,)).fetchone()
    if not row or not int(row["active"]):
        return {"valid": False, "code": clean_code, "discount_usd": 0.0, "final_usd": sub, "reason": "优惠码不存在或已停用"}
    if int(row["used_count"]) >= int(row["max_uses"]):
        return {"valid": False, "code": clean_code, "discount_usd": 0.0, "final_usd": sub, "reason": "优惠码名额已领完"}
    min_req = float(row["min_order_usd"] or 0.0)
    if sub < min_req:
        return {"valid": False, "code": clean_code, "discount_usd": 0.0, "final_usd": sub, "reason": f"订单需满 ${min_req:.2f} 方可使用"}

    if row["discount_type"] == "fixed":
        disc = min(sub, round(float(row["discount_value"]), 2))
    else:
        disc = round(sub * float(row["discount_value"]) / 100.0, 2)
    final_usd = round(max(0.01, sub - disc), 2)
    return {
        "valid": True,
        "code": clean_code,
        "discount_type": row["discount_type"],
        "discount_value": float(row["discount_value"]),
        "discount_usd": disc,
        "final_usd": final_usd,
        "reason": f"已享优惠 -${disc:.2f}",
    }


def consume_coupon_in_tx(conn: sqlite3.Connection, code: str) -> bool:
    """在结账同一写事务内原子核销折扣券名额（防并发超用）。"""
    clean_code = (code or "").strip().upper()
    if not clean_code:
        return False
    cur = conn.execute(
        """
        UPDATE coupons
        SET used_count = used_count + 1
        WHERE code = ? AND active = 1 AND used_count < max_uses
        """,
        (clean_code,),
    )
    return cur.rowcount > 0


def upsert_customer_in_tx(
    conn: sqlite3.Connection,
    *,
    email: str,
    name: str,
    country: str,
    paid_usd: float,
    channel: str = "direct",
    cac_usd: float = 0.0,
    session_id: str = "",
    created_at: str = "",
) -> str:
    """在同一订单写事务内同步更新 CRM 客户档案、分层（new/repeat/vip）、LTV 与 CAC，并闭环弃购单。"""
    norm_email = email.strip().lower()
    now = created_at or datetime.now().isoformat(timespec="seconds")
    row = conn.execute("SELECT * FROM crm_customers WHERE email = ?", (norm_email,)).fetchone()
    if row:
        cid = str(row["customer_id"])
        new_cnt = int(row["orders_count"] or 0) + 1
        new_spent = round(float(row["total_spent_usd"] or 0.0) + float(paid_usd), 2)
        new_tier = "vip" if (new_cnt >= 3 or new_spent >= 150.0) else ("repeat" if new_cnt >= 2 else "new")
        conn.execute(
            """
            UPDATE crm_customers
            SET name = ?, country = ?, tier = ?, orders_count = ?,
                total_spent_usd = ?, ltv_usd = ?, last_order_at = ?
            WHERE customer_id = ?
            """,
            (name, country, new_tier, new_cnt, new_spent, new_spent, now, cid),
        )
    else:
        cid = f"cus_{uuid.uuid4().hex[:8]}"
        spent = round(float(paid_usd), 2)
        tier = "vip" if spent >= 150.0 else "new"
        conn.execute(
            """
            INSERT INTO crm_customers (
                customer_id, email, name, country, tier, first_channel, cac_usd,
                orders_count, total_spent_usd, ltv_usd, last_order_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
            """,
            (cid, norm_email, name, country, tier, channel or "direct", round(float(cac_usd), 2), spent, spent, now, now),
        )

    if session_id:
        conn.execute(
            """
            UPDATE abandoned_carts
            SET status = 'recovered', recovered_at = ?
            WHERE session_id = ? AND status = 'abandoned'
            """,
            (now, session_id),
        )
    return cid


def trigger_abandoned_cart_recovery(db_path: str | None = None) -> dict[str, Any]:
    """为未召回弃购单自动绑定 RECOVER15 优惠券并标注待唤醒，返回处理数。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = datetime.now().isoformat(timespec="seconds")
    with db_transaction(resolved) as tx:
        cur = tx.execute(
            """
            UPDATE abandoned_carts
            SET coupon_code = 'RECOVER15', status = 'coupon_sent'
            WHERE status = 'abandoned'
            """
        )
        sent_cnt = int(cur.rowcount or 0)
        total_ab = int(tx.execute("SELECT COUNT(*) FROM abandoned_carts").fetchone()[0])
    return {"coupon_code": "RECOVER15", "dispatched_count": sent_cnt, "total_abandoned": total_ab, "ts": now}


def get_funnel_summary(product_id: str | None = None, db_path: str | None = None) -> list[dict[str, Any]]:
    """SQL 聚合 6 级独立站漏斗转化数据（兼容广告曝光与站内点击/下单全闭环）。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)

    params: list[Any] = []
    where_sql = ""
    if product_id:
        where_sql = "WHERE product_id = ?"
        params.append(product_id)

    rows = conn.execute(
        f"SELECT stage, COUNT(*) AS cnt FROM traffic_events {where_sql} GROUP BY stage",
        params,
    ).fetchall()
    counts = {str(r["stage"]): int(r["cnt"] or 0) for r in rows}

    # 如果还没有 traffic_events 的 impression，兼容叠加广告表里的曝光点击让漏斗完整可观测
    ad_sql = "SELECT COALESCE(SUM(impressions), 0) AS imp, COALESCE(SUM(clicks), 0) AS clk FROM ad_campaigns"
    ad_row = conn.execute(ad_sql + (" WHERE product_id = ?" if product_id else ""), params).fetchone()
    if ad_row:
        counts["impression"] = max(counts.get("impression", 0), int(ad_row["imp"] or 0))
        counts["click"] = max(counts.get("click", 0), int(ad_row["clk"] or 0))

    out: list[dict[str, Any]] = []
    prev_val = 0
    for idx, (stage_key, label) in enumerate(FUNNEL_STAGES):
        cnt = counts.get(stage_key, 0)
        conv_pct = 100.0 if idx == 0 else (round((cnt / max(1, prev_val)) * 100.0, 1) if prev_val > 0 else 0.0)
        out.append({"stage": stage_key, "label": label, "count": cnt, "step_rate_pct": conv_pct})
        prev_val = max(cnt, 0)
    return out


def get_crm_overview(limit: int = 20, db_path: str | None = None) -> dict[str, Any]:
    """SQL 聚合获客漏斗、客户分级、平均 CAC/LTV、弃购与折扣券台账。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)

    funnel = get_funnel_summary(db_path=str(resolved))
    cus_agg = conn.execute(
        """
        SELECT COUNT(*) AS total_customers,
               COALESCE(SUM(CASE WHEN tier = 'new' THEN 1 ELSE 0 END), 0) AS new_count,
               COALESCE(SUM(CASE WHEN tier = 'repeat' THEN 1 ELSE 0 END), 0) AS repeat_count,
               COALESCE(SUM(CASE WHEN tier = 'vip' THEN 1 ELSE 0 END), 0) AS vip_count,
               COALESCE(AVG(cac_usd), 0.0) AS avg_cac_usd,
               COALESCE(AVG(ltv_usd), 0.0) AS avg_ltv_usd
        FROM crm_customers
        """
    ).fetchone()
    cart_agg = conn.execute(
        """
        SELECT COUNT(*) AS total_carts,
               COALESCE(SUM(CASE WHEN status = 'recovered' THEN 1 ELSE 0 END), 0) AS recovered_count,
               COALESCE(SUM(CASE WHEN status IN ('abandoned', 'coupon_sent') THEN cart_value_usd ELSE 0.0 END), 0.0) AS at_risk_usd
        FROM abandoned_carts
        """
    ).fetchone()

    customers = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM crm_customers ORDER BY ltv_usd DESC, created_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    ]
    coupons = [dict(r) for r in conn.execute("SELECT * FROM coupons ORDER BY created_at DESC").fetchall()]

    avg_cac = round(float(cus_agg["avg_cac_usd"] or 0.0), 2) if cus_agg else 0.0
    avg_ltv = round(float(cus_agg["avg_ltv_usd"] or 0.0), 2) if cus_agg else 0.0
    total_carts = int(cart_agg["total_carts"] or 0) if cart_agg else 0
    recovered_cnt = int(cart_agg["recovered_count"] or 0) if cart_agg else 0

    return {
        "funnel": funnel,
        "summary": {
            "total_customers": int(cus_agg["total_customers"] or 0) if cus_agg else 0,
            "new_count": int(cus_agg["new_count"] or 0) if cus_agg else 0,
            "repeat_count": int(cus_agg["repeat_count"] or 0) if cus_agg else 0,
            "vip_count": int(cus_agg["vip_count"] or 0) if cus_agg else 0,
            "avg_cac_usd": avg_cac,
            "avg_ltv_usd": avg_ltv,
            "ltv_cac_ratio": round(avg_ltv / avg_cac, 2) if avg_cac > 0 else 0.0,
            "total_carts": total_carts,
            "recovered_carts": recovered_cnt,
            "recovery_rate_pct": round((recovered_cnt / max(1, total_carts)) * 100.0, 1) if total_carts else 0.0,
            "at_risk_usd": round(float(cart_agg["at_risk_usd"] or 0.0), 2) if cart_agg else 0.0,
        },
        "customers": customers,
        "coupons": coupons,
    }
