"""专项验证：生视频首帧锚定（I2V）、Token01 素材上传、返工智能路由、DAG 透传与前端首帧选择器契约。"""

import json
import os
from pathlib import Path
import tempfile
import time

from fastapi.testclient import TestClient
from PIL import Image

from ecom_core.config import set_offline_demo_mode
import ecom_core.model_gateway as gw_mod
from ecom_core.models import CostItem, GeneratedAsset, ProductContext, SourcingReport
import ecom_core.pipeline as pipeline_mod
from ecom_core.workflow_runner import run_workflow_dag


def _make_png(path: Path, color: tuple[int, int, int] = (210, 195, 175)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (200, 200), color=color)
    im.save(path, format="PNG")
    return path


def test_video_payload_and_i2v_prompt_contract() -> None:
    """1. 校验 T2V 兼容性与 I2V first_frame_url 互斥、adaptive 比例规则、保真前缀仅作用于发包载荷。"""
    t2v = gw_mod._build_video_payload("cat on windowsill", "MiniMax-H3", "768P", "16:9")
    assert t2v == {
        "model": "MiniMax-H3",
        "prompt": "cat on windowsill",
        "size": "768P",
        "duration": 5,
        "metadata": {"parameters": {"ratio": "16:9"}},
    }

    i2v_adaptive = gw_mod._build_video_payload(
        "slow push-in",
        "MiniMax-H3",
        "2K",
        "adaptive",
        first_frame_url="https://files.example.com/lamp.png?sig=1",
    )
    assert i2v_adaptive["first_frame_url"] == "https://files.example.com/lamp.png?sig=1"
    assert "image" not in i2v_adaptive and "reference_images" not in i2v_adaptive
    assert "metadata" not in i2v_adaptive

    i2v_explicit = gw_mod._build_video_payload(
        "slow push-in",
        "MiniMax-H3",
        "768P",
        "9:16",
        first_frame_url="https://files.example.com/lamp.png?sig=1",
    )
    assert i2v_explicit["metadata"] == {"parameters": {"ratio": "9:16"}}

    wrapped = gw_mod._build_i2v_motion_prompt("慢速推进环绕大理石台灯")
    assert "严格保持首帧" in wrapped
    assert gw_mod._build_i2v_motion_prompt(wrapped) == wrapped
    compat_wrapped = "Keep the exact product from the first frame: slow push-in"
    assert gw_mod._build_i2v_motion_prompt(compat_wrapped) == compat_wrapped


