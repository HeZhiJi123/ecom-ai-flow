"""轻量级后台异步任务管理器：支撑生图/生视频/全链路非阻塞执行与实时可观测进度。"""

from concurrent.futures import ThreadPoolExecutor
import threading
import time
import uuid
from typing import Literal

from pydantic import BaseModel

from ecom_core.cost_tracker import EcomLedger
from ecom_core.pipeline import run_creative_step, run_redraw_step, run_sourcing_step, run_video_step


class JobState(BaseModel):
    """单个后台生成任务的实时状态快照。"""

    job_id: str
    job_type: Literal["pipeline", "redraw", "video"]
    product_id: str = ""
    title: str = ""
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    progress: int = 0
    stage: str = "排队中"
    error: str = ""
    started_at: float
    updated_at: float
    finished_at: float | None = None

    def to_public_dict(self) -> dict:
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


def _create_job(job_type: Literal["pipeline", "redraw", "video"], title: str, product_id: str = "") -> JobState:
    now = time.time()
    job = JobState(
        job_id=f"job_{uuid.uuid4().hex[:8]}",
        job_type=job_type,
        product_id=product_id,
        title=title,
        status="queued",
        progress=3,
        stage="排队中",
        started_at=now,
        updated_at=now,
    )
    with _LOCK:
        _JOBS[job.job_id] = job
        _prune_old_jobs()
    return job


def _update_job(job_id: str, **fields) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        for k, v in fields.items():
            setattr(job, k, v)
        job.updated_at = time.time()
        if job.status in {"completed", "failed"} and job.finished_at is None:
            job.finished_at = job.updated_at


def get_job(job_id: str) -> dict | None:
    """查询单个任务当前进度快照。"""
    with _LOCK:
        job = _JOBS.get(job_id)
        return job.to_public_dict() if job else None


def list_jobs(limit: int = 20) -> list[dict]:
    """按创建时间倒序列出后台任务。"""
    with _LOCK:
        items = sorted(_JOBS.values(), key=lambda x: x.started_at, reverse=True)[:limit]
        return [j.to_public_dict() for j in items]


def submit_pipeline_job(
    source_input: str,
    estimated_cost_usd: float = 8.5,
    image_count: int = 2,
    generate_video: bool = False,
    custom_image_prompt: str = "",
    custom_video_prompt: str = "",
    video_size: str | None = None,
    video_ratio: str | None = None,
) -> dict:
    """异步提交「选品 -> 文案 -> 并发主图 -> 可选短视频」全链路任务。"""
    img_count = max(1, min(int(image_count), 4))
    job = _create_job("pipeline", title=source_input.strip()[:50])

    def _worker() -> None:
        try:
            _update_job(job.job_id, status="running", progress=10, stage="选品评估")
            ctx = run_sourcing_step(source_input, estimated_cost_usd=estimated_cost_usd)
            _update_job(job.job_id, product_id=ctx.product_id, title=ctx.raw_title[:60], progress=28, stage="英文文案")

            def _on_copy_done() -> None:
                _update_job(job.job_id, progress=32, stage="英文文案")

            img_end = 72 if generate_video else 96

            def _on_img_progress(done: int, total: int) -> None:
                pct = 38 + int((done / max(total, 1)) * (img_end - 38))
                _update_job(job.job_id, progress=pct, stage=f"并发主图 {done}/{total}")

            _update_job(job.job_id, progress=38, stage=f"并发主图 0/{img_count}")
            ctx = run_creative_step(
                ctx,
                image_count=img_count,
                custom_image_prompt=custom_image_prompt.strip() or None,
                copy_progress_cb=_on_copy_done,
                image_progress_cb=_on_img_progress,
            )

            if generate_video:
                def _on_vid_progress(vpct: int, vstage: str) -> None:
                    mapped = 74 + int((vpct / 100.0) * 24)
                    _update_job(job.job_id, progress=min(98, mapped), stage=vstage)

                _update_job(job.job_id, progress=74, stage="提交视频")
                ctx = run_video_step(
                    ctx,
                    force=True,
                    progress_cb=_on_vid_progress,
                    custom_video_prompt=custom_video_prompt.strip() or None,
                    video_size=video_size,
                    video_ratio=video_ratio,
                )

            _update_job(job.job_id, status="completed", progress=100, stage="已完成", product_id=ctx.product_id)
        except Exception as exc:
            _update_job(job.job_id, status="failed", stage="失败", error=str(exc))

    _EXECUTOR.submit(_worker)
    return get_job(job.job_id) or job.to_public_dict()


def submit_redraw_job(
    product_id: str,
    feedback_prompt: str,
    mode: Literal["direct", "append"] = "direct",
    count: int = 1,
) -> dict:
    """异步提交按自定义提示词生成或微调商品图片的后台任务。"""
    ledger = EcomLedger()
    ctx = ledger.get_product(product_id)
    if not ctx:
        raise KeyError("未找到该商品")
    img_count = max(1, min(int(count), 4))
    job = _create_job("redraw", title=ctx.raw_title[:50], product_id=product_id)

    def _worker() -> None:
        try:
            _update_job(job.job_id, status="running", progress=18, stage=f"生成图片 0/{img_count}")
            fresh_ctx = EcomLedger().get_product(product_id)
            if not fresh_ctx:
                raise RuntimeError("未找到该商品")
            run_redraw_step(
                fresh_ctx,
                feedback_prompt,
                mode=mode,
                count=img_count,
                progress_cb=lambda d, t: _update_job(
                    job.job_id,
                    progress=min(92, 18 + int((d / max(t, 1)) * 74)),
                    stage=f"生成图片 {d}/{t}",
                ),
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
) -> dict:
    """异步提交短视频生成任务（默认 MiniMax-H3，支持自定义提示词与参数覆盖）。"""
    ledger = EcomLedger()
    ctx = ledger.get_product(product_id)
    if not ctx:
        raise KeyError("未找到该商品")
    job = _create_job("video", title=ctx.raw_title[:50], product_id=product_id)

    def _worker() -> None:
        try:
            _update_job(job.job_id, status="running", progress=5, stage="提交视频")
            fresh_ctx = EcomLedger().get_product(product_id)
            if not fresh_ctx:
                raise RuntimeError("未找到该商品")
            fresh_ctx = run_video_step(
                fresh_ctx,
                force=True,
                progress_cb=lambda pct, stg: _update_job(job.job_id, progress=pct, stage=stg),
                custom_video_prompt=custom_prompt.strip() or None,
                video_size=video_size,
                video_ratio=video_ratio,
            )
            _update_job(job.job_id, status="completed", progress=100, stage="已完成")
        except Exception as exc:
            _update_job(job.job_id, status="failed", stage="失败", error=str(exc))

    _EXECUTOR.submit(_worker)
    return get_job(job.job_id) or job.to_public_dict()
