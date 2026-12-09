"""第 10 套专项 TDD 验证：视频异步防丢失持久化、transferring 宽限期、原子返工与零费用云端取回。"""

import json
import os
from pathlib import Path
import tempfile
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from ecom_core.config import Settings, set_offline_demo_mode
from ecom_core.cost_tracker import EcomLedger
import ecom_core.model_gateway as gw_mod
from ecom_core.models import GeneratedAsset, ProductContext, ReworkRecord, SourcingReport, VideoDecision
import ecom_core.pipeline as pipeline_mod
from ops_dashboard.app import app


class _FakeResp:
    """轻量模拟 httpx.Response。"""

    def __init__(self, status_code: int = 200, body: dict[str, Any] | None = None, content: bytes = b"") -> None:
        self.status_code = status_code
        self._body = body or {}
        self.content = content if content else json.dumps(self._body).encode("utf-8")
        self.text = json.dumps(self._body, ensure_ascii=False)

    def json(self) -> dict[str, Any]:
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}: {self.text}")


def _save_env() -> dict[str, str | None]:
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


def _make_png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (96, 96), color=(215, 210, 200))
    im.save(path, format="PNG")
    return path


def test_video_parsers_percentage_and_delivery_status() -> None:
    """1. 验证字符串百分比进度('99%'/'100%')、delivery_status 与扩展 URL 字段解析。"""
    payload = {
        "code": "success",
        "data": {
            "task_id": "task_123",
            "status": "IN_PROGRESS",
            "delivery_status": "transferring",
            "progress": "99%",
            "fail_reason": "",
        },
    }
    st, prog, err = gw_mod._extract_video_status_and_progress(payload)
    assert st == "in_progress"
    assert prog == 99
    assert err == ""
    assert gw_mod._extract_video_delivery_status(payload) == "transferring"

    url_meta = {"status": "completed", "metadata": {"url": "https://cdn.example.com/m.mp4"}}
    assert gw_mod._extract_video_url(url_meta) == "https://cdn.example.com/m.mp4"

    url_content = {"status": "completed", "content": {"video_url": "https://cdn.example.com/c.mp4"}}
    assert gw_mod._extract_video_url(url_content) == "https://cdn.example.com/c.mp4"


def test_submit_persistence_and_transferring_grace_success() -> None:
    """2. 验证提交即回调持久化凭证 + transferring 触发自动宽限最终成功下载成品。"""
    prev = _save_env()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        os.environ["ECOM_FORCE_MOCK"] = "false"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "grace.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "media")
        set_offline_demo_mode(False)
        try:
            fake_cfg = Settings(
                mock_mode_raw="auto",
                mock_mode=False,
                video_api_key="sk_test_dummy_key_for_unit_test_only",
                video_base_url="https://token01.net/v1",
                video_model="MiniMax-H3",
                video_size="2K",
                video_poll_timeout_sec=4,
                video_transfer_grace_sec=9,
                ecom_db_path=str(tmp / "grace.db"),
                media_storage_dir=str(tmp / "media"),
            )
            ctx = ProductContext(product_id="prod_grace", run_id="run_grace", raw_title="磁吸悬浮灯")
            submitted_events: list[dict[str, Any]] = []
            poll_count = {"n": 0}

            def _fake_post(url, headers=None, json=None, timeout=60):
                return _FakeResp(200, {"code": "success", "data": {"task_id": "task_grace_01"}})

            def _fake_get(url, headers=None, timeout=15):
                if "cdn.example.com/grace.mp4" in url:
                    return _FakeResp(200, content=b"FAKE_MP4_GRACE_BYTES")
                poll_count["n"] += 1
                if poll_count["n"] <= 2:
                    return _FakeResp(
                        200,
                        {
                            "code": "success",
                            "data": {
                                "task_id": "task_grace_01",
                                "status": "IN_PROGRESS",
                                "delivery_status": "transferring",
                                "progress": "99%",
                                "fail_reason": "",
                            },
                        },
                    )
                return _FakeResp(
                    200,
                    {
                        "code": "success",
                        "data": {
                            "task_id": "task_grace_01",
                            "status": "SUCCESS",
                            "delivery_status": "ready",
                            "progress": "100%",
                            "result_url": "https://cdn.example.com/grace.mp4",
                        },
                    },
                )

            with (
                patch("ecom_core.model_gateway.get_settings", return_value=fake_cfg),
                patch("ecom_core.model_gateway.httpx.post", side_effect=_fake_post),
                patch("ecom_core.model_gateway.httpx.get", side_effect=_fake_get),
                patch("ecom_core.model_gateway.time.sleep", return_value=None),
            ):
                asset, cost = gw_mod.generate_product_video(
                    ctx,
                    prompt="slow push-in",
                    use_first_frame=False,
                    on_task_submitted=lambda m: submitted_events.append(m),
                )

            assert len(submitted_events) == 1
            assert submitted_events[0]["task_id"] == "task_grace_01"
            assert poll_count["n"] == 3, "超过基础 4s 超时后必须因 transferring 宽限延续至第 3 次成功拿片"
            assert asset is not None and asset.remote_task_id == "task_grace_01"
            assert Path(asset.local_path).read_bytes() == b"FAKE_MP4_GRACE_BYTES"
            assert cost.is_mock is False
        finally:
            _restore_env(prev)


