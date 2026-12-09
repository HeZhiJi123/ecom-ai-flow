"""Langflow 节点 4：人工审核门禁与打回定向返工（支持参考图以图生图）。"""

from typing import Literal

from langflow.custom import Component
from langflow.io import DataInput, DropdownInput, MessageTextInput, Output
from langflow.schema import Data

from ecom_core.dag_engine import _stage_local_reference_image
from ecom_core.models import ProductContext
from ecom_core.pipeline import run_rework_step


class EcomReviewReworkComponent(Component):
    """编排人类审稿门禁：等待审核(wait_for_review)、带图/带意见打回返工(rework)、或确认放行(approve)。"""

    display_name = "4. 人工审核门禁与打回返工 (Review & Rework)"
    description = "控制商品是否允许进入上架节点；支持填写打回意见与粘贴/指定参考图触发 AI 定向返工。"
    icon = "shield-check"
    name = "EcomReviewRework"

    inputs = [
        DataInput(name="in_product_ctx", display_name="ProductContext"),
        DropdownInput(
            name="review_action",
            display_name="审核动作",
            options=["wait_for_review", "rework", "approve"],
            value="wait_for_review",
        ),
        MessageTextInput(
            name="feedback_text",
            display_name="打回修改意见（rework 模式）",
            value="",
        ),
        MessageTextInput(
            name="reference_image",
            display_name="打回参考图（/media/ 路径或本机图片路径）",
            value="",
            advanced=True,
        ),
        DropdownInput(
            name="rework_target",
            display_name="返工范围（auto=大脑自动判别）",
            options=["auto", "copy", "image", "video"],
            value="auto",
            advanced=True,
        ),
    ]

    outputs = [
        Output(display_name="ProductContext", name="out_product_ctx", method="run_node"),
    ]

    def run_node(self) -> Data:
        raw_in = dict(self.in_product_ctx.data or {})
        ctx = ProductContext.model_validate(raw_in)
        action = str(self.review_action or "wait_for_review").strip()

        if action == "approve":
            out_payload = ctx.model_dump()
            out_payload["_review_approved"] = True
            self.status = f"审核已放行 | 商品: {ctx.product_id} | 合规: {ctx.sourcing.compliance_status}"
            return Data(data=out_payload)

        if action == "rework":
            ref_url = _stage_local_reference_image(str(self.reference_image or ""))
            raw_tgt = self.rework_target
            explicit_targets: list[Literal["copy", "image", "video"]] | None = None
            if isinstance(raw_tgt, (list, tuple)):
                cand_list = [str(x).strip() for x in raw_tgt if str(x).strip() in {"copy", "image", "video"}]
                if cand_list:
                    explicit_targets = cand_list  # type: ignore[assignment]
            else:
                target_opt = str(raw_tgt or "auto").strip()
                if "," in target_opt:
                    cand_list = [x.strip() for x in target_opt.split(",") if x.strip() in {"copy", "image", "video"}]
                    if cand_list:
                        explicit_targets = cand_list  # type: ignore[assignment]
                elif target_opt in {"copy", "image", "video"}:
                    explicit_targets = [target_opt]  # type: ignore[list-item]
            ctx = run_rework_step(
                ctx,
                feedback_text=str(self.feedback_text or ""),
                reference_image_url=ref_url,
                explicit_targets=explicit_targets,
            )
            out_payload = ctx.model_dump()
            out_payload["_review_approved"] = False
            latest_rw = ctx.rework_history[-1] if ctx.rework_history else None
            targets_str = "/".join(latest_rw.routed_targets) if latest_rw else ""
            self.status = (
                f"返工完成(第{len(ctx.rework_history)}轮: {targets_str}) -> 待复审 | "
                f"资产数: {len(ctx.generated_assets)}"
            )
            return Data(data=out_payload)

        out_payload = ctx.model_dump()
        out_payload["_review_approved"] = False
        audit_url = f"/?page=review&product_id={ctx.product_id}"
        out_payload["_audit_url"] = audit_url
        self.status = f"等待审核台验收 ({ctx.status}) | 直达: {audit_url}"
        return Data(data=out_payload)
