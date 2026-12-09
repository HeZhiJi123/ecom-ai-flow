"""SQLite 持久化后台任务队列 + 高并发协程/线程池 + 进程内实时事件广播器（SSE 底座）。"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import threading
import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from ecom_core.db import db_transaction, ensure_schema, get_conn, resolve_db_path


class JobState(BaseModel):
    """单个后台生成任务的实时状态快照（持久化至 async_jobs 表，重启可观测）。"""

    job_id: str
    job_type: Literal["pipeline", "redraw", "video", "autopilot", "rework"]
    engine: str = "langflow_dag"
    dag_mode: str = "native_async"
    flow_source: str = ""
    flow_name: str = ""
    product_id: str = ""
    product_ids: list[str] = Field(default_factory=list)
    title: str = ""
    status: Literal["queued", "running", "completed", "failed", "interrupted"] = "queued"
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


_LOCK = threading.RLock()
_EXECUTOR = ThreadPoolExecutor(max_workers=16, thread_name_prefix="ecom-dag-worker")
_JOBS: dict[str, JobState] = {}
_JOB_DB_PATHS: dict[str, str] = {}

# 轻量进程内事件总线：供 Phase 3 SSE /api/events/stream 实时消费
_SUB_LOCK = threading.Lock()
_SUBSCRIBERS: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = set()


def publish_event(event_type: str, payload: dict[str, Any]) -> None:
    """向所有活跃 SSE 订阅者广播轻量增量事件（队列满时丢弃最旧帧不阻塞主业务）。"""
    evt = {
        "type": event_type,
        "ts": datetime.now().isoformat(timespec="seconds"),
        "data": payload,
    }
    with _SUB_LOCK:
        targets = list(_SUBSCRIBERS)
    for loop, q in targets:
        if loop.is_closed():
            continue

        def _put(queue: asyncio.Queue[dict[str, Any]] = q, item: dict[str, Any] = evt) -> None:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                pass

        try:
            loop.call_soon_threadsafe(_put)
        except RuntimeError:
            pass


def subscribe_events(maxsize: int = 128) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]:
    """注册当前协程事件循环对应的 SSE 实时订阅队列。"""
    loop = asyncio.get_running_loop()
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=maxsize)
    with _SUB_LOCK:
        _SUBSCRIBERS.add((loop, q))
    return loop, q


def unsubscribe_events(entry: tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]) -> None:
    """注销 SSE 订阅队列。"""
    with _SUB_LOCK:
        _SUBSCRIBERS.discard(entry)


def _persist_job_to_db(job: JobState, db_path: str | None = None) -> None:
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now_iso = datetime.now().isoformat(timespec="seconds")
    with db_transaction(resolved) as conn:
        conn.execute(
            """
            INSERT INTO async_jobs (
                job_id, kind, engine, title, status, progress, stage,
                product_id, product_ids_json, error, flow_source, flow_name,
                budget_limit_cny, spent_cny, steps_json, events_json,
                started_at, updated_at, finished_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                status=excluded.status,
                progress=excluded.progress,
                stage=excluded.stage,
                product_id=excluded.product_id,
                product_ids_json=excluded.product_ids_json,
                error=excluded.error,
                spent_cny=excluded.spent_cny,
                steps_json=excluded.steps_json,
                events_json=excluded.events_json,
                updated_at=excluded.updated_at,
                finished_at=excluded.finished_at
            """,
            (
                job.job_id,
                job.job_type,
                job.engine,
                job.title,
                job.status,
                int(job.progress),
                job.stage,
                job.product_id,
                json.dumps(job.product_ids, ensure_ascii=False),
                job.error,
                job.flow_source,
                job.flow_name,
                float(job.budget_limit_cny),
                float(job.spent_cny),
                json.dumps(job.steps, ensure_ascii=False),
                json.dumps(job.events, ensure_ascii=False),
                float(job.started_at),
                float(job.updated_at),
                job.finished_at,
                now_iso,
            ),
        )


def _row_to_job(r: Any) -> JobState:
    return JobState(
        job_id=str(r["job_id"]),
        job_type=str(r["kind"]),  # type: ignore[arg-type]
        engine=str(r["engine"] or "langflow_dag"),
        dag_mode="native_async",
        flow_source=str(r["flow_source"] or ""),
        flow_name=str(r["flow_name"] or ""),
        product_id=str(r["product_id"] or ""),
        product_ids=json.loads(r["product_ids_json"] or "[]"),
        title=str(r["title"] or ""),
        status=str(r["status"]),  # type: ignore[arg-type]
        progress=int(r["progress"] or 0),
        stage=str(r["stage"] or ""),
        error=str(r["error"] or ""),
        steps=json.loads(r["steps_json"] or "[]"),
        events=json.loads(r["events_json"] or "[]"),
        budget_limit_cny=float(r["budget_limit_cny"] or 0.5),
        spent_cny=float(r["spent_cny"] or 0.0),
        started_at=float(r["started_at"]),
        updated_at=float(r["updated_at"]),
        finished_at=r["finished_at"],
    )


def recover_interrupted_jobs(db_path: str | None = None) -> int:
    """服务启动时将遗留 queued/running 任务标为 interrupted，避免僵尸状态永驻。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    now = time.time()
    with db_transaction(resolved) as conn:
        cur = conn.execute(
            """
            UPDATE async_jobs
            SET status = 'interrupted', stage = '服务重启中断', updated_at = ?, finished_at = ?
            WHERE status IN ('queued', 'running')
            """,
            (now, now),
        )
        affected = int(cur.rowcount or 0)
    with _LOCK:
        for job in _JOBS.values():
            if job.status in {"queued", "running"}:
                job.status = "interrupted"
                job.stage = "服务重启中断"
                job.updated_at = now
                job.finished_at = now
    return affected


def _prune_old_memory_jobs() -> None:
    if len(_JOBS) <= 100:
        return
    finished = sorted(
        (j for j in _JOBS.values() if j.status in {"completed", "failed", "interrupted"}),
        key=lambda x: x.updated_at,
    )
    for item in finished[: max(0, len(_JOBS) - 100)]:
        _JOBS.pop(item.job_id, None)


def create_job(
    job_type: Literal["pipeline", "redraw", "video", "autopilot", "rework"],
    title: str,
    product_id: str = "",
    steps: list[dict[str, Any]] | None = None,
    budget_limit_cny: float = 0.5,
    product_ids: list[str] | None = None,
    flow_source: str = "",
    flow_name: str = "",
    db_path: str | None = None,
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
    resolved_str = str(resolve_db_path(db_path))
    with _LOCK:
        _JOBS[job.job_id] = job
        _JOB_DB_PATHS[job.job_id] = resolved_str
        _prune_old_memory_jobs()
    _persist_job_to_db(job, db_path=resolved_str)
    publish_event("job.created", job.to_public_dict())
    return job


def update_job(job_id: str, db_path: str | None = None, **fields: Any) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        for k, v in fields.items():
            setattr(job, k, v)
        job.updated_at = time.time()
        if job.status in {"completed", "failed", "interrupted"} and job.finished_at is None:
            job.finished_at = job.updated_at
        snap = job.model_copy(deep=True)
        target_db = db_path or _JOB_DB_PATHS.get(job_id)
    _persist_job_to_db(snap, db_path=target_db)
    publish_event(
        "job.progress",
        {
            "job_id": snap.job_id,
            "status": snap.status,
            "progress": snap.progress,
            "stage": snap.stage,
            "product_id": snap.product_id,
        },
    )


def set_job_step(
    job_id: str,
    step_id: str,
    status: Literal["pending", "running", "done", "skipped", "failed"],
    summary: str = "",
    duration_ms: int | None = None,
    cost_usd: float | None = None,
    component_type: str = "",
    db_path: str | None = None,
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
        snap = job.model_copy(deep=True)
        target_db = db_path or _JOB_DB_PATHS.get(job_id)
    _persist_job_to_db(snap, db_path=target_db)


def append_job_event(
    job_id: str,
    step: str,
    title: str,
    detail: str = "",
    links: list[dict[str, str]] | None = None,
    media_urls: list[str] | None = None,
    db_path: str | None = None,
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
        snap = job.model_copy(deep=True)
        target_db = db_path or _JOB_DB_PATHS.get(job_id)
    _persist_job_to_db(snap, db_path=target_db)


def get_job(job_id: str, db_path: str | None = None) -> dict[str, Any] | None:
    """先查内存镜像，未命中再回溯 SQLite 持久化记录（支持服务重启后可观测）。"""
    with _LOCK:
        job = _JOBS.get(job_id)
        if job:
            return job.to_public_dict()
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    row = get_conn(resolved).execute("SELECT * FROM async_jobs WHERE job_id = ?", (job_id,)).fetchone()
    return _row_to_job(row).to_public_dict() if row else None


def list_jobs(limit: int = 20, db_path: str | None = None) -> list[dict[str, Any]]:
    """从持久化队列按开始时间倒序列出最近后台任务。"""
    resolved = resolve_db_path(db_path)
    ensure_schema(resolved)
    rows = get_conn(resolved).execute(
        "SELECT * FROM async_jobs ORDER BY started_at DESC LIMIT ?",
        (max(1, int(limit)),),
    ).fetchall()
    return [_row_to_job(r).to_public_dict() for r in rows]


def submit_worker(fn: Any) -> Any:
    """投递后台工作任务至高并发线程池。"""
    return _EXECUTOR.submit(fn)
