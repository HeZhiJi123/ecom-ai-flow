"""第 5 套 TDD 验证：AI 全自动联网选品可视化、大脑视频 ROI 决策、打回返工闭环与参考图以图生图。"""

import io
import os
from pathlib import Path
import tempfile
import time
from typing import Any
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from ecom_core.config import set_offline_demo_mode


def _make_png_bytes(color: tuple[int, int, int] = (230, 215, 195), size: tuple[int, int] = (128, 128)) -> bytes:
    """生成内存中标准 PNG 图像字节流。"""
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _wait_job(client: TestClient, job_id: str, timeout_sec: float = 12.0) -> dict[str, Any]:
    """轮询后台异步任务直到结束或超时。"""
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


def test_market_research_live_parse_and_fallback() -> None:
    """1. 校验联网 Bing RSS 解析为 live_web 与超时异常平滑降级为 offline_fallback。"""
    from ecom_core.market_research import search_market_trends

    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    os.environ["ECOM_FORCE_MOCK"] = "false"
    set_offline_demo_mode(False)

    bing_rss = """<?xml version="1.0" encoding="utf-8" ?>
    <rss version="2.0"><channel>
      <item>
        <title>Minimalist Walnut Magnetic Lamp Trending on TikTok Shop</title>
        <link>https://example.com/trends/magnetic-lamp</link>
        <description><![CDATA[High-margin <b>home decor</b> gadget growing 140% in Q4.]]></description>
      </item>
      <item>
        <title>Brass Travel Espresso Press Gift Guide</title>
        <link>https://example.com/trends/espresso-press</link>
        <description>Portable camp coffee gear favored in US &amp; EU storefronts.</description>
      </item>
    </channel></rss>"""

    class _FakeResp:
        def __init__(self, text: str, status_code: int = 200) -> None:
            self.text = text
            self.status_code = status_code

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=httpx.Request("GET", "https://www.bing.com"), response=None)

    try:
        with patch("httpx.Client.get", return_value=_FakeResp(bing_rss)):
            evidences, mode = search_market_trends(niche="桌面好物", limit=5)
        assert mode == "live_web"
        assert len(evidences) >= 2
        assert evidences[0].title == "Minimalist Walnut Magnetic Lamp Trending on TikTok Shop"
        assert evidences[0].url == "https://example.com/trends/magnetic-lamp"
        assert "<b>" not in evidences[0].snippet
        assert evidences[0].source == "bing_live"

        # 模拟全部网络超时 -> 必须平滑回退且标明 offline_fallback
        with patch("httpx.Client.get", side_effect=httpx.TimeoutException("timeout")):
            fb_evidences, fb_mode = search_market_trends(niche="桌面好物", limit=4)
        assert fb_mode == "offline_fallback"
        assert len(fb_evidences) >= 1
        assert fb_evidences[0].source == "offline_cache"
    finally:
        if prev_force is None:
            os.environ.pop("ECOM_FORCE_MOCK", None)
        else:
            os.environ["ECOM_FORCE_MOCK"] = prev_force


def test_competitor_url_scrape() -> None:
    """2. 校验竞品链接 OpenGraph 解析并附带 url_scrape 调研证据。"""
    from ecom_core.market_research import scrape_competitor_url

    html = """<!doctype html><html><head>
      <meta property="og:title" content="Nordic Stone Diffuser Minimalist" />
      <meta property="og:description" content="Handcrafted porous ceramic stone diffuser for quiet bedrooms." />
      <meta property="og:image" content="https://cdn.example.com/diffuser.jpg" />
      <meta property="product:price:amount" content="44.90" />
    </head><body></body></html>"""

    class _FakeHtmlResp:
        status_code = 200
        text = html

        def raise_for_status(self) -> None:
            return None

    with patch("httpx.Client.get", return_value=_FakeHtmlResp()):
        data = scrape_competitor_url("https://shop.example.com/products/nordic-diffuser")
    assert data["title"] == "Nordic Stone Diffuser Minimalist"
    assert "ceramic stone diffuser" in data["description"]
    assert data["price"] == 44.9
    assert data["images"] == ["https://cdn.example.com/diffuser.jpg"]
    assert data["evidence"].source == "url_scrape"
    assert data["evidence"].url == "https://shop.example.com/products/nordic-diffuser"


