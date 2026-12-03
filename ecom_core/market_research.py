"""市场联网情报采集、竞品 URL 抓取与短视频 ROI 决策纯函数模块。"""

from datetime import datetime
import os
from typing import Any, Literal
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
import xml.etree.ElementTree as ET

import httpx
from bs4 import BeautifulSoup

from ecom_core.config import is_offline_demo_mode
from ecom_core.models import MarketEvidence, SourcingReport, VideoDecision

_PRICE_768P_CNY = 0.09
_PRICE_2K_CNY = 0.2201

_OFFLINE_EVIDENCE_SEEDS: list[dict[str, str]] = [
    {
        "title": "欧美桌面磁吸氛围照明与极简木艺品趋势观察",
        "url": "https://trends.example.invalid/nordic-desk-lighting",
        "snippet": "轻量化实木与悬浮光学家居品在海外独立站高客单转化突出，毛利率普遍处于 65%-75%。",
    },
    {
        "title": "海外便携手动咖啡器具与户外露营美学选品参考",
        "url": "https://trends.example.invalid/portable-coffee-gear",
        "snippet": "金属与黄铜质感露营器具具备强短视频视觉冲击力，适合 2K 特写展示萃取油脂细节。",
    },
    {
        "title": "欧美居家香薰与无印风陶瓷加湿类目热销特征",
        "url": "https://trends.example.invalid/ceramic-aroma-diffuser",
        "snippet": "超静音雾化与天然石陶材质在卧室场景复购稳定，合规风险低且无插电高危门槛。",
    },
]


def _clean_html_text(raw: str) -> str:
    """剥离摘要 HTML 标签并压缩空白字符。"""
    if not raw:
        return ""
    return BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)


def _is_force_offline() -> bool:
    """判断是否处于强制模拟或内存级离线演示模式。"""
    if is_offline_demo_mode():
        return True
    return os.environ.get("ECOM_FORCE_MOCK", "").strip().lower() in {"1", "true", "yes", "on"}


def _parse_bing_rss(xml_text: str, limit: int) -> list[MarketEvidence]:
    """解析 Bing RSS 搜索结果 XML 为结构化证据条目。"""
    evidences: list[MarketEvidence] = []
    if not xml_text or "<item" not in xml_text:
        return evidences
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return evidences

    now = datetime.now().isoformat(timespec="seconds")
    for item in root.findall(".//item"):
        title = _clean_html_text((item.findtext("title") or "").strip())
        link = (item.findtext("link") or "").strip()
        snippet = _clean_html_text((item.findtext("description") or "").strip())
        if not title or not link.startswith(("http://", "https://")):
            continue
        evidences.append(
            MarketEvidence(
                title=title[:140],
                url=link,
                snippet=snippet[:260],
                source="bing_live",
                fetched_at=now,
            )
        )
        if len(evidences) >= limit:
            break
    return evidences


def _extract_ddg_target_url(href: str) -> str:
    """还原 DuckDuckGo 重定向跳转地址。"""
    if "uddg=" in href:
        qs = parse_qs(urlparse(href).query)
        target = (qs.get("uddg") or [""])[0]
        if target:
            return unquote(target)
    if href.startswith("//"):
        return "https:" + href
    return href


def _parse_ddg_html(html_text: str, limit: int) -> list[MarketEvidence]:
    """解析 DuckDuckGo HTML 搜索结果页面。"""
    evidences: list[MarketEvidence] = []
    if not html_text:
        return evidences
    soup = BeautifulSoup(html_text, "html.parser")
    now = datetime.now().isoformat(timespec="seconds")
    for res in soup.select(".result"):
        a_tag = res.select_one("a.result__a")
        if not a_tag:
            continue
        title = a_tag.get_text(" ", strip=True)
        link = _extract_ddg_target_url(str(a_tag.get("href") or "").strip())
        snip_el = res.select_one(".result__snippet")
        snippet = snip_el.get_text(" ", strip=True) if snip_el else ""
        if not title or not link.startswith(("http://", "https://")):
            continue
        evidences.append(
            MarketEvidence(
                title=title[:140],
                url=link,
                snippet=snippet[:260],
                source="ddg_live",
                fetched_at=now,
            )
        )
        if len(evidences) >= limit:
            break
    return evidences


