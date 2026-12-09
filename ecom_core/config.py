"""全局配置热加载模块：每次获取配置时实时读取 .env，并提供各模块真实可用性单一真相源。"""

import os
from pathlib import Path
import threading
from pydantic import BaseModel

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
_PLACEHOLDER_MARKERS = ("your_", "shpat_xxx", "placeholder", "change_me")
# 仅驻留内存的线下演示降级开关（绝不写回 .env）
_RUNTIME_OFFLINE_DEMO = False
_DOTENV_LOCK = threading.Lock()
_DOTENV_CACHE_KEY: tuple[int, int] | None = None
_DOTENV_CACHE_VAL: dict[str, str] = {}


def set_offline_demo_mode(enabled: bool) -> bool:
    """设置内存级离线演示开关（方便线下无网或弱网环境一键流畅演示）。"""
    global _RUNTIME_OFFLINE_DEMO
    _RUNTIME_OFFLINE_DEMO = bool(enabled)
    return _RUNTIME_OFFLINE_DEMO


def is_offline_demo_mode() -> bool:
    """返回当前是否开启了内存级离线演示模式。"""
    return _RUNTIME_OFFLINE_DEMO


def _read_dotenv_dict() -> dict[str, str]:
    """按文件 mtime/size 缓存解析项目根目录 .env 文件内容（修改即热生效，零多余磁盘 IO）。"""
    global _DOTENV_CACHE_KEY, _DOTENV_CACHE_VAL
    if not _ENV_PATH.exists():
        return {}
    try:
        st = _ENV_PATH.stat()
        key = (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        key = None

    with _DOTENV_LOCK:
        if key is not None and _DOTENV_CACHE_KEY == key:
            return dict(_DOTENV_CACHE_VAL)
        result: dict[str, str] = {}
        for line in _ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key_name, _, val = line.partition("=")
            result[key_name.strip()] = val.strip().strip('"').strip("'")
        _DOTENV_CACHE_KEY = key
        _DOTENV_CACHE_VAL = dict(result)
        return dict(result)


def _get_val(key: str, default: str, dotenv_map: dict[str, str]) -> str:
    """配置读取优先级：.env 最新值 > 进程环境变量（无 .env 时回退） > 默认值。"""
    if key in dotenv_map:
        return dotenv_map[key]
    return os.environ.get(key, default)


def _as_bool(val: str, default: bool = False) -> bool:
    if not val:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(val: str, default: int, min_v: int, max_v: int) -> int:
    """安全解析整数字段并限制合法边界。"""
    try:
        parsed = int(str(val or "").strip())
    except Exception:
        return default
    return max(min_v, min(max_v, parsed))


def _is_real_secret(val: str) -> bool:
    """判断凭据是否为非空且非模板占位符。"""
    cleaned = val.strip().lower()
    if not cleaned:
        return False
    return not any(marker in cleaned for marker in _PLACEHOLDER_MARKERS)


class Settings(BaseModel):
    """系统运行时配置项（含单模块真实模式判断属性）。"""

    mock_mode_raw: str = "auto"
    mock_mode: bool = False

    # 1. 大模型大脑（默认 DeepSeek）
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"

    # 2. 生图模型（默认 stariver.top gpt-image-2.6-sunburst，兼容 /images/generations 与 /responses）
    image_api_key: str = ""
    image_base_url: str = "https://stariver.top/v1"
    image_model: str = "gpt-image-2.6-sunburst"
    image_wire_api: str = "auto"
    image_extra_headers: str = ""

    # 3. 图生视频模型（默认 token01.net MiniMax-H3）
    enable_video_gen: bool = False
    video_api_key: str = ""
    video_base_url: str = "https://token01.net/v1"
    video_model: str = "MiniMax-H3"
    video_size: str = "768P"
    video_ratio: str = "16:9"
    video_poll_timeout_sec: int = 600
    video_transfer_grace_sec: int = 360

    # 4. Shopify 独立站配置
    shopify_shop_domain: str = ""
    shopify_access_token: str = ""
    shopify_api_version: str = "2025-10"

    # 5. 存储与服务端口配置
    ecom_db_path: str = "./storage/ecommerce_mvp.db"
    media_storage_dir: str = "./storage/media"
    ops_dashboard_port: int = 8501
    langflow_host: str = "127.0.0.1"
    langflow_port: int = 7860

    @property
    def is_llm_live(self) -> bool:
        """大脑模型是否处于真实调用模式。"""
        return (not self.mock_mode) and _is_real_secret(self.llm_api_key)

    @property
    def is_image_live(self) -> bool:
        """生图模型是否处于真实调用模式。"""
        return (not self.mock_mode) and _is_real_secret(self.image_api_key)

    @property
    def is_video_live(self) -> bool:
        """短视频模型是否处于真实调用模式。"""
        return (not self.mock_mode) and _is_real_secret(self.video_api_key)

    @property
    def is_shopify_live(self) -> bool:
        """Shopify 独立站是否处于真实上架模式。"""
        domain = self.shopify_shop_domain.strip()
        return (
            (not self.mock_mode)
            and bool(domain)
            and ("your-dev-store" not in domain.lower())
            and _is_real_secret(self.shopify_access_token)
        )


def get_settings() -> Settings:
    """动态读取最新配置实例（修改 .env 后无需重启即可热生效）。"""
    dotenv_map = _read_dotenv_dict()
    if _as_bool(os.environ.get("ECOM_FORCE_MOCK", ""), default=False):
        mock_raw = "forced_mock"
        mock_flag = True
    elif _RUNTIME_OFFLINE_DEMO:
        mock_raw = "offline_demo"
        mock_flag = True
    else:
        mock_raw = _get_val("MOCK_MODE", "auto", dotenv_map).strip().lower() or "auto"
        mock_flag = _as_bool(mock_raw, default=False)

    return Settings(
        mock_mode_raw=mock_raw,
        mock_mode=mock_flag,
        llm_api_key=_get_val("LLM_API_KEY", "", dotenv_map),
        llm_base_url=_get_val("LLM_BASE_URL", "https://api.deepseek.com/v1", dotenv_map),
        llm_model=_get_val("LLM_MODEL", "deepseek-chat", dotenv_map),
        image_api_key=_get_val("IMAGE_API_KEY", "", dotenv_map),
        image_base_url=_get_val("IMAGE_BASE_URL", "https://stariver.top/v1", dotenv_map),
        image_model=_get_val("IMAGE_MODEL", "gpt-image-2.6-sunburst", dotenv_map),
        image_wire_api=(_get_val("IMAGE_WIRE_API", "auto", dotenv_map).strip().lower() or "auto"),
        image_extra_headers=_get_val("IMAGE_EXTRA_HEADERS", "", dotenv_map),
        enable_video_gen=_as_bool(_get_val("ENABLE_VIDEO_GEN", "false", dotenv_map), default=False),
        video_api_key=_get_val("VIDEO_API_KEY", "", dotenv_map),
        video_base_url=_get_val("VIDEO_BASE_URL", "https://token01.net/v1", dotenv_map),
        video_model=_get_val("VIDEO_MODEL", "MiniMax-H3", dotenv_map) or "MiniMax-H3",
        video_size=_get_val("VIDEO_SIZE", "768P", dotenv_map) or "768P",
        video_ratio=_get_val("VIDEO_RATIO", "16:9", dotenv_map) or "16:9",
        video_poll_timeout_sec=_as_int(_get_val("VIDEO_POLL_TIMEOUT_SEC", "600", dotenv_map), 600, 10, 1800),
        video_transfer_grace_sec=_as_int(_get_val("VIDEO_TRANSFER_GRACE_SEC", "360", dotenv_map), 360, 0, 900),
        shopify_shop_domain=_get_val("SHOPIFY_SHOP_DOMAIN", "", dotenv_map),
        shopify_access_token=_get_val("SHOPIFY_ACCESS_TOKEN", "", dotenv_map),
        shopify_api_version=_get_val("SHOPIFY_API_VERSION", "2025-10", dotenv_map),
        ecom_db_path=(os.environ.get("ECOM_TEST_DB_PATH") or "").strip()
        or _get_val("ECOM_DB_PATH", "./storage/ecommerce_mvp.db", dotenv_map),
        media_storage_dir=(os.environ.get("ECOM_TEST_MEDIA_DIR") or "").strip()
        or _get_val("MEDIA_STORAGE_DIR", "./storage/media", dotenv_map),
        ops_dashboard_port=int(_get_val("OPS_DASHBOARD_PORT", "8501", dotenv_map)),
        langflow_host=_get_val("LANGFLOW_HOST", "127.0.0.1", dotenv_map) or "127.0.0.1",
        langflow_port=int(_get_val("LANGFLOW_PORT", "7860", dotenv_map)),
    )
