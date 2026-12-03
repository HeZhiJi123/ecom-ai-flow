"""双层轻量记忆与工作流上下文交接服务（L1 交接包 + L2 SQLite 店群记忆）。"""

from datetime import datetime
from pathlib import Path
import sqlite3
from typing import Any, Literal
import uuid

from ecom_core.config import get_settings
from ecom_core.cost_tracker import EcomLedger
from ecom_core.model_gateway import call_llm_json
from ecom_core.models import ProductContext, StageHandoffNote, VisualBrief

MAX_STORE_RULES = 12
MAX_DEDUP_TITLES = 20
MAX_INJECT_CHARS = 700
MAX_HANDOFF_NOTES = 12
MAX_REVIEW_CONSTRAINTS = 6

RuleType = Literal["sourcing", "visual", "copy", "video"]
_VALID_RULE_TYPES = {"sourcing", "visual", "copy", "video"}

_RULE_TYPE_STAGE_MAP: dict[str, tuple[str, ...]] = {
    "sourcing": ("sourcing",),
    "copy": ("copy",),
    "image": ("visual",),
    "video": ("video", "visual"),
}


def record_handoff(
    ctx: ProductContext,
    node: str,
    summary: str,
    refs: list[str] | None = None,
) -> None:
    """向 L1 单品工作流交接包追加精炼记录（自动限长 <= 12 条）。"""
    text = (summary or "").strip()
    if not text:
        return
    clean_refs = [str(r).strip() for r in (refs or []) if str(r).strip()][:8]
    note = StageHandoffNote(node=node.strip(), summary=text[:200], refs=clean_refs)
    ctx.workflow_memory.handoff_notes.append(note)
    if len(ctx.workflow_memory.handoff_notes) > MAX_HANDOFF_NOTES:
        ctx.workflow_memory.handoff_notes = ctx.workflow_memory.handoff_notes[-MAX_HANDOFF_NOTES:]


def append_review_constraint(ctx: ProductContext, feedback_text: str) -> None:
    """将单轮审稿打回意见去重并累计进本品工作流约束列表。"""
    cleaned = " ".join((feedback_text or "").strip().split())
    if not cleaned:
        return
    existing = list(ctx.workflow_memory.review_constraints)
    if cleaned not in existing:
        existing.append(cleaned[:140])
    ctx.workflow_memory.review_constraints = existing[-MAX_REVIEW_CONSTRAINTS:]


def format_visual_brief_text(brief: VisualBrief) -> str:
    """将结构化 VisualBrief 渲染为高密度单段英文/双语上下文，供文案/生图/视频节点复用。"""
    parts: list[str] = []
    if brief.product_form:
        parts.append(f"外观造型={brief.product_form}")
    if brief.materials:
        parts.append(f"材质工艺={brief.materials}")
    if brief.color_palette:
        parts.append(f"色彩={brief.color_palette}")
    if brief.scene_style:
        parts.append(f"场景光影={brief.scene_style}")
    if brief.motion_cue:
        parts.append(f"物理动态={brief.motion_cue}")
    if brief.forbidden_elements:
        parts.append(f"视觉禁忌={', '.join(brief.forbidden_elements[:5])}")
    return "；".join(parts)