def test_upload_media_gateway_fallback_and_cache() -> None:
    """2. 校验优先走 files.token01.net、失败回退主站、multipart 自动边界与 12h 缓存复用。"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        img_path = _make_png(Path(tmpdir) / "lamp_first.png")
        gw_mod._VIDEO_MEDIA_UPLOAD_CACHE.clear()
        calls: list[dict] = []

        class _Resp:
            def __init__(self, status_code: int, body: dict):
                self.status_code = status_code
                self._body = body
                self.content = json.dumps(body).encode("utf-8")
                self.text = json.dumps(body)

            def json(self):
                return self._body

        orig_post = gw_mod.httpx.post

        def _fake_post(url, headers=None, files=None, timeout=45):
            calls.append({"url": url, "headers": dict(headers or {}), "has_file": "file" in (files or {})})
            if "files.token01.net" in url:
                return _Resp(502, {"error": {"message": "edge busy"}})
            return _Resp(200, {"url": "https://cdn.example.com/first.png?x-oss-signature=OK"})

        gw_mod.httpx.post = _fake_post
        try:
            url1 = gw_mod.upload_media_to_video_gateway(img_path)
            url2 = gw_mod.upload_media_to_video_gateway(img_path)
            assert url1 == "https://cdn.example.com/first.png?x-oss-signature=OK"
            assert url2 == url1
            assert len(calls) == 2
            assert calls[0]["url"] == "https://files.token01.net/v1/uploads/media"
            assert calls[1]["url"].endswith("/uploads/media")
            assert "Content-Type" not in calls[1]["headers"]
            assert calls[1]["has_file"] is True
        finally:
            gw_mod.httpx.post = orig_post
            gw_mod._VIDEO_MEDIA_UPLOAD_CACHE.clear()


def test_anchor_selection_priority_and_rework_consistency() -> None:
    """3/5. 校验锚点主图优先级，及『视频与图片不一致』打回精准只重拍视频且不污染中文运镜词。"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        img1 = _make_png(tmp / "img1.png", (180, 170, 160))
        img2 = _make_png(tmp / "img2.png", (120, 140, 160))
        ref_img = _make_png(tmp / "ref.png", (90, 90, 90))

        ctx = ProductContext(
            product_id="prod_i2v_1",
            run_id="run_i2v",
            raw_title="磁吸悬浮大理石台灯",
            sourcing=SourcingReport(
                video_prompt="5秒电影感慢速推进并环绕大理石磁吸悬浮台灯，柔和暖光掠过石纹表面，无文字无畸变",
            ),
            generated_assets=[
                GeneratedAsset(
                    asset_id="img_unadopted",
                    asset_type="image",
                    local_path=str(img1),
                    preview_url="/media/prod_i2v_1/img1.png",
                    adopted=False,
                ),
                GeneratedAsset(
                    asset_id="img_adopted",
                    asset_type="image",
                    local_path=str(img2),
                    preview_url="/media/prod_i2v_1/img2.png",
                    adopted=True,
                ),
            ],
        )

        # 优先级检验：指定 ID > 已采纳 > 参考图最高
        p_def, aid_def, _ = pipeline_mod.select_anchor_image_for_video(ctx)
        assert p_def == str(img2.resolve()) and aid_def == "img_adopted"

        p_pref, aid_pref, _ = pipeline_mod.select_anchor_image_for_video(ctx, preferred_asset_id="img_unadopted")
        assert p_pref == str(img1.resolve()) and aid_pref == "img_unadopted"

        p_ref, aid_ref, _ = pipeline_mod.select_anchor_image_for_video(ctx, reference_image_path=str(ref_img))
        assert p_ref == str(ref_img.resolve()) and aid_ref == ""

        # 打回意图识别：『视频中的商品和生成的图片不是一个东西』必须仅路由到 video，绝不重绘已采纳主图
        targets, reason = pipeline_mod.route_rework_intent("视频中的商品和生成的图片不是一个东西")
        assert targets == ["video"], (targets, reason)

        prev_force = os.environ.get("ECOM_FORCE_MOCK")
        prev_db = os.environ.get("ECOM_TEST_DB_PATH")
        prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "rw.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "media")

        captured: list[dict] = []
        orig_gen_vid = pipeline_mod.generate_product_video

        def _fake_gen_vid(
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
            captured.append(
                {
                    "prompt": prompt,
                    "source_image_path": source_image_path,
                    "source_asset_id": source_asset_id,
                    "use_first_frame": use_first_frame,
                }
            )
            fake_vid = tmp / "media" / c.product_id / "vid_rw.mp4"
            fake_vid.parent.mkdir(parents=True, exist_ok=True)
            fake_vid.write_bytes(b"mp4")
            return (
                GeneratedAsset(
                    asset_id="vid_rw",
                    asset_type="video",
                    local_path=str(fake_vid),
                    preview_url=f"/media/{c.product_id}/vid_rw.mp4",
                    prompt_used=prompt,
                    adopted=True,
                    model_used="MiniMax-H3",
                    source_asset_id=source_asset_id,
                    source_image_url=source_image_url,
                    generation_mode="i2v_first_frame" if source_image_path else "t2v",
                ),
                CostItem(stage="video", provider="mock", model="MiniMax-H3", is_mock=True),
            )

        pipeline_mod.generate_product_video = _fake_gen_vid
        try:
            out_ctx = pipeline_mod.run_rework_step(ctx, feedback_text="视频中的商品和生成的图片不是一个东西")
            assert len(captured) == 1
            assert captured[0]["source_image_path"] == str(img2.resolve())
            assert captured[0]["source_asset_id"] == "img_adopted"
            assert captured[0]["use_first_frame"] is True
            assert "Reviewer refinement" not in captured[0]["prompt"]
            assert "Additional adjustment" not in captured[0]["prompt"]
            assert "Keep earlier constraints" not in captured[0]["prompt"]
            assert "不是一个东西" not in captured[0]["prompt"]
            assert any("\u4e00" <= ch <= "\u9fff" for ch in captured[0]["prompt"])
            assert len([a for a in out_ctx.generated_assets if a.asset_type == "image"]) == 2
            vid_assets = [a for a in out_ctx.generated_assets if a.asset_type == "video"]
            assert vid_assets[-1].generation_mode == "i2v_first_frame"
            assert vid_assets[-1].source_asset_id == "img_adopted"
        finally:
            pipeline_mod.generate_product_video = orig_gen_vid
            for k, v in (
                ("ECOM_FORCE_MOCK", prev_force),
                ("ECOM_TEST_DB_PATH", prev_db),
                ("ECOM_TEST_MEDIA_DIR", prev_media),
            ):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def test_dag_pipeline_and_api_i2v_end_to_end() -> None:
    """4/6. 验证 5 节点 Langflow DAG 自动把节点 2 主图传入节点 3 首帧，及 API/前端契约。"""
    from ops_dashboard.app import app

    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")
    prev_flow = os.environ.get("ECOM_TEST_FLOW_PATH")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        flow_json = Path(__file__).resolve().parent.parent / "flows" / "ecom_full_pipeline.json"
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "dag_i2v.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "dag_media")
        os.environ["ECOM_TEST_FLOW_PATH"] = str(flow_json)
        set_offline_demo_mode(False)

        dag_calls: list[dict] = []
        orig_gen_vid = pipeline_mod.generate_product_video

        def _fake_gen_vid(
            ctx,
            prompt,
            progress_cb=None,
            video_size=None,
            video_ratio=None,
            source_image_path=None,
            source_asset_id="",
            source_image_url="",
            use_first_frame=True,
        ):
            dag_calls.append(
                {
                    "product_id": ctx.product_id,
                    "source_image_path": source_image_path,
                    "source_asset_id": source_asset_id,
                    "use_first_frame": use_first_frame,
                }
            )
            fake_mp4 = tmp / "dag_media" / ctx.product_id / "vid_i2v.mp4"
            fake_mp4.parent.mkdir(parents=True, exist_ok=True)
            fake_mp4.write_bytes(b"mp4")
            return (
                GeneratedAsset(
                    asset_id="vid_i2v",
                    asset_type="video",
                    local_path=str(fake_mp4),
                    preview_url=f"/media/{ctx.product_id}/vid_i2v.mp4",
                    prompt_used=prompt,
                    adopted=True,
                    model_used="MiniMax-H3",
                    source_asset_id=source_asset_id,
                    source_image_url=source_image_url,
                    generation_mode="i2v_first_frame" if source_image_path else "t2v",
                ),
                CostItem(stage="video", provider="mock-video", model="MiniMax-H3", is_mock=True),
            )

        pipeline_mod.generate_product_video = _fake_gen_vid
        try:
            dag_res = run_workflow_dag(
                tweaks_by_component={
                    "EcomSourcingComponent": {"auto_discover": False, "source_input": "磁吸大理石悬浮台灯"},
                    "EcomCreativeComponent": {"image_count": 2, "auto_localize": False},
                    "EcomVideoComponent": {"video_policy": "768P", "budget_limit_cny": 0.50},
                    "EcomReviewReworkComponent": {"review_action": "wait_for_review"},
                    "EcomShopifyPublishComponent": {"publish_immediately": False, "require_review_approval": True},
                }
            )
            final_ctx = dag_res["final_context_data"]
            assert len(dag_calls) == 1
            img_assets = [a for a in final_ctx["generated_assets"] if a["asset_type"] == "image"]
            assert len(img_assets) == 2
            assert dag_calls[0]["use_first_frame"] is True
            assert dag_calls[0]["source_asset_id"] == img_assets[0]["asset_id"]
            assert Path(dag_calls[0]["source_image_path"]).resolve() == Path(img_assets[0]["local_path"]).resolve()

            # 验证通过 HTTP /api/jobs/products/{pid}/video 指定第 2 张主图锁定首帧
            client = TestClient(app)
            pid = final_ctx["product_id"]
            second_aid = img_assets[1]["asset_id"]
            r_job = client.post(
                f"/api/jobs/products/{pid}/video",
                json={
                    "prompt": "Slow orbit around lamp",
                    "ratio": "adaptive",
                    "size": "768P",
                    "source_image_asset_id": second_aid,
                    "use_first_frame": True,
                },
            )
            assert r_job.status_code == 200, r_job.text
            jid = r_job.json()["job_id"]
            for _ in range(50):
                st = client.get(f"/api/jobs/{jid}").json()
                if st.get("status") in {"completed", "failed"}:
                    break
                time.sleep(0.05)
            assert st["status"] == "completed", st
            assert dag_calls[-1]["source_asset_id"] == second_aid
            assert Path(dag_calls[-1]["source_image_path"]).resolve() == Path(img_assets[1]["local_path"]).resolve()

            # 前端静态契约与单一入口守卫
            js_bundle = "\n".join(
                client.get(f"/static/js/{m}.js").text
                for m in ("core", "overview", "sourcing", "growth", "fulfillment", "erp", "system")
            )
            combined = f"{client.get('/').text}\n{client.get('/static/style.css').text}\n{js_bundle}"
            for marker in ("animateFromImage", "selectVideoSourceAsset", "vframe-bar", "vframe-chip", "跟随首帧"):
                assert marker in combined, f"Missing marker {marker}"
            assert combined.count("loadAll(true)") == 1
            assert combined.count("goPage('create')") == 1
            assert combined.count("goPage('system')") == 1
            print("VIDEO_I2V_CONSISTENCY_OK:", pid, second_aid)
        finally:
            pipeline_mod.generate_product_video = orig_gen_vid
            for k, v in (
                ("ECOM_FORCE_MOCK", prev_force),
                ("ECOM_TEST_DB_PATH", prev_db),
                ("ECOM_TEST_MEDIA_DIR", prev_media),
                ("ECOM_TEST_FLOW_PATH", prev_flow),
            ):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def test_chinese_native_prompts_end_to_end() -> None:
    """5. 校验选品/发现/一键生成/套图/参考图微调/导演精修/打回返工全链路均使用纯净中文提示词。"""
    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")

    forbidden = (
        "Editorial",
        "High-end commercial",
        "Additional adjustment",
        "Reviewer refinement",
        "Keep earlier constraints",
        "[Img2Img Ref]",
        "adhere strictly",
        "store style guideline",
        "Smooth cinematic",
    )

    def _assert_clean_zh(text: str, label: str) -> None:
        assert text and any("\u4e00" <= ch <= "\u9fff" for ch in text), f"{label} 应包含简体中文: {text}"
        for bad in forbidden:
            assert bad not in text, f"{label} 不应含英文模板/脏串 {bad}: {text}"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "zh_prompts.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "zh_media")
        set_offline_demo_mode(False)
        try:
            # 1) 爆品发掘 & 一键提示词建议
            discovered = pipeline_mod.discover_trending_products("桌面美学好物", count=3, use_store_memory=False)
            assert len(discovered) == 3
            for idx, item in enumerate(discovered):
                _assert_clean_zh(item["image_prompt"], f"discover[{idx}].image_prompt")
                _assert_clean_zh(item["video_prompt"], f"discover[{idx}].video_prompt")
                vb = item.get("visual_brief") or {}
                _assert_clean_zh(vb.get("materials", ""), f"discover[{idx}].visual_brief.materials")

            suggested = pipeline_mod.suggest_media_prompts("极简黑胡桃木氛围台灯")
            _assert_clean_zh(suggested["image_prompt"], "suggest.image_prompt")
            _assert_clean_zh(suggested["video_prompt"], "suggest.video_prompt")

            # 2) 选品 -> 创意套图 -> 参考图重绘 -> 导演精修 -> 打回返工
            ctx = pipeline_mod.run_sourcing_step("极简黑胡桃木氛围台灯", estimated_cost_usd=10.0, use_store_memory=False)
            _assert_clean_zh(ctx.sourcing.image_prompt, "sourcing.image_prompt")
            _assert_clean_zh(ctx.sourcing.video_prompt, "sourcing.video_prompt")
            _assert_clean_zh(ctx.workflow_memory.visual_brief.materials, "sourcing.visual_brief.materials")

            ctx = pipeline_mod.run_creative_step(ctx, image_count=2, consistent_series_from_first_image=True, use_store_memory=False)
            imgs = [a for a in ctx.generated_assets if a.asset_type == "image"]
            assert len(imgs) == 2
            for idx, img in enumerate(imgs):
                _assert_clean_zh(img.prompt_used, f"creative.img[{idx}]")

            ref_file = _make_png(tmp / "zh_media" / "refs" / "ref_desk.png")
            ctx = pipeline_mod.run_redraw_step(ctx, feedback_prompt="北欧浅橡木桌面柔和晨光", mode="append", count=1)
            _assert_clean_zh(ctx.generated_assets[-1].prompt_used, "redraw.append")
            assert "补充调整：" in ctx.generated_assets[-1].prompt_used

            ctx = pipeline_mod.run_redraw_step(ctx, feedback_prompt="", mode="direct", count=1, reference_image_path=str(ref_file))
            _assert_clean_zh(ctx.generated_assets[-1].prompt_used, "redraw.ref_empty")

            refined_vp = pipeline_mod.refine_video_prompt_from_context(ctx, anchor_asset_id=imgs[0].asset_id, use_store_memory=False)
            _assert_clean_zh(refined_vp, "refine_video_prompt")

            ctx = pipeline_mod.run_rework_step(
                ctx,
                feedback_text="主图背景改浅色大理石",
                reference_image_url="/media/refs/ref_desk.png",
                explicit_targets=["image"],
            )
            _assert_clean_zh(ctx.generated_assets[-1].prompt_used, "rework.image_with_ref")
            assert "保持参考图中的商品主体造型" in ctx.generated_assets[-1].prompt_used

            ctx = pipeline_mod.run_rework_step(
                ctx,
                feedback_text="增加桌面绿植虚化层次",
                explicit_targets=["image"],
            )
            _assert_clean_zh(ctx.generated_assets[-1].prompt_used, "rework.image_multi_round")
            assert "同时保留此前约束：" in ctx.generated_assets[-1].prompt_used
        finally:
            for k, v in (
                ("ECOM_FORCE_MOCK", prev_force),
                ("ECOM_TEST_DB_PATH", prev_db),
                ("ECOM_TEST_MEDIA_DIR", prev_media),
            ):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    test_video_payload_and_i2v_prompt_contract()
    test_upload_media_gateway_fallback_and_cache()
    test_anchor_selection_priority_and_rework_consistency()
    test_dag_pipeline_and_api_i2v_end_to_end()
    test_chinese_native_prompts_end_to_end()
