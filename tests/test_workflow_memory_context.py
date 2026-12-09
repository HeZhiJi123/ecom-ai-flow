"""第 9 套专项 TDD 验证：双层轻量上下文与店群记忆架构（L1 节点交接包 + L2 SQLite 店群记忆）。"""

import os
from pathlib import Path
import tempfile
import time
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from ecom_core.config import set_offline_demo_mode
from ecom_core.cost_tracker import EcomLedger
from ecom_core.memory_service import MAX_INJECT_CHARS, MAX_STORE_RULES, StoreMemoryService
from ecom_core.models import CostItem, GeneratedAsset, ProductContext, SourcingReport
import ecom_core.pipeline as pipeline_mod
from ops_dashboard.app import app


def _wait_job(client: TestClient, job_id: str, timeout_sec: float = 15.0) -> dict[str, Any]:
    """轮询异步任务直至结束。"""
    deadline = time.time() + timeout_sec
    last: dict[str, Any] = {}
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200, r.text
        last = r.json()
        if last.get("status") in {"completed", "failed"}:
            return last
        time.sleep(0.05)
    raise AssertionError(f"任务超时未完成: {last}")


def _with_isolated_env():
    """返回隔离临时目录环境变量上下文辅助字典。"""
    return {
        "ECOM_FORCE_MOCK": os.environ.get("ECOM_FORCE_MOCK"),
        "ECOM_TEST_DB_PATH": os.environ.get("ECOM_TEST_DB_PATH"),
        "ECOM_TEST_MEDIA_DIR": os.environ.get("ECOM_TEST_MEDIA_DIR"),
        "ECOM_TEST_FLOW_PATH": os.environ.get("ECOM_TEST_FLOW_PATH"),
    }


def _restore_env(prev: dict[str, str | None]) -> None:
    for k, v in prev.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def test_store_memory_dedup_eviction_and_prompt_cap() -> None:
    """1. 验证 L2 去重防撞款（含排重过滤）、12 条置顶优先淘汰与 ≤700 字注入上限。"""
    prev = _with_isolated_env()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "mem_test.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "media")
        os.environ["ECOM_TEST_FLOW_PATH"] = str(Path(__file__).resolve().parent.parent / "flows" / "ecom_full_pipeline.json")
        set_offline_demo_mode(False)
        try:
            ledger = EcomLedger()
            mem_svc = StoreMemoryService()

            # 写入 1 个已上架商品 + 1 个已淘汰商品：去重列表应包含非淘汰商品、排除已淘汰或包含按规约
            p_pub = ProductContext(
                product_id="prod_pub_01",
                run_id="run_01",
                raw_title="磁吸悬浮大理石台灯",
                status="published",
                sourcing=SourcingReport(score=85),
            )
            p_rej = ProductContext(
                product_id="prod_rej_01",
                run_id="run_02",
                raw_title="淘汰劣质塑料台灯",
                status="rejected",
                sourcing=SourcingReport(score=40),
            )
            ledger.save_product(p_pub)
            ledger.save_product(p_rej)

            dedup_titles = mem_svc.get_dedup_titles()
            assert "磁吸悬浮大理石台灯" in dedup_titles
            assert "淘汰劣质塑料台灯" not in dedup_titles

            # 2 条置顶规则 + 15 条普通规则 -> 总数严控 MAX_STORE_RULES(12) 且 2 条置顶 100% 存活
            r_pin1 = mem_svc.add_rule("所有主图禁用暖黄滤镜", rule_type="visual", source="manual", pinned=True)
            r_pin2 = mem_svc.add_rule("短视频保持缓推稳镜", rule_type="video", source="manual", pinned=True)
            for idx in range(15):
                mem_svc.add_rule(f"通用经验规则编号{idx:02d}", rule_type="visual", source="auto_distill", pinned=False)

            ov = mem_svc.get_memory_overview()
            assert ov["rule_count"] <= MAX_STORE_RULES
            rule_ids = {r["rule_id"] for r in ov["rules"]}
            assert r_pin1["rule_id"] in rule_ids
            assert r_pin2["rule_id"] in rule_ids

            # 注入上下文必须 <= MAX_INJECT_CHARS (700)
            ctx_text, applied_ids = mem_svc.build_prompt_context("sourcing")
            assert len(ctx_text) <= MAX_INJECT_CHARS
            assert len(applied_ids) >= 1

            # 验证 discover_trending_products 自动去重过滤已存在爆品，保留新款
            fake_llm_candidates = {
                "items": [
                    {
                        "title": "磁吸悬浮大理石台灯",
                        "trend_reason": "重复商品应该被过滤",
                        "estimated_cost_usd": 12.0,
                        "visual_brief": {"product_form": "悬浮灯", "materials": "大理石"},
                    },
                    {
                        "title": "黄铜便携手动意式浓缩咖啡壶",
                        "trend_reason": "未建档高毛利新品",
                        "estimated_cost_usd": 14.5,
                        "visual_brief": {
                            "product_form": "cylindrical brass espresso press",
                            "materials": "brushed brass & matte black steel",
                            "color_palette": "warm brass and charcoal",
                            "scene_style": "clean stone counter studio lighting",
                            "motion_cue": "slow steam rising and handle press",
                        },
                    },
                ]
            }
            with patch("ecom_core.pipeline.call_llm_json", return_value=(fake_llm_candidates, CostItem(stage="discover", provider="mock", model="deepseek", is_mock=True))):
                res = pipeline_mod.discover_trending_products(niche="户外与家居", count=2, include_meta=True, use_store_memory=True)
            titles = [c["title"] for c in res["items"]]
            assert "磁吸悬浮大理石台灯" not in titles
            assert "黄铜便携手动意式浓缩咖啡壶" in titles
        finally:
            _restore_env(prev)


