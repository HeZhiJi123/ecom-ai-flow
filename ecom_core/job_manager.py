"""后台异步任务管理器：统一经由 Langflow 工作流画布 DAG 引擎执行并回传节点级实时可观测进度。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import threading
import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from ecom_core.cost_tracker import EcomLedger
from ecom_core.model_gateway import VideoTaskPendingError
import ecom_core.pipeline as pipeline_mod
import ecom_core.workflow_runner as workflow_runner


class JobState(BaseModel):
    """单个后台生成任务的实时状态快照（含画布来源、拓扑节点步骤与实时事件流）。"""

    job_id: str
    job_type: Literal["pipeline", "redraw", "video", "autopilot", "rework"]
    engine: str = "langflow_dag"
    flow_source: str = ""
    flow_name: str = ""
    product_id: str = ""
    product_ids: list[str] = Field(default_factory=list)
    title: str = ""
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    progress: int = 0
    stage: str = "排队中"
    error: str = ""
    steps: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)
    budget_limit_cny: float = 0.5
    spent_cny: float = 0.0
    started_at: float
    updated_at: float
    finished_at: float | None = None

    def to_public_dict(self) -> dict[str, Any]:
        """输出包含动态已耗时的前端展示字典。"""
        end_ts = self.finished_at if self.finished_at is not None else time.time()
        return {
            **self.model_dump(),
            "elapsed_sec": max(0, int(end_ts - self.started_at)),
        }


_LOCK = threading.Lock()
_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ecom-job")
_JOBS: dict[str, JobState] = {}


def _prune_old_jobs() -> None:
    """保留最近 50 条任务记录，防止内存无限增长。"""
    if len(_JOBS) <= 50:
        return
    finished = sorted(
        (j for j in _JOBS.values() if j.status in {"completed", "failed"}),
        key=lambda x: x.updated_at,
    )
    for item in finished[: max(0, len(_JOBS) - 50)]:
        _JOBS.pop(item.job_id, None)


def _create_job(
    job_type: Literal["pipeline", "redraw", "video", "autopilot", "rework"],
    title: str,
    product_id: str = "",
    steps: list[dict[str, Any]] | None = None,
    budget_limit_cny: float = 0.5,
    product_ids: list[str] | None = None,
    flow_source: str = "",
    flow_name: str = "",
) -> JobState:
    now = time.time()
    job = JobState(
        job_id=f"job_{uuid.uuid4().hex[:8]}",
        job_type=job_type,
        flow_source=flow_source,
        flow_name=flow_name,
        product_id=product_id,
        product_ids=list(product_ids or ([product_id] if product_id else [])),
        title=title,
        status="queued",
        progress=3,
        stage="排队中",
        steps=list(steps or []),
        budget_limit_cny=float(budget_limit_cny),
        started_at=now,
        updated_at=now,
    )
    with _LOCK:
        _JOBS[job.job_id] = job
        _prune_old_jobs()
    return job


def _update_job(job_id: str, **fields: Any) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        for k, v in fields.items():
            setattr(job, k, v)
        job.updated_at = time.time()
        if job.status in {"completed", "failed"} and job.finished_at is None:
            job.finished_at = job.updated_at


def _steps_from_flow_meta(flow_meta: dict[str, Any]) -> list[dict[str, Any]]:
    """根据当前生效画布拓扑动态生成作业步骤轨道。"""
    steps: list[dict[str, Any]] = []
    for node in flow_meta.get("nodes") or []:
        steps.append(
            {
                "id": str(node["id"]),
                "prefix": str(node.get("prefix") or node["id"]),
                "component_type": str(node.get("component_type") or ""),
                "label": str(node.get("display_name") or node["id"]),
                "status": "pending",
                "duration_ms": 0,
                "cost_usd": 0.0,
                "summary": str(node.get("description") or "")[:48],
            }
        )
    return steps


def _set_job_step(
    job_id: str,
    step_id: str,
    status: Literal["pending", "running", "done", "skipped", "failed"],
    summary: str = "",
    duration_ms: int | None = None,
    cost_usd: float | None = None,
    component_type: str = "",
) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        new_steps: list[dict[str, Any]] = []
        matched_done = False
        for s in job.steps:
            is_match = (s.get("id") == step_id) or (component_type and s.get("component_type") == component_type)
            if is_match:
                matched_done = True
                updated = dict(s)
                updated["status"] = status
                if summary:
                    updated["summary"] = summary
                if duration_ms is not None:
                    updated["duration_ms"] = int(duration_ms)
                if cost_usd is not None:
                    updated["cost_usd"] = round(float(cost_usd), 4)
                new_steps.append(updated)
            else:
                new_steps.append(s)
        if status == "done" and matched_done:
            for s in new_steps:
                if s.get("status") == "pending":
                    s["status"] = "running"
                    break
        job.steps = new_steps
        job.updated_at = time.time()


def _append_job_event(
    job_id: str,
    step: str,
    title: str,
    detail: str = "",
    links: list[dict[str, str]] | None = None,
    media_urls: list[str] | None = None,
) -> None:
    evt = {
        "ts": datetime.now().strftime("%H:%M:%S"),
        "step": step,
        "title": title,
        "detail": detail,
        "links": list(links or []),
        "media_urls": list(media_urls or []),
    }
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job.events = [*job.events, evt][-60:]
        job.updated_at = time.time()


def get_job(job_id: str) -> dict[str, Any] | None:
    """查询单个任务当前进度快照。"""
    with _LOCK:
        job = _JOBS.get(job_id)
        return job.to_public_dict() if job else None


def list_jobs(limit: int = 20) -> list[dict[str, Any]]:
    """按创建时间倒序列出后台任务。"""
    with _LOCK:
        items = sorted(_JOBS.values(), key=lambda x: x.started_at, reverse=True)[:limit]
        return [j.to_public_dict() for j in items]


def _make_vertex_progress_handler(
    job_id: str,
    *,
    run_idx: int,
    run_total: int,
    total_nodes: int,
    accumulated_pids: list[str],
    spent_box: list[float],
) -> Any:
    """将工作流画布每个完成节点回调统一映射为步骤轨道状态与时间线证据流。"""
    done_in_round = [0]

    def _on_vertex_done(info: dict[str, Any]) -> None:
        done_in_round[0] += 1
        vid = info["vertex_id"]
        comp_type = info["component_type"]
        disp = info["display_name"]
        status_txt = info["status_text"]
        out_dict = info.get("output_data") or {}
        prefix_lbl = f"[{run_idx + 1}/{run_total}] " if run_total > 1 else ""

        _set_job_step(
            job_id,
            vid,
            "done",
            summary=status_txt[:72] or "节点执行完成",
            duration_ms=info["elapsed_ms"],
            component_type=comp_type,
        )

        round_ratio = done_in_round[0] / max(total_nodes, 1)
        overall_pct = int(((run_idx + round_ratio) / max(run_total, 1)) * 92) + 5
        _update_job(job_id, progress=min(96, overall_pct), stage=f"{prefix_lbl}{disp}")

        links: list[dict[str, str]] = []
        media_urls: list[str] = []
        detail = status_txt

        pid = str(out_dict.get("product_id") or "")
        if pid:
            if pid not in accumulated_pids:
                accumulated_pids.append(pid)
            _update_job(job_id, product_id=pid, product_ids=list(accumulated_pids))

        sourcing = out_dict.get("sourcing") if isinstance(out_dict.get("sourcing"), dict) else {}
        if comp_type == "EcomSourcing":
            for ev in (sourcing.get("market_evidences") or [])[:4]:
                if isinstance(ev, dict) and ev.get("url"):
                    links.append(
                        {
                            "title": str(ev.get("title") or ev.get("url")),
                            "url": str(ev["url"]),
                            "source": str(ev.get("source") or ""),
                        }
                    )
        elif comp_type == "EcomCreative":
            media_urls = [
                str(a["preview_url"])
                for a in (out_dict.get("generated_assets") or [])
                if isinstance(a, dict) and a.get("asset_type") == "image" and a.get("preview_url")
            ][:4]
        elif comp_type == "EcomVideo":
            vd = sourcing.get("video_decision") if isinstance(sourcing.get("video_decision"), dict) else {}
            if vd.get("reason"):
                detail = f"{status_txt} · {vd['reason']}" if status_txt else str(vd["reason"])
            media_urls = [
                str(a["preview_url"])
                for a in (out_dict.get("generated_assets") or [])
                if isinstance(a, dict) and a.get("asset_type") == "video" and a.get("preview_url")
            ][-1:]

        costs = out_dict.get("costs") if isinstance(out_dict.get("costs"), list) else []
        if costs:
            cur_usd = sum(float(c.get("cost_usd") or 0.0) for c in costs if isinstance(c, dict))
            base_spent = spent_box[0]
            _update_job(job_id, spent_cny=round((base_spent + cur_usd) * 7.2, 4))

        _append_job_event(
            job_id,
            comp_type or vid,
            f"{prefix_lbl}{disp}",
            detail=detail,
            links=links,
            media_urls=media_urls,
        )

    return _on_vertex_done


def submit_pipeline_job(
    source_input: str,
    estimated_cost_usd: float = 8.5,
    image_count: int = 2,
    generate_video: bool = False,
    custom_image_prompt: str = "",
    custom_video_prompt: str = "",
    video_size: str | None = None,
    video_ratio: str | None = None,
) -> dict[str, Any]:
    """异步提交人工建品 / 竞品链接任务（经当前生效 Langflow 画布 DAG 真实拓扑执行）。"""
    img_count = max(1, min(int(image_count), 4))
    flow_meta = workflow_runner.inspect_active_flow()
    steps = _steps_from_flow_meta(flow_meta)
    job = _create_job(
        "pipeline",
        title=source_input.strip()[:50],
        steps=steps,
        flow_source=str(flow_meta.get("source") or ""),
        flow_name=str(flow_meta.get("flow_name") or ""),
    )

    def _worker() -> None:
        pids: list[str] = []
        spent_box = [0.0]
        try:
            _update_job(job.job_id, status="running", progress=10, stage="驱动画布执行")
            if steps:
                _set_job_step(job.job_id, steps[0]["id"], "running", "正在运行画布节点...")

            handler = _make_vertex_progress_handler(
                job.job_id,
                run_idx=0,
                run_total=1,
                total_nodes=max(len(steps), 1),
                accumulated_pids=pids,
                spent_box=spent_box,
            )
            vid_policy = (video_size or "768P") if generate_video else "skip"
            result = workflow_runner.run_workflow_dag(
                tweaks_by_component={
                    "EcomSourcingComponent": {
                        "auto_discover": False,
                        "source_input": source_input.strip(),
                        "estimated_cost_usd": float(estimated_cost_usd),
                        "use_store_memory": True,
                    },
                    "EcomCreativeComponent": {
                        "image_count": img_count,
                        "auto_localize": False,
                        "consistent_series_from_first_image": True,
                        "use_store_memory": True,
                        "custom_image_prompt": custom_image_prompt.strip(),
                        "reference_image_path": "",
                    },
                    "EcomVideoComponent": {
                        "video_policy": vid_policy,
                        "budget_limit_cny": 1.0,
                        "use_generated_image_as_first_frame": True,
                        "refine_prompt_with_brain": True,
                        "source_image_asset_id": "",
                        "video_ratio": video_ratio or "adaptive",
                        "custom_video_prompt": custom_video_prompt.strip(),
                    },
                    "EcomReviewReworkComponent": {
                        "review_action": "wait_for_review",
                        "feedback_text": "",
                        "reference_image": "",
                        "rework_target": "auto",
                    },
                    "EcomShopifyPublishComponent": {
                        "channel": "self_hosted",
                        "publish_immediately": False,
                        "require_review_approval": True,
                        "sync_erp_inventory": False,
                    },
                },
                on_vertex_done=handler,
            )
            final_pid = str((result.get("final_context_data") or {}).get("product_id") or (pids[0] if pids else ""))
            _update_job(
                job.job_id,
                status="completed",
                progress=100,
                stage="已完成",
                product_id=final_pid,
                product_ids=pids or ([final_pid] if final_pid else []),
            )
        except Exception as exc:
            _append_job_event(job.job_id, "workflow", "画布执行异常", str(exc))
            _update_job(job.job_id, status="failed", stage="失败", error=str(exc))

    _EXECUTOR.submit(_worker)
    return get_job(job.job_id) or job.to_public_dict()


def submit_autopilot_job(
    niche: str = "",
    count: int = 1,
    image_count: int = 2,
    video_policy: Literal["auto", "768P", "2K", "skip"] = "auto",
    budget_limit_cny: float = 0.50,
    auto_localize: bool = True,
) -> dict[str, Any]:
    """异步提交 AI 全自动选品开跑任务：直接读取当前生效 Langflow 画布 DAG 拓扑执行并回传实时节点进度。"""
    run_cnt = max(1, min(int(count or 1), 3))
    img_cnt = max(1, min(int(image_count or 2), 4))
    limit_cny = max(0.0, float(budget_limit_cny if budget_limit_cny is not None else 0.50))
    focus_label = niche.strip() or "全品类蓝海自动挖掘"

    flow_meta = workflow_runner.inspect_active_flow()
    steps = _steps_from_flow_meta(flow_meta)
    job = _create_job(
        "autopilot",
        title=f"全自动工作流 · {focus_label} (x{run_cnt})"[:56],
        steps=steps,
        budget_limit_cny=round(limit_cny * run_cnt, 2),
        flow_source=str(flow_meta.get("source") or ""),
        flow_name=str(flow_meta.get("flow_name") or ""),
    )

    def _worker() -> None:
        created_pids: list[str] = []
        spent_box = [0.0]
        try:
            _update_job(job.job_id, status="running", progress=6, stage="加载工作流画布")
            _append_job_event(
                job.job_id,
                "workflow",
                f"启动工作流引擎（{flow_meta.get('source_label')} · {len(steps)} 个画布节点）",
                f"工作流：{flow_meta.get('flow_name')}，目标赛道：{focus_label}",
            )

            for idx in range(run_cnt):
                round_steps = _steps_from_flow_meta(flow_meta)
                if round_steps:
                    round_steps[0]["status"] = "running"
                _update_job(job.job_id, steps=round_steps)

                handler = _make_vertex_progress_handler(
                    job.job_id,
                    run_idx=idx,
                    run_total=run_cnt,
                    total_nodes=max(len(round_steps), 1),
                    accumulated_pids=created_pids,
                    spent_box=spent_box,
                )
                result = workflow_runner.run_workflow_dag(
                    tweaks_by_component={
                        "EcomSourcingComponent": {
                            "auto_discover": True,
                            "source_input": niche.strip(),
                            "estimated_cost_usd": 8.5,
                            "use_store_memory": True,
                        },
                        "EcomCreativeComponent": {
                            "image_count": img_cnt,
                            "auto_localize": bool(auto_localize),
                            "consistent_series_from_first_image": True,
                            "use_store_memory": True,
                            "custom_image_prompt": "",
                            "reference_image_path": "",
                        },
                        "EcomVideoComponent": {
                            "video_policy": video_policy,
                            "budget_limit_cny": limit_cny,
                            "use_generated_image_as_first_frame": True,
                            "refine_prompt_with_brain": True,
                            "source_image_asset_id": "",
                            "video_ratio": "adaptive",
                            "custom_video_prompt": "",
                        },
                        "EcomReviewReworkComponent": {
                            "review_action": "wait_for_review",
                            "feedback_text": "",
                            "reference_image": "",
                            "rework_target": "auto",
                        },
                        "EcomShopifyPublishComponent": {
                            "channel": "self_hosted",
                            "publish_immediately": False,
                            "require_review_approval": True,
                            "sync_erp_inventory": True,
                        },
                    },
                    on_vertex_done=handler,
                )
                final_data = result.get("final_context_data") or {}
                item_usd = sum(float(c.get("cost_usd") or 0.0) for c in (final_data.get("costs") or []) if isinstance(c, dict))
                spent_box[0] += item_usd
                _update_job(job.job_id, spent_cny=round(spent_box[0] * 7.2, 4))

            _append_job_event(
                job.job_id,
                "review",
                "画布全链路执行完成，已进入人工审核台",
                f"共产出 {len(created_pids)} 款商品，等待审核官确认上架或打回返工",
            )
            _update_job(job.job_id, status="completed", progress=100, stage="已完成")
        except Exception as exc:
            _append_job_event(job.job_id, "workflow", "工作流执行异常", str(exc))
            _update_job(job.job_id, status="failed", stage="失败", error=str(exc))

    _EXECUTOR.submit(_worker)
    return get_job(job.job_id) or job.to_public_dict()


def submit_rework_job(
    product_id: str,
    feedback_text: str = "",
    reference_image_url: str = "",
    targets: list[Literal["copy", "image", "video"]] | None = None,
) -> dict[str, Any]:
    """异步提交审核打回返工任务：经 lfx.graph.Graph 调度画布 EcomReviewRework 节点执行。"""
    ledger = EcomLedger()
    ctx = ledger.get_product(product_id)
    if not ctx:
        raise KeyError("未找到该商品")
    if ctx.status == "published":
        raise ValueError("商品已正式上架，请先下架后再发起打回返工")
    if not (feedback_text or "").strip() and not (reference_image_url or "").strip():
        raise ValueError("请至少填写打回修改意见或提供一张参考效果图")

    routed, routing_reason = pipeline_mod.route_rework_intent(feedback_text, reference_image_url, targets)
    flow_meta = workflow_runner.inspect_active_flow()
    job = _create_job(
        "rework",
        title=f"打回返工 · {ctx.raw_title[:42]}",
        product_id=product_id,
        product_ids=[product_id],
        flow_source=str(flow_meta.get("source") or ""),
        flow_name=str(flow_meta.get("flow_name") or ""),
        steps=[
            {"id": t, "label": {"copy": "文案改写", "image": "主图重绘", "video": "视频重拍"}[t], "status": "pending", "duration_ms": 0, "cost_usd": 0.0, "summary": ""}
            for t in routed
        ],
    )
    _append_job_event(
        job.job_id,
        "rework",
        f"经工作流返工节点接单：{' / '.join(routed)}",
        routing_reason,
    )

    def _worker() -> None:
        try:
            _update_job(job.job_id, status="running", progress=18, stage=f"返工节点 {'/'.join(routed)}")
            fresh_ctx = EcomLedger().get_product(product_id)
            if not fresh_ctx:
                raise RuntimeError("未找到该商品")

            for t in routed:
                _set_job_step(job.job_id, t, "running", "工作流节点重跑中...")

            res = workflow_runner.run_rework_via_workflow(
                fresh_ctx,
                feedback_text=feedback_text,
                reference_image_url=reference_image_url,
                targets=targets,
            )
            for t in routed:
                _set_job_step(job.job_id, t, "done", "返工完成")
            final_data = res.get("final_context_data") or {}
            rw_hist = final_data.get("rework_history") or []
            _append_job_event(
                job.job_id,
                "review",
                "工作流返工节点执行完成，商品已回到待审核",
                f"第 {len(rw_hist)} 轮修订已落库",
            )
            _update_job(job.job_id, status="completed", progress=100, stage="返工完成")
        except Exception as exc:
            is_pending = isinstance(exc, VideoTaskPendingError) or ("task_id=" in str(exc) and "同步云端视频" in str(exc))
            _append_job_event(
                job.job_id,
                "rework",
                "云端视频正在转存，已保留凭证待零费用取回" if is_pending else "返工失败（商品已恢复待审）",
                str(exc),
            )
            _update_job(
                job.job_id,
                status="failed",
                stage="待同步取回" if is_pending else "失败",
                error=str(exc),
            )

    _EXECUTOR.submit(_worker)
    return get_job(job.job_id) or job.to_public_dict()


def submit_redraw_job(
    product_id: str,
    feedback_prompt: str,
    mode: Literal["direct", "append"] = "direct",
    count: int = 1,
    reference_image_url: str = "",
) -> dict[str, Any]:
    """异步提交按自定义提示词或参考图生成/微调商品图片的后台任务。"""
    ledger = EcomLedger()
    ctx = ledger.get_product(product_id)
    if not ctx:
        raise KeyError("未找到该商品")
    img_count = max(1, min(int(count), 4))
    job = _create_job("redraw", title=ctx.raw_title[:50], product_id=product_id)
    ref_local = pipeline_mod.resolve_ref_local_path(reference_image_url)

    def _worker() -> None:
        try:
            _update_job(job.job_id, status="running", progress=18, stage=f"生成图片 0/{img_count}")
            fresh_ctx = EcomLedger().get_product(product_id)
            if not fresh_ctx:
                raise RuntimeError("未找到该商品")
            pipeline_mod.run_redraw_step(
                fresh_ctx,
                feedback_prompt,
                mode=mode,
                count=img_count,
                progress_cb=lambda d, t: _update_job(
                    job.job_id,
                    progress=min(92, 18 + int((d / max(t, 1)) * 74)),
                    stage=f"生成图片 {d}/{t}",
                ),
                reference_image_path=ref_local,
            )
            _update_job(job.job_id, status="completed", progress=100, stage="已完成")
        except Exception as exc:
            _update_job(job.job_id, status="failed", stage="失败", error=str(exc))

    _EXECUTOR.submit(_worker)
    return get_job(job.job_id) or job.to_public_dict()


def submit_video_job(
    product_id: str,
    custom_prompt: str = "",
    video_size: str | None = None,
    video_ratio: str | None = None,
    source_image_asset_id: str = "",
    reference_image_url: str = "",
    use_first_frame: bool = True,
) -> dict[str, Any]:
    """异步提交短视频生成任务（支持锁定主图首帧图生视频 I2V 与自定义提示词/参数覆盖）。"""
    ledger = EcomLedger()
    ctx = ledger.get_product(product_id)
    if not ctx:
        raise KeyError("未找到该商品")
    job = _create_job("video", title=ctx.raw_title[:50], product_id=product_id)
    ref_local = pipeline_mod.resolve_ref_local_path(reference_image_url)
    cleaned_aid = (source_image_asset_id or "").strip() or None

    def _worker() -> None:
        try:
            _update_job(job.job_id, status="running", progress=5, stage="提交视频")
            fresh_ctx = EcomLedger().get_product(product_id)
            if not fresh_ctx:
                raise RuntimeError("未找到该商品")
            run_kwargs: dict[str, Any] = {
                "force": True,
                "progress_cb": lambda pct, stg: _update_job(job.job_id, progress=pct, stage=stg),
                "custom_video_prompt": custom_prompt.strip() or None,
                "video_size": video_size,
                "video_ratio": video_ratio,
                "source_image_asset_id": cleaned_aid,
                "reference_image_path": ref_local,
                "use_first_frame": bool(use_first_frame),
            }
            fresh_ctx = pipeline_mod.run_video_step(fresh_ctx, **run_kwargs)
            _update_job(job.job_id, status="completed", progress=100, stage="已完成")
        except Exception as exc:
            is_pending = isinstance(exc, VideoTaskPendingError) or ("task_id=" in str(exc) and "同步云端视频" in str(exc))
            _update_job(
                job.job_id,
                status="failed",
                stage="待同步取回" if is_pending else "失败",
                error=str(exc),
            )

    _EXECUTOR.submit(_worker)
    return get_job(job.job_id) or job.to_public_dict()
