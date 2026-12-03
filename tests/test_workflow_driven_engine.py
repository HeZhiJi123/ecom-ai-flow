"""第 7 套核心铁证 TDD：AI 自动化完全由 Langflow 画布 DAG 驱动（支持动态改图/删节点/随机后缀注参/图引擎返工）。"""

import io
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from ecom_core.config import set_offline_demo_mode


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (140, 140), color=(215, 225, 210))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _wait_job(client: TestClient, job_id: str, timeout_sec: float = 15.0) -> dict[str, Any]:
    deadline = time.time() + timeout_sec
    last: dict[str, Any] = {}
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200, r.text
        last = r.json()
        if last.get("status") in {"completed", "failed"}:
            return last
        time.sleep(0.05)
    raise AssertionError(f"任务超时: {last}")


def _build_4node_flow_without_video(base_flow: dict[str, Any]) -> dict[str, Any]:
    """从标准 5 节点画布中删掉视频节点，并将 Creative 直接连到 ReviewRework。"""
    mutated = json.loads(json.dumps(base_flow))
    nodes = mutated["data"]["nodes"]
    edges = mutated["data"]["edges"]

    vid_node = next(n for n in nodes if "EcomVideo" in str(n.get("id")) or n.get("data", {}).get("type") == "EcomVideo")
    vid_id = vid_node["id"]

    edge_in = next(e for e in edges if e["target"] == vid_id)
    edge_out = next(e for e in edges if e["source"] == vid_id)

    new_edge = json.loads(json.dumps(edge_in))
    new_edge["target"] = edge_out["target"]
    new_edge["targetHandle"] = edge_out["targetHandle"]
    new_edge["data"]["targetHandle"] = edge_out["data"]["targetHandle"]
    new_edge["id"] = f"reactflow__edge-{edge_in['source']}{edge_in['sourceHandle']}-{edge_out['target']}{edge_out['targetHandle']}"

    mutated["data"]["nodes"] = [n for n in nodes if n["id"] != vid_id]
    mutated["data"]["edges"] = [e for e in edges if e["source"] != vid_id and e["target"] != vid_id] + [new_edge]
    return mutated


def _rename_video_node_suffix(base_flow: dict[str, Any], new_id: str) -> dict[str, Any]:
    """模拟用户在 Langflow 画布重新拖入视频节点导致节点后缀变化。"""
    mutated = json.loads(json.dumps(base_flow))
    nodes = mutated["data"]["nodes"]
    edges = mutated["data"]["edges"]

    vid_node = next(n for n in nodes if n.get("data", {}).get("type") == "EcomVideo")
    old_id = vid_node["id"]
    vid_node["id"] = new_id
    if isinstance(vid_node.get("data"), dict):
        vid_node["data"]["id"] = new_id

    for e in edges:
        if e["source"] == old_id:
            e["source"] = new_id
            if isinstance(e.get("data", {}).get("sourceHandle"), dict):
                e["data"]["sourceHandle"]["id"] = new_id
            e["sourceHandle"] = str(e["sourceHandle"]).replace(old_id, new_id)
        if e["target"] == old_id:
            e["target"] = new_id
            if isinstance(e.get("data", {}).get("targetHandle"), dict):
                e["data"]["targetHandle"]["id"] = new_id
            e["targetHandle"] = str(e["targetHandle"]).replace(old_id, new_id)
        e["id"] = str(e["id"]).replace(old_id, new_id)
    return mutated


