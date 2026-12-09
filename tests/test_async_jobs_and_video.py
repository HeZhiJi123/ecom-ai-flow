"""验证 MiniMax-H3 请求载荷与双格式响应解析、异步进度任务队列与拆分后的静态前端资源。"""

import os
from pathlib import Path
import re
import subprocess
import time
from fastapi.testclient import TestClient

from ecom_core.config import get_settings
from ecom_core.model_gateway import (
    _build_video_payload,
    _extract_video_status_and_progress,
    _extract_video_url,
)
from ecom_core.models import CostItem
import ecom_core.pipeline as pipeline_mod
from ops_dashboard.app import app


def test_video_parsers() -> None:
    """校验 token01.net /video/generations 与 /videos 双端点解析能力。"""
    gen_done = {
        "code": "success",
        "data": {"status": "SUCCESS", "fail_reason": "", "result_url": "https://example.com/a.mp4"},
    }
    assert _extract_video_url(gen_done) == "https://example.com/a.mp4"

    vid_done = {
        "id": "task_1",
        "status": "completed",
        "progress": 100,
        "output": {"video_url": "https://example.com/b.mp4"},
    }
    assert _extract_video_url(vid_done) == "https://example.com/b.mp4"

    assert _extract_video_status_and_progress({"status": "in_progress", "progress": 42, "error": None}) == (
        "in_progress",
        42,
        "",
    )
    assert _extract_video_status_and_progress(
        {"code": "success", "data": {"status": "FAILURE", "fail_reason": "NSFW"}}
    ) == ("failure", None, "NSFW")

    cfg = get_settings()
    assert cfg.video_model == "MiniMax-H3"
    assert cfg.video_size == "768P"
    assert cfg.video_ratio == "16:9"

    payload = _build_video_payload(
        prompt="一只橘猫在洒满阳光的窗台上伸懒腰，镜头缓缓推近",
        model_name=cfg.video_model,
        video_size=cfg.video_size,
        video_ratio=cfg.video_ratio,
    )
    assert payload == {
        "model": "MiniMax-H3",
        "prompt": "一只橘猫在洒满阳光的窗台上伸懒腰，镜头缓缓推近",
        "size": "768P",
        "duration": 5,
        "metadata": {"parameters": {"ratio": "16:9"}},
    }


def _wait_job(client: TestClient, job_id: str) -> dict:
    """轮询等待指定后台任务完成。"""
    st: dict = {}
    for _ in range(80):
        st = client.get(f"/api/jobs/{job_id}").json()
        if st.get("status") in {"completed", "failed"}:
            return st
        time.sleep(0.1)
    return st


