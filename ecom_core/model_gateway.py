"""模型网关与计费封装：统一对接 DeepSeek（大脑）、生图 API、生视频 API，并支持 MOCK_MODE 零成本调试。"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import base64
import io
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import httpx
from openai import OpenAI
from PIL import Image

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
    "gpt-image-2.6-sunburst": 0.04,
    "Doubao-Seedream-5.0-flash": 0.03,
    "doubao-seedream-5-0-lite": 0.03,
    "doubao-seedream-5-0-pro": 0.05,
    "gpt-image-1": 0.04,
}


def _parse_extra_headers(raw: str, base_url: str = "") -> dict[str, str]:
    """解析生图网关扩展请求头（支持 JSON 对象或分号分隔 k:v；stariver.top 自动补全扩展头）。"""
    parsed: dict[str, str] = {}
    text = (raw or "").strip()
    if text:
        if text.startswith("{"):
            try:
                obj = json.loads(text)
                if isinstance(obj, dict):
                    parsed.update({str(k).strip(): str(v).strip() for k, v in obj.items() if str(k).strip()})
            except Exception:
                pass
        else:
            for seg in text.split(";"):
                if ":" in seg:
                    k, _, v = seg.partition(":")
                    if k.strip():
                        parsed[k.strip()] = v.strip()
    if "stariver.top" in (base_url or "").lower() and "x-openai-actor-authorization" not in {
        k.lower() for k in parsed
    }:
        parsed["x-openai-actor-authorization"] = "local-image-extension"
    return parsed


def _decode_image_b64(raw_b64: str) -> bytes:
    """解码图片 Base64 字符串（自动剥离 data:image/...;base64, 前缀）。"""
    text = (raw_b64 or "").strip()
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1].strip()
    return base64.b64decode(text)


def _extract_image_from_responses(resp_json: dict[str, Any]) -> tuple[bytes | None, str | None]:
    """解析 OpenAI Responses API (/responses) 返回的图像字节或 URL。"""
    for item in resp_json.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "image_generation_call" and item.get("result"):
            return _decode_image_b64(str(item["result"])), None
        if item.get("b64_json"):
            return _decode_image_b64(str(item["b64_json"])), None
        if item.get("url"):
            return None, str(item["url"])
        for part in item.get("content") or []:
            if not isinstance(part, dict):
                continue
            if part.get("b64_json"):
                return _decode_image_b64(str(part["b64_json"])), None
            if part.get("result"):
                return _decode_image_b64(str(part["result"])), None
            img_u = part.get("image_url") or part.get("url")
            if isinstance(img_u, dict):
                img_u = img_u.get("url")
            if isinstance(img_u, str) and img_u.strip():
                val = img_u.strip()
                if val.startswith("data:image/"):
                    return _decode_image_b64(val), None
                return None, val

    if resp_json.get("b64_json"):
        return _decode_image_b64(str(resp_json["b64_json"])), None
    return None, None
_VIDEO_PRICE_PER_CALL = {
    "MiniMax-H3": 0.0125,
}


def _get_video_unit_price_usd(model_name: str, video_size: str | None) -> float:
    """按分辨率计费（768P = ¥0.09 -> $0.0125；2K = ¥0.2201 -> $0.030569，基准汇率 7.2）。"""
    size = (video_size or "768P").strip().upper()
    if "2K" in size:
        return round(0.2201 / 7.2, 6)
    if "768" in size or "minimax" in (model_name or "").lower() or "h3" in (model_name or "").lower():
        return round(0.09 / 7.2, 6)
    return _VIDEO_PRICE_PER_CALL.get(model_name, 0.0125)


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


def _create_mock_product_image(
    save_path: Path,
    title: str,
    variant_idx: int,
    category: str = "智能家居",
) -> None:
    """优先复制本地真实公开商品实拍图，无本地缓存时退化为极简纯色占位（零程序假实物画）。"""
    from ecom_core.data_sources import find_cached_category_image

    save_path.parent.mkdir(parents=True, exist_ok=True)
    seed = sum(ord(ch) * (idx + 1) for idx, ch in enumerate(f"{category}:{title}")) + int(variant_idx)
    cached_real = find_cached_category_image(category, seed_index=seed)
    if cached_real is not None:
        with Image.open(cached_real) as im:
            im.convert("RGB").save(save_path, format="PNG")
        return
    Image.new("RGB", (640, 640), (242, 244, 247)).save(save_path, format="PNG")


def _build_responses_img2img_payload(
    model_name: str,
    prompt: str,
    ref_bytes: bytes,
    mime: str = "image/png",
) -> dict[str, Any]:
    """构造 OpenAI Responses API 多模态参考图生图载荷。"""
    b64_ref = base64.b64encode(ref_bytes).decode("ascii")
    return {
        "model": model_name,
        "input": [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": prompt},
                    {"type": "input_image", "image_url": f"data:{mime};base64,{b64_ref}"},
                ],
            }
        ],
        "tools": [{"type": "image_generation"}],
    }


def _extract_ref_style_hint(ref_path: Path) -> str:
    """用 Pillow 提取参考图尺寸构图与色温亮度特征，作为跨网关简体中文兜底提示增强。"""
    try:
        with Image.open(ref_path) as im:
            w, h = im.size
            aspect = "横构图" if w > h * 1.1 else ("竖构图" if h > w * 1.1 else "方形构图")
            rgb = im.convert("RGB").resize((24, 24))
            pixels = list(rgb.getdata())
            r_avg = sum(p[0] for p in pixels) / max(len(pixels), 1)
            g_avg = sum(p[1] for p in pixels) / max(len(pixels), 1)
            b_avg = sum(p[2] for p in pixels) / max(len(pixels), 1)
            luma = 0.299 * r_avg + 0.587 * g_avg + 0.114 * b_avg
            tone = "暖色调" if r_avg >= b_avg + 10 else ("冷色调" if b_avg >= r_avg + 10 else "中性色调")
            light = "明亮采光" if luma >= 145 else ("暗调氛围光" if luma <= 90 else "柔和均衡光线")
            return f"{w}x{h} {aspect}，{tone}{light}质感"
    except Exception:
        return ""


def generate_product_images(
    ctx: ProductContext,
    prompt: str,
    count: int = 2,
    progress_cb: Callable[[int, int], None] | None = None,
    reference_image_path: str | None = None,
) -> tuple[list[GeneratedAsset], CostItem]:
    """并发调用生图 API 生成多张候选商品图（支持参考图以图生图、MOCK_MODE 与逐张进度回调）。"""
    settings = get_settings()
    start = time.perf_counter()
    media_dir = Path(settings.media_storage_dir) / ctx.product_id
    media_dir.mkdir(parents=True, exist_ok=True)

    ref_file: Path | None = None
    ref_bytes: bytes | None = None
    ref_mime = "image/png"
    ref_hint = ""
    if reference_image_path and Path(reference_image_path).is_file():
        ref_file = Path(reference_image_path)
        ref_bytes = ref_file.read_bytes()
        suf = ref_file.suffix.lower()
        if suf in {".jpg", ".jpeg"}:
            ref_mime = "image/jpeg"
        elif suf == ".webp":
            ref_mime = "image/webp"
        ref_hint = _extract_ref_style_hint(ref_file)

    ref_desc = f"（{ref_hint}）" if ref_hint else ""
    effective_prompt = (prompt or "").strip() or (
        f"商业影棚产品摄影，高度贴合参考图的商品主体造型、构图与光影质感{ref_desc}，高清细节，无文字无水印"
        if ref_file
        else (ctx.raw_title or "极简商业影棚商品主图摄影，自然光影，无文字水印")
    )

    assets: list[GeneratedAsset] = []

    if not settings.is_image_live:
        stored_prompt = effective_prompt
        for i in range(count):
            item_start = time.perf_counter()
            asset_id = f"img_{uuid.uuid4().hex[:8]}"
            file_path = media_dir / f"{asset_id}.png"
            _create_mock_product_image(
                file_path,
                ctx.raw_title or ctx.product_id,
                i,
                category=ctx.category or "智能家居",
            )
            item_ms = max(1, int((time.perf_counter() - item_start) * 1000))
            assets.append(
                GeneratedAsset(
                    asset_id=asset_id,
                    asset_type="image",
                    local_path=str(file_path),
                    preview_url=f"/media/{ctx.product_id}/{asset_id}.png",
                    prompt_used=stored_prompt,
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

    # 真实 HTTP 并发多图生成（支持 /images/edits 参考图重绘、/images/generations 与 /responses）
    base_url = settings.image_base_url.rstrip("/")
    extra_headers = _parse_extra_headers(settings.image_extra_headers, base_url)
    auth_only_headers = {
        "Authorization": f"Bearer {settings.image_api_key}",
        **extra_headers,
    }
    headers = {
        **auth_only_headers,
        "Content-Type": "application/json",
    }
    wire_api = (settings.image_wire_api or "auto").strip().lower()
    is_seedream = "seedream" in settings.image_model.lower()
    unit_price = _IMAGE_PRICE_PER_CALL.get(settings.image_model, 0.04)

    def _parse_images_json(body: dict[str, Any]) -> tuple[bytes | None, str | None]:
        data_list = body.get("data") or []
        if not data_list:
            return None, None
        item = data_list[0]
        if item.get("b64_json"):
            return _decode_image_b64(str(item["b64_json"])), None
        if item.get("url"):
            return None, str(item["url"])
        return None, None

    def _request_images_api(text_prompt: str) -> tuple[bytes | None, str | None]:
        payload: dict[str, Any] = {
            "model": settings.image_model,
            "prompt": text_prompt,
            "size": "2K" if is_seedream else "1024x1024",
        }
        if is_seedream:
            payload["watermark"] = False
        r = httpx.post(f"{base_url}/images/generations", headers=headers, json=payload, timeout=120)
        if wire_api == "auto" and r.status_code in (404, 405, 501):
            return None, None
        r.raise_for_status()
        return _parse_images_json(r.json())

    def _request_images_edits_api(text_prompt: str) -> tuple[bytes | None, str | None]:
        if not ref_file or not ref_bytes:
            return None, None
        r = httpx.post(
            f"{base_url}/images/edits",
            headers=auth_only_headers,
            data={
                "model": settings.image_model,
                "prompt": text_prompt,
                "size": "2K" if is_seedream else "1024x1024",
            },
            files={"image": (ref_file.name, ref_bytes, ref_mime)},
            timeout=120,
        )
        if r.status_code in (400, 404, 405, 415, 422, 501):
            return None, None
        r.raise_for_status()
        return _parse_images_json(r.json())

    def _request_responses_api(text_prompt: str, with_ref: bool = False) -> tuple[bytes | None, str | None]:
        if with_ref and ref_bytes:
            payload = _build_responses_img2img_payload(settings.image_model, text_prompt, ref_bytes, ref_mime)
        else:
            payload = {
                "model": settings.image_model,
                "input": text_prompt,
                "tools": [{"type": "image_generation"}],
            }
        r = httpx.post(f"{base_url}/responses", headers=headers, json=payload, timeout=120)
        if with_ref and r.status_code in (400, 404, 405, 422, 501):
            return None, None
        r.raise_for_status()
        return _extract_image_from_responses(r.json())

    def _gen_one() -> GeneratedAsset:
        item_start = time.perf_counter()
        img_bytes: bytes | None = None
        img_url: str | None = None

        if ref_file and ref_bytes:
            img_bytes, img_url = _request_images_edits_api(effective_prompt)
            if img_bytes is None and not img_url:
                img_bytes, img_url = _request_responses_api(effective_prompt, with_ref=True)
            if img_bytes is None and not img_url:
                fallback_prompt = (
                    f"{effective_prompt}；画面构图与光影氛围贴合参考图特征（{ref_hint}）"
                    if ref_hint
                    else effective_prompt
                )
                img_bytes, img_url = _request_images_api(fallback_prompt)
                if img_bytes is None and not img_url and wire_api == "auto":
                    img_bytes, img_url = _request_responses_api(fallback_prompt, with_ref=False)
        elif wire_api == "responses":
            img_bytes, img_url = _request_responses_api(effective_prompt, with_ref=False)
        else:
            img_bytes, img_url = _request_images_api(effective_prompt)
            if img_bytes is None and not img_url and wire_api == "auto":
                img_bytes, img_url = _request_responses_api(effective_prompt, with_ref=False)

        if img_bytes is None and not img_url:
            raise RuntimeError("生图接口未返回有效图片字节或下载链接")

        asset_id = f"img_{uuid.uuid4().hex[:8]}"
        file_path = media_dir / f"{asset_id}.png"
        if img_bytes is not None:
            file_path.write_bytes(img_bytes)
        elif img_url:
            img_resp = httpx.get(img_url, timeout=60)
            img_resp.raise_for_status()
            file_path.write_bytes(img_resp.content)

        return GeneratedAsset(
            asset_id=asset_id,
            asset_type="image",
            local_path=str(file_path),
            preview_url=f"/media/{ctx.product_id}/{asset_id}.png",
            prompt_used=effective_prompt,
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


class VideoTaskPendingError(RuntimeError):
    """云端生视频任务仍在渲染或转存中（已持久化 task_id，可零费用同步取回）。"""

    def __init__(
        self,
        task_id: str,
        model_name: str = "MiniMax-H3",
        status: str = "in_progress",
        delivery_status: str = "",
        progress: int | None = None,
        detail: str = "",
    ) -> None:
        self.task_id = str(task_id or "").strip()
        self.model_name = str(model_name or "MiniMax-H3").strip()
        self.status = str(status or "in_progress").strip()
        self.delivery_status = str(delivery_status or "").strip()
        self.progress = progress
        pct_hint = f"（进度 {progress}%）" if progress is not None else ""
        stage_hint = (
            "云端已完成渲染并正在转存成品"
            if self.delivery_status == "transferring"
            else "云端仍在队列或渲染中"
        )
        msg = detail or (
            f"{self.model_name} 任务已提交但超出当前等待窗：{stage_hint}{pct_hint}；"
            f"系统已保留凭证，请勿重复提交，点击「同步云端视频」即可零费用取回（task_id={self.task_id}）"
        )
        super().__init__(msg)


def _extract_video_url(data: dict[str, Any]) -> str:
    """兼容多种生视频响应结构的 URL 提取（支持 /videos 与 /video/generations 嵌套格式）。"""
    if not isinstance(data, dict):
        return ""
    candidates: list[dict[str, Any]] = [data]
    inner = data.get("data")
    for sub in (data.get("output"), inner, data.get("metadata"), data.get("content")):
        if isinstance(sub, dict):
            candidates.append(sub)
        elif isinstance(sub, list) and sub and isinstance(sub[0], dict):
            candidates.append(sub[0])
    if isinstance(inner, dict):
        for deep in (inner.get("output"), inner.get("data"), inner.get("metadata"), inner.get("content")):
            if isinstance(deep, dict):
                candidates.append(deep)
            elif isinstance(deep, list) and deep and isinstance(deep[0], dict):
                candidates.append(deep[0])
    for obj in candidates:
        for key in ("url", "video_url", "result_url"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _parse_progress_value(raw_progress: Any) -> int | None:
    """将数字或百分比字符串（如 '99%' / '100%' / 42）解析为 0-100 整数。"""
    if isinstance(raw_progress, bool) or raw_progress is None:
        return None
    if isinstance(raw_progress, (int, float)):
        return max(0, min(100, int(raw_progress)))
    text = str(raw_progress).strip().rstrip("%").strip()
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    try:
        return max(0, min(100, int(float(m.group(1)))))
    except Exception:
        return None


def _extract_video_status_and_progress(data: dict[str, Any]) -> tuple[str, int | None, str]:
    """提取视频异步任务的状态、进度百分比与失败原因。"""
    if not isinstance(data, dict):
        return "", None, ""
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    raw_status = data.get("status") or inner.get("status") or ""
    status = str(raw_status).strip().lower()

    raw_progress = data.get("progress")
    if raw_progress is None:
        raw_progress = inner.get("progress")
    progress = _parse_progress_value(raw_progress)

    err = data.get("error") or inner.get("fail_reason") or data.get("message") or ""
    if isinstance(err, dict):
        err = err.get("message") or json.dumps(err, ensure_ascii=False)
    return status, progress, str(err).strip()


def _extract_video_delivery_status(data: dict[str, Any]) -> str:
    """提取视频网关的转存投递状态（如 Token01 返回的 transferring / ready）。"""
    if not isinstance(data, dict):
        return ""
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    raw = data.get("delivery_status") or inner.get("delivery_status") or ""
    return str(raw).strip().lower()


_VIDEO_MEDIA_UPLOAD_CACHE: dict[tuple[str, float], tuple[str, float]] = {}
_VIDEO_UPLOAD_CACHE_TTL_SEC = 12 * 3600


def _resolve_video_upload_urls(base_url: str) -> list[str]:
    """解析视频网关素材上传地址（优先 Token01 新媒体站 files.token01.net，主站兜底）。"""
    cleaned = (base_url or "https://token01.net/v1").rstrip("/")
    candidates: list[str] = []
    if "token01.net" in cleaned.lower():
        candidates.append("https://files.token01.net/v1/uploads/media")
    fallback_url = f"{cleaned}/uploads/media" if cleaned.endswith("/v1") else f"{cleaned}/v1/uploads/media"
    if fallback_url not in candidates:
        candidates.append(fallback_url)
    return candidates


def upload_media_to_video_gateway(local_path: str | Path) -> str:
    """将本地图片上传至视频网关临时媒体存储（不扣模型额度），返回供 I2V 使用的签名 URL。"""
    src = Path(local_path).resolve()
    if not src.is_file():
        raise RuntimeError(f"首帧主图文件不存在：{src}")

    mtime = src.stat().st_mtime
    cache_key = (str(src), mtime)
    cached = _VIDEO_MEDIA_UPLOAD_CACHE.get(cache_key)
    if cached and (time.time() - cached[1]) < _VIDEO_UPLOAD_CACHE_TTL_SEC:
        return cached[0]

    raw_bytes = src.read_bytes()
    if not raw_bytes:
        raise RuntimeError(f"首帧主图文件为空：{src}")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as im_check:
            fmt = (im_check.format or "").upper()
        if fmt == "JPEG":
            ext, mime = ".jpg", "image/jpeg"
        elif fmt == "WEBP":
            ext, mime = ".webp", "image/webp"
        elif fmt == "PNG":
            ext, mime = ".png", "image/png"
        else:
            with Image.open(io.BytesIO(raw_bytes)) as im_conv:
                buf = io.BytesIO()
                im_conv.convert("RGB").save(buf, format="JPEG", quality=92)
                raw_bytes = buf.getvalue()
            ext, mime = ".jpg", "image/jpeg"
    except Exception as exc:
        raise RuntimeError(f"读取或校验首帧主图格式失败：{exc}") from exc

    settings = get_settings()
    headers = {"Authorization": f"Bearer {settings.video_api_key}"}
    fname = f"{src.stem}{ext}"
    last_err = "未尝试上传"

    for up_url in _resolve_video_upload_urls(settings.video_base_url):
        try:
            resp = httpx.post(
                up_url,
                headers=headers,
                files={"file": (fname, raw_bytes, mime)},
                timeout=45,
            )
            if resp.status_code == 200:
                body = resp.json() if resp.content else {}
                data_obj = body.get("data") if isinstance(body.get("data"), dict) else {}
                media_url = str(body.get("url") or data_obj.get("url") or "").strip()
                if media_url:
                    _VIDEO_MEDIA_UPLOAD_CACHE[cache_key] = (media_url, time.time())
                    return media_url
                last_err = f"接口返回成功但缺少 url 字段：{str(body)[:240]}"
            else:
                last_err = f"HTTP {resp.status_code}: {resp.text[:240]}"
        except Exception as exc:
            last_err = str(exc)

    raise RuntimeError(f"上传首帧主图至视频网关失败：{last_err}")


def _build_i2v_motion_prompt(prompt: str) -> str:
    """在发往模型的请求体内叠加首帧主体保真中文约束（不污染存储的原始提示词）。"""
    cleaned = (prompt or "").strip()
    low = cleaned.lower()
    if any(
        k in low
        for k in (
            "严格保持首帧",
            "以首帧商品为准",
            "首帧商品造型",
            "first frame",
            "keep the exact product",
            "anchor image",
            "from the reference image",
        )
    ):
        return cleaned
    return (
        "严格保持首帧画面中的商品造型、结构比例、材质纹理与环境背景不变，"
        f"仅施加平稳电影级运镜与柔和自然光影动态：{cleaned}"
    )


def _build_video_payload(
    prompt: str,
    model_name: str,
    video_size: str,
    video_ratio: str,
    first_frame_url: str | None = None,
    reference_image_urls: list[str] | None = None,
) -> dict[str, Any]:
    """构建视频生成提交载荷（支持纯文生 T2V、首帧图生 I2V 与多图参考，严格遵循互斥约束）。"""
    is_minimax = "minimax" in model_name.lower() or "h3" in model_name.lower()
    default_size = "768P" if is_minimax else "720P"
    payload: dict[str, Any] = {
        "model": model_name,
        "prompt": prompt,
        "size": video_size or default_size,
        "duration": 5,
    }
    first_frame = (first_frame_url or "").strip()
    norm_ratio = (video_ratio or "").strip()

    if first_frame:
        # Token01 MiniMax-H3 官方规范：first_frame_url 与 image / reference_images 互斥
        payload["first_frame_url"] = first_frame
        if norm_ratio and norm_ratio.lower() not in {"adaptive", "auto"}:
            payload["metadata"] = {"parameters": {"ratio": norm_ratio}}
        return payload

    ref_urls = [str(u).strip() for u in (reference_image_urls or []) if str(u).strip()][:9]
    if ref_urls:
        payload["reference_images"] = ref_urls
        if norm_ratio and norm_ratio.lower() not in {"adaptive", "auto"}:
            payload["metadata"] = {"parameters": {"ratio": norm_ratio}}
        return payload

    if is_minimax or norm_ratio:
        payload["metadata"] = {
            "parameters": {
                "ratio": norm_ratio or "16:9",
            }
        }
    return payload


def query_video_task_remote(task_id: str) -> dict[str, Any]:
    """零费用只读查询云端视频任务状态、转存标记（transferring）与成品下载地址。"""
    tid = str(task_id or "").strip()
    if not tid:
        return {
            "task_id": "",
            "status": "unknown",
            "delivery_status": "",
            "progress": None,
            "video_url": "",
            "fail_reason": "",
            "raw": {},
        }
    settings = get_settings()
    base_url = settings.video_base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {settings.video_api_key}"}

    # 优先 /video/generations/{tid} 以获取完整的 delivery_status / fail_reason，再由 /videos/{tid} 补全 URL
    poll_urls = [
        f"{base_url}/video/generations/{tid}",
        f"{base_url}/videos/{tid}",
    ]
    merged_status = ""
    merged_delivery = ""
    merged_progress: int | None = None
    merged_url = ""
    merged_fail = ""
    raw_payload: dict[str, Any] = {}

    for p_url in poll_urls:
        try:
            resp = httpx.get(p_url, headers=headers, timeout=15)
            if resp.status_code != 200:
                continue
            body = resp.json()
            if not isinstance(body, dict):
                continue
            raw_payload = body
            st, prog, fail_msg = _extract_video_status_and_progress(body)
            d_st = _extract_video_delivery_status(body)
            v_url = _extract_video_url(body)

            if d_st and not merged_delivery:
                merged_delivery = d_st
            if st and (
                not merged_status
                or st in {"failed", "failure", "error", "canceled", "cancelled", "success", "completed"}
            ):
                merged_status = st
            if prog is not None:
                merged_progress = prog if merged_progress is None else max(merged_progress, prog)
            if fail_msg and not merged_fail:
                merged_fail = fail_msg
            if v_url and not merged_url:
                merged_url = v_url

            if merged_url or merged_status in {"failed", "failure", "error", "canceled", "cancelled"}:
                break
        except Exception:
            continue

    return {
        "task_id": tid,
        "status": merged_status or "unknown",
        "delivery_status": merged_delivery,
        "progress": merged_progress,
        "video_url": merged_url,
        "fail_reason": merged_fail,
        "raw": raw_payload,
    }


def download_video_to_asset(
    ctx: ProductContext,
    video_url: str,
    *,
    prompt: str,
    model_name: str,
    provider_name: str,
    video_size: str,
    duration_ms: int = 0,
    source_asset_id: str = "",
    source_image_url: str = "",
    generation_mode: str = "t2v",
    remote_task_id: str = "",
) -> tuple[GeneratedAsset, CostItem]:
    """下载成品 MP4 至本地媒体目录（含 1 次容错重试），构造 GeneratedAsset 与 CostItem。"""
    settings = get_settings()
    media_dir = Path(settings.media_storage_dir) / ctx.product_id
    media_dir.mkdir(parents=True, exist_ok=True)
    asset_id = f"vid_{uuid.uuid4().hex[:8]}"
    file_path = media_dir / f"{asset_id}.mp4"

    last_exc: Exception | None = None
    content = b""
    for attempt in range(2):
        try:
            vid_resp = httpx.get(video_url, timeout=120)
            vid_resp.raise_for_status()
            if not vid_resp.content:
                raise RuntimeError("云端视频下载地址返回空文件")
            content = vid_resp.content
            break
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(1.5)
    if not content:
        raise RuntimeError(f"下载成品视频失败：{last_exc}")

    file_path.write_bytes(content)
    unit_price = _get_video_unit_price_usd(model_name, video_size)
    is_i2v = generation_mode == "i2v_first_frame"
    asset = GeneratedAsset(
        asset_id=asset_id,
        asset_type="video",
        local_path=str(file_path),
        preview_url=f"/media/{ctx.product_id}/{asset_id}.mp4",
        prompt_used=prompt,
        adopted=True,
        model_used=model_name,
        duration_ms=max(0, int(duration_ms)),
        cost_usd=unit_price,
        source_asset_id=source_asset_id if is_i2v else "",
        source_image_url=source_image_url if is_i2v else "",
        generation_mode=generation_mode,
        remote_task_id=str(remote_task_id or "").strip(),
    )
    cost = CostItem(
        stage="video",
        provider=provider_name,
        model=model_name,
        cost_usd=unit_price,
        duration_ms=max(0, int(duration_ms)),
        is_mock=False,
    )
    return asset, cost


def generate_product_video(
    ctx: ProductContext,
    prompt: str,
    progress_cb: Callable[[int, str], None] | None = None,
    video_size: str | None = None,
    video_ratio: str | None = None,
    source_image_path: str | None = None,
    source_asset_id: str = "",
    source_image_url: str = "",
    use_first_frame: bool = True,
    on_task_submitted: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[GeneratedAsset | None, CostItem]:
    """调用 token01.net 生视频接口（提交即持久化凭证 + transferring 自适应宽限 + 默认锁定首帧 I2V）。"""
    settings = get_settings()
    model_name = settings.video_model or "MiniMax-H3"
    is_minimax = "minimax" in model_name.lower() or "h3" in model_name.lower()
    provider_name = "token01-minimax-h3" if is_minimax else "token01-video"
    start = time.perf_counter()
    media_dir = Path(settings.media_storage_dir) / ctx.product_id
    media_dir.mkdir(parents=True, exist_ok=True)

    effective_src: Path | None = None
    if use_first_frame and source_image_path:
        cand = Path(source_image_path)
        if cand.is_file():
            effective_src = cand

    if not settings.is_video_live:
        asset: GeneratedAsset | None = None
        if os.environ.get("ECOM_SIM_VIDEO_MP4", "1").strip().lower() in {"1", "true", "yes"}:
            from ecom_core.data_sources import render_kenburns_promo_video

            vid_id = f"vid_{uuid.uuid4().hex[:8]}"
            vid_path = media_dir / f"{vid_id}.mp4"
            ok = render_kenburns_promo_video(
                source_image_path=effective_src,
                output_mp4_path=vid_path,
                title=ctx.raw_title or ctx.product_id,
                ratio=video_ratio or settings.video_ratio or "16:9",
            )
            if ok:
                gen_mode_sim = "i2v_first_frame" if effective_src else "sim_text2video"
                asset = GeneratedAsset(
                    asset_id=vid_id,
                    asset_type="video",
                    local_path=str(vid_path),
                    preview_url=f"/media/{ctx.product_id}/{vid_id}.mp4",
                    prompt_used=prompt,
                    adopted=True,
                    model_used="local-kenburns-h264",
                    duration_ms=max(1, int((time.perf_counter() - start) * 1000)),
                    cost_usd=0.0,
                    source_asset_id=source_asset_id if effective_src else "",
                    source_image_url=source_image_url if effective_src else "",
                    generation_mode=gen_mode_sim,
                )
        if progress_cb:
            progress_cb(100, "已完成")
        cost = CostItem(
            stage="video",
            provider="mock-video",
            model=asset.model_used if asset else model_name,
            cost_usd=0.0,
            duration_ms=max(1, int((time.perf_counter() - start) * 1000)),
            is_mock=True,
        )
        return asset, cost

    first_frame_url: str | None = None
    if effective_src is not None:
        if progress_cb:
            progress_cb(3, "上传首帧主图")
        first_frame_url = upload_media_to_video_gateway(effective_src)

    base_url = settings.video_base_url.rstrip("/")
    submit_endpoint = f"{base_url}/video/generations"
    headers = {
        "Authorization": f"Bearer {settings.video_api_key}",
        "Content-Type": "application/json",
    }
    effective_size = (video_size or "").strip() or settings.video_size
    if first_frame_url:
        effective_ratio = (video_ratio or "").strip()
        wire_prompt = _build_i2v_motion_prompt(prompt)
        gen_mode = "i2v_first_frame"
    else:
        effective_ratio = (video_ratio or "").strip() or settings.video_ratio
        wire_prompt = prompt
        gen_mode = "t2v"

    payload = _build_video_payload(
        prompt=wire_prompt,
        model_name=model_name,
        video_size=effective_size,
        video_ratio=effective_ratio,
        first_frame_url=first_frame_url,
    )

    if progress_cb:
        progress_cb(5, "提交图生视频任务" if first_frame_url else "提交任务")

    resp = httpx.post(submit_endpoint, headers=headers, json=payload, timeout=60)
    if resp.status_code == 400 and first_frame_url and "metadata" in payload:
        # 部分首帧图生视频渠道不接受显式比例覆盖，剥离 metadata 自动重试一次（400 未立项不扣费）
        retry_payload = dict(payload)
        retry_payload.pop("metadata", None)
        resp = httpx.post(submit_endpoint, headers=headers, json=retry_payload, timeout=60)
    resp.raise_for_status()
    resp_json = resp.json()
    video_url = _extract_video_url(resp_json)

    inner_submit = resp_json.get("data") if isinstance(resp_json.get("data"), dict) else {}
    task_id = str(resp_json.get("task_id") or resp_json.get("id") or inner_submit.get("task_id") or "").strip()

    if task_id and on_task_submitted is not None:
        try:
            on_task_submitted(
                {
                    "task_id": task_id,
                    "model_used": model_name,
                    "provider": provider_name,
                    "video_size": effective_size,
                    "video_ratio": effective_ratio,
                    "prompt_used": prompt,
                    "source_asset_id": source_asset_id if first_frame_url else "",
                    "source_image_url": source_image_url if first_frame_url else "",
                    "generation_mode": gen_mode,
                    "status": "submitted",
                    "delivery_status": _extract_video_delivery_status(resp_json),
                    "progress": 5,
                }
            )
        except Exception:
            pass

    last_status = "submitted"
    last_delivery = ""
    last_prog: int | None = None

    if not video_url and task_id:
        if progress_cb:
            progress_cb(8, "排队中")

        base_timeout = max(5, int(settings.video_poll_timeout_sec or 600))
        grace_sec = max(0, int(settings.video_transfer_grace_sec or 360))
        max_budget = float(base_timeout)
        grace_applied = False
        virtual_elapsed = 0.0

        while not video_url and virtual_elapsed < max_budget:
            if virtual_elapsed < 60.0:
                sleep_sec = 3.0
            elif virtual_elapsed < 240.0:
                sleep_sec = 5.0
            else:
                sleep_sec = 6.0

            iter_start = time.monotonic()
            time.sleep(min(sleep_sec, max(0.05, max_budget - virtual_elapsed)))
            remote = query_video_task_remote(task_id)
            real_step = max(0.0, time.monotonic() - iter_start)
            virtual_elapsed += max(real_step, sleep_sec)

            if remote.get("video_url"):
                video_url = str(remote["video_url"])
                break

            status = str(remote.get("status") or "")
            raw_prog = remote.get("progress")
            fail_reason = str(remote.get("fail_reason") or "")
            delivery_status = str(remote.get("delivery_status") or "")

            if status and status != "unknown":
                last_status = status
            if delivery_status:
                last_delivery = delivery_status
            if raw_prog is not None:
                last_prog = int(raw_prog)

            if status in {"failed", "failure", "error", "canceled", "cancelled"}:
                raise RuntimeError(f"{model_name} 生视频失败：{fail_reason or remote.get('raw')}")

            if not grace_applied and (
                delivery_status == "transferring" or (raw_prog is not None and raw_prog >= 95)
            ):
                max_budget = float(base_timeout + grace_sec)
                grace_applied = True

            if progress_cb:
                if delivery_status == "transferring":
                    mapped = min(94, max(88, int(raw_prog) if raw_prog is not None else 90))
                    stage_label = f"云端转存成品中 {raw_prog}%" if raw_prog is not None else "云端转存成品中"
                elif raw_prog is not None and raw_prog > 0:
                    mapped = min(92, max(12, int(10 + raw_prog * 0.82)))
                    stage_label = (
                        "排队中"
                        if status in {"queued", "pending", "submitted"}
                        else f"视频渲染中 {raw_prog}%"
                    )
                else:
                    mapped = min(88, int(10 + (virtual_elapsed / max(120.0, max_budget)) * 78))
                    stage_label = "排队中" if status in {"queued", "pending", "submitted"} else "视频渲染中"
                progress_cb(mapped, stage_label)

    if not video_url:
        if task_id:
            raise VideoTaskPendingError(
                task_id=task_id,
                model_name=model_name,
                status="transferring" if last_delivery == "transferring" else last_status,
                delivery_status=last_delivery,
                progress=last_prog,
            )
        raise RuntimeError(f"{model_name} 未返回有效任务 ID 或视频链接")

    if progress_cb:
        progress_cb(95, "下载视频")

    total_ms = int((time.perf_counter() - start) * 1000)
    asset, cost = download_video_to_asset(
        ctx,
        video_url,
        prompt=prompt,
        model_name=model_name,
        provider_name=provider_name,
        video_size=effective_size,
        duration_ms=total_ms,
        source_asset_id=source_asset_id,
        source_image_url=source_image_url,
        generation_mode=gen_mode,
        remote_task_id=task_id,
    )

    if progress_cb:
        progress_cb(100, "已完成")
    return asset, cost
