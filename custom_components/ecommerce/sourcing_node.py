"""Langflow 节点 1：AI 联网选品挖掘与评估。"""

from langflow.custom import Component
from langflow.io import BoolInput, FloatInput, MessageTextInput, Output
from langflow.schema import Data

from ecom_core.pipeline import discover_trending_products, run_sourcing_step


class EcomSourcingComponent(Component):
    """支持 AI 联网自动挖掘或指定竞品 URL / 关键词，输出含市场调研依据的 ProductContext。"""

    display_name = "1. AI 联网选品与评估 (Sourcing)"
    description = "默认先联网采集公开市场趋势再选品；关闭自动模式时直接解析指定商品名或竞品 URL。"
    icon = "search"
    name = "EcomSourcing"

    inputs = [
        BoolInput(
            name="auto_discover",
            display_name="启用 AI 联网自动挖掘选品",
            value=True,
        ),
        MessageTextInput(
            name="source_input",
            display_name="赛道方向 / 商品名或竞品链接",
            info="自动模式填写聚焦赛道（留空则全品类发掘）；手动模式或输入 URL 时直接解析指定商品",
            value="",
        ),
        FloatInput(
            name="estimated_cost_usd",
            display_name="参考采购成本 (USD)",
            value=8.5,
        ),
        BoolInput(
            name="use_store_memory",
            display_name="启用店群去重与历史记忆",
            info="自动读取已存在商品防止重复选同款，并注入店群选品偏好",
            value=True,
            advanced=True,
        ),
    ]

    outputs = [
        Output(display_name="ProductContext", name="out_product_ctx", method="run_node"),
    ]

    def run_node(self) -> Data:
        raw_input = str(self.source_input or "").strip()
        is_url = raw_input.startswith(("http://", "https://"))
        use_mem = bool(self.use_store_memory)
        video_hint: dict = {}

        if bool(self.auto_discover) and not is_url:
            pack = discover_trending_products(
                niche=raw_input,
                count=1,
                include_meta=True,
                use_store_memory=use_mem,
            )
            candidates = list(pack.get("items") or [])
            cand = candidates[0] if candidates else None
            evidences = list(pack.get("market_evidences") or [])
            research_mode = pack.get("research_mode") or "offline_fallback"
            if cand:
                video_hint = {
                    "recommended_video_size": cand.get("recommended_video_size", "768P"),
                    "video_roi_reason": cand.get("video_roi_reason", ""),
                }
            target_title = cand["title"] if cand else (raw_input or "极简桌面氛围灯")
            cost_val = float((cand or {}).get("estimated_cost_usd") or self.estimated_cost_usd)
            ctx = run_sourcing_step(
                source_input=target_title,
                estimated_cost_usd=cost_val,
                market_evidences=evidences,
                research_mode=research_mode,
                prefilled_candidate=cand,
                use_store_memory=use_mem,
            )
        else:
            ctx = run_sourcing_step(
                source_input=raw_input or "极简无线磁吸桌面灯",
                estimated_cost_usd=float(self.estimated_cost_usd),
                use_store_memory=use_mem,
            )

        out_payload = ctx.model_dump()
        if video_hint:
            out_payload["_video_llm_hint"] = video_hint
        self.status = (
            f"选品完成 ({ctx.sourcing.research_mode}) | {ctx.raw_title} | "
            f"评分: {ctx.sourcing.score} | 毛利: {ctx.sourcing.estimated_margin_pct}%"
        )
        return Data(data=out_payload)