def test_async_jobs_and_ui() -> None:
    """在隔离模拟模式下验证自定义提示词全链路直通、异步进度队列与静态前端校验。"""
    prev = os.environ.get("ECOM_FORCE_MOCK")
    os.environ["ECOM_FORCE_MOCK"] = "true"
    client = TestClient(app)
    pid = ""
    try:
        sys_st = client.get("/api/system/status").json()
        assert sys_st.get("langflow_url", "").startswith("http://"), sys_st

        long_img_prompt = (
            "纯白无缝背景，静音宠物自动饮水机产品摄影，简约现代造型，白色与浅灰配色，"
            "水箱与饮水盘一体式设计，透明水位窗，无线水泵结构，纯白背景无杂物，"
            "柔和影棚布光，干净柔和投影，产品边缘锐利，质感清晰，居中构图，"
            "商业电商主图风格，8k，照片级真实，画面中不出现任何文字、水印、logo、人物，比例1:1"
        )
        j1 = client.post(
            "/api/jobs/pipeline",
            json={
                "source_input": "静音宠物自动饮水机",
                "estimated_cost_usd": 11.0,
                "image_count": 2,
                "generate_video": False,
                "custom_image_prompt": long_img_prompt,
            },
        ).json()
        st = _wait_job(client, j1["job_id"])
        assert st.get("status") == "completed" and st.get("progress") == 100 and st.get("product_id"), st
        pid = st["product_id"]

        prod = next(x for x in client.get("/api/products").json() if x["product_id"] == pid)
        assert prod["sourcing"]["image_prompt"] == long_img_prompt
        assert len(prod["generated_assets"]) == 2
        assert all(a["prompt_used"] == long_img_prompt for a in prod["generated_assets"])
        assert all(a["model_used"] and a["duration_ms"] >= 0 and a["created_at"] for a in prod["generated_assets"])

        # 按词直出（2 张）
        direct_prompt = "莫兰迪灰极简大理石台面，斜45度俯拍，柔和窗边侧逆光"
        j_direct = client.post(
            f"/api/jobs/products/{pid}/redraw",
            json={"feedback_prompt": direct_prompt, "mode": "direct", "count": 2},
        ).json()
        st_direct = _wait_job(client, j_direct["job_id"])
        assert st_direct.get("status") == "completed" and st_direct.get("progress") == 100, st_direct
        prod = next(x for x in client.get("/api/products").json() if x["product_id"] == pid)
        assert len(prod["generated_assets"]) == 4
        assert all(a["prompt_used"] == direct_prompt for a in prod["generated_assets"][2:])

        # 原图微调拼接（1 张）
        j2 = client.post(
            f"/api/jobs/products/{pid}/redraw",
            json={"feedback_prompt": "北欧桌面", "mode": "append", "count": 1},
        ).json()
        st2 = _wait_job(client, j2["job_id"])
        assert st2.get("status") == "completed" and st2.get("progress") == 100, st2
        prod = next(x for x in client.get("/api/products").json() if x["product_id"] == pid)
        assert len(prod["generated_assets"]) == 5
        last_prompt = prod["generated_assets"][-1]["prompt_used"]
        assert "补充调整：" in last_prompt and "北欧桌面" in last_prompt and "Additional adjustment" not in last_prompt

        # 验证生视频自定义提示词、比例、清晰度透传（使用 monkeypatch，不发真实网络请求）
        captured_video_calls: list[dict] = []
        orig_gen_vid = pipeline_mod.generate_product_video

        def _fake_gen_vid(ctx, prompt, progress_cb=None, video_size=None, video_ratio=None):
            captured_video_calls.append(
                {"prompt": prompt, "video_size": video_size, "video_ratio": video_ratio}
            )
            if progress_cb:
                progress_cb(100, "已完成")
            return None, CostItem(stage="video", provider="mock-video", model="MiniMax-H3", is_mock=True)

        pipeline_mod.generate_product_video = _fake_gen_vid
        try:
            j_vid_custom = client.post(
                f"/api/jobs/products/{pid}/video",
                json={"prompt": "自定义运镜词", "ratio": "9:16", "size": "2K"},
            ).json()
            st_vid_custom = _wait_job(client, j_vid_custom["job_id"])
            assert st_vid_custom.get("status") == "completed", st_vid_custom
            assert captured_video_calls == [
                {"prompt": "自定义运镜词", "video_size": "2K", "video_ratio": "9:16"}
            ]
        finally:
            pipeline_mod.generate_product_video = orig_gen_vid

        # 向后兼容空 body 调用
        resp_empty_vid = client.post(f"/api/jobs/products/{pid}/video")
        assert resp_empty_vid.status_code == 200, resp_empty_vid.text
        j3 = resp_empty_vid.json()
        st3 = _wait_job(client, j3["job_id"])
        assert st3.get("status") == "completed" and st3.get("progress") == 100, st3

        jobs = client.get("/api/jobs").json()
        assert len(jobs) >= 5

        # 分别校验拆分后的 HTML / CSS / 模块化 JS 静态资源路由
        js_modules = ["core.js", "overview.js", "sourcing.js", "growth.js", "fulfillment.js", "erp.js", "system.js"]
        r_html = client.get("/")
        r_css = client.get("/static/style.css")
        assert r_html.status_code == 200
        assert r_css.status_code == 200
        html, css = r_html.text, r_css.text
        js_parts = []
        for mod in js_modules:
            r_mod = client.get(f"/static/js/{mod}")
            assert r_mod.status_code == 200, f"Missing module {mod}"
            assert f"/static/js/{mod}" in html
            js_parts.append(r_mod.text)
        js = "\n".join(js_parts)
        assert "/static/style.css" in html
        combined = f"{html}\n{css}\n{js}"

        for marker in [
            "jobDock",
            "ghost-card",
            "progress-bar",
            "autoGrow",
            "composer-card",
            "reuseAssetPrompt",
            "customImgPrompt",
            "aggregateStageCosts",
            "openStageModal",
            "stageModal",
            "mediaObsPills_",
            "执行观测",
            "workbench-split",
            "wb-left",
            "wb-right",
            "setInspectorTab",
            "detail-meta-strip",
            "openDescModal",
            "中文核心卖点",
            "英文五点卖点",
            "sidebar-cta",
            "toggleTheme",
            "themeToggleBtn",
            "--ease-spring",
            "spot-card",
            "composer-beam",
            "animateKpiNumbers",
            "langflowLink",
        ]:
            assert marker in combined, f"Missing {marker}"
        assert combined.count("loadAll(true)") == 1, "Refresh entry should appear exactly once"
        assert combined.count("goPage('create')") == 1, "Create entry should appear exactly once"
        assert combined.count("goPage('system')") == 1, "System entry should appear exactly once"
        assert "进入审核台" not in combined, "Overview page should not duplicate review button"
        assert "卖点与成本明细" not in combined, "Old cost detail heading should be removed"
        assert "商品卖点与详情" not in combined, "Old bottom fold heading should be removed"
        assert 'class="card fold"' not in combined, "Old bottom fold element should be removed"
        assert "listing-grid" not in combined, "Old single-column listing card should be removed"
        assert "<h1>商品审核</h1>" not in combined, "Redundant review page header should be removed"
        for bad in ["📊", "✨", "✅", "⚙️", "🧩", "🔄", "🎬"]:
            assert bad not in combined, f"Unexpected emoji {bad}"

        js_dir = Path(__file__).resolve().parent.parent / "ops_dashboard" / "static" / "js"
        for mod in js_modules:
            res = subprocess.run(["node", "--check", str(js_dir / mod)], capture_output=True, text=True, encoding="utf-8")
            assert res.returncode == 0, f"{mod}: {res.stderr}"

        m_order = re.search(r"const STAGE_ORDER = \[.*?\];", js)
        m_agg = re.search(r"function aggregateStageCosts\(costs\) \{.*?\n\}", js, re.S)
        m_plain = re.search(r"function htmlToPlainText\(html\) \{.*?\n\}", js, re.S)
        assert m_order and m_agg and m_plain, "Failed to extract pure JS helpers"

        test_js = (
            m_order.group(0)
            + "\n"
            + m_agg.group(0)
            + "\n"
            + m_plain.group(0)
            + "\n"
            + r"""
const out = aggregateStageCosts([
  { stage: 'image', model: 'Doubao-Seedream-5.0-flash', duration_ms: 29880, cost_usd: 0.06, is_mock: false },
  { stage: 'publish', model: 'admin-api', duration_ms: 150, cost_usd: 0, is_mock: true },
  { stage: 'image', model: 'Doubao-Seedream-5.0-flash', duration_ms: 15210, cost_usd: 0.03, is_mock: false },
  { stage: 'publish', model: 'admin-api', duration_ms: 150, cost_usd: 0, is_mock: true },
  { stage: 'publish', model: 'admin-api', duration_ms: 150, cost_usd: 0, is_mock: true },
  { stage: 'video', model: 'MiniMax-H3', duration_ms: 143160, cost_usd: 0.12, is_mock: false },
  { stage: 'publish', model: 'admin-api', duration_ms: 150, cost_usd: 0, is_mock: true }
]);
if (out.length !== 3) throw new Error('expected 3 groups, got ' + out.length);
if (out.map(x => x.stage).join(',') !== 'image,video,publish') throw new Error('bad order: ' + out.map(x => x.stage).join(','));
if (out[0].count !== 2 || out[0].totalDurationMs !== 45090 || Math.abs(out[0].totalCostUsd - 0.09) >= 1e-6) {
  throw new Error('bad image group: ' + JSON.stringify(out[0]));
}
if (out[2].count !== 4 || !out[2].modelDisplay.includes('模拟')) {
  throw new Error('bad publish group: ' + JSON.stringify(out[2]));
}
const plain = htmlToPlainText("<h3>Title</h3>  <p>Hello\n\tWorld</p>");
if (plain !== "Title Hello World") throw new Error('bad htmlToPlainText: ' + JSON.stringify(plain));
console.log('JS_PURE_HELPERS_OK');
"""
        )
        node_res = subprocess.run(["node", "-"], input=test_js, capture_output=True, text=True, encoding="utf-8")
        assert node_res.returncode == 0 and "JS_PURE_HELPERS_OK" in node_res.stdout, node_res.stderr
        print("ASYNC_VIDEO_UI_ALL_OK:", len(jobs))
    finally:
        if pid:
            client.delete(f"/api/products/{pid}")
        if prev is None:
            os.environ.pop("ECOM_FORCE_MOCK", None)
        else:
            os.environ["ECOM_FORCE_MOCK"] = prev


if __name__ == "__main__":
    test_video_parsers()
    test_async_jobs_and_ui()