def test_master_anchor_img2img_series_and_video_brain() -> None:
    """2. 验证图 #1 定母版 + 图 #2~N 传图 #1 走 img2img_series + 节点 3 结合上下文精修视频词。"""
    prev = _with_isolated_env()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "series_test.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "media")
        os.environ["ECOM_TEST_FLOW_PATH"] = str(Path(__file__).resolve().parent.parent / "flows" / "ecom_full_pipeline.json")
        set_offline_demo_mode(False)
        try:
            ctx = pipeline_mod.run_sourcing_step(
                "北欧哑光陶瓷香薰机",
                estimated_cost_usd=10.0,
                prefilled_candidate={
                    "title": "北欧哑光陶瓷香薰机",
                    "reason": "桌面香薰高毛利选品",
                    "estimated_cost_usd": 10.0,
                    "selling_points": ["哑光素烧陶瓷外壳", "微米级冷雾静音加湿", "Type-C 长续航"],
                    "visual_brief": {
                        "product_form": "dome matte ceramic aroma diffuser",
                        "materials": "unglazed matte stoneware ceramic",
                        "color_palette": "warm ivory and sand beige",
                        "scene_style": "minimalist oak tabletop morning light",
                        "motion_cue": "delicate fine mist rising gently",
                    },
                },
            )
            assert ctx.workflow_memory.visual_brief.product_form == "dome matte ceramic aroma diffuser"
            assert len(ctx.workflow_memory.handoff_notes) >= 1

            captured_img_calls: list[dict[str, Any]] = []
            orig_gen_imgs = pipeline_mod.generate_product_images

            def _spy_gen_imgs(c, prompt, count=2, progress_cb=None, reference_image_path=None):
                captured_img_calls.append({"count": count, "ref": reference_image_path, "prompt": prompt})
                return orig_gen_imgs(c, prompt, count=count, progress_cb=progress_cb, reference_image_path=reference_image_path)

            with patch("ecom_core.pipeline.generate_product_images", side_effect=_spy_gen_imgs):
                ctx = pipeline_mod.run_creative_step(ctx, image_count=2, consistent_series_from_first_image=True)

            # 必须串行拆分为图 #1（无参考，定母版）和图 #2（自动携带图 #1 本地路径做同款换视角）
            assert len(captured_img_calls) == 2
            assert captured_img_calls[0]["count"] == 1 and not captured_img_calls[0]["ref"]
            assert captured_img_calls[1]["count"] == 1 and captured_img_calls[1]["ref"]

            imgs = [a for a in ctx.generated_assets if a.asset_type == "image"]
            assert len(imgs) == 2
            assert imgs[0].generation_mode == "t2i_anchor"
            assert imgs[1].generation_mode == "img2img_series"
            assert ctx.workflow_memory.anchor_image_asset_id == imgs[0].asset_id
            assert captured_img_calls[1]["ref"] == imgs[0].local_path
            img_costs = [c for c in ctx.costs if c.stage == "image"]
            assert len(img_costs) == 1, "母版与同款套图应合并为单条 image CostItem"

            # 节点 3 结合 L1 视觉身份证、Listing 与审稿约束精修英文运镜词，且默认锁图 #1 为首帧
            ctx.workflow_memory.review_constraints.append("保持底部石材底座纹理不变")
            refined_vp = pipeline_mod.refine_video_prompt_from_context(ctx, anchor_asset_id=imgs[0].asset_id)
            assert "dome matte ceramic aroma diffuser" in refined_vp or len(refined_vp) > 20

            captured_vid_calls: list[dict[str, Any]] = []

            def _spy_gen_vid(
                c,
                prompt,
                progress_cb=None,
                video_size=None,
                video_ratio=None,
                source_image_path=None,
                source_asset_id="",
                source_image_url="",
                use_first_frame=True,
            ):
                captured_vid_calls.append(
                    {
                        "prompt": prompt,
                        "source_image_path": source_image_path,
                        "source_asset_id": source_asset_id,
                        "use_first_frame": use_first_frame,
                    }
                )
                asset = GeneratedAsset(
                    asset_id="vid_mock_i2v_01",
                    asset_type="video",
                    local_path="",
                    preview_url="/media/mock_i2v.mp4",
                    prompt_used=prompt,
                    model_used="MiniMax-H3",
                    source_asset_id=source_asset_id,
                    source_image_url=source_image_url,
                    generation_mode="i2v_first_frame" if (use_first_frame and source_image_path) else "t2v",
                )
                return asset, CostItem(stage="video", provider="mock-video", model="MiniMax-H3", is_mock=True)

            with patch("ecom_core.pipeline.generate_product_video", side_effect=_spy_gen_vid):
                ctx = pipeline_mod.run_video_step(ctx, force=True, refine_prompt_with_brain=True)

            assert len(captured_vid_calls) == 1
            assert captured_vid_calls[0]["source_image_path"] == imgs[0].local_path
            assert captured_vid_calls[0]["source_asset_id"] == imgs[0].asset_id
            assert captured_vid_calls[0]["use_first_frame"] is True
            assert captured_vid_calls[0]["prompt"] == ctx.sourcing.video_prompt
            vids = [a for a in ctx.generated_assets if a.asset_type == "video"]
            assert len(vids) == 1
            assert vids[0].generation_mode == "i2v_first_frame"
            assert vids[0].source_asset_id == imgs[0].asset_id
            assert any(n.node == "video" for n in ctx.workflow_memory.handoff_notes)
        finally:
            _restore_env(prev)


