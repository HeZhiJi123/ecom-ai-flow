"""运营审核与可观测看板服务（FastAPI + 静态前端双栏工作台）。"""

from pathlib import Path
from typing import Any, Literal

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ecom_core.config import get_settings
from ecom_core.cost_tracker import EcomLedger
from ecom_core.job_manager import (
    get_job,
    list_jobs,
    submit_pipeline_job,
    submit_redraw_job,
    submit_video_job,
)
from ecom_core.models import ProductContext
from ecom_core.pipeline import (
    run_creative_step,
    run_publish_step,
    run_redraw_step,
    run_sourcing_step,
    run_video_step,
)

app = FastAPI(title="跨境电商 AI 工作台", version="0.4.0")

settings = get_settings()
media_root = Path(settings.media_storage_dir)
media_root.mkdir(parents=True, exist_ok=True)
static_dir = Path(__file__).resolve().parent / "static"

app.mount("/media", StaticFiles(directory=str(media_root)), name="media")
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


class NewTaskRequest(BaseModel):
    source_input: str
    estimated_cost_usd: float = 8.5
    image_count: int = 2
    generate_video: bool = False
    custom_image_prompt: str = ""
    custom_video_prompt: str = ""
    video_ratio: str | None = None
    video_size: str | None = None


class ReviewUpdateRequest(BaseModel):
    title: str | None = None
    adopted_asset_ids: list[str] | None = None


class RedrawRequest(BaseModel):
    feedback_prompt: str
    mode: Literal["direct", "append"] = "direct"
    count: int = 1


class VideoGenerateRequest(BaseModel):
    prompt: str = ""
    ratio: str | None = None
    size: str | None = None


class PublishRequest(BaseModel):
    publish_immediately: bool = False


def _serialize_product(p: ProductContext) -> dict[str, Any]:
    return {
        **p.model_dump(),
        "total_cost_usd": p.total_cost_usd,
    }


def _get_product_or_404(product_id: str) -> tuple[EcomLedger, ProductContext]:
    ledger = EcomLedger()
    ctx = ledger.get_product(product_id)
    if not ctx:
        raise HTTPException(status_code=404, detail="未找到该商品")
    return ledger, ctx


@app.get("/api/system/status")
def api_system_status() -> dict[str, Any]:
    """返回各模块当前运行状态与画布入口（仅返回连接状态与模型名，不暴露任何密钥）。"""
    cfg = get_settings()
    return {
        "mode": cfg.mock_mode_raw,
        "mock_mode": cfg.mock_mode,
        "langflow_url": f"http://{cfg.langflow_host}:{cfg.langflow_port}/flow/e0a1f001-0000-4000-8000-000000000001",
        "llm": {"ready": cfg.is_llm_live, "model": cfg.llm_model},
        "image": {"ready": cfg.is_image_live, "model": cfg.image_model},
        "video": {"ready": cfg.is_video_live, "enabled": cfg.enable_video_gen, "model": cfg.video_model},
        "shopify": {"ready": cfg.is_shopify_live, "domain": cfg.shopify_shop_domain if cfg.is_shopify_live else ""},
    }


@app.get("/api/metrics")
def api_metrics() -> dict[str, Any]:
    """获取运营看板顶部汇总指标。"""
    return EcomLedger().get_ops_metrics()


@app.get("/api/products")
def api_list_products(status: str | None = None) -> list[dict[str, Any]]:
    """获取商品队列列表（含单品成本与采纳率明细）。"""
    items = EcomLedger().list_products(status=status)
    return [_serialize_product(p) for p in items]


@app.post("/api/products/run")
def api_run_pipeline(req: NewTaskRequest) -> dict[str, Any]:
    """发起一条新的选品 -> 生图文案 -> 短视频（按勾选）全链路任务，进入待审核队列。"""
    try:
        img_count = max(1, min(int(req.image_count), 4))
        ctx = run_sourcing_step(req.source_input, estimated_cost_usd=req.estimated_cost_usd)
        ctx = run_creative_step(
            ctx,
            image_count=img_count,
            custom_image_prompt=req.custom_image_prompt.strip() or None,
        )
        ctx = run_video_step(
            ctx,
            force=req.generate_video,
            custom_video_prompt=(req.custom_video_prompt.strip() or None) if req.generate_video else None,
            video_size=req.video_size if req.generate_video else None,
            video_ratio=req.video_ratio if req.generate_video else None,
        )
        return _serialize_product(ctx)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"任务执行失败：{exc}") from exc


