"""统一 SQLite 持久连接池、进程级一次性建表、15+ 复合索引与 V1->V2 无损平滑迁移中心。"""

from __future__ import annotations

import atexit
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import shutil
import sqlite3
import threading
from typing import Any, Iterator

from ecom_core.config import get_settings

_POOL_LOCK = threading.RLock()
_SCHEMA_LOCK = threading.RLock()
_TLS = threading.local()
# 记录所有活跃连接，便于显式 close_db_connections 时跨线程回收，彻底消除 Windows WinError 32
_ALL_CONNECTIONS: dict[int, tuple[str, sqlite3.Connection]] = {}
# 记录已在本进程完成 V2 Schema 检查与索引建立的库路径及其迁移后文件签名
_INITIALIZED_KEYS: set[str] = set()

_DEFAULT_EMPLOYEES: list[tuple[str, str, str, str, float]] = [
    ("emp_ops_01", "陈悦", "运营部", "ops", 8.0),
    ("emp_prod_01", "林晨", "产品部", "ops", 5.0),
    ("emp_sc_01", "周明", "供应链部", "supply_chain", 2.0),
    ("emp_fin_01", "许静", "财务部", "finance", 0.0),
]

_DEFAULT_SUPPLIERS: list[tuple[str, str, str, str, str, int, int, float, float, float, str]] = [
    ("sup_home_01", "佛山顺德极简照明科技厂", "广东·佛山顺德", "智能家居", "CE / FCC / RoHS", 6, 50, 97.6, 0.5, 4.9, "1688 实力商家 · 陈工"),
    ("sup_home_02", "中山古镇原木家居灯饰厂", "广东·中山古镇", "智能家居", "CE / UL / ISO9001", 8, 80, 95.8, 0.8, 4.7, "线下验厂直供 · 林经理"),
    ("sup_coffee_01", "金华永康双层杯壶实业", "浙江·金华永康", "便携咖啡", "FDA / LFGB / BSCI", 7, 100, 98.1, 0.4, 4.9, "1688 超级工厂 · 周厂长"),
    ("sup_coffee_02", "宁波慈溪精品咖啡器具厂", "浙江·宁波慈溪", "便携咖啡", "CE / LFGB / RoHS", 5, 50, 96.4, 0.7, 4.8, "产业带直联 · 吴总监"),
    ("sup_pet_01", "东莞松山湖宠物智能设备厂", "广东·东莞松山湖", "宠物科技", "CE / FCC / FDA", 6, 50, 97.2, 0.6, 4.8, "1688 实力商家 · 刘总"),
    ("sup_pet_02", "温州平阳宠物出行装备厂", "浙江·温州平阳", "宠物科技", "BSCI / OEKO-TEX", 5, 40, 95.9, 0.9, 4.7, "产业带源头 · 郑经理"),
    ("sup_desk_01", "苏州吴江桌面效率金属加工厂", "江苏·苏州吴江", "桌面效率", "ISO9001 / RoHS", 7, 50, 97.8, 0.5, 4.9, "CNC 精工合作 · 孙工"),
    ("sup_desk_02", "深圳宝安智造电子厂", "广东·深圳宝安", "桌面效率", "CE / FCC / Qi", 5, 30, 98.3, 0.4, 4.9, "深圳核心仓直供 · 黄总"),
    ("sup_outdoor_01", "台州黄岩户外露营装备厂", "浙江·台州黄岩", "户外露营", "ISO9001 / IPX6", 7, 60, 96.5, 0.7, 4.8, "1688 源头工厂 · 徐经理"),
    ("sup_outdoor_02", "杭州富阳轻量化户外面料厂", "浙江·杭州富阳", "户外露营", "GRS / BSCI", 6, 50, 95.6, 0.8, 4.7, "外贸大厂 · 钱总监"),
    ("sup_sport_01", "厦门同安运动康复科技厂", "福建·厦门同安", "运动康复", "CE / FCC / FDA", 6, 50, 97.0, 0.6, 4.8, "1688 超级工厂 · 蔡工"),
    ("sup_sport_02", "泉州晋江轻量鞋服智造厂", "福建·泉州晋江", "运动康复", "BSCI / ISO9001", 8, 80, 96.2, 0.9, 4.7, "晋江产业带直采 · 许厂长"),
    ("sup_auto_01", "惠州仲恺车载磁吸数码厂", "广东·惠州仲恺", "车载数码", "CE / FCC / RoHS", 5, 50, 97.5, 0.5, 4.8, "3C 认证源头厂 · 何总"),
    ("sup_auto_02", "东莞长安精密五金配件厂", "广东·东莞长安", "车载数码", "ISO9001 / IATF16949", 7, 100, 96.8, 0.6, 4.8, "精密模具直供 · 谢工"),
    ("sup_store_01", "汕头澄海环保居家收纳厂", "广东·汕头澄海", "居家收纳", "BSCI / SGS", 6, 60, 96.9, 0.7, 4.8, "1688 实力源头 · 张经理"),
    ("sup_store_02", "义乌商贸城轻奢生活制品厂", "浙江·金华义乌", "居家收纳", "ISO9001 / LFGB", 4, 20, 95.4, 1.0, 4.6, "小单快反基地 · 金总"),
]