def _offline_evidences(niche: str, limit: int) -> list[MarketEvidence]:
    """生成离线缓存趋势依据并显式标注 offline_cache 来源，绝不伪造实时链接。"""
    now = datetime.now().isoformat(timespec="seconds")
    focus = niche.strip() or "欧美高客单独立站轻小件"
    out: list[MarketEvidence] = []
    for idx, seed in enumerate(_OFFLINE_EVIDENCE_SEEDS[: max(1, limit)]):
        title = f"[{focus}] {seed['title']}" if idx == 0 and niche.strip() else seed["title"]
        out.append(
            MarketEvidence(
                title=title,
                url=seed["url"],
                snippet=seed["snippet"],
                source="offline_cache",
                fetched_at=now,
            )
        )
    return out


def search_market_trends(
    niche: str = "",
    limit: int = 6,
) -> tuple[list[MarketEvidence], Literal["live_web", "offline_fallback"]]:
    """零额外 Key 实时联网采集跨境热品与市场趋势，异常/离线自动降级并如实标注来源。"""
    n_limit = max(1, min(int(limit or 6), 10))
    if _is_force_offline():
        return _offline_evidences(niche, n_limit), "offline_fallback"

    topic = niche.strip() or "minimalist home gadget gift trending shopify"
    query = f"trending ecommerce product {topic} 2026"
    seen_urls: set[str] = set()
    collected: list[MarketEvidence] = []

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
    }
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True, headers=headers) as client:
            try:
                bing_url = f"https://www.bing.com/search?q={quote_plus(query)}&format=rss"
                r_bing = client.get(bing_url)
                r_bing.raise_for_status()
                for ev in _parse_bing_rss(r_bing.text, n_limit):
                    if ev.url not in seen_urls:
                        seen_urls.add(ev.url)
                        collected.append(ev)
            except Exception:
                pass

            if len(collected) < min(2, n_limit):
                try:
                    ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
                    r_ddg = client.get(ddg_url)
                    r_ddg.raise_for_status()
                    for ev in _parse_ddg_html(r_ddg.text, n_limit - len(collected)):
                        if ev.url not in seen_urls:
                            seen_urls.add(ev.url)
                            collected.append(ev)
                except Exception:
                    pass
    except Exception:
        pass

    if collected:
        return collected[:n_limit], "live_web"
    return _offline_evidences(niche, n_limit), "offline_fallback"


def scrape_competitor_url(url: str) -> dict[str, Any]:
    """抓取竞品链接详情（优先 Shopify JSON 接口，其次 OpenGraph 元数据）并返回结构化证据。"""
    cleaned_url = url.strip()
    parsed = urlparse(cleaned_url)
    now = datetime.now().isoformat(timespec="seconds")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

    try:
        with httpx.Client(timeout=12.0, follow_redirects=True, headers=headers) as client:
            if "/products/" in parsed.path:
                base_path = parsed.path.split("?")[0].rstrip("/")
                json_url = f"{parsed.scheme}://{parsed.netloc}{base_path}.json"
                try:
                    rj = client.get(json_url)
                    if rj.status_code == 200 and "product" in rj.json():
                        prod = rj.json()["product"]
                        variants = prod.get("variants") or [{}]
                        images = [img.get("src") for img in (prod.get("images") or []) if img.get("src")]
                        title = str(prod.get("title") or cleaned_url).strip()
                        desc = _clean_html_text(str(prod.get("body_html") or ""))
                        price = float(variants[0].get("price") or 0.0)
                        return {
                            "title": title,
                            "description": desc,
                            "price": price,
                            "images": images[:3],
                            "evidence": MarketEvidence(
                                title=title[:140],
                                url=cleaned_url,
                                snippet=desc[:240] or "Shopify 公开商品接口抓取",
                                source="url_scrape",
                                fetched_at=now,
                            ),
                        }
                except Exception:
                    pass

            resp = client.get(cleaned_url)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")

            def _meta(prop: str, attr: str = "property") -> str:
                tag = soup.find("meta", attrs={attr: prop})
                return str(tag.get("content") or "").strip() if tag else ""

            title = _meta("og:title") or ((soup.title.string or "").strip() if soup.title else "") or cleaned_url
            desc = _meta("og:description") or _meta("description", attr="name")
            og_img = _meta("og:image")
            price_raw = _meta("product:price:amount") or _meta("og:price:amount")
            try:
                price_val = float(price_raw) if price_raw else 0.0
            except ValueError:
                price_val = 0.0

            return {
                "title": title,
                "description": desc,
                "price": price_val,
                "images": [og_img] if og_img else [],
                "evidence": MarketEvidence(
                    title=title[:140],
                    url=cleaned_url,
                    snippet=desc[:240] or "网页 OpenGraph 元信息抓取",
                    source="url_scrape",
                    fetched_at=now,
                ),
            }
    except Exception:
        return {
            "title": cleaned_url,
            "description": "未能自动抓取详情，请结合人工补充",
            "price": 0.0,
            "images": [],
            "evidence": MarketEvidence(
                title=cleaned_url[:140],
                url=cleaned_url,
                snippet="目标页面未能抓取，已回退基础链接信息",
                source="url_scrape",
                fetched_at=now,
            ),
        }