@app.post("/api/products/{product_id}/review")
def api_update_review(product_id: str, req: ReviewUpdateRequest) -> dict[str, Any]:
    """运营行内修改前台商品标题或勾选采纳素材。"""
    ledger, ctx = _get_product_or_404(product_id)
    if req.title is not None:
        ctx.listing.title = req.title.strip()
    if req.adopted_asset_ids is not None:
        adopted_set = set(req.adopted_asset_ids)
        for asset in ctx.generated_assets:
            asset.adopted = asset.asset_id in adopted_set
    ledger.save_product(ctx)
    return _serialize_product(ctx)


@app.post("/api/products/{product_id}/redraw")
def api_redraw_image(product_id: str, req: RedrawRequest) -> dict[str, Any]:
    """运营按自定义提示词直接生图或在原词基础上微调重绘（1-4 张）。"""
    if not req.feedback_prompt.strip():
        raise HTTPException(status_code=400, detail="请输入生图提示词")
    _, ctx = _get_product_or_404(product_id)
    try:
        ctx = run_redraw_step(ctx, req.feedback_prompt, mode=req.mode, count=req.count)
        return _serialize_product(ctx)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"生成图片失败：{exc}") from exc


@app.post("/api/products/{product_id}/video")
def api_generate_video(
    product_id: str,
    req: VideoGenerateRequest | None = Body(default=None),
) -> dict[str, Any]:
    """针对审核商品单点生成 5 秒展示短视频（支持自定义提示词、比例与清晰度）。"""
    _, ctx = _get_product_or_404(product_id)
    try:
        ctx = run_video_step(
            ctx,
            force=True,
            custom_video_prompt=(req.prompt.strip() or None) if req else None,
            video_size=req.size if req else None,
            video_ratio=req.ratio if req else None,
        )
        return _serialize_product(ctx)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"生成短视频失败：{exc}") from exc


@app.post("/api/products/{product_id}/reject")
def api_reject_product(product_id: str) -> dict[str, Any]:
    """运营将不满意的商品标记为已淘汰。"""
    ledger, ctx = _get_product_or_404(product_id)
    ctx.status = "rejected"
    ledger.save_product(ctx)
    return _serialize_product(ctx)


@app.delete("/api/products/{product_id}")
def api_delete_product(product_id: str) -> dict[str, Any]:
    """删除商品记录（用于清理测试数据）。"""
    if not EcomLedger().delete_product(product_id):
        raise HTTPException(status_code=404, detail="未找到该商品")
    return {"deleted": True, "product_id": product_id}


@app.post("/api/products/{product_id}/publish")
def api_publish_shopify(product_id: str, req: PublishRequest) -> dict[str, Any]:
    """确认审核通过并推送至独立站店铺。"""
    _, ctx = _get_product_or_404(product_id)
    try:
        ctx = run_publish_step(ctx, publish_immediately=req.publish_immediately)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _serialize_product(ctx)


@app.post("/api/jobs/pipeline")
def api_submit_pipeline_job(req: NewTaskRequest) -> dict[str, Any]:
    """非阻塞提交新品全链路后台任务，立刻返回 JobState。"""
    return submit_pipeline_job(
        source_input=req.source_input,
        estimated_cost_usd=req.estimated_cost_usd,
        image_count=req.image_count,
        generate_video=req.generate_video,
        custom_image_prompt=req.custom_image_prompt,
        custom_video_prompt=req.custom_video_prompt,
        video_size=req.video_size,
        video_ratio=req.video_ratio,
    )


@app.post("/api/jobs/products/{product_id}/redraw")
def api_submit_redraw_job(product_id: str, req: RedrawRequest) -> dict[str, Any]:
    """非阻塞提交按提示词生成/微调图片后台任务，立刻返回 JobState。"""
    if not req.feedback_prompt.strip():
        raise HTTPException(status_code=400, detail="请输入生图提示词")
    try:
        return submit_redraw_job(
            product_id=product_id,
            feedback_prompt=req.feedback_prompt,
            mode=req.mode,
            count=req.count,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="未找到该商品") from exc


@app.post("/api/jobs/products/{product_id}/video")
def api_submit_video_job(
    product_id: str,
    req: VideoGenerateRequest | None = Body(default=None),
) -> dict[str, Any]:
    """非阻塞提交短视频后台任务，支持自定义提示词与比例/清晰度参数。"""
    try:
        return submit_video_job(
            product_id=product_id,
            custom_prompt=req.prompt if req else "",
            video_size=req.size if req else None,
            video_ratio=req.ratio if req else None,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="未找到该商品") from exc


@app.get("/api/jobs")
def api_list_jobs() -> list[dict[str, Any]]:
    """查询运行中及近期后台任务实时进度。"""
    return list_jobs(limit=20)


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    """查询单个后台任务状态快照。"""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="未找到该后台任务")
    return job


@app.get("/")
def index() -> FileResponse:
    """返回运营工作台单页应用入口。"""
    return FileResponse(static_dir / "index.html")