_PRODUCT_EXTRA_COLUMNS: list[tuple[str, str]] = [
    ("category", "TEXT NOT NULL DEFAULT ''"),
    ("brand", "TEXT NOT NULL DEFAULT ''"),
    ("listing_title", "TEXT NOT NULL DEFAULT ''"),
    ("selling_price_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("cost_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("gross_margin_pct", "REAL NOT NULL DEFAULT 0.0"),
    ("hero_image_url", "TEXT NOT NULL DEFAULT ''"),
    ("video_url", "TEXT NOT NULL DEFAULT ''"),
    ("has_video", "INTEGER NOT NULL DEFAULT 0"),
    ("source_type", "TEXT NOT NULL DEFAULT 'sim'"),
    ("compliance_status", "TEXT NOT NULL DEFAULT 'green'"),
    ("sourcing_score", "INTEGER NOT NULL DEFAULT 0"),
    ("assets_count", "INTEGER NOT NULL DEFAULT 0"),
    ("adopted_count", "INTEGER NOT NULL DEFAULT 0"),
    ("publish_channel", "TEXT NOT NULL DEFAULT 'self_hosted'"),
    ("seo_tags_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("roas", "REAL NOT NULL DEFAULT 0.0"),
    ("sold_qty", "INTEGER NOT NULL DEFAULT 0"),
    ("gmv_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("return_rate", "REAL NOT NULL DEFAULT 0.0"),
    ("supplier_status", "TEXT NOT NULL DEFAULT 'unconfirmed'"),
    ("primary_supplier_name", "TEXT NOT NULL DEFAULT ''"),
]

_ORDER_EXTRA_COLUMNS: list[tuple[str, str]] = [
    ("fulfillment_status", "TEXT NOT NULL DEFAULT 'paid'"),
    ("campaign_id", "TEXT NOT NULL DEFAULT ''"),
    ("channel", "TEXT NOT NULL DEFAULT 'direct'"),
    ("coupon_code", "TEXT NOT NULL DEFAULT ''"),
    ("discount_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("shipping_cost_usd", "REAL NOT NULL DEFAULT 0.0"),
    ("customer_id", "TEXT NOT NULL DEFAULT ''"),
    ("tracking_no", "TEXT NOT NULL DEFAULT ''"),
]

_INDEX_SQLS: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_products_status_updated ON products(status, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_products_updated ON products(updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_products_cat_status_roas ON products(category, status, roas DESC)",
    "CREATE INDEX IF NOT EXISTS idx_orders_status_created ON orders(status, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_orders_product_status ON orders(product_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_orders_status_prod_total ON orders(status, product_id, total_usd)",
    "CREATE INDEX IF NOT EXISTS idx_orders_fulfillment ON orders(fulfillment_status, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_fin_category_created ON erp_finance_ledger(category, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_fin_created_desc ON erp_finance_ledger(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_fin_product_cat ON erp_finance_ledger(product_id, category)",
    "CREATE INDEX IF NOT EXISTS idx_fin_ref ON erp_finance_ledger(ref_type, ref_id)",
    "CREATE INDEX IF NOT EXISTS idx_fin_ref_prod_cat ON erp_finance_ledger(ref_type, product_id, category, amount_usd)",
    "CREATE INDEX IF NOT EXISTS idx_po_status_product ON erp_purchase_orders(status, product_id)",
    "CREATE INDEX IF NOT EXISTS idx_inv_owner ON erp_inventory(owner_id)",
    "CREATE INDEX IF NOT EXISTS idx_inv_prod_owner ON erp_inventory(product_id, owner_id)",
    "CREATE INDEX IF NOT EXISTS idx_cost_events_product ON ai_cost_events(product_id, stage)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_status_updated ON async_jobs(status, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_campaigns_status_roas ON ad_campaigns(status, roas DESC)",
    "CREATE INDEX IF NOT EXISTS idx_campaigns_product ON ad_campaigns(product_id, channel)",
    "CREATE INDEX IF NOT EXISTS idx_creatives_campaign ON ad_creatives(campaign_id, media_type)",
    "CREATE INDEX IF NOT EXISTS idx_ad_hourly_camp ON ad_metrics_hourly(campaign_id, bucket_hour DESC)",
    "CREATE INDEX IF NOT EXISTS idx_traffic_stage_ct ON traffic_events(stage, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_traffic_prod_stage ON traffic_events(product_id, stage)",
    "CREATE INDEX IF NOT EXISTS idx_crm_tier_ltv ON crm_customers(tier, ltv_usd DESC)",
    "CREATE INDEX IF NOT EXISTS idx_carts_status ON abandoned_carts(status, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_shipments_status_upd ON shipments(status, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_shipments_tracking ON shipments(tracking_no)",
    "CREATE INDEX IF NOT EXISTS idx_fulfill_evt_ship ON fulfillment_events(shipment_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_sup_quotes_product ON product_supplier_quotes(product_id, role)",
    "CREATE INDEX IF NOT EXISTS idx_sup_quotes_supplier ON product_supplier_quotes(supplier_id)",
)


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    """规范化数据库路径为绝对 Path，确保测试环境与生产环境键空间严格隔离。"""
    raw = str(db_path) if db_path is not None and str(db_path).strip() else get_settings().ecom_db_path
    return Path(raw).resolve()


def _tls_conns() -> dict[str, tuple[sqlite3.Connection, int]]:
    conns = getattr(_TLS, "conns", None)
    if conns is None:
        conns = {}
        _TLS.conns = conns
    return conns


def _tls_tx_depth() -> dict[str, int]:
    depths = getattr(_TLS, "tx_depth", None)
    if depths is None:
        depths = {}
        _TLS.tx_depth = depths
    return depths


def _apply_pragmas(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA cache_size=-32000")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")


def _file_inode(path: Path) -> int:
    try:
        return int(path.stat().st_ino)
    except OSError:
        return 0


def _open_conn(resolved: Path) -> sqlite3.Connection:
    resolved.parent.mkdir(parents=True, exist_ok=True)
    # 设为 None 显式接管事务边界，避免 Python sqlite3 隐式事务混淆读写语义
    conn = sqlite3.connect(str(resolved), timeout=15.0, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    _apply_pragmas(conn)
    return conn


def get_conn(db_path: str | Path | None = None) -> sqlite3.Connection:
    """获取当前线程复用的持久 SQLite 连接（若底层文件被重建或外部删除则自动重连）。"""
    resolved = resolve_db_path(db_path)
    key = str(resolved)
    conns = _tls_conns()
    cached = conns.get(key)

    if cached is not None:
        conn, cached_ino = cached
        cur_ino = _file_inode(resolved)
        if resolved.exists() and (cached_ino == 0 or cur_ino == cached_ino):
            try:
                conn.execute("SELECT 1")
                return conn
            except sqlite3.Error:
                pass
        # 连接已失效或文件已被外部替换：清理旧连接并标记重新初始化 Schema
        _close_single_conn(conn)
        conns.pop(key, None)
        _tls_tx_depth().pop(key, None)
        with _POOL_LOCK:
            _INITIALIZED_KEYS.discard(key)

    conn = _open_conn(resolved)
    ino = _file_inode(resolved)
    conns[key] = (conn, ino)
    with _POOL_LOCK:
        _ALL_CONNECTIONS[id(conn)] = (key, conn)
    return conn


def _close_single_conn(conn: sqlite3.Connection) -> None:
    with _POOL_LOCK:
        _ALL_CONNECTIONS.pop(id(conn), None)
    try:
        conn.close()
    except sqlite3.Error:
        pass


def close_db_connections(db_path: str | Path | None = None) -> None:
    """显式关闭指定数据库或全部数据库的缓存连接，释放 WAL/文件句柄。"""
    target_key = str(resolve_db_path(db_path)) if db_path is not None else None

    conns = _tls_conns()
    depths = _tls_tx_depth()
    if target_key is None:
        conns.clear()
        depths.clear()
    else:
        conns.pop(target_key, None)
        depths.pop(target_key, None)

    to_close: list[tuple[int, sqlite3.Connection]] = []
    with _POOL_LOCK:
        if target_key is None:
            _INITIALIZED_KEYS.clear()
        else:
            _INITIALIZED_KEYS.discard(target_key)
        for cid, (ckey, cobj) in list(_ALL_CONNECTIONS.items()):
            if target_key is None or ckey == target_key:
                to_close.append((cid, cobj))
                _ALL_CONNECTIONS.pop(cid, None)

    for _, cobj in to_close:
        try:
            if cobj.in_transaction:
                cobj.rollback()
        except sqlite3.Error:
            pass
        try:
            cobj.close()
        except sqlite3.Error:
            pass


atexit.register(close_db_connections)


@contextmanager
def db_transaction(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """统一写事务上下文管理器（支持嵌套 Savepoint，写完提交但保留持久复用连接）。"""
    resolved = resolve_db_path(db_path)
    key = str(resolved)
    conn = get_conn(resolved)
    depths = _tls_tx_depth()
    depth = depths.get(key, 0)

    if depth == 0:
        conn.execute("BEGIN IMMEDIATE")
        depths[key] = 1
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            depths[key] = 0
    else:
        sp_name = f"sp_ecom_{depth}"
        conn.execute(f"SAVEPOINT {sp_name}")
        depths[key] = depth + 1
        try:
            yield conn
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
        except BaseException:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            except sqlite3.Error:
                pass
            raise
        finally:
            depths[key] = depth


def _ensure_columns(conn: sqlite3.Connection, table: str, specs: list[tuple[str, str]]) -> None:
    existing = {str(r["name"]) for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
    for col_name, col_def in specs:
        if col_name not in existing:
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{col_name}" {col_def}')


def extract_product_projection(ctx_or_dict: Any) -> dict[str, Any]:
    """从 ProductContext 或反序列化字典中抽取关系热读投影列（直接属性读取，零重复 model_dump 开销）。"""
    if hasattr(ctx_or_dict, "sourcing") and hasattr(ctx_or_dict, "effective_selling_price_usd"):
        ctx = ctx_or_dict
        eff_price = float(ctx.effective_selling_price_usd)
        total_cost = float(ctx.total_cost_usd)
        sourcing = ctx.sourcing
        listing = ctx.listing
        assets = ctx.generated_assets
        orig_imgs = ctx.original_images

        hero_img = ""
        first_img = ""
        video_url = ""
        adopted_cnt = 0
        for a in assets:
            if a.adopted:
                adopted_cnt += 1
            url = a.preview_url
            if a.asset_type == "image" and url:
                if not first_img:
                    first_img = url
                if a.adopted and not hero_img:
                    hero_img = url
            elif a.asset_type == "video" and url:
                if a.adopted or not video_url:
                    video_url = url
        hero_img = hero_img or first_img or (str(orig_imgs[0]) if orig_imgs else "")

        cost_usd = round(float(sourcing.estimated_cost_usd or 8.0), 2)
        margin_pct = (
            round(((eff_price - cost_usd) / eff_price) * 100.0, 1)
            if eff_price > 0
            else float(sourcing.estimated_margin_pct or 0.0)
        )
        raw_title = str(ctx.raw_title or "")
        listing_title = str(listing.title or raw_title)
        research_mode = str(sourcing.research_mode or "offline_fallback")
        source_type = "live_web" if research_mode == "live_web" else ("url_scrape" if research_mode == "url_scrape" else "sim")
        return {
            "product_id": str(ctx.product_id),
            "run_id": str(ctx.run_id),
            "raw_title": raw_title,
            "status": str(ctx.status),
            "total_cost_usd": total_cost,
            "created_at": str(ctx.created_at),
            "updated_at": str(ctx.updated_at),
            "category": str(getattr(ctx, "category", "") or getattr(sourcing, "category", "") or "通用精品"),
            "brand": str(getattr(ctx, "brand", "") or "NOVA STUDIO"),
            "listing_title": listing_title,
            "selling_price_usd": eff_price,
            "cost_usd": cost_usd,
            "gross_margin_pct": margin_pct,
            "hero_image_url": hero_img,
            "video_url": video_url,
            "has_video": 1 if video_url else 0,
            "source_type": str(getattr(ctx, "source_type", "") or source_type),
            "compliance_status": str(sourcing.compliance_status or "green"),
            "sourcing_score": int(sourcing.score or 0),
            "assets_count": len(assets),
            "adopted_count": adopted_cnt,
            "publish_channel": str(ctx.publish_channel or "self_hosted"),
            "seo_tags_json": json.dumps([str(t) for t in (listing.seo_tags or [])[:16]], ensure_ascii=False),
        }

    if isinstance(ctx_or_dict, dict):
        data = ctx_or_dict
        pricing = data.get("pricing") or {}
        sourcing = data.get("sourcing") or {}
        raw_p = float(data.get("raw_price_usd") or 0.0)
        sell_p = float(pricing.get("selling_price_usd") or 0.0)
        sugg_p = float(sourcing.get("suggested_price_usd") or 0.0)
        eff_price = round(sell_p if sell_p > 0 else (sugg_p if sugg_p > 0 else (raw_p if raw_p > 0 else 29.99)), 2)
        costs = data.get("costs") or []
        total_cost = round(sum(float(c.get("cost_usd") or 0.0) for c in costs if isinstance(c, dict)), 6)
        if total_cost == 0.0 and data.get("total_cost_usd"):
            total_cost = float(data.get("total_cost_usd") or 0.0)
    else:
        raise TypeError("ctx_or_dict 必须为 ProductContext 或 dict")

    sourcing = data.get("sourcing") if isinstance(data.get("sourcing"), dict) else {}
    listing = data.get("listing") if isinstance(data.get("listing"), dict) else {}
    assets = data.get("generated_assets") if isinstance(data.get("generated_assets"), list) else []
    orig_imgs = data.get("original_images") if isinstance(data.get("original_images"), list) else []

    imgs = [a for a in assets if isinstance(a, dict) and a.get("asset_type") == "image" and a.get("preview_url")]
    adopted_imgs = [a for a in imgs if a.get("adopted")]
    hero_img = (
        str((adopted_imgs[0] if adopted_imgs else imgs[0]).get("preview_url") or "")
        if imgs
        else (str(orig_imgs[0]) if orig_imgs else "")
    )

    vids = [a for a in assets if isinstance(a, dict) and a.get("asset_type") == "video" and a.get("preview_url")]
    adopted_vids = [a for a in vids if a.get("adopted")]
    video_url = str((adopted_vids[-1] if adopted_vids else vids[-1]).get("preview_url") or "") if vids else ""

    cost_usd = round(float(sourcing.get("estimated_cost_usd") or 8.0), 2)
    margin_pct = round(((eff_price - cost_usd) / eff_price) * 100.0, 1) if eff_price > 0 else float(sourcing.get("estimated_margin_pct") or 0.0)

    adopted_cnt = sum(1 for a in assets if isinstance(a, dict) and bool(a.get("adopted")))
    seo_tags = listing.get("seo_tags") if isinstance(listing.get("seo_tags"), list) else []
    raw_title = str(data.get("raw_title") or "")
    listing_title = str(listing.get("title") or raw_title)

    research_mode = str(sourcing.get("research_mode") or "offline_fallback")
    source_type = "live_web" if research_mode == "live_web" else ("url_scrape" if research_mode == "url_scrape" else "sim")

    return {
        "product_id": str(data.get("product_id") or ""),
        "run_id": str(data.get("run_id") or ""),
        "raw_title": raw_title,
        "status": str(data.get("status") or "sourcing_done"),
        "total_cost_usd": total_cost,
        "created_at": str(data.get("created_at") or datetime.now().isoformat(timespec="seconds")),
        "updated_at": str(data.get("updated_at") or datetime.now().isoformat(timespec="seconds")),
        "category": str(data.get("category") or sourcing.get("category") or "通用精品"),
        "brand": str(data.get("brand") or "NOVA STUDIO"),
        "listing_title": listing_title,
        "selling_price_usd": eff_price,
        "cost_usd": cost_usd,
        "gross_margin_pct": margin_pct,
        "hero_image_url": hero_img,
        "video_url": video_url,
        "has_video": 1 if video_url else 0,
        "source_type": str(data.get("source_type") or source_type),
        "compliance_status": str(sourcing.get("compliance_status") or "green"),
        "sourcing_score": int(sourcing.get("score") or 0),
        "assets_count": len(assets),
        "adopted_count": adopted_cnt,
        "publish_channel": str(data.get("publish_channel") or "self_hosted"),
        "seo_tags_json": json.dumps([str(t) for t in seo_tags[:16]], ensure_ascii=False),
    }


def _backup_v1_if_needed(resolved: Path, conn: sqlite3.Connection) -> None:
    """首次从 V1 旧库升级前，自动保存一份 .v1.bak 无损备份。"""
    tables = {
        str(r["name"])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    if "products" in tables and "product_blobs" not in tables and resolved.exists():
        cnt_row = conn.execute("SELECT COUNT(*) AS c FROM products").fetchone()
        if cnt_row and int(cnt_row["c"]) > 0:
            bak_path = Path(f"{resolved}.v1.bak")
            if not bak_path.exists():
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
                shutil.copy2(resolved, bak_path)


def _create_base_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS products (
            product_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            raw_title TEXT,
            status TEXT NOT NULL,
            total_cost_usd REAL DEFAULT 0.0,
            context_json TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    _ensure_columns(conn, "products", _PRODUCT_EXTRA_COLUMNS)

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS product_blobs (
            product_id TEXT PRIMARY KEY,
            context_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_cost_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id TEXT NOT NULL,
            run_id TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            input_tokens INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0,
            cost_usd REAL DEFAULT 0.0,
            duration_ms INTEGER DEFAULT 0,
            is_mock INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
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
    _ensure_columns(conn, "orders", _ORDER_EXTRA_COLUMNS)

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
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS store_memories (
            rule_id TEXT PRIMARY KEY,
            rule_type TEXT NOT NULL,
            content TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            pinned INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS async_jobs (
            job_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            engine TEXT NOT NULL DEFAULT 'native_async',
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            progress INTEGER NOT NULL DEFAULT 0,
            stage TEXT NOT NULL DEFAULT '',
            product_id TEXT NOT NULL DEFAULT '',
            product_ids_json TEXT NOT NULL DEFAULT '[]',
            error TEXT NOT NULL DEFAULT '',
            flow_source TEXT NOT NULL DEFAULT '',
            flow_name TEXT NOT NULL DEFAULT '',
            budget_limit_cny REAL NOT NULL DEFAULT 0.5,
            spent_cny REAL NOT NULL DEFAULT 0.0,
            steps_json TEXT NOT NULL DEFAULT '[]',
            events_json TEXT NOT NULL DEFAULT '[]',
            started_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            finished_at REAL,
            created_at TEXT NOT NULL
        )
        """
    )
    _ensure_columns(
        conn,
        "async_jobs",
        [
            ("engine", "TEXT NOT NULL DEFAULT 'native_async'"),
            ("budget_limit_cny", "REAL NOT NULL DEFAULT 0.5"),
            ("finished_at", "REAL"),
        ],
    )
    # Phase 2：混合采集缓存 + 第 5~8 段闭环表（引流投放 / 获客漏斗 CRM / 跨境履约售后 / 沙盘时钟）
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS market_cache (
            cache_key TEXT PRIMARY KEY,
            source_type TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '',
            payload_json TEXT NOT NULL,
            fetched_at REAL NOT NULL,
            ttl_sec INTEGER NOT NULL DEFAULT 21600
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ad_campaigns (
            campaign_id TEXT PRIMARY KEY,
            product_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            daily_budget_usd REAL NOT NULL DEFAULT 50.0,
            total_spend_usd REAL NOT NULL DEFAULT 0.0,
            impressions INTEGER NOT NULL DEFAULT 0,
            clicks INTEGER NOT NULL DEFAULT 0,
            conversions INTEGER NOT NULL DEFAULT 0,
            gmv_usd REAL NOT NULL DEFAULT 0.0,
            ctr_pct REAL NOT NULL DEFAULT 0.0,
            cvr_pct REAL NOT NULL DEFAULT 0.0,
            roas REAL NOT NULL DEFAULT 0.0,
            creative_type TEXT NOT NULL DEFAULT 'image',
            target_roas REAL NOT NULL DEFAULT 2.5,
            last_rule_action TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ad_creatives (
            creative_id TEXT PRIMARY KEY,
            campaign_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            media_type TEXT NOT NULL,
            media_url TEXT NOT NULL,
            hook_copy TEXT NOT NULL DEFAULT '',
            weight REAL NOT NULL DEFAULT 1.0,
            impressions INTEGER NOT NULL DEFAULT 0,
            clicks INTEGER NOT NULL DEFAULT 0,
            conversions INTEGER NOT NULL DEFAULT 0,
            spend_usd REAL NOT NULL DEFAULT 0.0,
            gmv_usd REAL NOT NULL DEFAULT 0.0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ad_metrics_hourly (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            bucket_hour TEXT NOT NULL,
            spend_usd REAL NOT NULL DEFAULT 0.0,
            impressions INTEGER NOT NULL DEFAULT 0,
            clicks INTEGER NOT NULL DEFAULT 0,
            conversions INTEGER NOT NULL DEFAULT 0,
            gmv_usd REAL NOT NULL DEFAULT 0.0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS traffic_events (
            event_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            campaign_id TEXT NOT NULL DEFAULT '',
            channel TEXT NOT NULL DEFAULT 'direct',
            stage TEXT NOT NULL,
            customer_email TEXT NOT NULL DEFAULT '',
            value_usd REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS crm_customers (
            customer_id TEXT PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            country TEXT NOT NULL DEFAULT 'United States',
            tier TEXT NOT NULL DEFAULT 'new',
            first_channel TEXT NOT NULL DEFAULT 'direct',
            cac_usd REAL NOT NULL DEFAULT 0.0,
            orders_count INTEGER NOT NULL DEFAULT 0,
            total_spent_usd REAL NOT NULL DEFAULT 0.0,
            ltv_usd REAL NOT NULL DEFAULT 0.0,
            last_order_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS coupons (
            code TEXT PRIMARY KEY,
            discount_type TEXT NOT NULL DEFAULT 'pct',
            discount_value REAL NOT NULL DEFAULT 10.0,
            min_order_usd REAL NOT NULL DEFAULT 0.0,
            max_uses INTEGER NOT NULL DEFAULT 100,
            used_count INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'manual',
            active INTEGER NOT NULL DEFAULT 1,
            expires_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS abandoned_carts (
            cart_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            customer_email TEXT NOT NULL DEFAULT '',
            cart_value_usd REAL NOT NULL DEFAULT 0.0,
            coupon_code TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'abandoned',
            created_at TEXT NOT NULL,
            recovered_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shipments (
            shipment_id TEXT PRIMARY KEY,
            order_id TEXT UNIQUE NOT NULL,
            product_id TEXT NOT NULL,
            warehouse TEXT NOT NULL DEFAULT '深圳总仓',
            carrier TEXT NOT NULL DEFAULT '云途专线 YunExpress',
            tracking_no TEXT UNIQUE NOT NULL,
            status TEXT NOT NULL DEFAULT 'paid',
            shipping_cost_usd REAL NOT NULL DEFAULT 4.5,
            sla_days INTEGER NOT NULL DEFAULT 7,
            destination_country TEXT NOT NULL DEFAULT 'United States',
            exception_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            delivered_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS fulfillment_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shipment_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            status TEXT NOT NULL,
            location TEXT NOT NULL,
            memo TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rma_refunds (
            rma_id TEXT PRIMARY KEY,
            order_id TEXT UNIQUE NOT NULL,
            product_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            refund_usd REAL NOT NULL,
            restock_qty INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'refunded',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sim_clock_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            mode TEXT NOT NULL DEFAULT 'paused',
            speed_multiplier INTEGER NOT NULL DEFAULT 1,
            sim_day INTEGER NOT NULL DEFAULT 1,
            sim_hour INTEGER NOT NULL DEFAULT 8,
            total_ticks INTEGER NOT NULL DEFAULT 0,
            last_tick_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS suppliers (
            supplier_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            region TEXT NOT NULL,
            specialty_category TEXT NOT NULL,
            certifications TEXT NOT NULL DEFAULT '',
            lead_time_days INTEGER NOT NULL DEFAULT 7,
            moq INTEGER NOT NULL DEFAULT 50,
            on_time_rate_pct REAL NOT NULL DEFAULT 96.0,
            defect_rate_pct REAL NOT NULL DEFAULT 0.8,
            rating REAL NOT NULL DEFAULT 4.8,
            contact_channel TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS product_supplier_quotes (
            quote_id TEXT PRIMARY KEY,
            product_id TEXT NOT NULL,
            supplier_id TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'candidate',
            unit_cost_usd REAL NOT NULL,
            tier_price_json TEXT NOT NULL DEFAULT '[]',
            moq INTEGER NOT NULL DEFAULT 50,
            lead_time_days INTEGER NOT NULL DEFAULT 7,
            sample_status TEXT NOT NULL DEFAULT 'unrequested',
            sample_note TEXT NOT NULL DEFAULT '',
            sourcing_url TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )
        """
    )


def _migrate_v1_data(conn: sqlite3.Connection) -> None:
    """将 V1 大 JSON Blob、僵尸 cost_logs 与默认员工/履约字段幂等无损迁入 V2 结构。"""
    # 1. 将 products.context_json 迁入 product_blobs 并回填热投影列，随后置空热表大字段
    legacy_rows = conn.execute(
        """
        SELECT product_id, context_json, updated_at
        FROM products
        WHERE context_json IS NOT NULL AND length(context_json) > 2
        """
    ).fetchall()
    for row in legacy_rows:
        pid = str(row["product_id"])
        raw_json = str(row["context_json"])
        try:
            data = json.loads(raw_json)
            proj = extract_product_projection(data)
            conn.execute(
                """
                UPDATE products
                SET category = ?, brand = ?, listing_title = ?, selling_price_usd = ?,
                    cost_usd = ?, gross_margin_pct = ?, hero_image_url = ?, video_url = ?,
                    has_video = ?, source_type = ?, compliance_status = ?, sourcing_score = ?,
                    assets_count = ?, adopted_count = ?, publish_channel = ?, seo_tags_json = ?,
                    context_json = ''
                WHERE product_id = ?
                """,
                (
                    proj["category"],
                    proj["brand"],
                    proj["listing_title"],
                    proj["selling_price_usd"],
                    proj["cost_usd"],
                    proj["gross_margin_pct"],
                    proj["hero_image_url"],
                    proj["video_url"],
                    proj["has_video"],
                    proj["source_type"],
                    proj["compliance_status"],
                    proj["sourcing_score"],
                    proj["assets_count"],
                    proj["adopted_count"],
                    proj["publish_channel"],
                    proj["seo_tags_json"],
                    pid,
                ),
            )
            conn.execute(
                """
                INSERT INTO product_blobs (product_id, context_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    context_json = excluded.context_json,
                    updated_at = excluded.updated_at
                """,
                (pid, raw_json, str(row["updated_at"])),
            )
        except Exception:
            # 异常 JSON 不阻断启动，但仍保护原内容拷贝至冷表
            conn.execute(
                "INSERT OR IGNORE INTO product_blobs (product_id, context_json, updated_at) VALUES (?, ?, ?)",
                (pid, raw_json, str(row["updated_at"])),
            )

    # 2. 迁移废弃的 cost_logs 僵尸表到 ai_cost_events 后清理旧表
    has_old_cost_logs = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cost_logs'"
    ).fetchone()
    if has_old_cost_logs:
        conn.execute(
            """
            INSERT INTO ai_cost_events (
                product_id, run_id, stage, provider, model,
                input_tokens, output_tokens, cost_usd, duration_ms, is_mock, created_at
            )
            SELECT product_id, COALESCE(run_id, ''), COALESCE(stage, ''), COALESCE(provider, ''),
                   COALESCE(model, ''), COALESCE(input_tokens, 0), COALESCE(output_tokens, 0),
                   COALESCE(cost_usd, 0.0), COALESCE(duration_ms, 0), COALESCE(is_mock, 0),
                   COALESCE(created_at, '')
            FROM cost_logs
            """
        )
        conn.execute("DROP TABLE IF EXISTS cost_logs")

    # 3. 同步订单履约状态初始值
    conn.execute(
        "UPDATE orders SET fulfillment_status = status WHERE fulfillment_status = '' OR fulfillment_status IS NULL"
    )

    # 4. 员工默认种子数据
    cnt_row = conn.execute("SELECT COUNT(*) AS c FROM erp_employees").fetchone()
    if cnt_row and int(cnt_row["c"]) == 0:
        now = datetime.now().isoformat(timespec="seconds")
        conn.executemany(
            """
            INSERT INTO erp_employees (emp_id, name, department, role, commission_pct, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [(eid, name, dept, role, pct, now) for eid, name, dept, role, pct in _DEFAULT_EMPLOYEES],
        )

    # 5. 初始化全局经营沙盘时钟（默认暂停）与示例优惠券
    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT OR IGNORE INTO sim_clock_state (id, mode, speed_multiplier, sim_day, sim_hour, total_ticks, last_tick_at)
        VALUES (1, 'paused', 1, 1, 8, 0, ?)
        """,
        (now,),
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO coupons (code, discount_type, discount_value, min_order_usd, max_uses, used_count, source, active, expires_at, created_at)
        VALUES ('WELCOME10', 'pct', 10.0, 0.0, 9999, 0, 'system_seed', 1, '', ?)
        """,
        (now,),
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO coupons (code, discount_type, discount_value, min_order_usd, max_uses, used_count, source, active, expires_at, created_at)
        VALUES ('RECOVER15', 'pct', 15.0, 30.0, 9999, 0, 'abandoned_cart', 1, '', ?)
        """,
        (now,),
    )

    # 6. 初始化覆盖 8 大品类的国内产业带合作工厂名录种子数据
    sup_cnt_row = conn.execute("SELECT COUNT(*) AS c FROM suppliers").fetchone()
    if sup_cnt_row and int(sup_cnt_row["c"]) == 0:
        conn.executemany(
            """
            INSERT INTO suppliers (
                supplier_id, name, region, specialty_category, certifications,
                lead_time_days, moq, on_time_rate_pct, defect_rate_pct, rating, contact_channel, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(*item, now) for item in _DEFAULT_SUPPLIERS],
        )


def ensure_schema(db_path: str | Path | None = None, force: bool = False) -> Path:
    """进程级幂等初始化表结构、索引并完成 V1->V2 无损迁移（高频重复调用近乎 0 开销）。"""
    resolved = resolve_db_path(db_path)
    key = str(resolved)
    with _SCHEMA_LOCK:
        if not force and key in _INITIALIZED_KEYS and resolved.exists():
            return resolved

        conn = get_conn(resolved)
        _backup_v1_if_needed(resolved, conn)
        with db_transaction(resolved) as tx:
            _create_base_tables(tx)
            _migrate_v1_data(tx)
            for idx_sql in _INDEX_SQLS:
                tx.execute(idx_sql)
            tx.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', '2.0')"
            )
        _INITIALIZED_KEYS.add(key)
    return resolved


def reset_schema_cache(db_path: str | Path | None = None) -> None:
    """重置指定或全部库的初始化缓存标记（主要供测试清理后重新建库使用）。"""
    with _SCHEMA_LOCK:
        if db_path is None:
            _INITIALIZED_KEYS.clear()
        else:
            _INITIALIZED_KEYS.discard(str(resolve_db_path(db_path)))