def test_dynamic_dag_topology_mutation_and_rework_engine() -> None:
    """1 & 3. 删掉画布视频节点后，即使传 video_policy=2K 也应动态按 4 节点图运行且 0 视频；再验证图引擎返工。"""
    from ops_dashboard.app import app
    from scripts.build_default_flow import build_default_flow

    build_default_flow()
    base_flow = json.loads((Path(__file__).resolve().parent.parent / "flows" / "ecom_full_pipeline.json").read_text(encoding="utf-8"))
    flow_4node = _build_4node_flow_without_video(base_flow)

    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")
    prev_flow = os.environ.get("ECOM_TEST_FLOW_PATH")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        flow_file = tmp / "mutated_4node.json"
        flow_file.write_text(json.dumps(flow_4node, ensure_ascii=False), encoding="utf-8")

        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "wf_eng.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "wf_media")
        os.environ["ECOM_TEST_FLOW_PATH"] = str(flow_file)
        set_offline_demo_mode(False)

        client = TestClient(app)
        try:
            # 1a. 验证 /api/workflow/active 实时反映删掉视频节点的 4 节点拓扑
            r_meta = client.get("/api/workflow/active")
            assert r_meta.status_code == 200, r_meta.text
            meta = r_meta.json()
            assert meta["node_count"] == 4, meta
            comp_types = [n["component_type"] for n in meta["nodes"]]
            assert "EcomVideo" not in comp_types and "EcomVideoComponent" not in str(meta["nodes"])

            # 1b. 启动全自动跑品（故意传 video_policy="2K"）-> 必须完全听命 4 节点画布，产出 0 条视频
            r_auto = client.post(
                "/api/jobs/autopilot",
                json={"niche": "桌面好物", "count": 1, "image_count": 2, "video_policy": "2K", "budget_limit_cny": 1.0},
            )
            assert r_auto.status_code == 200, r_auto.text
            job = _wait_job(client, r_auto.json()["job_id"])
            assert job["status"] == "completed", job
            assert job["engine"] == "langflow_dag"
            assert len(job["steps"]) == 4
            assert all(s["status"] == "done" for s in job["steps"]), job["steps"]

            pid = job["product_ids"][0]
            prod = next(p for p in client.get("/api/products").json() if p["product_id"] == pid)
            assert prod["status"] == "pending_review"
            imgs = [a for a in prod["generated_assets"] if a["asset_type"] == "image"]
            vids = [a for a in prod["generated_assets"] if a["asset_type"] == "video"]
            assert len(imgs) == 2 and len(vids) == 0, "删掉视频节点后不应再生成视频"

            # 3. 审核打回返工同样经由工作流图引擎驱动 EcomReviewReworkComponent 执行
            r_up = client.post("/api/media/upload-ref", files={"file": ("ref.png", _make_png_bytes(), "image/png")})
            assert r_up.status_code == 200, r_up.text
            r_rw = client.post(
                f"/api/jobs/products/{pid}/rework",
                json={"feedback_text": "按参考图重新构图", "reference_image_url": r_up.json()["reference_image_url"]},
            )
            assert r_rw.status_code == 200, r_rw.text
            rw_job = _wait_job(client, r_rw.json()["job_id"])
            assert rw_job["status"] == "completed", rw_job
            assert rw_job["engine"] == "langflow_dag"

            prod_after = next(p for p in client.get("/api/products").json() if p["product_id"] == pid)
            assert prod_after["status"] == "pending_review"
            imgs_after = [a for a in prod_after["generated_assets"] if a["asset_type"] == "image"]
            assert len(imgs_after) == 3
            assert imgs_after[-1]["adopted"] is True and imgs_after[0]["adopted"] is False
            print("WORKFLOW_DAG_MUTATION_AND_REWORK_OK:", pid, comp_types)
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


def test_tweaks_match_random_suffix_node_ids() -> None:
    """2. 验证画布节点重拖后随机 ID 后缀变化时，workflow_runner 仍能精准注参并触发 768P 预算降档。"""
    from ecom_core.workflow_runner import load_active_flow, run_workflow_dag

    base_flow = json.loads((Path(__file__).resolve().parent.parent / "flows" / "ecom_full_pipeline.json").read_text(encoding="utf-8"))
    renamed_flow = _rename_video_node_suffix(base_flow, "EcomVideoComponent-RAND9")

    prev_force = os.environ.get("ECOM_FORCE_MOCK")
    prev_db = os.environ.get("ECOM_TEST_DB_PATH")
    prev_media = os.environ.get("ECOM_TEST_MEDIA_DIR")
    prev_flow = os.environ.get("ECOM_TEST_FLOW_PATH")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        flow_file = tmp / "renamed_suffix.json"
        flow_file.write_text(json.dumps(renamed_flow, ensure_ascii=False), encoding="utf-8")

        os.environ["ECOM_FORCE_MOCK"] = "true"
        os.environ["ECOM_TEST_DB_PATH"] = str(tmp / "suffix.db")
        os.environ["ECOM_TEST_MEDIA_DIR"] = str(tmp / "suffix_media")
        os.environ["ECOM_TEST_FLOW_PATH"] = str(flow_file)
        set_offline_demo_mode(False)

        try:
            bundle = load_active_flow(prefer_live_db=False)
            result = run_workflow_dag(
                tweaks_by_component={
                    "EcomSourcingComponent": {"auto_discover": True, "source_input": "桌面氛围"},
                    "EcomCreativeComponent": {"image_count": 1, "auto_localize": False},
                    "EcomVideoComponent": {"video_policy": "auto", "budget_limit_cny": 0.15},
                    "EcomReviewReworkComponent": {"review_action": "wait_for_review"},
                    "EcomShopifyPublishComponent": {"publish_immediately": False, "require_review_approval": True},
                },
                flow_bundle=bundle,
            )
            ctx_data = result["final_context_data"]
            vd = ctx_data["sourcing"]["video_decision"]
            assert vd["size"] == "768P" and vd["budget_capped"] is True, vd
            assert any(n["vertex_id"] == "EcomVideoComponent-RAND9" for n in result["executed_nodes"])
            print("RANDOM_SUFFIX_TWEAKS_OK:", vd)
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
    test_tweaks_match_random_suffix_node_ids()
    test_dynamic_dag_topology_mutation_and_rework_engine()