def test_video_roi_decision_and_budget_cap() -> None:
    """3. 校验视频 ROI 决策纯函数与单品预算硬上限截断规则。"""
    from ecom_core.market_research import decide_video_plan
    from ecom_core.models import SourcingReport

    high_roi = SourcingReport(score=92, estimated_cost_usd=10.0, suggested_price_usd=45.0, estimated_margin_pct=72.0)

    plan_2k = decide_video_plan(high_roi, video_policy="auto", budget_limit_cny=0.50)
    assert plan_2k.action == "generate"
    assert plan_2k.size == "2K"
    assert plan_2k.estimated_cost_cny == 0.2201
    assert plan_2k.budget_capped is False
    assert plan_2k.duration_sec == 5

    # 预算 0.15 元不足跑 2K (0.2201) -> 强制降档为 768P (0.09)
    plan_capped_768 = decide_video_plan(high_roi, video_policy="auto", budget_limit_cny=0.15)
    assert plan_capped_768.action == "generate"
    assert plan_capped_768.size == "768P"
    assert plan_capped_768.estimated_cost_cny == 0.09
    assert plan_capped_768.budget_capped is True
    assert "预算" in plan_capped_768.reason

    # 预算低于最低档 0.09 -> 强制跳过
    plan_capped_skip = decide_video_plan(high_roi, video_policy="auto", budget_limit_cny=0.05)
    assert plan_capped_skip.action == "skip"
    assert plan_capped_skip.estimated_cost_cny == 0.0
    assert plan_capped_skip.budget_capped is True

    # 显式跳过
    plan_skip = decide_video_plan(high_roi, video_policy="skip", budget_limit_cny=1.0)
    assert plan_skip.action == "skip"
    assert plan_skip.estimated_cost_cny == 0.0


def test_img2img_gateway_payload_and_mock() -> None:
    """5. 校验参考图以图生图载荷构造、视觉特征提示提取与 Mock 生图。"""
    from ecom_core.model_gateway import (
        _build_responses_img2img_payload,
        _extract_ref_style_hint,
        generate_product_images,
    )
    from ecom_core.models import ProductContext

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        ref_path = tmp / "ref_sample.png"
        png_bytes = _make_png_bytes(color=(210, 180, 140), size=(240, 160))
        ref_path.write_bytes(png_bytes)

        payload = _build_responses_img2img_payload("gpt-image-2.6-sunburst", "Keep warm wood", png_bytes)
        assert payload["model"] == "gpt-image-2.6-sunburst"
        content = payload["input"][0]["content"]
        assert content[0] == {"type": "input_text", "text": "Keep warm wood"}
        assert content[1]["type"] == "input_image"
        assert content[1]["image_url"].startswith("data:image/png;base64,")

        hint = _extract_ref_style_hint(ref_path)
        assert "240x160" in hint or "landscape" in hint

        prev_force = os.environ.get("ECOM_FORCE_MOCK")
        prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "media")
        try:
            ctx = ProductContext(product_id="prod_img2img_t", run_id="run_t", raw_title="Ceramic Cup")
            assets, cost = generate_product_images(
                ctx,
                "Minimalist cup studio shot",
                count=1,
                reference_image_path=str(ref_path),
            )
            assert len(assets) == 1
            assert Path(assets[0].local_path).exists()
            assert cost.is_mock is True
        finally:
            if prev_force is None:
                os.environ.pop("ECOM_FORCE_MOCK", None)
            else:
                os.environ["ECOM_FORCE_MOCK"] = prev_force
            if prev_media is None:
                os.environ.pop("ECOM_TEST_MEDIA_DIR", None)
            else:
                os.environ["ECOM_TEST_MEDIA_DIR"] = prev_media


