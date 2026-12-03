"""Langflow 节点 3：AI 短视频 ROI 智能决策与图生视频 I2V 预算护栏生成。"""

from langflow.custom import Component
from langflow.io import BoolInput, DataInput, DropdownInput, FloatInput, MessageTextInput, Output
from langflow.schema import Data

from ecom_core.cost_tracker import EcomLedger
from ecom_core.market_research import decide_video_plan
from ecom_core.models import ProductContext
from ecom_core.pipeline import run_video_step


class EcomVideoComponent(Component):
    """由大脑按评分、毛利与单品预算硬上限自动抉择 768P/2K/跳过，并默认锁定商品主图为首帧生成视频。"""

    display_name = "3. AI 视频 ROI 决策与生成 (Video)"
    description = "自动评估 768P(¥0.09) 与 2K(¥0.22) 投放性价比并锁定主图首帧生成商品一致视频。"
    icon = "video"
    name = "EcomVideo"

    inputs = [
        DataInput(name="in_product_ctx", display_name="ProductContext"),
        DropdownInput(
            name="video_policy",
            display_name="视频清晰度策略",
            options=["auto", "768P", "2K", "skip"],
            value="auto",
        ),
        FloatInput(
            name="budget_limit_cny",
            display_name="单品视频预算上限 (¥ CNY)",
            value=0.50,
        ),
        BoolInput(
            name="use_generated_image_as_first_frame",
            display_name="锁定上游主图为首帧 (图生视频 I2V)",
            info="开启后自动以上游已采纳主图作为首帧生成视频，确保商品外观完全一致",
            value=True,
        ),
        BoolInput(
            name="refine_prompt_with_brain",
            display_name="大脑结合主图上下文精修运镜词",
            info="结合视觉身份证、Listing 卖点与已锁定主图自动优化英文 I2V 运镜词",
            value=True,
        ),
        MessageTextInput(
            name="source_image_asset_id",
            display_name="指定首帧主图 ID（留空自动取已采纳主图）",
            value="",
            advanced=True,
        ),
        DropdownInput(
            name="video_ratio",
            display_name="画面比例",
            options=["adaptive", "16:9", "9:16", "1:1", "4:3", "3:4"],
            value="adaptive",
            advanced=True,
        ),
        MessageTextInput(
            name="custom_video_prompt",
            display_name="自定义视频运镜词（可选）",
            value="",
            advanced=True,
        ),
    ]

    outputs = [
        Output(display_name="ProductContext", name="out_product_ctx", method="run_node"),
    ]

    def run_node(self) -> Data:
        raw_in = dict(self.in_product_ctx.data or {})
        llm_hint = raw_in.get("_video_llm_hint")
        ctx = ProductContext.model_validate(raw_in)

        plan = decide_video_plan(
            ctx.sourcing,
            video_policy=str(self.video_policy or "auto"),
            budget_limit_cny=float(self.budget_limit_cny),
            llm_hint=llm_hint if isinstance(llm_hint, dict) else None,
        )
        ctx.sourcing.video_decision = plan
        EcomLedger().save_product(ctx)

        if plan.action == "generate":
            custom_vid = str(self.custom_video_prompt or "").strip() or None
            use_i2v = bool(self.use_generated_image_as_first_frame)
            pref_aid = str(self.source_image_asset_id or "").strip() or None
            raw_ratio = str(self.video_ratio or plan.ratio or "").strip()
            effective_ratio = None if raw_ratio.lower() in {"adaptive", "auto", ""} else raw_ratio
            prev_vid_cnt = sum(1 for a in ctx.generated_assets if a.asset_type == "video")
            ctx = run_video_step(
                ctx,
                force=True,
                custom_video_prompt=custom_vid,
                video_size=plan.size,
                video_ratio=effective_ratio,
                source_image_asset_id=pref_aid,
                use_first_frame=use_i2v,
                refine_prompt_with_brain=bool(self.refine_prompt_with_brain),
                use_store_memory=True,
            )
            vid_assets = [a for a in ctx.generated_assets if a.asset_type == "video"]
            newest_vid = vid_assets[-1] if len(vid_assets) > prev_vid_cnt else None
            mode_label = "图生视频" if (newest_vid and newest_vid.generation_mode == "i2v_first_frame") or use_i2v else "文生视频"
            if newest_vid and newest_vid.source_asset_id:
                mode_label += f"[首帧:{newest_vid.source_asset_id}]"
            tag = f"{mode_label} {plan.size} (¥{plan.estimated_cost_cny:.2f})"
            if plan.budget_capped:
                tag += " [预算降档]"
        else:
            tag = "已跳过视频"

        out_payload = ctx.model_dump()
        self.status = f"{tag} | 状态: {ctx.status} | 累计成本: ${ctx.total_cost_usd}"
        return Data(data=out_payload)
