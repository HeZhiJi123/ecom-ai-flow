"""⑤ 引流/推流引擎：5 大跨境流量渠道、图文 vs 视频 A/B 创意赛马、分时指标与 ROAS 自动放量/止损。"""

from __future__ import annotations

from datetime import datetime
import random
from typing import Any
import uuid

from ecom_core.db import db_transaction, ensure_schema, get_conn, resolve_db_path

CHANNEL_CONFIGS: dict[str, dict[str, Any]] = {
    "tiktok": {
        "label": "TikTok 信息流",
        "cpc": 0.38,
        "base_ctr": 2.4,
        "base_cvr": 2.8,
        "daily_budget": 80.0,
    },
    "meta": {
        "label": "Meta 广告",
        "cpc": 0.55,
        "base_ctr": 1.8,
        "base_cvr": 3.1,
        "daily_budget": 90.0,
    },
    "google_shopping": {
        "label": "Google 购物搜索",
        "cpc": 0.72,
        "base_ctr": 1.5,
        "base_cvr": 4.2,
        "daily_budget": 100.0,
    },
    "pinterest": {
        "label": "Pinterest 种草",
        "cpc": 0.42,
        "base_ctr": 1.6,
        "base_cvr": 2.5,
        "daily_budget": 50.0,
    },
    "seo": {
        "label": "自然搜索 SEO",
        "cpc": 0.05,
        "base_ctr": 3.2,
        "base_cvr": 3.4,
        "daily_budget": 20.0,
    },
}


