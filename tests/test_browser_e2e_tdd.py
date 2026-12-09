"""多浏览器（Chrome + Edge）前端展示、防缓存自愈与全交互同步 TDD 测试套件。"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

from ecom_core.db import close_db_connections, reset_schema_cache

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.verify_live_browsers import (  # noqa: E402
    FORBIDDEN_EMOJIS,
    FORBIDDEN_LEAKS,
    CdpSession as _BaseCdpSession,
    _find_free_port,
    _wait_http_ok,
    discover_installed_browsers,
)

PY_EXE = sys.executable


class CdpSession(_BaseCdpSession):
    """继承通用桌面浏览器 CDP 会话，补充老缓存 HTML 自愈拦截能力。"""

    def __init__(self, ws_url: str) -> None:
        super().__init__(ws_url)
        self._intercept_old_html = False
        self._port = 0

    def _handle_event(self, msg: dict) -> None:
        if msg.get("method") == "Fetch.requestPaused":
            p = msg.get("params") or {}
            req_id = p.get("requestId")
            url = str((p.get("request") or {}).get("url") or "")
            if self._intercept_old_html and url.rstrip("/").endswith(f":{self._port}"):
                # 模拟老浏览器强缓存了旧版 HTML 并只引用 /static/app.js
                self._intercept_old_html = False
                old_html = "<!doctype html><html><head><title>OldCache</title></head><body><script src='/static/app.js'></script></body></html>"
                b64 = base64.b64encode(old_html.encode("utf-8")).decode("ascii")
                self.ws.send(
                    json.dumps(
                        {
                            "id": 999001,
                            "method": "Fetch.fulfillRequest",
                            "params": {
                                "requestId": req_id,
                                "responseCode": 200,
                                "responseHeaders": [{"name": "Content-Type", "value": "text/html; charset=utf-8"}],
                                "body": b64,
                            },
                        }
                    )
                )
            else:
                self.ws.send(json.dumps({"id": 999002, "method": "Fetch.continueRequest", "params": {"requestId": req_id}}))
            return
        super()._handle_event(msg)


def _run_browser_suite(browser_name: str, browser_exe: str, port: int) -> None:
    show_ui = os.environ.get("ECOM_SHOW_BROWSER") == "1"
    cdp_port = _find_free_port()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof_dir:
        args = [
            browser_exe,
            f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={prof_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
        ]
        if not show_ui:
            args.append("--headless=new")
        args.append("about:blank")

        b_proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cdp: CdpSession | None = None
        try:
            _wait_http_ok(f"http://127.0.0.1:{cdp_port}/json/version", timeout=15.0)
            with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=5) as r:
                targets = json.loads(r.read().decode("utf-8"))
            ws_url = next(t["webSocketDebuggerUrl"] for t in targets if t.get("type") == "page")

            cdp = CdpSession(ws_url)
            cdp._port = port  # type: ignore[attr-defined]
            cdp.call("Page.enable")
            cdp.call("Runtime.enable")
            cdp.call("Network.enable")

            # 1. 老缓存 HTML 请求 /static/app.js 自动自愈刷新防白屏 TDD
            cdp._intercept_old_html = True
            cdp.call("Fetch.enable", {"patterns": [{"urlPattern": f"http://127.0.0.1:{port}/*"}]})
            cdp.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
            cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{port}/"})
            cdp.wait_until(
                "document.querySelectorAll('.sidebar .nav-item').length >= 6 && (document.getElementById('topStorePill')?.innerText || '').includes('在售')",
                timeout=10.0,
                err_msg=f"{browser_name}: Legacy cached HTML self-heal failed",
            )
            cdp.call("Fetch.disable")

            # 2. 验证概览首屏渲染与顶栏交互（主题 + 币种 + 沙盘推进 + Dashboard 几何契约）
            top_pill = cdp.eval_js("return document.getElementById('topStorePill')?.innerText || '';")
            assert "检测中" not in top_pill and "在售" in top_pill, f"{browser_name}: Topbar stuck loading: {top_pill}"
            assert cdp.eval_js("return document.querySelectorAll('#kpiStrip .kpi-cell').length;") == 4
            assert cdp.eval_js("return document.querySelectorAll('#overviewChainStrip .chain-node').length;") == 8

            # 2.1 Dashboard 核心布局几何与字体色板硬断言（1440x900）
            cdp.wait_until(
                "Boolean(document.getElementById('overviewTrendCard')) && Boolean(document.getElementById('overviewBreakdownCard'))",
                timeout=8.0,
                err_msg=f"{browser_name}: Overview trend or breakdown chart missing",
            )
            geo = cdp.eval_js(
                """
                const kpiStrip = document.getElementById('kpiStrip');
                const chartsRow = document.getElementById('overviewChartsRow');
                const chainStrip = document.getElementById('overviewChainStrip');
                const prodCard = chainStrip?.nextElementSibling;
                const h1 = document.querySelector('#page-overview .page-header h1');
                const shells = Array.from(document.querySelectorAll('#kpiStrip .kpi-shell'));
                const cells = Array.from(document.querySelectorAll('#kpiStrip .kpi-cell'));
                const shellRect0 = shells[0]?.getBoundingClientRect();
                const shellRect1 = shells[1]?.getBoundingClientRect();
                const trendRect = document.getElementById('overviewTrendCard').getBoundingClientRect();
                const breakRect = document.getElementById('overviewBreakdownCard').getBoundingClientRect();
                const kpiRect = kpiStrip.getBoundingClientRect();
                const chartsRect = chartsRow.getBoundingClientRect();
                const chainRect = chainStrip.getBoundingClientRect();
                const prodRect = prodCard.getBoundingClientRect();
                const h1Rect = h1.getBoundingClientRect();

                const shellCs = getComputedStyle(shells[0]);
                const cellCs = getComputedStyle(cells[0]);
                const hdrBtn = document.getElementById('overviewAdvanceBtn');
                const hdrTabs = document.getElementById('overviewDaysTabs');
                const topSearch = document.getElementById('globalSearch');
                const topRefresh = document.querySelector('.topbar-right .top-icon-btn');

                const numThs = Array.from(document.querySelectorAll('#recentWrap th.num-col'));
                const numTds = Array.from(document.querySelectorAll('#recentWrap td.num-col'));
                const kpiValCs = getComputedStyle(document.querySelector('#kpiStrip .kpi-value'));
                const deltaUpEl = document.querySelector('.delta-up');
                const primaryBtnEl = document.getElementById('overviewAdvanceBtn');
                const parseRgb = (s) => (s.match(/\\d+/g) || []).slice(0, 3).map(Number);

                return {
                  kpiGap: Math.round((shellRect1.left - shellRect0.right) * 10) / 10,
                  chartsGap: Math.round((breakRect.left - trendRect.right) * 10) / 10,
                  kpiToChartsVGap: Math.round((chartsRect.top - kpiRect.bottom) * 10) / 10,
                  chartsToChainVGap: Math.round((chainRect.top - chartsRect.bottom) * 10) / 10,
                  outerRadius: parseFloat(shellCs.borderTopLeftRadius),
                  innerRadius: parseFloat(cellCs.borderTopLeftRadius),
                  shellPadding: parseFloat(shellCs.paddingTop),
                  trayBg: shellCs.backgroundColor,
                  cardBg: cellCs.backgroundColor,
                  hdrBtnH: Math.round(hdrBtn.getBoundingClientRect().height * 10) / 10,
                  hdrTabsH: Math.round(hdrTabs.getBoundingClientRect().height * 10) / 10,
                  topSearchH: Math.round(topSearch.getBoundingClientRect().height * 10) / 10,
                  topRefreshH: Math.round(topRefresh.getBoundingClientRect().height * 10) / 10,
                  widthRatio: trendRect.width / breakRect.width,
                  leftEdges: [h1Rect.left, kpiRect.left, chartsRect.left, chainRect.left, prodRect.left],
                  rightEdges: [kpiRect.right, chartsRect.right, chainRect.right, prodRect.right],
                  kpiFont: kpiValCs.fontFamily.toLowerCase(),
                  tdNumFont: numTds[0] ? getComputedStyle(numTds[0]).fontFamily.toLowerCase() : '',
                  allNumThRight: numThs.length > 0 && numThs.every(el => getComputedStyle(el).textAlign === 'right'),
                  allNumTdRight: numTds.length > 0 && numTds.every(el => getComputedStyle(el).textAlign === 'right'),
                  deltaUpRgb: deltaUpEl ? parseRgb(getComputedStyle(deltaUpEl).color) : null,
                  primaryBtnRgb: parseRgb(getComputedStyle(primaryBtnEl).backgroundColor),
                };
                """
            )
            assert abs(geo["kpiGap"] - 24.0) <= 1.0, f"{browser_name}: kpiGap={geo['kpiGap']}"
            assert abs(geo["chartsGap"] - 24.0) <= 1.0, f"{browser_name}: chartsGap={geo['chartsGap']}"
            assert abs(geo["kpiToChartsVGap"] - 24.0) <= 1.0, f"{browser_name}: kpiToChartsVGap={geo['kpiToChartsVGap']}"
            assert abs(geo["chartsToChainVGap"] - 24.0) <= 1.0, f"{browser_name}: chartsToChainVGap={geo['chartsToChainVGap']}"
            assert abs(geo["outerRadius"] - (geo["innerRadius"] + geo["shellPadding"])) <= 0.5, f"{browser_name}: concentric radius mismatch {geo}"
            assert geo["trayBg"] != geo["cardBg"], f"{browser_name}: kpi tray and card share same bg {geo['trayBg']}"
            assert abs(geo["hdrBtnH"] - 40.0) <= 1.0 and abs(geo["hdrTabsH"] - 40.0) <= 1.0, f"{browser_name}: header control height != 40: {geo['hdrBtnH']}, {geo['hdrTabsH']}"
            assert abs(geo["topSearchH"] - 32.0) <= 1.0 and abs(geo["topRefreshH"] - 32.0) <= 1.0, f"{browser_name}: topbar height != 32: {geo['topSearchH']}, {geo['topRefreshH']}"
            assert 1.92 <= geo["widthRatio"] <= 2.08, f"{browser_name}: 2/3 vs 1/3 ratio out of range: {geo['widthRatio']}"
            assert max(geo["leftEdges"]) - min(geo["leftEdges"]) <= 1.5, f"{browser_name}: left edges misaligned: {geo['leftEdges']}"
            assert max(geo["rightEdges"]) - min(geo["rightEdges"]) <= 1.5, f"{browser_name}: right edges misaligned: {geo['rightEdges']}"
            assert "mono" in geo["kpiFont"] and "mono" in geo["tdNumFont"], f"{browser_name}: monospace missing: {geo['kpiFont']} / {geo['tdNumFont']}"
            assert geo["allNumThRight"] and geo["allNumTdRight"], f"{browser_name}: numeric columns not right-aligned"
            if geo["deltaUpRgb"]:
                r_g, g_g, b_g = geo["deltaUpRgb"]
                assert g_g > r_g and g_g > b_g, f"{browser_name}: delta-up not green: {geo['deltaUpRgb']}"
            r_p, g_p, b_p = geo["primaryBtnRgb"]
            assert b_p > g_p and b_p > r_p, f"{browser_name}: primary accent should be cobalt blue, got {geo['primaryBtnRgb']}"

            # 2.2 双图与周期切换交互验证
            cdp.click_by_text("#overviewDaysTabs .seg-tab", "7 天")
            cdp.wait_until(
                "(document.getElementById('overviewTrendCard')?.innerText || '').includes('近 7 天')",
                timeout=6.0,
                err_msg=f"{browser_name}: 7-day switch failed",
            )
            cdp.click_by_text("#overviewTrendCard .seg-mini-btn", "订单")
            cdp.wait_until(
                "(document.getElementById('overviewTrendCard')?.innerText || '').includes('成交订单趋势')",
                timeout=4.0,
                err_msg=f"{browser_name}: trend metric switch failed",
            )
            cdp.click_by_text("#overviewTrendCard .seg-mini-btn", "净利")
            cdp.click_by_text("#overviewTrendCard .seg-mini-btn", "营收")
            cdp.click_by_text("#overviewBreakdownCard .seg-mini-btn", "渠道")
            cdp.wait_until(
                "(document.getElementById('overviewBreakdownCard')?.innerText || '').includes('按渠道')",
                timeout=4.0,
                err_msg=f"{browser_name}: breakdown dimension switch failed",
            )
            cdp.click_by_text("#overviewBreakdownCard .seg-mini-btn", "品类")
            cdp.click_by_text("#overviewDaysTabs .seg-tab", "30 天")
            cdp.wait_until(
                "(document.getElementById('overviewTrendCard')?.innerText || '').includes('近 30 天')",
                timeout=6.0,
                err_msg=f"{browser_name}: 30-day restore failed",
            )

            # 主题切换按钮实测
            cdp.click_selector("#themeToggleBtn")
            assert cdp.eval_js("return document.documentElement.getAttribute('data-theme');") == "dark"
            cdp.click_selector("#themeToggleBtn")
            assert cdp.eval_js("return document.documentElement.getAttribute('data-theme');") == "light"

            # 币种切换 USD / CNY 实测
            cdp.click_selector(".curr-btn[data-curr='USD']")
            assert "$" in cdp.eval_js("return document.getElementById('kpiStrip')?.innerText || '';")
            cdp.click_selector(".curr-btn[data-curr='CNY']")
            assert "¥" in cdp.eval_js("return document.getElementById('kpiStrip')?.innerText || '';")

            # 时钟推进 1 小时实测
            before_clock = cdp.eval_js("return document.getElementById('simClockLabel')?.innerText || '';")
            cdp.click_selector("#simClockCapsule .clock-btn")
            cdp.wait_until(
                f"(document.getElementById('simClockLabel')?.innerText || '') !== {json.dumps(before_clock)}",
                timeout=6.0,
                err_msg=f"{browser_name}: Clock did not advance on click",
            )

            # 双桌面视口下全量切页交互与排版门禁检查
            for vw, vh in ((1440, 900), (1280, 720)):
                cdp.call("Emulation.setDeviceMetricsOverride", {"width": vw, "height": vh, "deviceScaleFactor": 1, "mobile": False})
                for pg in ("overview", "review", "growth", "fulfillment", "erp", "system"):
                    cdp.click_selector(f".sidebar [data-page='{pg}']")
                    cdp.wait_until(
                        f"document.getElementById('page-{pg}')?.classList.contains('active')",
                        timeout=5.0,
                        err_msg=f"{browser_name}: Page {pg} did not activate",
                    )
                    if pg == "review":
                        cdp.wait_until(
                            "Boolean(document.querySelector('#detailPane .composer-card')) && document.querySelectorAll('#queueList .queue-item img').length >= 1",
                            timeout=6.0,
                            err_msg=f"{browser_name}: Review composer or queue images missing",
                        )
                        comp_h = cdp.eval_js("return document.querySelector('#detailPane .composer-card').getBoundingClientRect().height;")
                        assert comp_h >= 100, f"{browser_name} {vw}x{vh}: composer collapsed height={comp_h}"
                        cdp.click_by_text("#detailPane .inspector-head .seg-tab", "文案")
                        cdp.wait_until(
                            "document.querySelectorAll('#detailPane .bullet-item').length >= 1",
                            timeout=4.0,
                            err_msg=f"{browser_name}: Review English bullets missing",
                        )
                        rev_chk = cdp.eval_js(
                            """
                            const qItems = Array.from(document.querySelectorAll('#queueList .queue-item'));
                            const imgs = qItems.map(el => el.querySelector('img')).filter(Boolean);
                            const allLoaded = imgs.length > 0 && imgs.every(im => im.complete && im.naturalWidth >= 100);
                            const qTitles = qItems.map(el => el.querySelector('.q-title')?.innerText || '');
                            const metaHeights = qItems.map(el => el.querySelector('.q-meta')?.getBoundingClientRect().height || 0);
                            const detailTitle = document.querySelector('#detailPane .detail-title-txt')?.innerText || '';
                            const enBullets = Array.from(document.querySelectorAll('#detailPane .bullet-item span:last-child')).map(el => el.innerText || '');
                            return { allLoaded, qTitles, metaHeights, detailTitle, enBullets };
                            """
                        )
                        assert rev_chk["allLoaded"], f"{browser_name} review queue images failed to load"
                        assert max(rev_chk["metaHeights"] or [0]) <= 28, f"{browser_name} {vw}x{vh}: .q-meta wrapped: {rev_chk['metaHeights']}"
                        assert all(re.search(r"[\u4e00-\u9fff]", t) and not re.search(r"[A-Za-z]{4,}", t) for t in rev_chk["qTitles"]), f"{browser_name} English leaked in queue: {rev_chk['qTitles']}"
                        assert re.search(r"[\u4e00-\u9fff]", rev_chk["detailTitle"]), f"{browser_name} review detail header not Chinese: {rev_chk['detailTitle']}"
                        assert rev_chk["enBullets"] and all(not re.search(r"[\u4e00-\u9fff]", b) for b in rev_chk["enBullets"]), f"{browser_name} English listing bullets contain Chinese: {rev_chk['enBullets']}"

                        cdp.click_by_text("#detailPane .inspector-head .seg-tab", "供应链")
                        cdp.wait_until(
                            "document.querySelectorAll('#detailPane .sup-quote-card').length >= 1",
                            timeout=4.0,
                            err_msg=f"{browser_name}: Review supply chain quotes missing",
                        )
                        sup_chk = cdp.eval_js(
                            "return { quoteCnt: document.querySelectorAll('#detailPane .sup-quote-card').length, has1688: Boolean(document.querySelector(\"#detailPane a[href*='1688']\")) };"
                        )
                        assert sup_chk["quoteCnt"] >= 1 and sup_chk["has1688"], f"{browser_name} review supply chain incomplete: {sup_chk}"

                        cdp.click_by_text("#detailPane .inspector-head .seg-tab", "定价")
                        assert "保本 ROAS" in cdp.eval_js("return document.getElementById('detailPane')?.innerText || '';")
                        cdp.click_by_text("#detailPane .inspector-head .seg-tab", "观测")
                        assert "累计费用" in cdp.eval_js("return document.getElementById('detailPane')?.innerText || '';")
                        cdp.click_by_text("#detailPane .inspector-head .seg-tab", "文案")
                    elif pg == "growth":
                        cdp.wait_until(
                            "Boolean(document.querySelector('#growthHeaderControls .seg-tab'))",
                            timeout=6.0,
                            err_msg=f"{browser_name}: growth controls did not render",
                        )
                        cdp.click_by_text("#growthHeaderControls .seg-tab", "获客漏斗与挽回")
                        assert "转化漏斗" in cdp.eval_js("return document.getElementById('growthStage')?.innerText || '';")
                        cdp.click_by_text("#growthHeaderControls .seg-tab", "客户分层与优惠券")
                        assert "优惠券台账" in cdp.eval_js("return document.getElementById('growthStage')?.innerText || '';")
                    elif pg == "fulfillment":
                        cdp.wait_until(
                            "Boolean(document.querySelector('#fulfillmentHeaderControls .seg-tab')) && Boolean(document.querySelector('#ordersTableWrap .shipments-table tbody tr'))",
                            timeout=6.0,
                            err_msg=f"{browser_name}: fulfillment shipments table did not render",
                        )
                        ful_chk = cdp.eval_js(
                            """
                            const kpis = Array.from(document.querySelectorAll('#ordersKpiStrip .kpi-cell')).map(c => ({
                              lbl: c.querySelector('.kpi-label')?.innerText || '',
                              val: c.querySelector('.kpi-value')?.innerText || '',
                              valH: c.querySelector('.kpi-value')?.getBoundingClientRect().height || 0
                            }));
                            const wrapTxt = document.getElementById('ordersTableWrap')?.innerText || '';
                            const prodNames = Array.from(document.querySelectorAll('#ordersTableWrap .prod-name')).map(x => x.innerText || '');
                            return { kpis, wrapTxt, prodNames };
                            """
                        )
                        net_kpi = ful_chk["kpis"][3]
                        assert "累计净利润" in net_kpi["lbl"] and "0.00" not in net_kpi["val"], f"{browser_name} net profit KPI bad: {net_kpi}"
                        assert net_kpi["valH"] <= 36, f"{browser_name} net profit KPI wrapped: {net_kpi}"
                        assert "United Kingdom" not in ful_chk["wrapTxt"] and "United States" not in ful_chk["wrapTxt"], f"{browser_name} raw English country leaked"
                        assert all(re.search(r"[\u4e00-\u9fff]", n) for n in ful_chk["prodNames"]), f"{browser_name} shipment prod name not Chinese: {ful_chk['prodNames']}"

                        # 点击运单行内详情按钮校验业财弹窗
                        cdp.click_selector("#ordersTableWrap .shipments-table tbody tr .ship-ops-group button")
                        cdp.wait_until("document.getElementById('stageModal')?.classList.contains('open')", timeout=5.0, err_msg=f"{browser_name}: shipment detail modal failed to open")
                        assert "订单净利润" in cdp.eval_js("return document.getElementById('stageModal')?.innerText || '';")
                        cdp.click_selector("#stageModal .modal-head button")

                        cdp.click_by_text("#fulfillmentHeaderControls .seg-tab", "订单与售后明细")
                        cdp.wait_until(
                            "(document.getElementById('ordersTableWrap')?.innerText || '').includes('下单时间')",
                            timeout=5.0,
                            err_msg=f"{browser_name}: orders table missing",
                        )
                        # 真实点击首条订单验证业财拆解弹窗
                        cdp.click_selector("#ordersTableWrap tbody tr")
                        cdp.wait_until("document.getElementById('stageModal')?.classList.contains('open')", timeout=5.0, err_msg=f"{browser_name}: order modal failed to open")
                        assert "订单净利润" in cdp.eval_js("return document.getElementById('stageModal')?.innerText || '';")
                        cdp.click_selector("#stageModal .modal-head button")
                        cdp.click_by_text("#fulfillmentHeaderControls .seg-tab", "6 段跨境物流看板")
                    elif pg == "erp":
                        cdp.wait_until(
                            "Boolean(document.querySelector('#erpHeaderControls .seg-tab')) && !(document.getElementById('erpStage')?.innerText || '').includes('加载 ERP 数据中')",
                            timeout=6.0,
                            err_msg=f"{browser_name}: ERP stage did not finish loading",
                        )
                        erp_names = cdp.eval_js("return Array.from(document.querySelectorAll('#erpStage .prod-name')).map(x => x.innerText || '');")
                        assert erp_names and all(re.search(r"[\u4e00-\u9fff]", n) and not re.search(r"[A-Za-z]{4,}", n) for n in erp_names), f"{browser_name} ERP inventory titles contain English: {erp_names}"
                        cdp.click_by_text("#erpHeaderControls .seg-tab", "供应商名录")
                        cdp.wait_until(
                            "document.querySelectorAll('#erpStage table tbody tr').length >= 16",
                            timeout=5.0,
                            err_msg=f"{browser_name}: ERP suppliers directory table incomplete",
                        )
                        assert "合作工厂与资质名录" in cdp.eval_js("return document.getElementById('erpStage')?.innerText || '';")
                        cdp.click_by_text("#erpHeaderControls .seg-tab", "财务流水与盈亏")
                        assert "真实经营净利" in cdp.eval_js("return document.getElementById('erpStage')?.innerText || '';")
                        cdp.click_by_text("#erpHeaderControls .seg-tab", "团队与绩效")
                        assert "团队绩效" in cdp.eval_js("return document.getElementById('erpStage')?.innerText || '';")
                        cdp.click_by_text("#erpHeaderControls .seg-tab", "供应链与库存")
                    elif pg == "system":
                        cdp.wait_until(
                            "Boolean(document.querySelector('.memory-add-row')) && document.querySelectorAll('.dag-step-card').length === 5",
                            timeout=6.0,
                            err_msg=f"{browser_name}: system panel or 5 DAG step cards did not render",
                        )
                        sys_chk = cdp.eval_js(
                            """
                            const steps = Array.from(document.querySelectorAll('.dag-step-card'));
                            const tops = steps.map(s => s.getBoundingClientRect().top);
                            const texts = steps.map(s => s.innerText || '');
                            const trayCnt = document.querySelectorAll('#sysGrid .kpi-shell .kpi-cell').length;
                            const memH = document.querySelector('.memory-add-row')?.getBoundingClientRect().height || 0;
                            const heroTxt = document.getElementById('sysHero')?.innerText || '';
                            return { tops, texts, trayCnt, memH, heroTxt };
                            """
                        )
                        assert max(sys_chk["tops"]) - min(sys_chk["tops"]) <= 4.0, f"{browser_name} {vw}x{vh}: DAG steps wrapped across lines: {sys_chk['tops']}"
                        assert sys_chk["trayCnt"] == 4, f"{browser_name} system cards not using kpi-shell tray: {sys_chk['trayCnt']}"
                        assert "(Sourcing)" not in sys_chk["heroTxt"] and "600 MB" not in sys_chk["heroTxt"] and "01 1." not in sys_chk["heroTxt"]
                        assert 25 <= sys_chk["memH"] <= 95, f"{browser_name}: memory add row layout broken height={sys_chk['memH']}"

                    # 通用 .card 子元素越界防线：任何按钮/表格/子块均不可超出其所在卡片右边界
                    card_overflow = cdp.eval_js(
                        """
                        const bad = [];
                        document.querySelectorAll('.page-view.active .card').forEach(card => {
                          const cr = card.getBoundingClientRect();
                          if (cr.width <= 0 || cr.height <= 0) return;
                          card.querySelectorAll('button, th, td, .kpi-cell, .dag-step-card').forEach(el => {
                            const er = el.getBoundingClientRect();
                            if (er.width > 0 && er.right > cr.right + 1.5) {
                              bad.push({ tag: el.tagName, cls: el.className, text: (el.innerText || '').slice(0, 24), diff: Math.round(er.right - cr.right) });
                            }
                          });
                        });
                        return bad;
                        """
                    )
                    assert not card_overflow, f"{browser_name} {vw}x{vh} {pg}: elements overflow .card right edge: {card_overflow}"

                    metrics = cdp.eval_js(
                        "return { sw: document.documentElement.scrollWidth, iw: window.innerWidth, text: document.body.innerText || '' };"
                    )
                    assert metrics["sw"] <= metrics["iw"] + 2, f"{browser_name} {vw}x{vh} {pg}: overflow {metrics['sw']} > {metrics['iw']}"
                    for leak in FORBIDDEN_LEAKS:
                        assert leak not in metrics["text"], f"{browser_name} {pg}: raw status code leaked: {leak}"
                    for em in FORBIDDEN_EMOJIS:
                        assert em not in metrics["text"], f"{browser_name} {pg}: forbidden emoji leaked: {em}"

            # 3. 独立站 /store 2.0 真实购物 -> 优惠券核销 -> 下单 -> 查件全流程交互 TDD
            cdp.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
            cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{port}/store"})
            cdp.wait_until(
                "document.querySelectorAll('#storeMain .prod-card').length >= 1",
                timeout=8.0,
                err_msg=f"{browser_name}: Storefront product cards did not render",
            )
            store_chk = cdp.eval_js(
                """
                const imgs = Array.from(document.querySelectorAll('#storeMain .prod-card img'));
                const allImgsOk = imgs.length > 0 && imgs.every(im => im.complete && im.naturalWidth >= 100);
                const titles = Array.from(document.querySelectorAll('#storeMain .prod-card .prod-title-link')).map(el => el.innerText || '');
                const tags = Array.from(document.querySelectorAll('#storeMain .prod-tag-chip')).map(el => el.innerText || '');
                return { allImgsOk, titles, tags };
                """
            )
            assert store_chk["allImgsOk"], f"{browser_name} /store product images broken"
            assert store_chk["titles"] and all(re.search(r"[A-Za-z]", t) and not re.search(r"[\u4e00-\u9fff]", t) for t in store_chk["titles"]), f"{browser_name} /store titles not pure English: {store_chk['titles']}"
            assert store_chk["tags"] and all(not re.search(r"[\u4e00-\u9fff]", tg) for tg in store_chk["tags"]), f"{browser_name} /store tag chips contain Chinese: {store_chk['tags']}"
            cdp.click_selector("#storeMain .prod-card .quick-add-btn:not([disabled])")
            cdp.wait_until("document.getElementById('bagDrawer')?.classList.contains('open')", timeout=5.0, err_msg=f"{browser_name}: Bag drawer failed to open")

            cdp.set_input_value("#ckCouponCode", "WELCOME10")
            cdp.click_by_text("#bagFoot button", "Apply")
            cdp.wait_until(
                "(document.getElementById('bagFoot')?.innerText || '').includes('WELCOME10')",
                timeout=6.0,
                err_msg=f"{browser_name}: Coupon discount row not rendered",
            )

            cdp.click_selector("#placeOrderBtn")
            cdp.wait_until(
                "(document.getElementById('bagBody')?.innerText || '').includes('YT')",
                timeout=8.0,
                err_msg=f"{browser_name}: Order confirmation with tracking number missing",
            )
            cdp.click_selector("#bagBody .order-success-card button")
            cdp.wait_until(
                "(document.getElementById('storeMain')?.innerText || '').includes('YT') && Boolean(document.querySelector('.track-timeline .track-step'))",
                timeout=6.0,
                err_msg=f"{browser_name}: Tracking page timeline did not render",
            )

            cdp.drain(0.3)
            assert not cdp.console_errors, f"{browser_name} console errors: {cdp.console_errors}"
            assert not cdp.page_exceptions, f"{browser_name} page exceptions: {cdp.page_exceptions}"
            assert not cdp.http_errors, f"{browser_name} HTTP errors: {cdp.http_errors}"
        finally:
            if cdp is not None:
                try:
                    cdp.close()
                except Exception:
                    pass
            b_proc.terminate()
            try:
                b_proc.wait(timeout=5)
            except Exception:
                b_proc.kill()


def test_cross_browser_e2e_rendering_cache_and_interactions() -> None:
    """多浏览器同步 TDD：在隔离服务端口逐一用 Chrome 与 Edge 真实操作验证前端展示、防缓存自愈与全闭环交互。"""
    browsers = discover_installed_browsers()
    assert browsers, "未检测到任何可用的 Chromium 浏览器（Chrome/Edge）进行多浏览器 TDD 验证"

    port = _find_free_port()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp_path = Path(tmpdir)
        db_path = tmp_path / "browser_e2e_tdd.db"
        media_dir = tmp_path / "media"
        srv_env = os.environ.copy()
        srv_env["PYTHONPATH"] = str(PROJECT_ROOT)
        srv_env["ECOM_FORCE_MOCK"] = "true"
        srv_env["ECOM_TEST_DB_PATH"] = str(db_path)
        srv_env["ECOM_TEST_MEDIA_DIR"] = str(media_dir)

        srv_proc = subprocess.Popen(
            [PY_EXE, "-m", "uvicorn", "ops_dashboard.app:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(PROJECT_ROOT),
            env=srv_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_http_ok(f"http://127.0.0.1:{port}/api/system/status")

            # 检验服务端响应头与版本指纹契约
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                cc = r.headers.get("Cache-Control", "")
                html = r.read().decode("utf-8")
                assert "no-store" in cc
                assert "/static/style.css?v=" in html and "/static/js/core.js?v=" in html
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/static/app.js", timeout=5) as r:
                assert r.status == 200
                assert "location.replace" in r.read().decode("utf-8")

            # 预置公开真实跨境样本数据（12 款跨多品类公开商品 + 30 天历史订单与履约运单，零付费隔离库）
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/sourcing/import-public-dataset",
                data=json.dumps({"product_count": 12, "days": 30}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                assert r.status == 200
            sim_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/sim/advance-days",
                data=json.dumps({"days": 2, "ensure_campaigns": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(sim_req, timeout=15) as r:
                assert r.status == 200

            for b_name, b_exe in browsers:
                _run_browser_suite(b_name, b_exe, port)
                print(f"BROWSER_E2E_TDD_OK: {b_name}")
        finally:
            srv_proc.terminate()
            try:
                srv_proc.wait(timeout=5)
            except Exception:
                srv_proc.kill()
            close_db_connections(db_path)
            reset_schema_cache(db_path)
            shutil.rmtree(tmp_path, ignore_errors=True)