def test_atomic_rework_pending_recovery_legacy_and_ui_contracts() -> None:
    """3/4/5. 验证超时异常不清空旧采纳资产、sync 接口零费用取回与历史遗留 task_id 恢复、前端契约。"""
    prev = _save_env()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "resilience.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "media")
        os.environ["ECOM_TEST_FLOW_PATH"] = str(Path(__file__).resolve().parent.parent / "flows" / "ecom_full_pipeline.json")
        set_offline_demo_mode(False)

        client = TestClient(app)
        try:
            ledger = EcomLedger()
            img_path = _make_png(tmp / "media" / "prod_atomic" / "anchor.png")
            old_vid_path = tmp / "media" / "prod_atomic" / "vid_old.mp4"
            old_vid_path.write_bytes(b"OLD_MP4")

            ctx = ProductContext(
                product_id="prod_atomic",
                run_id="run_atomic",
                raw_title="磁吸悬浮大理石台灯",
                status="pending_review",
                sourcing=SourcingReport(
                    score=92,
                    video_prompt="Slow cinematic push-in on marble lamp",
                    video_decision=VideoDecision(action="generate", size="2K", ratio="16:9"),
                ),
                generated_assets=[
                    GeneratedAsset(
                        asset_id="img_anchor_ok",
                        asset_type="image",
                        local_path=str(img_path),
                        preview_url="/media/prod_atomic/anchor.png",
                        adopted=True,
                        generation_mode="t2i_anchor",
                    ),
                    GeneratedAsset(
                        asset_id="vid_old",
                        asset_type="video",
                        local_path=str(old_vid_path),
                        preview_url="/media/prod_atomic/vid_old.mp4",
                        adopted=True,
                        generation_mode="t2v",
                    ),
                ],
            )
            ledger.save_product(ctx)

            # A. 模拟 generate_product_video 提交拿到了 task_id 但本地轮询窗口超时抛出 VideoTaskPendingError
            def _timeout_gen_vid(
                c,
                prompt,
                progress_cb=None,
                video_size=None,
                video_ratio=None,
                source_image_path=None,
                source_asset_id="",
                source_image_url="",
                use_first_frame=True,
                on_task_submitted=None,
            ):
                if on_task_submitted:
                    on_task_submitted(
                        {
                            "task_id": "task_pending_01",
                            "model_used": "MiniMax-H3",
                            "provider": "token01-minimax-h3",
                            "video_size": "2K",
                            "video_ratio": "",
                            "prompt_used": prompt,
                            "source_asset_id": source_asset_id,
                            "source_image_url": source_image_url,
                            "generation_mode": "i2v_first_frame",
                            "status": "submitted",
                            "delivery_status": "",
                            "progress": 5,
                        }
                    )
                raise gw_mod.VideoTaskPendingError(
                    task_id="task_pending_01",
                    model_name="MiniMax-H3",
                    status="transferring",
                    delivery_status="transferring",
                    progress=99,
                )

            raised_pending = False
            with patch("ecom_core.pipeline.generate_product_video", side_effect=_timeout_gen_vid):
                try:
                    pipeline_mod.run_rework_step(
                        ctx,
                        feedback_text="根据主图去生成视频，确保与主图商品一致",
                        explicit_targets=["video"],
                    )
                except gw_mod.VideoTaskPendingError:
                    raised_pending = True

            assert raised_pending is True
            saved = ledger.get_product("prod_atomic")
            assert saved is not None
            # 原子性：旧视频和主图必须保持 adopted=True，未被误清空！
            assert next(a for a in saved.generated_assets if a.asset_id == "img_anchor_ok").adopted is True
            assert next(a for a in saved.generated_assets if a.asset_id == "vid_old").adopted is True
            assert len(saved.pending_video_tasks) == 1
            assert saved.pending_video_tasks[0].task_id == "task_pending_01"
            assert saved.rework_history[-1].status == "running"
            assert "task_id=task_pending_01" in saved.human_error_message

            # B. 调用零费用同步接口取回云端成品 MP4 + 验证二次调用幂等
            with (
                patch(
                    "ecom_core.pipeline.query_video_task_remote",
                    return_value={
                        "task_id": "task_pending_01",
                        "status": "completed",
                        "delivery_status": "ready",
                        "progress": 100,
                        "video_url": "https://files.example.com/recovered.mp4",
                        "fail_reason": "",
                        "raw": {},
                    },
                ),
                patch(
                    "ecom_core.model_gateway.httpx.get",
                    return_value=_FakeResp(200, content=b"RECOVERED_MP4_2K_BYTES"),
                ),
            ):
                r_sync = client.post("/api/products/prod_atomic/sync-video-tasks", json={})
                assert r_sync.status_code == 200, r_sync.text
                sync_data = r_sync.json()
                assert sync_data["result"]["completed"] == 1
                assert len(sync_data["result"]["synced_asset_ids"]) == 1

                # 二次调 sync 必须严格幂等（checked == 0，不重复下载）
                r_sync_again = client.post("/api/products/prod_atomic/sync-video-tasks", json={})
                assert r_sync_again.status_code == 200
                assert r_sync_again.json()["result"]["checked"] == 0

            after_sync = ledger.get_product("prod_atomic")
            assert after_sync is not None
            assert after_sync.human_error_message == ""
            assert after_sync.rework_history[-1].status == "completed"
            assert next(a for a in after_sync.generated_assets if a.asset_id == "vid_old").adopted is False
            rec_vid = next(a for a in after_sync.generated_assets if a.remote_task_id == "task_pending_01")
            assert rec_vid.adopted is True
            assert rec_vid.source_asset_id == "img_anchor_ok"
            assert Path(rec_vid.local_path).read_bytes() == b"RECOVERED_MP4_2K_BYTES"

            # C. 验证仅留存历史报错文本（task_id=xxx）且 pending_video_tasks 为空的旧故障商品也能零费用自动补救
            legacy_ctx = ProductContext(
                product_id="prod_legacy",
                run_id="run_legacy",
                raw_title="历史超时商品",
                status="pending_review",
                human_error_message="返工失败：MiniMax-H3 生成超时或未返回视频链接（task_id=task_legacy_999）",
                sourcing=SourcingReport(video_prompt="Slow orbit around product"),
                rework_history=[
                    ReworkRecord(
                        round_no=1,
                        feedback_text="重新根据主图生视频",
                        routed_targets=["video"],
                        status="failed",
                    )
                ],
                generated_assets=[
                    GeneratedAsset(
                        asset_id="img_leg_1",
                        asset_type="image",
                        local_path=str(img_path),
                        preview_url="/media/prod_atomic/anchor.png",
                        adopted=True,
                    )
                ],
            )
            ledger.save_product(legacy_ctx)

            queried_tids: list[str] = []

            def _spy_query(tid: str) -> dict[str, Any]:
                queried_tids.append(tid)
                return {
                    "task_id": tid,
                    "status": "completed",
                    "delivery_status": "ready",
                    "progress": 100,
                    "video_url": "https://files.example.com/legacy.mp4",
                    "fail_reason": "",
                    "raw": {},
                }

            with (
                patch("ecom_core.pipeline.query_video_task_remote", side_effect=_spy_query),
                patch("ecom_core.model_gateway.httpx.get", return_value=_FakeResp(200, content=b"LEGACY_MP4_OK")),
            ):
                r_leg = client.post("/api/products/prod_legacy/sync-video-tasks")
                assert r_leg.status_code == 200, r_leg.text
                assert r_leg.json()["result"]["completed"] == 1

            assert queried_tids == ["task_legacy_999"]
            leg_after = ledger.get_product("prod_legacy")
            assert leg_after is not None
            assert leg_after.human_error_message == ""
            assert leg_after.rework_history[0].status == "completed"
            assert any(a.remote_task_id == "task_legacy_999" and a.adopted for a in leg_after.generated_assets)

            # D. 前端静态契约与单一入口防回潮校验
            combined = "\n".join(
                [
                    client.get("/").text,
                    client.get("/static/style.css").text,
                    *[
                        client.get(f"/static/js/{m}.js").text
                        for m in ("core", "overview", "sourcing", "growth", "fulfillment", "erp", "system")
                    ],
                ]
            )
            for marker in [
                "syncPendingVideoTasks",
                "/sync-video-tasks",
                "同步云端视频",
                "pending-video-box",
            ]:
                assert marker in combined, f"缺少视频异步恢复前端契约标记: {marker}"
            assert combined.count("loadAll(true)") == 1
            assert combined.count("goPage('create')") == 1
            assert combined.count("goPage('system')") == 1
            assert "进入审核台" not in combined
            for bad in ["📊", "✨", "✅", "⚙️", "🧩", "🔄", "🎬"]:
                assert bad not in combined, f"检测到禁用 Emoji: {bad}"

            print("VIDEO_ASYNC_RESILIENCE_ALL_OK")
        finally:
            _restore_env(prev)


if __name__ == "__main__":
    test_video_parsers_percentage_and_delivery_status()
    test_submit_persistence_and_transferring_grace_success()
    test_atomic_rework_pending_recovery_legacy_and_ui_contracts()