def launch_campaigns_for_product(
    product_id: str,
    channels: list[str] | None = None,
    daily_budget_usd: float | None = None,
    target_roas: float = 2.5,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """为指定商品开启多渠道推广计划并自动挂载图文+视频 A/B 创意素材。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)
    prod = conn.execute(
        "SELECT product_id, raw_title, listing_title, hero_image_url, video_url, has_video FROM products WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    if not prod:
        raise KeyError("未找到该商品")

    ch_list = [c for c in (channels or ["tiktok", "meta", "google_shopping"]) if c in CHANNEL_CONFIGS]
    if not ch_list:
        ch_list = ["tiktok", "meta"]

    now = datetime.now().isoformat(timespec="seconds")
    title = str(prod["listing_title"] or prod["raw_title"] or product_id)[:36]
    hero_img = str(prod["hero_image_url"] or f"/media/{product_id}/main.png")
    vid_url = str(prod["video_url"] or "")
    has_vid = bool(prod["has_video"] or vid_url)

    created_ids: list[str] = []
    camp_rows: list[tuple[Any, ...]] = []
    creative_rows: list[tuple[Any, ...]] = []

    with db_transaction(resolved) as tx:
        existing_ch = {
            str(r["channel"])
            for r in tx.execute("SELECT channel FROM ad_campaigns WHERE product_id = ?", (product_id,)).fetchall()
        }
        for ch in ch_list:
            if ch in existing_ch:
                continue
            cfg = CHANNEL_CONFIGS[ch]
            cid = f"cmp_{uuid.uuid4().hex[:8]}"
            budget = float(daily_budget_usd) if daily_budget_usd is not None else float(cfg["daily_budget"])
            ctype = "video" if has_vid else "image"
            camp_rows.append(
                (
                    cid,
                    product_id,
                    ch,
                    f"{cfg['label']} · {title}",
                    "active",
                    round(budget, 2),
                    float(target_roas),
                    ctype,
                    now,
                    now,
                )
            )
            created_ids.append(cid)
            # 创意 A：高清主图卡片
            creative_rows.append(
                (
                    f"crt_{uuid.uuid4().hex[:8]}",
                    cid,
                    product_id,
                    "image",
                    hero_img,
                    f"【爆款直降】{title}",
                    1.0,
                    now,
                )
            )
            # 创意 B：若有短视频则同时上线视频素材参与 A/B 赛马
            if has_vid:
                creative_rows.append(
                    (
                        f"crt_{uuid.uuid4().hex[:8]}",
                        cid,
                        product_id,
                        "video",
                        vid_url or f"/media/{product_id}/promo.mp4",
                        f"【沉浸实拍】3秒看懂 {title}",
                        1.35,
                        now,
                    )
                )

        if camp_rows:
            tx.executemany(
                """
                INSERT INTO ad_campaigns (
                    campaign_id, product_id, channel, name, status,
                    daily_budget_usd, target_roas, creative_type, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                camp_rows,
            )
        if creative_rows:
            tx.executemany(
                """
                INSERT INTO ad_creatives (
                    creative_id, campaign_id, product_id, media_type, media_url, hook_copy, weight, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                creative_rows,
            )

    if not created_ids:
        rows = get_conn(resolved).execute(
            "SELECT * FROM ad_campaigns WHERE product_id = ? ORDER BY created_at DESC",
            (product_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    placeholders = ",".join("?" for _ in created_ids)
    rows = get_conn(resolved).execute(
        f"SELECT * FROM ad_campaigns WHERE campaign_id IN ({placeholders})",
        created_ids,
    ).fetchall()
    return [dict(r) for r in rows]


def launch_campaigns_batch(
    product_ids: list[str],
    channels: list[str] | None = None,
    db_path: str | None = None,
) -> int:
    """单事务批量为数百款已上架商品铺开投放计划与 A/B 素材（供千级压测与一键开跑）。"""
    if not product_ids:
        return 0
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    ch_list = [c for c in (channels or ["tiktok", "meta"]) if c in CHANNEL_CONFIGS]
    now = datetime.now().isoformat(timespec="seconds")

    conn = get_conn(resolved)
    existing_pairs = {
        (str(r["product_id"]), str(r["channel"]))
        for r in conn.execute("SELECT product_id, channel FROM ad_campaigns").fetchall()
    }
    placeholders = ",".join("?" for _ in product_ids)
    prod_rows = conn.execute(
        f"SELECT product_id, raw_title, hero_image_url, video_url, has_video FROM products WHERE product_id IN ({placeholders})",
        product_ids,
    ).fetchall()

    camp_rows: list[tuple[Any, ...]] = []
    creative_rows: list[tuple[Any, ...]] = []
    for p in prod_rows:
        pid = str(p["product_id"])
        title = str(p["raw_title"] or pid)[:32]
        hero = str(p["hero_image_url"] or f"/media/{pid}/main.png")
        has_vid = bool(p["has_video"])
        vid_url = str(p["video_url"] or f"/media/{pid}/promo.mp4")
        for ch in ch_list:
            if (pid, ch) in existing_pairs:
                continue
            cfg = CHANNEL_CONFIGS[ch]
            cid = f"cmp_{uuid.uuid4().hex[:10]}"
            camp_rows.append(
                (cid, pid, ch, f"{cfg['label']} · {title}", "active", float(cfg["daily_budget"]), 2.5, "video" if has_vid else "image", now, now)
            )
            creative_rows.append((f"crt_{uuid.uuid4().hex[:10]}", cid, pid, "image", hero, f"{title} 主图创意", 1.0, now))
            if has_vid:
                creative_rows.append((f"crt_{uuid.uuid4().hex[:10]}", cid, pid, "video", vid_url, f"{title} 视频创意", 1.35, now))

    if not camp_rows:
        return 0
    with db_transaction(resolved) as tx:
        tx.executemany(
            """
            INSERT INTO ad_campaigns (
                campaign_id, product_id, channel, name, status,
                daily_budget_usd, target_roas, creative_type, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            camp_rows,
        )
        tx.executemany(
            """
            INSERT INTO ad_creatives (
                creative_id, campaign_id, product_id, media_type, media_url, hook_copy, weight, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            creative_rows,
        )
    return len(camp_rows)


def update_campaign_status(campaign_id: str, status: str, db_path: str | None = None) -> dict[str, Any]:
    """手动启停或恢复广告计划状态。"""
    norm = status.strip()
    if norm not in {"active", "scaling", "paused_roas", "stopped"}:
        raise ValueError("不支持的广告计划状态")
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = datetime.now().isoformat(timespec="seconds")
    with db_transaction(resolved) as tx:
        cur = tx.execute(
            "UPDATE ad_campaigns SET status = ?, last_rule_action = ?, updated_at = ? WHERE campaign_id = ?",
            (norm, f"人工切换为 {norm}", now, campaign_id),
        )
        if cur.rowcount == 0:
            raise KeyError("未找到广告计划")
        row = tx.execute("SELECT * FROM ad_campaigns WHERE campaign_id = ?", (campaign_id,)).fetchone()
    return dict(row)


def update_campaign_budget(campaign_id: str, daily_budget_usd: float, db_path: str | None = None) -> dict[str, Any]:
    """人工调整广告计划日预算。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    budget = round(max(5.0, min(float(daily_budget_usd), 5000.0)), 2)
    now = datetime.now().isoformat(timespec="seconds")
    with db_transaction(resolved) as tx:
        cur = tx.execute(
            "UPDATE ad_campaigns SET daily_budget_usd = ?, last_rule_action = ?, updated_at = ? WHERE campaign_id = ?",
            (budget, f"人工调预算至 ${budget:.2f}/天", now, campaign_id),
        )
        if cur.rowcount == 0:
            raise KeyError("未找到广告计划")
        row = tx.execute("SELECT * FROM ad_campaigns WHERE campaign_id = ?", (campaign_id,)).fetchone()
    return dict(row)


def simulate_ad_hour_batch(
    bucket_hour: str,
    intensity: float = 1.0,
    seed: int | None = None,
    db_path: str | None = None,
    event_time: str | None = None,
) -> dict[str, Any]:
    """单事务批量结算所有活跃广告计划本小时消耗、曝光与点击（视频创意天然享高 CTR 增益）。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)
    camps = conn.execute(
        """
        SELECT c.campaign_id, c.product_id, c.channel, c.daily_budget_usd, c.total_spend_usd,
               c.impressions, c.clicks, c.gmv_usd, c.creative_type,
               p.selling_price_usd, p.sourcing_score
        FROM ad_campaigns c
        JOIN products p ON c.product_id = p.product_id
        WHERE c.status IN ('active', 'scaling') AND p.status = 'published'
        """
    ).fetchall()
    if not camps:
        return {"campaigns_ticked": 0, "total_spend_usd": 0.0, "total_clicks": 0, "traffic_batches": []}

    creatives_rows = conn.execute(
        "SELECT creative_id, campaign_id, media_type FROM ad_creatives WHERE status = 'active'"
    ).fetchall()
    creatives_by_camp: dict[str, list[dict[str, Any]]] = {}
    for cr in creatives_rows:
        creatives_by_camp.setdefault(str(cr["campaign_id"]), []).append(dict(cr))

    rng = random.Random(seed if seed is not None else hash(bucket_hour))
    now = event_time or datetime.now().isoformat(timespec="seconds")

    hourly_rows: list[tuple[Any, ...]] = []
    camp_updates: list[tuple[Any, ...]] = []
    creative_updates: list[tuple[Any, ...]] = []
    fin_rows: list[tuple[Any, ...]] = []
    traffic_batches: list[dict[str, Any]] = []

    total_spend_all = 0.0
    total_clicks_all = 0

    for c in camps:
        cid = str(c["campaign_id"])
        pid = str(c["product_id"])
        ch = str(c["channel"])
        cfg = CHANNEL_CONFIGS.get(ch, CHANNEL_CONFIGS["tiktok"])
        budget = float(c["daily_budget_usd"] or 50.0)
        has_vid = c["creative_type"] == "video"

        # 每模拟小时消耗约为日预算的 1/24 * intensity * 随机波动
        spend = round(max(0.15, (budget / 24.0) * intensity * rng.uniform(0.75, 1.35)), 2)
        cpc = float(cfg["cpc"]) * (0.9 if has_vid else 1.0)
        clicks = max(1, int(round(spend / max(0.03, cpc))))
        ctr_pct = float(cfg["base_ctr"]) * (1.42 if has_vid else 1.0) * rng.uniform(0.88, 1.15)
        impr = max(clicks * 8, int(round(clicks * 100.0 / max(0.5, ctr_pct))))

        new_spend = round(float(c["total_spend_usd"] or 0.0) + spend, 2)
        new_impr = int(c["impressions"] or 0) + impr
        new_clicks = int(c["clicks"] or 0) + clicks
        new_ctr = round((new_clicks / max(1, new_impr)) * 100.0, 2)
        cur_gmv = float(c["gmv_usd"] or 0.0)
        new_roas = round(cur_gmv / new_spend, 2) if new_spend > 0 else 0.0

        hourly_rows.append((cid, pid, ch, bucket_hour, spend, impr, clicks, 0, 0.0))
        camp_updates.append((new_spend, new_impr, new_clicks, new_ctr, new_roas, now, cid))
        fin_rows.append(
            (
                f"fin_{uuid.uuid4().hex[:10]}",
                "ad_campaign",
                cid,
                pid,
                "ad_spend",
                "out",
                spend,
                f"{cfg['label']} {bucket_hour} 广告投放消耗",
                now,
            )
        )

        # 拆给该计划下的 A/B 创意素材
        crs = creatives_by_camp.get(cid) or []
        if crs:
            vid_crs = [x for x in crs if x["media_type"] == "video"]
            img_crs = [x for x in crs if x["media_type"] != "video"]
            if vid_crs and img_crs:
                # 62% 预算倾斜视频创意，38% 图文对照
                for cr in vid_crs:
                    creative_updates.append((int(impr * 0.62), max(1, int(clicks * 0.68)), round(spend * 0.62, 2), cr["creative_id"]))
                for cr in img_crs:
                    creative_updates.append((int(impr * 0.38), max(1, int(clicks * 0.32)), round(spend * 0.38, 2), cr["creative_id"]))
            else:
                share_i = max(1, impr // len(crs))
                share_c = max(1, clicks // len(crs))
                share_s = round(spend / len(crs), 2)
                for cr in crs:
                    creative_updates.append((share_i, share_c, share_s, cr["creative_id"]))

        total_spend_all += spend
        total_clicks_all += clicks
        traffic_batches.append(
            {
                "campaign_id": cid,
                "product_id": pid,
                "channel": ch,
                "spend": spend,
                "impressions": impr,
                "clicks": clicks,
                "base_cvr": float(cfg["base_cvr"]) * (1.25 if has_vid else 1.0),
                "selling_price_usd": float(c["selling_price_usd"] or 39.99),
                "sourcing_score": int(c["sourcing_score"] or 80),
            }
        )

    with db_transaction(resolved) as tx:
        tx.executemany(
            """
            INSERT INTO ad_metrics_hourly (
                campaign_id, product_id, channel, bucket_hour, spend_usd, impressions, clicks, conversions, gmv_usd
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            hourly_rows,
        )
        tx.executemany(
            """
            UPDATE ad_campaigns
            SET total_spend_usd = ?, impressions = ?, clicks = ?, ctr_pct = ?, roas = ?, updated_at = ?
            WHERE campaign_id = ?
            """,
            camp_updates,
        )
        if creative_updates:
            tx.executemany(
                """
                UPDATE ad_creatives
                SET impressions = impressions + ?, clicks = clicks + ?, spend_usd = ROUND(spend_usd + ?, 2)
                WHERE creative_id = ?
                """,
                creative_updates,
            )
        tx.executemany(
            """
            INSERT INTO erp_finance_ledger (
                entry_id, ref_type, ref_id, product_id, category, direction, amount_usd, memo, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            fin_rows,
        )

    return {
        "campaigns_ticked": len(camps),
        "total_spend_usd": round(total_spend_all, 2),
        "total_clicks": total_clicks_all,
        "traffic_batches": traffic_batches,
    }


def record_campaign_conversions_batch(
    conversions_by_camp: dict[str, tuple[int, float]],
    bucket_hour: str = "",
    db_path: str | None = None,
) -> None:
    """把归因成交数与 GMV 批量回写至广告计划与视频优先创意，更新真实 ROAS 与 CVR。"""
    if not conversions_by_camp:
        return
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = datetime.now().isoformat(timespec="seconds")
    cids = list(conversions_by_camp.keys())
    placeholders = ",".join("?" for _ in cids)
    rows = get_conn(resolved).execute(
        f"SELECT campaign_id, product_id, clicks, conversions, total_spend_usd, gmv_usd FROM ad_campaigns WHERE campaign_id IN ({placeholders})",
        cids,
    ).fetchall()

    updates: list[tuple[Any, ...]] = []
    prod_gmv: dict[str, tuple[int, float]] = {}
    for r in rows:
        cid = str(r["campaign_id"])
        pid = str(r["product_id"])
        add_cnt, add_gmv = conversions_by_camp.get(cid, (0, 0.0))
        if add_cnt <= 0 and add_gmv <= 0:
            continue
        new_conv = int(r["conversions"] or 0) + add_cnt
        new_gmv = round(float(r["gmv_usd"] or 0.0) + add_gmv, 2)
        spend = float(r["total_spend_usd"] or 0.0)
        clicks = int(r["clicks"] or 0)
        cvr = round((new_conv / max(1, clicks)) * 100.0, 2)
        roas = round(new_gmv / spend, 2) if spend > 0 else 0.0
        updates.append((new_conv, new_gmv, cvr, roas, now, cid))
        prev_q, prev_g = prod_gmv.get(pid, (0, 0.0))
        prod_gmv[pid] = (prev_q + add_cnt, round(prev_g + add_gmv, 2))

    with db_transaction(resolved) as tx:
        if updates:
            tx.executemany(
                """
                UPDATE ad_campaigns
                SET conversions = ?, gmv_usd = ?, cvr_pct = ?, roas = ?, updated_at = ?
                WHERE campaign_id = ?
                """,
                updates,
            )
        if prod_gmv:
            tx.executemany(
                """
                UPDATE products
                SET sold_qty = sold_qty + ?, gmv_usd = ROUND(gmv_usd + ?, 2)
                WHERE product_id = ?
                """,
                [(q, g, pid) for pid, (q, g) in prod_gmv.items()],
            )
            # 同步更新主表平均 ROAS
            tx.execute(
                """
                UPDATE products
                SET roas = COALESCE(
                    (SELECT ROUND(SUM(gmv_usd) / NULLIF(SUM(total_spend_usd), 0), 2)
                     FROM ad_campaigns WHERE ad_campaigns.product_id = products.product_id),
                    roas
                )
                WHERE product_id IN ({})
                """.format(",".join("?" for _ in prod_gmv)),
                list(prod_gmv.keys()),
            )
        if bucket_hour:
            for cid, (cnt, gmv) in conversions_by_camp.items():
                if cnt > 0:
                    tx.execute(
                        """
                        UPDATE ad_metrics_hourly
                        SET conversions = conversions + ?, gmv_usd = ROUND(gmv_usd + ?, 2)
                        WHERE id = (
                            SELECT id FROM ad_metrics_hourly
                            WHERE campaign_id = ? AND bucket_hour = ?
                            ORDER BY id DESC LIMIT 1
                        )
                        """,
                        (cnt, gmv, cid, bucket_hour),
                    )


def apply_roas_guardrails(
    scale_roas: float = 2.8,
    stop_roas: float = 1.0,
    min_spend_scale: float = 20.0,
    min_spend_stop: float = 25.0,
    db_path: str | None = None,
) -> dict[str, Any]:
    """自动执行 ROAS 规则：高绩效计划提预算 +30% 标为 scaling，亏损计划熔断标为 paused_roas。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)
    rows = conn.execute(
        """
        SELECT campaign_id, name, status, daily_budget_usd, total_spend_usd, gmv_usd, roas
        FROM ad_campaigns
        WHERE status IN ('active', 'scaling')
        """
    ).fetchall()

    now = datetime.now().isoformat(timespec="seconds")
    scaled_logs: list[dict[str, Any]] = []
    paused_logs: list[dict[str, Any]] = []
    updates: list[tuple[Any, ...]] = []

    for r in rows:
        cid = str(r["campaign_id"])
        spend = float(r["total_spend_usd"] or 0.0)
        gmv = float(r["gmv_usd"] or 0.0)
        roas = round(gmv / spend, 2) if spend > 0 else float(r["roas"] or 0.0)
        budget = float(r["daily_budget_usd"] or 50.0)

        if spend >= min_spend_stop and roas < stop_roas:
            act = f"亏损熔断（消耗 ${spend:.2f}, ROAS {roas:.2f} < {stop_roas}）"
            updates.append(("paused_roas", budget, roas, act, now, cid))
            paused_logs.append({"campaign_id": cid, "name": r["name"], "roas": roas, "spend": spend, "action": act})
        elif spend >= min_spend_scale and roas >= scale_roas and budget < 500.0:
            next_budget = round(min(500.0, budget * 1.3), 2)
            act = f"爆款放量（ROAS {roas:.2f} >= {scale_roas}, 预算 ${budget:.0f} -> ${next_budget:.0f}）"
            updates.append(("scaling", next_budget, roas, act, now, cid))
            scaled_logs.append({"campaign_id": cid, "name": r["name"], "roas": roas, "new_budget": next_budget, "action": act})

    if updates:
        with db_transaction(resolved) as tx:
            tx.executemany(
                """
                UPDATE ad_campaigns
                SET status = ?, daily_budget_usd = ?, roas = ?, last_rule_action = ?, updated_at = ?
                WHERE campaign_id = ?
                """,
                updates,
            )

    return {
        "evaluated": len(rows),
        "scaled_count": len(scaled_logs),
        "paused_count": len(paused_logs),
        "scaled": scaled_logs[:20],
        "paused": paused_logs[:20],
    }


def get_growth_overview(limit: int = 24, db_path: str | None = None) -> dict[str, Any]:
    """SQL 聚合返回多渠道投放汇总、分渠道效率、A/B 创意赛马与最近计划列表。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    conn = get_conn(resolved)

    agg = conn.execute(
        """
        SELECT COUNT(*) AS total_campaigns,
               COALESCE(SUM(CASE WHEN status IN ('active', 'scaling') THEN 1 ELSE 0 END), 0) AS active_count,
               COALESCE(SUM(CASE WHEN status = 'scaling' THEN 1 ELSE 0 END), 0) AS scaling_count,
               COALESCE(SUM(CASE WHEN status = 'paused_roas' THEN 1 ELSE 0 END), 0) AS paused_roas_count,
               COALESCE(SUM(total_spend_usd), 0.0) AS total_spend_usd,
               COALESCE(SUM(impressions), 0) AS total_impressions,
               COALESCE(SUM(clicks), 0) AS total_clicks,
               COALESCE(SUM(conversions), 0) AS total_conversions,
               COALESCE(SUM(gmv_usd), 0.0) AS total_gmv_usd
        FROM ad_campaigns
        """
    ).fetchone()

    total_spend = round(float(agg["total_spend_usd"] or 0.0), 2) if agg else 0.0
    total_gmv = round(float(agg["total_gmv_usd"] or 0.0), 2) if agg else 0.0
    total_impr = int(agg["total_impressions"] or 0) if agg else 0
    total_clicks = int(agg["total_clicks"] or 0) if agg else 0
    overall_roas = round(total_gmv / total_spend, 2) if total_spend > 0 else 0.0
    overall_ctr = round((total_clicks / max(1, total_impr)) * 100.0, 2) if total_impr > 0 else 0.0

    ch_rows = conn.execute(
        """
        SELECT channel,
               COUNT(*) AS campaigns_count,
               COALESCE(SUM(total_spend_usd), 0.0) AS spend_usd,
               COALESCE(SUM(impressions), 0) AS impressions,
               COALESCE(SUM(clicks), 0) AS clicks,
               COALESCE(SUM(conversions), 0) AS conversions,
               COALESCE(SUM(gmv_usd), 0.0) AS gmv_usd
        FROM ad_campaigns
        GROUP BY channel
        ORDER BY gmv_usd DESC
        """
    ).fetchall()
    by_channel = []
    for r in ch_rows:
        sp = round(float(r["spend_usd"] or 0.0), 2)
        gv = round(float(r["gmv_usd"] or 0.0), 2)
        by_channel.append(
            {
                "channel": r["channel"],
                "channel_label": CHANNEL_CONFIGS.get(str(r["channel"]), {}).get("label", r["channel"]),
                "campaigns_count": int(r["campaigns_count"]),
                "spend_usd": sp,
                "impressions": int(r["impressions"]),
                "clicks": int(r["clicks"]),
                "conversions": int(r["conversions"]),
                "gmv_usd": gv,
                "roas": round(gv / sp, 2) if sp > 0 else 0.0,
            }
        )

    ab_rows = conn.execute(
        """
        SELECT media_type,
               COUNT(*) AS creatives_count,
               COALESCE(SUM(impressions), 0) AS impressions,
               COALESCE(SUM(clicks), 0) AS clicks,
               COALESCE(SUM(spend_usd), 0.0) AS spend_usd
        FROM ad_creatives
        GROUP BY media_type
        """
    ).fetchall()
    creative_ab = [
        {
            "media_type": r["media_type"],
            "label": "短视频创意" if r["media_type"] == "video" else "图文卡片创意",
            "creatives_count": int(r["creatives_count"]),
            "impressions": int(r["impressions"]),
            "clicks": int(r["clicks"]),
            "ctr_pct": round((int(r["clicks"]) / max(1, int(r["impressions"]))) * 100.0, 2) if int(r["impressions"]) else 0.0,
            "spend_usd": round(float(r["spend_usd"] or 0.0), 2),
        }
        for r in ab_rows
    ]

    camp_rows = conn.execute(
        """
        SELECT c.*, p.raw_title, p.hero_image_url
        FROM ad_campaigns c
        LEFT JOIN products p ON c.product_id = p.product_id
        ORDER BY c.roas DESC, c.updated_at DESC
        LIMIT ?
        """,
        (max(1, int(limit)),),
    ).fetchall()
    campaigns = [
        {
            **dict(r),
            "channel_label": CHANNEL_CONFIGS.get(str(r["channel"]), {}).get("label", r["channel"]),
        }
        for r in camp_rows
    ]

    return {
        "summary": {
            "total_campaigns": int(agg["total_campaigns"] or 0) if agg else 0,
            "active_count": int(agg["active_count"] or 0) if agg else 0,
            "scaling_count": int(agg["scaling_count"] or 0) if agg else 0,
            "paused_roas_count": int(agg["paused_roas_count"] or 0) if agg else 0,
            "total_spend_usd": total_spend,
            "total_impressions": total_impr,
            "total_clicks": total_clicks,
            "total_conversions": int(agg["total_conversions"] or 0) if agg else 0,
            "total_gmv_usd": total_gmv,
            "overall_roas": overall_roas,
            "overall_ctr_pct": overall_ctr,
        },
        "by_channel": by_channel,
        "creative_ab": creative_ab,
        "campaigns": campaigns,
    }