def test_autopilot_rework_memory_accumulation_and_api_ui_contracts() -> None:
    """3. 验证 5 节点 DAG 交接链、多轮打回累计约束防遗忘、记忆 REST 接口与前端契约防回潮。"""
    prev = _with_isolated_env()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "e2e_mem.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "media")
        os.environ["ECOM_TEST_FLOW_PATH"] = str(Path(__file__).resolve().parent.parent / "flows" / "ecom_full_pipeline.json")
        set_offline_demo_mode(False)

        client = TestClient(app)
        try:
            # 记忆 API 增删置顶与提炼清空校验
            assert client.post("/api/memory/rules", json={"content": "   ", "rule_type": "visual"}).status_code == 400
            r_add = client.post(
                "/api/memory/rules",
                json={"content": "严禁画面出现悬浮文字水印", "rule_type": "visual", "pinned": True},
            )
            assert r_add.status_code == 200, r_add.text
            rule_id = r_add.json()["rule"]["rule_id"]
            assert r_add.json()["overview"]["rule_count"] >= 1

            r_pin = client.post(f"/api/memory/rules/{rule_id}/pin", json={"pinned": False})
            assert r_pin.status_code == 200 and r_pin.json()["rule"]["pinned"] is False
            r_pin_back = client.post(f"/api/memory/rules/{rule_id}/pin", json={"pinned": True})
            assert r_pin_back.status_code == 200 and r_pin_back.json()["rule"]["pinned"] is True

            # 跑一次完整 5 节点 Langflow Autopilot
            r_auto = client.post(
                "/api/jobs/autopilot",
                json={
                    "niche": "桌面美学照明",
                    "count": 1,
                    "image_count": 2,
                    "video_policy": "768P",
                    "budget_limit_cny": 1.0,
                    "auto_localize": True,
                },
            )
            assert r_auto.status_code == 200, r_auto.text
            done = _wait_job(client, r_auto.json()["job_id"])
            assert done["status"] == "completed", done
            pid = done["product_ids"][0]

            prod = next(p for p in client.get("/api/products").json() if p["product_id"] == pid)
            wf_mem = prod["workflow_memory"]
            assert wf_mem["anchor_image_asset_id"]
            assert len(wf_mem["handoff_notes"]) >= 3
            nodes_seen = {n["node"] for n in wf_mem["handoff_notes"]}
            assert {"sourcing", "creative", "video"}.issubset(nodes_seen)

            # 连续两轮打回返工：验证第 2 轮不遗忘第 1 轮约束
            r_rw1 = client.post(
                f"/api/jobs/products/{pid}/rework",
                json={"feedback_text": "主图桌面改为深色胡桃木纹理", "targets": ["image"]},
            )
            assert r_rw1.status_code == 200
            assert _wait_job(client, r_rw1.json()["job_id"])["status"] == "completed"

            r_rw2 = client.post(
                f"/api/jobs/products/{pid}/rework",
                json={"feedback_text": "视频中增加底部柔和暖光照射", "targets": ["video"]},
            )
            assert r_rw2.status_code == 200
            assert _wait_job(client, r_rw2.json()["job_id"])["status"] == "completed"

            prod2 = next(p for p in client.get("/api/products").json() if p["product_id"] == pid)
            constraints = prod2["workflow_memory"]["review_constraints"]
            assert any("深色胡桃木" in c for c in constraints)
            assert any("柔和暖光" in c for c in constraints)

            # L2 提炼 & 清空（默认保留置顶规则） & 删除规则
            assert client.post("/api/memory/distill").status_code == 200
            r_clr = client.post("/api/memory/clear", json={"include_pinned": False})
            assert r_clr.status_code == 200
            mem_now = client.get("/api/memory").json()
            assert any(r["rule_id"] == rule_id for r in mem_now["rules"])
            assert client.delete(f"/api/memory/rules/{rule_id}").status_code == 200

            # 前端静态契约与单一入口防回潮校验
            html = client.get("/").text
            css = client.get("/static/style.css").text
            js = "\n".join(
                client.get(f"/static/js/{m}.js").text
                for m in ("core", "overview", "sourcing", "growth", "fulfillment", "erp", "system")
            )
            combined = f"{html}\n{css}\n{js}"
            for marker in [
                "sysMemoryWrap",
                "AI 店群记忆",
                "工作流上下文交接链",
                "addStoreMemoryRule",
                "母版",
                "同款",
                "执行观测",
                "STAGE_ORDER",
            ]:
                assert marker in combined, f"前端缺少预期记忆标记: {marker}"
            assert combined.count("loadAll(true)") == 1
            assert combined.count("goPage('create')") == 1
            assert combined.count("goPage('system')") == 1
            assert "进入审核台" not in combined
            for bad in ["📊", "✨", "✅", "⚙️", "🧩", "🔄", "🎬"]:
                assert bad not in combined, f"检测到禁用 Emoji: {bad}"

            print("WORKFLOW_MEMORY_CONTEXT_ALL_OK:", pid)
        finally:
            _restore_env(prev)


if __name__ == "__main__":
    test_store_memory_dedup_eviction_and_prompt_cap()
    test_master_anchor_img2img_series_and_video_brain()
    test_autopilot_rework_memory_accumulation_and_api_ui_contracts()
