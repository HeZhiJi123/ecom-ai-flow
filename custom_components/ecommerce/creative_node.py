"""Langflow 节点 2：AI 文案多语种与商品主图（支持参考图以图生图）。"""

from pathlib import Path

from langflow.custom import Component
from langflow.io import BoolInput, DataInput, IntInput, MessageTextInput, Output
from langflow.schema import Data

from ecom_core.models import ProductContext
from ecom_core.pipeline import resolve_ref_local_path, run_creative_step, run_localize_step


class EcomCreativeComponent(Component):
    """基于选品上下文生成英文及多语种 Listing（DE/JA），并并发产出场景主图（支持参考图重绘）。"""

    display_name = "2. AI 文案多语与主图 (Creative)"
    description = "生成合规英文及多语种文案，并调用星河生图网关输出多张商业主图（可选参考图以图生图）。"
    icon = "image"
    name = "EcomCreative"

    inputs = [
        DataInput(name="in_product_ctx", display_name="ProductContext"),
        IntInput(name="image_count", display_name="生成候选图数量", value=2),
        BoolInput(
            name="auto_localize",
            display_name="自动生成德语 / 日语多语种 (DE/JA)",
            value=True,
        ),
        BoolInput(
            name="consistent_series_from_first_image",
            display_name="以图 #1 为母版生成同款套图 (Img2Img)",
            info="多图时先出图 #1 定型，再以其为参考图以图生图换视角，确保多图属同一商品",
            value=True,
        ),
        BoolInput(
            name="use_store_memory",
            display_name="注入店群记忆约束",
            value=True,
            advanced=True,
        ),
        MessageTextInput(
            name="custom_image_prompt",
            display_name="自定义生图提示词（可选）",
            value="",
            advanced=True,
        ),
        MessageTextInput(
            name="reference_image_path",
            display_name="参考效果图路径（可选 · 以图生图）",
            info="支持传入 /media/... 相对路径或本机图片绝对路径",
            value="",
            advanced=True,
        ),
    ]

    outputs = [
        Output(display_name="ProductContext", name="out_product_ctx", method="run_node"),
    ]

    def run_node(self) -> Data:
        raw_in = dict(self.in_product_ctx.data or {})
        video_hint = raw_in.get("_video_llm_hint")
        ctx = ProductContext.model_validate(raw_in)

        custom_prompt = str(self.custom_image_prompt or "").strip() or None
        raw_ref = str(self.reference_image_path or "").strip()
        ref_path: str | None = None
        if raw_ref:
            if raw_ref.startswith("/media/"):
                ref_path = resolve_ref_local_path(raw_ref)
            elif Path(raw_ref).is_file():
                ref_path = raw_ref

        ctx = run_creative_step(
            ctx,
            image_count=int(self.image_count),
            custom_image_prompt=custom_prompt,
            reference_image_path=ref_path,
            consistent_series_from_first_image=bool(self.consistent_series_from_first_image),
            use_store_memory=bool(self.use_store_memory),
        )
        if bool(self.auto_localize):
            ctx = run_localize_step(ctx, ["de", "ja"])

        out_payload = ctx.model_dump()
        if video_hint:
            out_payload["_video_llm_hint"] = video_hint
        self.status = (
            f"产出 {len(ctx.generated_assets)} 份素材 | "
            f"多语: {list(ctx.localized_listings.keys()) or ['en']} | 累计成本: ${ctx.total_cost_usd}"
        )
        return Data(data=out_payload)
