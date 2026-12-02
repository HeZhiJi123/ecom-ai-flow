"""模型网关与计费封装：统一对接 DeepSeek（大脑）、生图 API、生视频 API，并支持 MOCK_MODE 零成本调试。"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import base64
import json
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import httpx
from openai import OpenAI
from PIL import Image, ImageDraw

from ecom_core.config import get_settings
from ecom_core.models import CostItem, GeneratedAsset, ProductContext


# 常见模型单价估算（美元），用于 MVP 单品成本统计
_LLM_PRICE_PER_1M = {
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
}
_IMAGE_PRICE_PER_CALL = {
    "Doubao-Seedream-5.0-flash": 0.03,
    "doubao-seedream-5-0-lite": 0.03,
    "doubao-seedream-5-0-pro": 0.05,
    "gpt-image-1": 0.04,
}
_VIDEO_PRICE_PER_CALL = {
    "MiniMax-H3": 0.12,
}


def call_llm_json(
    stage: str,
    system_prompt: str,
    user_prompt: str,
    mock_fallback: dict[str, Any],
) -> tuple[dict[str, Any], CostItem]:
    """调用大模型返回 JSON，并自动生成 CostItem 成本记录。"""
    settings = get_settings()
    start = time.perf_counter()

    if not settings.is_llm_live:
        duration_ms = int((time.perf_counter() - start) * 1000) + 120
        cost = CostItem(
            stage=stage,
            provider="mock-llm",
            model=settings.llm_model,
            input_tokens=320,
            output_tokens=280,
            cost_usd=0.0,
            duration_ms=duration_ms,
            is_mock=True,
        )
        return mock_fallback, cost

    client = OpenAI(api_key=settings.llm_api_key, base_url=settings.llm_base_url)
    resp = client.chat.completions.create(
        model=settings.llm_model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
        temperature=0.4,
    )
    duration_ms = int((time.perf_counter() - start) * 1000)
    content = resp.choices[0].message.content or "{}"
    data = json.loads(content)

    usage = resp.usage
    in_tok = usage.prompt_tokens if usage else 0
    out_tok = usage.completion_tokens if usage else 0
    in_price, out_price = _LLM_PRICE_PER_1M.get(settings.llm_model, (0.30, 1.20))
    cost_usd = round((in_tok * in_price + out_tok * out_price) / 1_000_000, 6)

    cost = CostItem(
        stage=stage,
        provider="deepseek" if "deepseek" in settings.llm_base_url else "openai-compat",
        model=settings.llm_model,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=cost_usd,
        duration_ms=duration_ms,
        is_mock=False,
    )
    return data, cost


def _create_mock_product_image(save_path: Path, title: str, variant_idx: int) -> None:
    """生成本地高颜值 Mock 商品场景样图，便于零成本联调审核台对比功能。"""
    palettes = [
        ((245, 240, 232), (45, 55, 72), "Lifestyle Studio Scene"),
        ((232, 241, 245), (26, 54, 93), "Minimalist Desk Scene"),
        ((244, 236, 247), (68, 51, 122), "Warm Home Detail Shot"),
    ]
    bg, accent, scene_label = palettes[variant_idx % len(palettes)]
    img = Image.new("RGB", (800, 800), color=bg)
    draw = ImageDraw.Draw(img)

    # 绘制卡片边框与中心商品占位块
    draw.rectangle([40, 40, 760, 760], outline=accent, width=4)
    draw.rounded_rectangle([180, 160, 620, 560], radius=24, fill=(255, 255, 255), outline=accent, width=3)
    draw.text((220, 320), f"AI GENERATED #{variant_idx + 1}", fill=accent)
    draw.text((220, 360), scene_label, fill=(100, 116, 139))
    short_title = (title[:36] + "...") if len(title) > 36 else title
    draw.text((100, 630), f"Product: {short_title}", fill=accent)
    draw.text((100, 670), "Mock preview (Configure IMAGE_API_KEY in .env for real generation)", fill=(120, 120, 120))
    img.save(save_path, format="PNG")


def generate_product_images(
    ctx: ProductContext,
    prompt: str,
    count: int = 2,
    progress_cb: Callable[[int, int], None] | None = None,
) -> tuple[list[GeneratedAsset], CostItem]:
    """并发调用生图 API 生成多张候选商品图（支持 MOCK_MODE 与逐张进度回调）。"""
    settings = get_settings()
    start = time.perf_counter()
    media_dir = Path(settings.media_storage_dir) / ctx.product_id
    media_dir.mkdir(parents=True, exist_ok=True)

    assets: list[GeneratedAsset] = []

    if not settings.is_image_live:
        for i in range(count):
            item_start = time.perf_counter()
            asset_id = f"img_{uuid.uuid4().hex[:8]}"
            file_path = media_dir / f"{asset_id}.png"
            _create_mock_product_image(file_path, ctx.raw_title or ctx.product_id, i)
            item_ms = max(1, int((time.perf_counter() - item_start) * 1000))
            assets.append(
                GeneratedAsset(
                    asset_id=asset_id,
                    asset_type="image",
                    local_path=str(file_path),
                    preview_url=f"/media/{ctx.product_id}/{asset_id}.png",
                    prompt_used=prompt,
                    adopted=True,
                    model_used=settings.image_model,
                    duration_ms=item_ms,
                    cost_usd=0.0,
                )
            )
            if progress_cb:
                progress_cb(i + 1, count)
        cost = CostItem(
            stage="image",
            provider="mock-image",
            model=settings.image_model,
            cost_usd=0.0,
            duration_ms=int((time.perf_counter() - start) * 1000) + 200,
            is_mock=True,
        )
        return assets, cost

    # 真实 HTTP 并发多图生成（严格对齐 token01.net / OpenAI 兼容 /images/generations 格式）
    base_url = settings.image_base_url.rstrip("/")
    endpoint = f"{base_url}/images/generations"
    headers = {
        "Authorization": f"Bearer {settings.image_api_key}",
        "Content-Type": "application/json",
    }
    is_seedream = "seedream" in settings.image_model.lower()
    unit_price = _IMAGE_PRICE_PER_CALL.get(settings.image_model, 0.03)

    def _gen_one() -> GeneratedAsset:
        item_start = time.perf_counter()
        payload: dict[str, Any] = {
            "model": settings.image_model,
            "prompt": prompt,
            "size": "2K" if is_seedream else "1024x1024",
        }
        if is_seedream:
            payload["watermark"] = False

        r = httpx.post(endpoint, headers=headers, json=payload, timeout=120)
        r.raise_for_status()
        resp_json = r.json()
        data_list = resp_json.get("data") or []
        if not data_list:
            raise RuntimeError(f"生图接口未返回图片数据：{resp_json}")
        item = data_list[0]

        asset_id = f"img_{uuid.uuid4().hex[:8]}"
        file_path = media_dir / f"{asset_id}.png"
        if item.get("b64_json"):
            file_path.write_bytes(base64.b64decode(item["b64_json"]))
        elif item.get("url"):
            img_resp = httpx.get(item["url"], timeout=60)
            img_resp.raise_for_status()
            file_path.write_bytes(img_resp.content)
        else:
            raise RuntimeError(f"生图响应缺少 url 或 b64_json：{item}")

        return GeneratedAsset(
            asset_id=asset_id,
            asset_type="image",
            local_path=str(file_path),
            preview_url=f"/media/{ctx.product_id}/{asset_id}.png",
            prompt_used=prompt,
            adopted=True,
            model_used=settings.image_model,
            duration_ms=int((time.perf_counter() - item_start) * 1000),
            cost_usd=unit_price,
        )

    if count <= 1:
        assets.append(_gen_one())
        if progress_cb:
            progress_cb(1, 1)
    else:
        with ThreadPoolExecutor(max_workers=min(count, 4)) as pool:
            futures = [pool.submit(_gen_one) for _ in range(count)]
            done_cnt = 0
            for fut in as_completed(futures):
                assets.append(fut.result())
                done_cnt += 1
                if progress_cb:
                    progress_cb(done_cnt, count)

    cost = CostItem(
        stage="image",
        provider="seedream" if is_seedream else "image-api",
        model=settings.image_model,
        cost_usd=round(unit_price * count, 4),
        duration_ms=int((time.perf_counter() - start) * 1000),
        is_mock=False,
    )
    return assets, cost


def _extract_video_url(data: dict[str, Any]) -> str:
    """兼容多种生视频响应结构的 URL 提取（支持 /videos 与 /video/generations 嵌套格式）。"""
    candidates: list[dict[str, Any]] = [data]
    for sub in (data.get("output"), data.get("data")):
        if isinstance(sub, dict):
            candidates.append(sub)
        elif isinstance(sub, list) and sub and isinstance(sub[0], dict):
            candidates.append(sub[0])
    for obj in candidates:
        for key in ("url", "video_url", "result_url"):
            if obj.get(key):
                return str(obj[key])
    return ""


def _extract_video_status_and_progress(data: dict[str, Any]) -> tuple[str, int | None, str]:
    """提取视频异步任务的状态、进度百分比与失败原因。"""
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    raw_status = data.get("status") or inner.get("status") or ""
    status = str(raw_status).strip().lower()

    raw_progress = data.get("progress")
    if raw_progress is None:
        raw_progress = inner.get("progress")
    progress: int | None = None
    if isinstance(raw_progress, (int, float)):
        progress = max(0, min(100, int(raw_progress)))

    err = data.get("error") or inner.get("fail_reason") or data.get("message") or ""
    if isinstance(err, dict):
        err = err.get("message") or json.dumps(err, ensure_ascii=False)
    return status, progress, str(err).strip()


def _build_video_payload(
    prompt: str,
    model_name: str,
    video_size: str,
    video_ratio: str,
) -> dict[str, Any]:
    """构建视频生成提交载荷（兼容 MiniMax-H3 参数规范）。"""
    is_minimax = "minimax" in model_name.lower() or "h3" in model_name.lower()
    default_size = "768P" if is_minimax else "720P"
    payload: dict[str, Any] = {
        "model": model_name,
        "prompt": prompt,
        "size": video_size or default_size,
        "duration": 5,
    }
    if is_minimax or video_ratio:
        payload["metadata"] = {
            "parameters": {
                "ratio": video_ratio or "16:9",
            }
        }
    return payload


def generate_product_video(
    ctx: ProductContext,
    prompt: str,
    progress_cb: Callable[[int, str], None] | None = None,
    video_size: str | None = None,
    video_ratio: str | None = None,
) -> tuple[GeneratedAsset | None, CostItem]:
    """调用 token01.net 生视频接口（默认 MiniMax-H3，双端点轮询 + 实时进度回调）。"""
    settings = get_settings()
    model_name = settings.video_model or "MiniMax-H3"
    is_minimax = "minimax" in model_name.lower() or "h3" in model_name.lower()
    provider_name = "token01-minimax-h3" if is_minimax else "token01-video"
    start = time.perf_counter()
    media_dir = Path(settings.media_storage_dir) / ctx.product_id
    media_dir.mkdir(parents=True, exist_ok=True)

    if not settings.is_video_live:
        if progress_cb:
            progress_cb(100, "已完成")
        cost = CostItem(
            stage="video",
            provider="mock-video",
            model=model_name,
            cost_usd=0.0,
            duration_ms=int((time.perf_counter() - start) * 1000) + 180,
            is_mock=True,
        )
        return None, cost

    base_url = settings.video_base_url.rstrip("/")
    submit_endpoint = f"{base_url}/video/generations"
    headers = {
        "Authorization": f"Bearer {settings.video_api_key}",
        "Content-Type": "application/json",
    }
    effective_size = (video_size or "").strip() or settings.video_size
    effective_ratio = (video_ratio or "").strip() or settings.video_ratio
    payload = _build_video_payload(
        prompt=prompt,
        model_name=model_name,
        video_size=effective_size,
        video_ratio=effective_ratio,
    )

    if progress_cb:
        progress_cb(5, "提交任务")

    resp = httpx.post(submit_endpoint, headers=headers, json=payload, timeout=60)
    resp.raise_for_status()
    resp_json = resp.json()
    video_url = _extract_video_url(resp_json)

    inner_submit = resp_json.get("data") if isinstance(resp_json.get("data"), dict) else {}
    task_id = resp_json.get("task_id") or resp_json.get("id") or inner_submit.get("task_id")

    if not video_url and task_id:
        if progress_cb:
            progress_cb(8, "排队中")

        poll_urls = [
            f"{base_url}/videos/{task_id}",
            f"{base_url}/video/generations/{task_id}",
        ]
        # 最长等待 300 秒（每 2.5 秒轮询一次）
        for _ in range(120):
            time.sleep(2.5)
            poll_json: dict[str, Any] | None = None
            for p_url in poll_urls:
                try:
                    poll = httpx.get(p_url, headers=headers, timeout=15)
                    if poll.status_code == 200:
                        poll_json = poll.json()
                        break
                except Exception:
                    continue

            if not poll_json:
                continue

            video_url = _extract_video_url(poll_json)
            if video_url:
                break

            status, raw_prog, fail_reason = _extract_video_status_and_progress(poll_json)
            if status in {"failed", "failure", "error", "canceled", "cancelled"}:
                raise RuntimeError(f"{model_name} 生视频失败：{fail_reason or poll_json}")

            if progress_cb:
                elapsed = time.perf_counter() - start
                if raw_prog is not None and raw_prog > 0:
                    mapped = min(92, max(12, int(10 + raw_prog * 0.82)))
                else:
                    mapped = min(88, int(10 + (elapsed / 140.0) * 78))
                stage_label = "排队中" if status in {"queued", "pending", "submitted"} else "视频渲染中"
                progress_cb(mapped, stage_label)

    if not video_url:
        raise RuntimeError(f"{model_name} 生成超时或未返回视频链接（task_id={task_id}）")

    if progress_cb:
        progress_cb(95, "下载视频")

    asset_id = f"vid_{uuid.uuid4().hex[:8]}"
    file_path = media_dir / f"{asset_id}.mp4"
    vid_bytes = httpx.get(video_url, timeout=120)
    vid_bytes.raise_for_status()
    file_path.write_bytes(vid_bytes.content)

    if progress_cb:
        progress_cb(100, "已完成")

    total_ms = int((time.perf_counter() - start) * 1000)
    unit_price = _VIDEO_PRICE_PER_CALL.get(model_name, 0.12 if is_minimax else 0.15)
    asset = GeneratedAsset(
        asset_id=asset_id,
        asset_type="video",
        local_path=str(file_path),
        preview_url=f"/media/{ctx.product_id}/{asset_id}.mp4",
        prompt_used=prompt,
        adopted=True,
        model_used=model_name,
        duration_ms=total_ms,
        cost_usd=unit_price,
    )
    cost = CostItem(
        stage="video",
        provider=provider_name,
        model=model_name,
        cost_usd=unit_price,
        duration_ms=total_ms,
        is_mock=False,
    )
    return asset, cost