def decide_video_plan(
    sourcing: SourcingReport,
    video_policy: str = "auto",
    budget_limit_cny: float = 0.50,
    llm_hint: dict[str, Any] | None = None,
) -> VideoDecision:
    """结合选品评分/毛利与单品预算硬上限，决策短视频清晰度或跳过（保护账户余额）。"""
    policy = (video_policy or "auto").strip()
    limit_cny = max(0.0, float(budget_limit_cny if budget_limit_cny is not None else 0.50))

    if policy == "skip":
        return VideoDecision(
            action="skip",
            size="768P",
            duration_sec=5,
            estimated_cost_cny=0.0,
            budget_capped=False,
            reason="已按策略跳过短视频生成（¥0.00）",
        )

    hint = llm_hint or {}
    hint_size = str(hint.get("recommended_video_size") or "").strip().upper()
    hint_reason = str(hint.get("video_roi_reason") or "").strip()

    if policy in {"768P", "2K"}:
        want_size: Literal["768P", "2K"] = "2K" if policy == "2K" else "768P"
        base_reason = f"按指定清晰度 {want_size} 生成 5 秒短视频"
    else:
        high_score = sourcing.score >= 85
        high_margin = sourcing.estimated_margin_pct >= 65.0
        prefer_2k = (hint_size == "2K" and (sourcing.score >= 82 or sourcing.estimated_margin_pct >= 60.0)) or (
            high_score and high_margin
        )
        want_size = "2K" if prefer_2k else "768P"
        if hint_reason:
            base_reason = hint_reason
        elif want_size == "2K":
            base_reason = (
                f"选品 {sourcing.score} 分 / 毛利 {sourcing.estimated_margin_pct}% 处于高溢价区间，"
                f"值得用 2K 超清（¥{_PRICE_2K_CNY:.4f}）放大细节转化"
            )
        else:
            base_reason = (
                f"选品 {sourcing.score} 分 / 毛利 {sourcing.estimated_margin_pct}% 优先控制投放测试成本，"
                f"选用高性价比 768P（¥{_PRICE_768P_CNY:.2f}）"
            )

    if limit_cny + 1e-9 < _PRICE_768P_CNY:
        return VideoDecision(
            action="skip",
            size="768P",
            duration_sec=5,
            estimated_cost_cny=0.0,
            budget_capped=True,
            reason=f"预算护栏拦截：单品视频预算上限 ¥{limit_cny:.2f} 低于最低档 768P（¥{_PRICE_768P_CNY:.2f}），已自动跳过",
        )

    if want_size == "2K" and limit_cny + 1e-9 < _PRICE_2K_CNY:
        return VideoDecision(
            action="generate",
            size="768P",
            duration_sec=5,
            estimated_cost_cny=_PRICE_768P_CNY,
            budget_capped=True,
            reason=(
                f"预算护栏生效：单品上限 ¥{limit_cny:.2f} 低于 2K（¥{_PRICE_2K_CNY:.4f}），"
                f"已自动降档为 768P（¥{_PRICE_768P_CNY:.2f}）"
            ),
        )

    est_cost = _PRICE_2K_CNY if want_size == "2K" else _PRICE_768P_CNY
    return VideoDecision(
        action="generate",
        size=want_size,
        duration_sec=5,
        estimated_cost_cny=est_cost,
        budget_capped=False,
        reason=base_reason,
    )
