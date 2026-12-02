"""电商平台上架适配器：实现 Shopify Admin REST API 对接。"""

import time
import uuid
import httpx

from ecom_core.config import get_settings
from ecom_core.models import CostItem, ProductContext


class ShopifyAdapter:
    """Shopify 独立站 Admin REST 适配器。"""

    def publish_product(self, ctx: ProductContext, publish_immediately: bool = False) -> tuple[dict, CostItem]:
        settings = get_settings()
        start = time.perf_counter()

        target_status = "active" if publish_immediately else "draft"

        if not settings.is_shopify_live:
            product_id = ctx.shopify_product_id or f"99{uuid.uuid4().hex[:8]}"
            domain = settings.shopify_shop_domain or "demo-dev-store.myshopify.com"
            result = {
                "platform": "shopify",
                "mode": "mock",
                "shopify_product_id": product_id,
                "status": target_status,
                "admin_url": f"https://{domain}/admin/products/{product_id}",
                "storefront_url": f"https://{domain}/products/{ctx.product_id}" if publish_immediately else "",
            }
            cost = CostItem(
                stage="publish",
                provider="mock-shopify",
                model="admin-api",
                cost_usd=0.0,
                duration_ms=int((time.perf_counter() - start) * 1000) + 150,
                is_mock=True,
            )
            return result, cost

        # 真实 Shopify Admin REST API 调用（若已有 shopify_product_id 则原位更新，不重复创建商品）
        domain = settings.shopify_shop_domain.replace("https://", "").replace("http://", "").strip("/")
        headers = {
            "X-Shopify-Access-Token": settings.shopify_access_token,
            "Content-Type": "application/json",
        }
        product_body: dict = {
            "title": ctx.listing.title or ctx.raw_title,
            "body_html": ctx.listing.description_html or ctx.raw_description,
            "tags": ", ".join(ctx.listing.seo_tags),
            "status": target_status,
        }

        try:
            if ctx.shopify_product_id:
                endpoint = f"https://{domain}/admin/api/{settings.shopify_api_version}/products/{ctx.shopify_product_id}.json"
                product_body["id"] = ctx.shopify_product_id
                resp = httpx.put(endpoint, headers=headers, json={"product": product_body}, timeout=30)
            else:
                endpoint = f"https://{domain}/admin/api/{settings.shopify_api_version}/products.json"
                product_body["variants"] = [
                    {
                        "price": str(ctx.sourcing.suggested_price_usd or ctx.raw_price_usd or 29.99),
                        "sku": ctx.product_id.upper(),
                    }
                ]
                resp = httpx.post(endpoint, headers=headers, json={"product": product_body}, timeout=30)

            resp.raise_for_status()
            product = resp.json().get("product", {})
            pid = str(product.get("id", ""))
            handle = product.get("handle", "")
            remote_status = product.get("status", target_status)
            result = {
                "platform": "shopify",
                "mode": "live",
                "shopify_product_id": pid,
                "status": remote_status,
                "admin_url": f"https://{domain}/admin/products/{pid}",
                "storefront_url": f"https://{domain}/products/{handle}" if (remote_status == "active" and handle) else "",
            }
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code == 401:
                raise RuntimeError("Shopify 认证失败（401）：请检查 .env 中的 SHOPIFY_ACCESS_TOKEN 是否有效。") from exc
            if code == 422:
                raise RuntimeError(f"Shopify 参数校验失败（422）：{exc.response.text}") from exc
            raise RuntimeError(f"Shopify 接口异常（{code}）：{exc.response.text}") from exc

        cost = CostItem(
            stage="publish",
            provider="shopify",
            model=settings.shopify_api_version,
            cost_usd=0.0,
            duration_ms=int((time.perf_counter() - start) * 1000),
            is_mock=False,
        )
        return result, cost