class StoreMemoryService:
    """L2 跨工作流轻量店群记忆服务（SQLite 单表 + 0 费用实时去重 + ≤250 tokens 注入）。"""

    def __init__(self, db_path: str | None = None) -> None:
        settings = get_settings()
        self.db_path = Path(db_path or settings.ecom_db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # 保证共享库及 products / orders 基础表已初始化
        EcomLedger(str(self.db_path))
        self._init_table()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_table(self) -> None:
        with self._connect() as conn:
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

    @staticmethod
    def _norm_text(text: str) -> str:
        return " ".join(text.strip().lower().split())

    def list_rules(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        """列出店群规则记忆（置顶优先，按更新时间倒序）。"""
        sql = "SELECT * FROM store_memories"
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY pinned DESC, updated_at DESC, rowid DESC"
        with self._connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [
            {
                "rule_id": str(r["rule_id"]),
                "rule_type": str(r["rule_type"]),
                "content": str(r["content"]),
                "source": str(r["source"]),
                "pinned": bool(r["pinned"]),
                "enabled": bool(r["enabled"]),
                "created_at": str(r["created_at"]),
                "updated_at": str(r["updated_at"]),
            }
            for r in rows
        ]

    def _enforce_capacity(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute(
            "SELECT rule_id, pinned FROM store_memories ORDER BY pinned ASC, updated_at ASC, rowid ASC"
        ).fetchall()
        overflow = len(rows) - MAX_STORE_RULES
        if overflow <= 0:
            return
        to_delete = [r["rule_id"] for r in rows[:overflow]]
        for rid in to_delete:
            conn.execute("DELETE FROM store_memories WHERE rule_id = ?", (rid,))

    def add_rule(
        self,
        content: str,
        rule_type: str = "visual",
        source: str = "manual",
        pinned: bool = False,
    ) -> dict[str, Any]:
        """新增一条店群偏好规则（自动去重并严格淘汰超限旧规则 <= 12 条）。"""
        cleaned = " ".join((content or "").strip().split())[:100]
        if not cleaned:
            raise ValueError("规则内容不能为空")
        rtype = rule_type.strip().lower()
        if rtype not in _VALID_RULE_TYPES:
            rtype = "visual"
        src_val = "ai_distilled" if source == "ai_distilled" else "manual"
        now = datetime.now().isoformat(timespec="seconds")
        norm_new = self._norm_text(cleaned)

        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM store_memories").fetchall()
            for r in existing:
                if self._norm_text(str(r["content"])) == norm_new and str(r["rule_type"]) == rtype:
                    new_pinned = 1 if (pinned or r["pinned"]) else 0
                    conn.execute(
                        "UPDATE store_memories SET pinned = ?, enabled = 1, updated_at = ? WHERE rule_id = ?",
                        (new_pinned, now, r["rule_id"]),
                    )
                    row = conn.execute(
                        "SELECT * FROM store_memories WHERE rule_id = ?", (r["rule_id"],)
                    ).fetchone()
                    return {
                        "rule_id": str(row["rule_id"]),
                        "rule_type": str(row["rule_type"]),
                        "content": str(row["content"]),
                        "source": str(row["source"]),
                        "pinned": bool(row["pinned"]),
                        "enabled": bool(row["enabled"]),
                        "created_at": str(row["created_at"]),
                        "updated_at": str(row["updated_at"]),
                    }

            rule_id = f"mem_{uuid.uuid4().hex[:8]}"
            conn.execute(
                """
                INSERT INTO store_memories (
                    rule_id, rule_type, content, source, pinned, enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (rule_id, rtype, cleaned, src_val, 1 if pinned else 0, now, now),
            )
            self._enforce_capacity(conn)

        return {
            "rule_id": rule_id,
            "rule_type": rtype,
            "content": cleaned,
            "source": src_val,
            "pinned": bool(pinned),
            "enabled": True,
            "created_at": now,
            "updated_at": now,
        }

    def toggle_pin(self, rule_id: str, pinned: bool) -> dict[str, Any] | None:
        """切换规则置顶状态。"""
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE store_memories SET pinned = ?, updated_at = ? WHERE rule_id = ?",
                (1 if pinned else 0, now, rule_id),
            )
            if cur.rowcount == 0:
                return None
            r = conn.execute("SELECT * FROM store_memories WHERE rule_id = ?", (rule_id,)).fetchone()
        return {
            "rule_id": str(r["rule_id"]),
            "rule_type": str(r["rule_type"]),
            "content": str(r["content"]),
            "source": str(r["source"]),
            "pinned": bool(r["pinned"]),
            "enabled": bool(r["enabled"]),
            "created_at": str(r["created_at"]),
            "updated_at": str(r["updated_at"]),
        }

    def delete_rule(self, rule_id: str) -> bool:
        """删除单条店群规则。"""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM store_memories WHERE rule_id = ?", (rule_id,))
            return cur.rowcount > 0

    def clear_rules(self, include_pinned: bool = False) -> int:
        """清空 AI 提炼或全部记忆规则。"""
        with self._connect() as conn:
            if include_pinned:
                cur = conn.execute("DELETE FROM store_memories")
            else:
                cur = conn.execute("DELETE FROM store_memories WHERE pinned = 0")
            return int(cur.rowcount or 0)

    def get_dedup_titles(self, limit: int = MAX_DEDUP_TITLES) -> list[str]:
        """零 LLM 成本实时获取近期非淘汰商品标题清单，用于选品防撞款。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT raw_title FROM products
                WHERE status != 'rejected' AND trim(coalesce(raw_title, '')) != ''
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
        seen: list[str] = []
        for r in rows:
            t = str(r["raw_title"]).strip()
            if t and t not in seen:
                seen.append(t)
        return seen

    def get_memory_overview(self) -> dict[str, Any]:
        """返回系统页展示所需的店群记忆与样本统计快照。"""
        rules = self.list_rules(enabled_only=False)
        dedup_titles = self.get_dedup_titles()
        with self._connect() as conn:
            pub_cnt = int(
                conn.execute("SELECT count(*) FROM products WHERE status = 'published'").fetchone()[0]
            )
            rej_cnt = int(
                conn.execute("SELECT count(*) FROM products WHERE status = 'rejected'").fetchone()[0]
            )
        return {
            "rules": rules,
            "rule_count": len(rules),
            "max_rules": MAX_STORE_RULES,
            "dedup_titles": dedup_titles,
            "dedup_count": len(dedup_titles),
            "published_sample_count": pub_cnt,
            "rejected_sample_count": rej_cnt,
        }

    def build_prompt_context(
        self,
        stage: Literal["sourcing", "copy", "image", "video"],
    ) -> tuple[str, list[str]]:
        """按环节按需组装超轻量注入文本（严格 <= MAX_INJECT_CHARS 防止冗余）。"""
        target_types = _RULE_TYPE_STAGE_MAP.get(stage, ("visual",))
        all_rules = self.list_rules(enabled_only=True)
        matched = [r for r in all_rules if r["rule_type"] in target_types]

        blocks: list[str] = []
        applied_summaries: list[str] = []

        if stage == "sourcing":
            dedup = self.get_dedup_titles(MAX_DEDUP_TITLES)
            if dedup:
                dedup_str = "、".join(dedup[:12])
                blocks.append(f"【店铺已存在商品（严禁重复选同款）】：{dedup_str}")
                applied_summaries.append(f"去重清单({len(dedup)}款)")

        if matched:
            rule_lines = [f"- [{r['rule_type']}] {r['content']}" for r in matched[:8]]
            blocks.append("【店铺历史偏好与避坑规则】：\n" + "\n".join(rule_lines))
            applied_summaries.extend(f"[{r['rule_type']}] {r['content']}" for r in matched[:6])

        combined = "\n".join(blocks).strip()
        if len(combined) > MAX_INJECT_CHARS:
            combined = combined[: MAX_INJECT_CHARS - 3].rstrip() + "..."
        return combined, applied_summaries

    def distill_from_feedback(
        self,
        feedback_text: str,
        targets: list[str] | None = None,
    ) -> dict[str, Any] | None:
        """从人工打回意见中提炼可复用的店群规则（一次性投诉不入库，防记忆污染）。"""
        text = " ".join((feedback_text or "").strip().split())
        if len(text) < 4:
            return None

        low = text.lower()
        ephemeral_only = (
            "不是一个东西",
            "不一致",
            "不一样",
            "重跑",
            "再试一次",
            "重生成",
        )
        # 若纯属具体某张素材损坏或 I2V 没对齐的诉求，不作为店群偏好污染长期规则
        has_reusable_cue = any(
            k in low
            for k in (
                "不要", "去掉", "严禁", "避免", "保持", "突出", "柔和", "简约", "北欧",
                "真实", "材质", "背景", "光", "夸张", "慢", "自然", "清晰", "简洁", "质感",
            )
        )
        if any(e in low for e in ephemeral_only) and not has_reusable_cue:
            return None
        if not has_reusable_cue and len(text) < 8:
            return None

        tgt_list = list(targets or [])
        default_type: RuleType = "video" if "video" in tgt_list else ("copy" if "copy" in tgt_list else "visual")
        rule_prefix_clean = text.replace("打回：", "").replace("按这张参考图", "").strip()
        fallback_rule = rule_prefix_clean[:60]

        sys_p = (
            "你是跨境独立站店群规则提炼器。判断审稿人意见是否包含可跨商品复用的长期偏好（如构图/光线/去杂物/文案去夸张/镜头节奏）。"
            "若是纯粹针对当前某一张图的一次性指令，返回 {\"should_save\": false}；否则提炼为 <= 35 字的简洁准则，返回严格 JSON："
            '{"should_save": true, "rule_type": "visual|copy|video|sourcing", "rule": "精炼后的规则短句"}'
        )
        usr_p = f"打回环节：{tgt_list}\n审稿意见：{text}"
        data, _ = call_llm_json(
            "distill_feedback",
            sys_p,
            usr_p,
            {"should_save": has_reusable_cue, "rule_type": default_type, "rule": fallback_rule},
        )
        if not isinstance(data, dict) or not data.get("should_save"):
            return None
        rule_txt = str(data.get("rule") or fallback_rule).strip()
        rtype = str(data.get("rule_type") or default_type).strip().lower()
        if not rule_txt:
            return None
        return self.add_rule(content=rule_txt, rule_type=rtype, source="ai_distilled", pinned=False)

    def distill_from_history(self) -> dict[str, Any]:
        """一键扫描近期已上架商品与历史返工记录，提炼 1~3 条店铺共用规则。"""
        products = EcomLedger(str(self.db_path)).list_products()
        published = [p for p in products if p.status == "published"][:8]
        reworked = [p for p in products if p.rework_history][:8]
        rejected = [p for p in products if p.status == "rejected"][:6]

        pub_brief = "\n".join(
            f"- {p.raw_title}（评分 {p.sourcing.score}，毛利 {p.sourcing.estimated_margin_pct}%）"
            for p in published
        ) or "暂无已上架样本"
        rw_brief = "\n".join(
            f"- {p.raw_title} 返工：{rw.feedback_text}"
            for p in reworked
            for rw in p.rework_history[-2:]
            if rw.feedback_text
        ) or "暂无打回记录"
        rej_brief = "、".join(p.raw_title for p in rejected) or "无"

        mock_rules = [
            {"rule_type": "sourcing", "rule": "优先选择带强视觉质感差异化、毛利 >= 65% 的轻小件家居桌面品"},
            {"rule_type": "visual", "rule": "主图统一保持自然柔和漫反射光影与整洁台面，严禁水印与杂乱文字"},
        ]
        if any("video" in rw.routed_targets for p in reworked for rw in p.rework_history):
            mock_rules.append({"rule_type": "video", "rule": "视频强制锁定已采纳首帧主图并使用缓慢平滑推近运镜"})

        sys_p = (
            "你是跨境电商 AI 工作流经验总结器。请分析店铺近期已上架爆品与审稿打回记录，提炼 1-3 条精简可复用规律，返回严格 JSON："
            '{"rules": [{"rule_type": "sourcing|visual|copy|video", "rule": "35字以内精简规则"}]}'
        )
        usr_p = f"已上架正样本：\n{pub_brief}\n历史打回记录：\n{rw_brief}\n已淘汰品：{rej_brief}"
        data, _ = call_llm_json("distill_store_memory", sys_p, usr_p, {"rules": mock_rules})
        items = data.get("rules") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            items = mock_rules

        for it in items[:3]:
            if not isinstance(it, dict):
                continue
            r_txt = str(it.get("rule") or "").strip()
            r_type = str(it.get("rule_type") or "visual").strip().lower()
            if r_txt:
                self.add_rule(content=r_txt, rule_type=r_type, source="ai_distilled", pinned=False)

        return self.get_memory_overview()