def test_full_autopilot_rework_and_contracts() -> None:
    """4/6/7/8. 在完全隔离的临时库与媒体目录中验证参考图上传、全自动 5 节点画布 DAG 轨道、打回返工闭环与前端防回潮契约。"""
    from ops_dashboard.app import app

    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")
    prev_flow = os.environ.get("ECOM_TEST_FLOW_PATH")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "test_ecom.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "test_media")
        os.environ["ECOM_TEST_FLOW_PATH"] = str(Path(__file__).resolve().parent.parent / "flows" / "ecom_full_pipeline.json")
        set_offline_demo_mode(False)

        client = TestClient(app)
        try:
            # 4. 参考图上传接口：合法 PNG 成功 + 静态路径可读 + 非法内容/超大 400
            png_bytes = _make_png_bytes(color=(160, 190, 210), size=(160, 160))
            r_up = client.post(
                "/api/media/upload-ref",
                files={"file": ("ref.png", png_bytes, "image/png")},
            )
            assert r_up.status_code == 200, r_up.text
            up_data = r_up.json()
            assert up_data["reference_image_url"].startswith("/media/")
            assert up_data["width"] == 160 and up_data["height"] == 160
            assert Path(up_data["local_path"]).exists()
            assert client.get(up_data["reference_image_url"]).status_code == 200

            r_bad_type = client.post(
                "/api/media/upload-ref",
                files={"file": ("fake.png", b"not actually a png file", "image/png")},
            )
            assert r_bad_type.status_code == 400

            r_too_big = client.post(
                "/api/media/upload-ref",
                files={"file": ("huge.png", b"\x89PNG\r\n\x1a\n" + b"0" * (8 * 1024 * 1024 + 100), "image/png")},
            )
            assert r_too_big.status_code == 400

            # 6. POST /api/jobs/autopilot 由 Langflow 5 节点画布 DAG 真实驱动端到端
            r_auto = client.post(
                "/api/jobs/autopilot",
                json={
                    "niche": "家居香薰",
                    "count": 1,
                    "image_count": 2,
                    "video_policy": "auto",
                    "budget_limit_cny": 0.50,
                    "auto_localize": True,
                },
            )
            assert r_auto.status_code == 200, r_auto.text
            auto_job = r_auto.json()
            assert auto_job["job_type"] == "autopilot"
            assert auto_job["engine"] == "langflow_dag"
            assert len(auto_job["steps"]) == 5, auto_job["steps"]
            assert [s.get("component_type") for s in auto_job["steps"]] == [
                "EcomSourcing",
                "EcomCreative",
                "EcomVideo",
                "EcomReviewRework",
                "EcomShopifyPublish",
            ]

            done_auto = _wait_job(client, auto_job["job_id"])
            assert done_auto["status"] == "completed", done_auto
            assert all(s["status"] == "done" for s in done_auto["steps"]), done_auto["steps"]
            assert len(done_auto["events"]) >= 5
            assert len(done_auto["product_ids"]) == 1
            pid = done_auto["product_ids"][0]

            prods = client.get("/api/products").json()
            prod = next(p for p in prods if p["product_id"] == pid)
            assert prod["status"] == "pending_review"
            assert len(prod["sourcing"]["market_evidences"]) >= 1
            assert prod["sourcing"]["video_decision"] is not None
            assert "de" in prod["localized_listings"] and "ja" in prod["localized_listings"]
            orig_img_ids = [a["asset_id"] for a in prod["generated_assets"] if a["asset_type"] == "image"]
            assert len(orig_img_ids) == 2

            # 7. 打回返工闭环：空反馈 400 -> 文案定向返工 -> 参考图以图生图返工 -> 已上架禁止返工 400 -> 异常不卡死
            r_empty_rework = client.post(
                f"/api/jobs/products/{pid}/rework",
                json={"feedback_text": "   ", "reference_image_url": ""},
            )
            assert r_empty_rework.status_code == 400

            r_rw_copy = client.post(
                f"/api/jobs/products/{pid}/rework",
                json={"feedback_text": "卖点太虚，去掉夸张词并突出静音续航"},
            )
            assert r_rw_copy.status_code == 200, r_rw_copy.text
            done_rw_copy = _wait_job(client, r_rw_copy.json()["job_id"])
            assert done_rw_copy["status"] == "completed", done_rw_copy

            prod_after_copy = next(p for p in client.get("/api/products").json() if p["product_id"] == pid)
            assert prod_after_copy["status"] == "pending_review"
            assert len(prod_after_copy["rework_history"]) == 1
            assert prod_after_copy["rework_history"][0]["round_no"] == 1
            assert prod_after_copy["rework_history"][0]["routed_targets"] == ["copy"]

            # 仅传参考图或图文并茂 -> 自动路由必含 image，旧图 adopted=False，新图 adopted=True
            r_rw_img = client.post(
                f"/api/jobs/products/{pid}/rework",
                json={
                    "feedback_text": "按这张参考图构图重绘",
                    "reference_image_url": up_data["reference_image_url"],
                },
            )
            assert r_rw_img.status_code == 200, r_rw_img.text
            done_rw_img = _wait_job(client, r_rw_img.json()["job_id"])
            assert done_rw_img["status"] == "completed", done_rw_img

            prod_after_img = next(p for p in client.get("/api/products").json() if p["product_id"] == pid)
            assert prod_after_img["status"] == "pending_review"
            assert len(prod_after_img["rework_history"]) == 2
            assert "image" in prod_after_img["rework_history"][1]["routed_targets"]
            assert prod_after_img["rework_history"][1]["reference_image_url"] == up_data["reference_image_url"]
            img_assets = [a for a in prod_after_img["generated_assets"] if a["asset_type"] == "image"]
            assert len(img_assets) >= 3
            for old_id in orig_img_ids:
                old_obj = next(a for a in img_assets if a["asset_id"] == old_id)
                assert old_obj["adopted"] is False, "返工后旧图应标为未选对比"
            new_imgs = [a for a in img_assets if a["asset_id"] not in orig_img_ids]
            assert any(a["adopted"] is True for a in new_imgs)

            # 注入内部异常时，商品状态不能卡死在 reworking
            with patch("ecom_core.pipeline.run_redraw_step", side_effect=RuntimeError("模拟生图网关超时")):
                r_rw_err = client.post(
                    f"/api/jobs/products/{pid}/rework",
                    json={"feedback_text": "重绘主图背景", "targets": ["image"]},
                )
                assert r_rw_err.status_code == 200
                done_err = _wait_job(client, r_rw_err.json()["job_id"])
                assert done_err["status"] == "failed"

            prod_recovered = next(p for p in client.get("/api/products").json() if p["product_id"] == pid)
            assert prod_recovered["status"] == "pending_review"
            assert "模拟生图网关超时" in prod_recovered["human_error_message"]
            assert prod_recovered["rework_history"][-1]["status"] == "failed"

            # 清除合规拦截（如有）并确认主供应商后上架 -> 已上架后调 rework 必须 400
            client.post(
                f"/api/products/{pid}/review",
                json={
                    "title": "Nordic Matte Stone Aroma Diffuser",
                    "bullet_points": ["Silent mist output for peaceful sleep", "Handcrafted matte ceramic body"],
                },
            )
            sup_quotes = client.get(f"/api/products/{pid}/suppliers").json()["quotes"]
            assert client.post(
                f"/api/products/{pid}/suppliers/confirm",
                json={"quote_id": sup_quotes[0]["quote_id"], "role": "primary"},
            ).status_code == 200
            r_pub = client.post(
                f"/api/products/{pid}/publish",
                json={"publish_immediately": True, "channel": "self_hosted"},
            )
            assert r_pub.status_code == 200, r_pub.text
            r_rw_pub = client.post(
                f"/api/jobs/products/{pid}/rework",
                json={"feedback_text": "再改改主图"},
            )
            assert r_rw_pub.status_code == 400

            # 8. 前端静态契约与单一入口防回潮
            html = client.get("/").text
            css = client.get("/static/style.css").text
            js = "\n".join(client.get(f"/static/js/{m}.js").text for m in ("core", "overview", "sourcing", "growth", "fulfillment", "erp", "system"))
            combined = f"{html}\n{css}\n{js}"
            for marker in [
                "autopilotStage",
                "startAutopilot",
                "reworkModal",
                "openReworkModal",
                "submitRework",
                "/api/media/upload-ref",
                "reworking",
            ]:
                assert marker in combined, f"Missing frontend contract marker: {marker}"
            assert combined.count("loadAll(true)") == 1
            assert combined.count("goPage('create')") == 1
            assert combined.count("goPage('system')") == 1
            assert "进入审核台" not in combined
            for bad in ["📊", "✨", "✅", "⚙️", "🧩", "🔄", "🎬"]:
                assert bad not in combined, f"Unexpected emoji: {bad}"

            print("AUTOPILOT_REWORK_TDD_OK:", pid)
        finally:
            if prev_force is None:
                os.environ.pop("ECOM_FORCE_MOCK", None)
            else:
                os.environ["ECOM_FORCE_MOCK"] = prev_force
            if prev_db is None:
                os.environ.pop("ECOM_TEST_DB_PATH", None)
            else:
                os.environ["ECOM_TEST_DB_PATH"] = prev_db
            if prev_media is None:
                os.environ.pop("ECOM_TEST_MEDIA_DIR", None)
            else:
                os.environ["ECOM_TEST_MEDIA_DIR"] = prev_media
            if prev_flow is None:
                os.environ.pop("ECOM_TEST_FLOW_PATH", None)
            else:
                os.environ["ECOM_TEST_FLOW_PATH"] = prev_flow


if __name__ == "__main__":
    test_market_research_live_parse_and_fallback()
    test_competitor_url_scrape()
    test_video_roi_decision_and_budget_cap()
    test_img2img_gateway_payload_and_mock()
    test_full_autopilot_rework_and_contracts()
