"""真实桌面浏览器（Chrome + Edge）独立窗口全链路实测与视觉验收脚本。

默认使用高速无头桌面内核，在 `1440x900` 与 `1280x720` 双视口下直连线上服务并生成 PNG 截图；
传入 `--show` 或设置 `ECOM_SHOW_BROWSER=1` 时将真实弹出桌面浏览器窗口供人工全程观摩交互。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from websockets.sync.client import connect

FORBIDDEN_LEAKS = ("pending_review", "paused_roas", "in_transit", "auto_low_stock")
FORBIDDEN_EMOJIS = ("📊", "✨", "✅", "⚙️", "🧩", "🔄", "🎬")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def discover_installed_browsers(selected: str = "all") -> list[tuple[str, str]]:
    """探测本机已安装的 Chromium 内核浏览器（Chrome / Edge / Brave）。"""
    env_sel = (selected or os.environ.get("ECOM_BROWSERS") or "all").strip().lower()
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    lad = os.environ.get("LOCALAPPDATA", "")

    catalog = [
        (
            "chrome",
            [
                rf"{pf}\Google\Chrome\Application\chrome.exe",
                rf"{pf86}\Google\Chrome\Application\chrome.exe",
                rf"{lad}\Google\Chrome\Application\chrome.exe",
            ],
        ),
        (
            "edge",
            [
                rf"{pf86}\Microsoft\Edge\Application\msedge.exe",
                rf"{pf}\Microsoft\Edge\Application\msedge.exe",
            ],
        ),
        (
            "brave",
            [
                rf"{pf}\BraveSoftware\Brave-Browser\Application\brave.exe",
                rf"{lad}\BraveSoftware\Brave-Browser\Application\brave.exe",
            ],
        ),
    ]
    found: list[tuple[str, str]] = []
    wanted = {x.strip() for x in env_sel.split(",") if x.strip()}
    for name, cands in catalog:
        if env_sel != "all" and name not in wanted:
            continue
        exe = next((p for p in cands if p and Path(p).is_file()), None)
        if exe:
            found.append((name, exe))
    return found


def _wait_http_ok(url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.25)
    raise TimeoutError(f"服务或调试端口未在预期时间内就绪: {url}")


def _http_json(method: str, url: str, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"detail": body}
        return exc.code, parsed


class CdpSession:
    """轻量 CDP 桌面浏览器自动化会话。"""

    def __init__(self, ws_url: str) -> None:
        self.ws = connect(ws_url, max_size=24 * 1024 * 1024)
        self.seq = 0
        self.console_errors: list[str] = []
        self.page_exceptions: list[str] = []
        self.http_errors: list[str] = []

    def close(self) -> None:
        self.ws.close()

    def call(self, method: str, params: dict | None = None) -> dict:
        self.seq += 1
        cid = self.seq
        self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = self.ws.recv(timeout=20)
            msg = json.loads(raw)
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                return msg.get("result", {})
            self._handle_event(msg)

    def drain(self, sec: float = 0.25) -> None:
        end = time.time() + sec
        while time.time() < end:
            try:
                raw = self.ws.recv(timeout=0.05)
                self._handle_event(json.loads(raw))
            except Exception:
                break

    def _handle_event(self, msg: dict) -> None:
        m = msg.get("method")
        p = msg.get("params") or {}
        if m == "Runtime.consoleAPICalled" and p.get("type") == "error":
            args = [str(a.get("value") or a.get("description") or "") for a in p.get("args", [])]
            self.console_errors.append(" ".join(args))
        elif m == "Runtime.exceptionThrown":
            exc = p.get("exceptionDetails", {})
            self.page_exceptions.append(str(exc.get("text") or exc))
        elif m == "Network.responseReceived":
            resp = p.get("response") or {}
            st = int(resp.get("status") or 0)
            url = str(resp.get("url") or "")
            if st >= 400 and "favicon.ico" not in url:
                self.http_errors.append(f"{st} {url}")

    def eval_js(self, expr: str):
        res = self.call(
            "Runtime.evaluate",
            {"expression": f"(async () => {{ {expr} }})()", "awaitPromise": True, "returnByValue": True},
        )
        exc = res.get("exceptionDetails")
        if exc:
            raise RuntimeError(f"JS eval error: {exc}")
        return res.get("result", {}).get("value")

    def wait_until(self, js_cond: str, timeout: float = 10.0, err_msg: str = "Condition timeout") -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.drain(0.05)
            if self.eval_js(f"return Boolean({js_cond});"):
                return
            time.sleep(0.12)
        raise TimeoutError(err_msg)

    def click_selector(self, selector: str) -> None:
        box = self.eval_js(
            rf"""
            const el = document.querySelector({json.dumps(selector)});
            if (!el) return null;
            el.scrollIntoView({{ block: 'center', inline: 'center' }});
            const r = el.getBoundingClientRect();
            return {{ x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height }};
            """
        )
        assert box and box["w"] > 0 and box["h"] > 0, f"元素不可点击: {selector}"
        x, y = float(box["x"]), float(box["y"])
        self.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
        self.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
        self.drain(0.18)

    def click_by_text(self, selector: str, text_sub: str) -> None:
        box = self.eval_js(
            rf"""
            const items = Array.from(document.querySelectorAll({json.dumps(selector)}));
            const el = items.find(x => (x.innerText || '').includes({json.dumps(text_sub)}));
            if (!el) return null;
            el.scrollIntoView({{ block: 'center', inline: 'center' }});
            const r = el.getBoundingClientRect();
            return {{ x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height }};
            """
        )
        assert box and box["w"] > 0 and box["h"] > 0, f"未找到文本含 '{text_sub}' 的可点元素: {selector}"
        x, y = float(box["x"]), float(box["y"])
        self.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
        self.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
        self.drain(0.18)

    def set_input_value(self, selector: str, val: str) -> None:
        ok = self.eval_js(
            rf"""
            const el = document.querySelector({json.dumps(selector)});
            if (!el) return false;
            el.focus();
            el.value = {json.dumps(val)};
            el.dispatchEvent(new Event('input', {{ bubbles: true }}));
            el.dispatchEvent(new Event('change', {{ bubbles: true }}));
            return true;
            """
        )
        assert ok, f"输入框未找到: {selector}"

    def screenshot(self, out_path: Path) -> None:
        self.drain(0.2)
        res = self.call("Page.captureScreenshot", {"format": "png"})
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(base64.b64decode(res["data"]))


def _assert_layout_clean(cdp: CdpSession, browser_name: str, vw: int, vh: int, page_name: str) -> None:
    """校验当前可见页无卡片右侧溢出、无横向滚动条、无禁用状态码与 Emoji。"""
    overflow = cdp.eval_js(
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
    assert not overflow, f"{browser_name} {vw}x{vh} {page_name}: .card 子元素右越界 {overflow}"

    metrics = cdp.eval_js(
        "return { sw: document.documentElement.scrollWidth, iw: window.innerWidth, text: document.body.innerText || '' };"
    )
    assert metrics["sw"] <= metrics["iw"] + 2, (
        f"{browser_name} {vw}x{vh} {page_name}: 横向滚动溢出 {metrics['sw']} > {metrics['iw']}"
    )
    for leak in FORBIDDEN_LEAKS:
        assert leak not in metrics["text"], f"{browser_name} {page_name}: 泄漏数据库英文状态码 '{leak}'"
    for em in FORBIDDEN_EMOJIS:
        assert em not in metrics["text"], f"{browser_name} {page_name}: 泄漏禁用系统 Emoji '{em}'"


def verify_overview_period_switching(
    cdp: CdpSession,
    browser_name: str,
    vw: int = 1440,
    vh: int = 900,
    out_dir: Path | None = None,
) -> list[Path]:
    """跨 7 / 14 / 30 天切换并校验概览 4 张 KPI 卡、ROAS、收入构成周期标题及 X 轴刻度零重叠。"""
    shots: list[Path] = []
    snaps: dict[int, list[dict[str, str]]] = {}

    for days in (14, 7, 30):
        cdp.click_by_text("#overviewDaysTabs .seg-tab", f"{days} 天")
        cdp.wait_until(
            f"document.getElementById('overviewTrendCard')?.dataset.days === '{days}' "
            f"&& document.querySelectorAll('#overviewTrendCard .trend-pt-group').length === {days} "
            f"&& (document.querySelector('#kpiStrip .kpi-cell .kpi-label')?.innerText || '').includes('{days} 天') "
            f"&& (document.getElementById('overviewBreakdownCard')?.innerText || '').includes('近 {days} 天') "
            f"&& (document.querySelector('#kpiStrip .kpi-cell .kpi-value')?.innerText || '') === (document.querySelector('#overviewTrendCard .chart-kpi-val')?.innerText || '')",
            timeout=6.0,
            err_msg=f"{browser_name} {vw}x{vh}: 切换 {days} 天后概览指标、曲线点数与图卡未一致联动",
        )
        chk = cdp.eval_js(
            """
            const cells = Array.from(document.querySelectorAll('#kpiStrip .kpi-cell')).map(c => ({
              label: c.querySelector('.kpi-label')?.innerText || '',
              val: c.querySelector('.kpi-value')?.innerText || '',
              sub: c.querySelector('.kpi-sub')?.innerText || '',
              subH: c.querySelector('.kpi-sub')?.getBoundingClientRect().height || 0,
            }));
            const ticks = Array.from(document.querySelectorAll('#overviewTrendCard .x-axis-tick')).map(t => {
              const r = t.getBoundingClientRect();
              return { text: t.textContent || '', left: r.left, right: r.right };
            });
            const chainMeta = Array.from(document.querySelectorAll('#overviewChainStrip .chain-node-meta')).map(m => m.innerText || '');
            return { cells, ticks, chainMeta };
            """
        )
        cells = chk["cells"]
        assert len(cells) == 4, f"{browser_name}: KPI 卡数量异常: {len(cells)}"
        assert max(float(c["subH"]) for c in cells) <= 24.5, f"{browser_name} {vw}x{vh} {days}天: KPI 副标题折行 {cells}"
        assert "净利率" in cells[2]["sub"] and "8193" not in cells[2]["sub"], f"{browser_name}: 净利卡副标题口径异常: {cells[2]}"
        assert f"近 {days} 天动销" in cells[3]["sub"], f"{browser_name}: 第 4 卡缺少周期动销统计: {cells[3]}"
        assert all("8193" not in txt for txt in chk["chainMeta"]), f"{browser_name}: 08 节点仍含畸形倍数: {chk['chainMeta']}"

        ticks = chk["ticks"]
        for i in range(1, len(ticks)):
            assert ticks[i - 1]["right"] + 4.0 <= ticks[i]["left"], (
                f"{browser_name} {vw}x{vh} {days}天: X 轴刻度碰撞 {ticks[i - 1]} vs {ticks[i]}"
            )
        snaps[days] = cells

        if out_dir is not None and (
            (browser_name == "chrome" and vw == 1440 and days in (7, 14))
            or (browser_name == "edge" and vw == 1280 and days == 14)
        ):
            shot_p = out_dir / f"{browser_name}_{vw}_overview_{days}d.png"
            cdp.screenshot(shot_p)
            shots.append(shot_p)

    for idx in (0, 1, 2):
        distinct_vals = {snaps[d][idx]["val"] for d in (7, 14, 30)}
        assert len(distinct_vals) == 3, f"{browser_name} {vw}x{vh}: 卡 {idx + 1} 主值在 7/14/30 天下未全部联动变化: {snaps}"
    return shots


def _verify_supply_interactive_loop(cdp: CdpSession, base_url: str, browser_name: str) -> None:
    """在首个浏览器上执行非破坏性零付费临时商品的打样 -> 锁主厂 -> 门禁解锁闭环，并完整清理。"""
    st, gen = _http_json(
        "POST",
        f"{base_url}/api/sourcing/batch-generate",
        {"count": 1, "niche": "便携咖啡", "auto_publish": False, "auto_campaign": False},
    )
    assert st == 200 and gen.get("product_ids"), f"生成零付费临时验证商品失败: {st} {gen}"
    tmp_pid = gen["product_ids"][0]
    try:
        # 1. 未锁主厂前由 API 发正式上架请求应被供应链硬门禁拦截 400
        gate_st, gate_body = _http_json(
            "POST",
            f"{base_url}/api/products/{tmp_pid}/publish",
            {"publish_immediately": True, "channel": "self_hosted"},
        )
        assert gate_st == 400 and "供应链门禁拦截" in str(gate_body.get("detail") or ""), (
            f"{browser_name}: 未锁主厂硬门禁未生效: {gate_st} {gate_body}"
        )

        # 2. 工作台点击刷新按钮并选中该临时商品，在浏览器内真实点击 寄样 -> 样品合格 -> 设为主厂
        cdp.click_selector("button[onclick*='loadAll(true)']")
        cdp.click_by_text("#filterBar .filter-pill", "待审核")
        item_sel = f"#queueList .queue-item[onclick*={json.dumps(tmp_pid)}]"
        cdp.wait_until(f"Boolean(document.querySelector({json.dumps(item_sel)}))", timeout=8.0, err_msg="临时验证商品未出现在待审核队列")
        cdp.click_selector(item_sel)
        cdp.click_by_text("#detailPane .inspector-head .seg-tab", "供应链")
        cdp.wait_until(
            "document.querySelectorAll('#detailPane .sup-quote-card').length >= 3",
            timeout=6.0,
            err_msg="临时商品 3 家候选报价卡片未加载",
        )

        cdp.click_by_text("#detailPane .sup-quote-card button", "寄样")
        cdp.wait_until(
            "(document.querySelector('#detailPane .sup-quote-card')?.innerText || '').includes('寄样中')",
            timeout=6.0,
            err_msg="点击寄样未更新为寄样中",
        )
        cdp.click_by_text("#detailPane .sup-quote-card button", "样品合格")
        cdp.wait_until(
            "(document.querySelector('#detailPane .sup-quote-card')?.innerText || '').includes('样品合格')",
            timeout=6.0,
            err_msg="点击样品合格未更新",
        )
        cdp.click_by_text("#detailPane .sup-quote-card button", "设为主厂")
        cdp.wait_until(
            "(document.querySelector('#detailPane .sup-summary-box')?.innerText || '').includes('主厂已锁')",
            timeout=6.0,
            err_msg="点击设为主厂未同步摘要区已确认状态",
        )

        # 3. 锁主厂后再次尝试上架应解锁 200
        pub_st, pub_body = _http_json(
            "POST",
            f"{base_url}/api/products/{tmp_pid}/publish",
            {"publish_immediately": True, "channel": "self_hosted"},
        )
        assert pub_st == 200 and pub_body.get("status") == "published", f"锁厂后正式上架失败: {pub_st} {pub_body}"
    finally:
        _http_json("DELETE", f"{base_url}/api/products/{tmp_pid}")
        cdp.click_selector("button[onclick*='loadAll(true)']")
        cdp.drain(0.3)


def verify_browser(browser_name: str, browser_exe: str, base_url: str, out_dir: Path, show_ui: bool, run_interactive: bool) -> list[Path]:
    """启动指定本机桌面浏览器驱动线上真实端口，校验全页布局并保存截图。"""
    cdp_port = _find_free_port()
    saved_shots: list[Path] = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof_dir:
        args = [
            browser_exe,
            f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={prof_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1480,960",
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
            cdp.call("Page.enable")
            cdp.call("Runtime.enable")
            cdp.call("Network.enable")

            for vw, vh in ((1440, 900), (1280, 720)):
                cdp.call("Emulation.setDeviceMetricsOverride", {"width": vw, "height": vh, "deviceScaleFactor": 1, "mobile": False})
                cdp.call("Page.navigate", {"url": f"{base_url}/"})
                cdp.wait_until(
                    "document.querySelectorAll('#overviewChainStrip .chain-node').length === 8 && (document.getElementById('topStorePill')?.innerText || '').includes('在售')",
                    timeout=10.0,
                    err_msg=f"{browser_name} {vw}x{vh}: 概览页首屏未完成渲染",
                )
                chain_txt = cdp.eval_js("return document.getElementById('overviewChainStrip')?.innerText || '';")
                assert "寻源找厂" in chain_txt, f"{browser_name}: 8 段链路未展示 '02 寻源找厂': {chain_txt}"
                saved_shots.extend(verify_overview_period_switching(cdp, browser_name, vw, vh, out_dir=out_dir))
                _assert_layout_clean(cdp, browser_name, vw, vh, "overview")
                if vw == 1440:
                    p_ov = out_dir / f"{browser_name}_{vw}_overview.png"
                    cdp.screenshot(p_ov)
                    saved_shots.append(p_ov)

                # 审核工作台（切换待审核待锁厂示例商品 + 4-Tab 全检 + 供应链卡片）
                cdp.click_selector(".sidebar [data-page='review']")
                cdp.wait_until("document.getElementById('page-review')?.classList.contains('active')", timeout=5.0)
                cdp.click_by_text("#filterBar .filter-pill", "待审核")
                cdp.wait_until("document.querySelectorAll('#queueList .queue-item').length >= 1", timeout=6.0)
                for tab_label in ("文案", "定价", "观测", "供应链"):
                    cdp.click_by_text("#detailPane .inspector-head .seg-tab", tab_label)
                cdp.wait_until(
                    "document.querySelectorAll('#detailPane .sup-quote-card').length >= 3 && Boolean(document.querySelector(\"#detailPane a[href*='1688']\"))",
                    timeout=6.0,
                    err_msg=f"{browser_name} {vw}x{vh}: 审核台供应链 3 候选厂卡片或 1688 比价链接缺失",
                )
                _assert_layout_clean(cdp, browser_name, vw, vh, "review_supply")
                p_rev = out_dir / f"{browser_name}_{vw}_review_supply.png"
                cdp.screenshot(p_rev)
                saved_shots.append(p_rev)

                if run_interactive and vw == 1440:
                    _verify_supply_interactive_loop(cdp, base_url, browser_name)

                # 增长 page
                cdp.click_selector(".sidebar [data-page='growth']")
                cdp.wait_until("document.getElementById('page-growth')?.classList.contains('active')", timeout=5.0)
                cdp.wait_until("Boolean(document.querySelector('#growthHeaderControls .seg-tab'))", timeout=6.0)
                _assert_layout_clean(cdp, browser_name, vw, vh, "growth")

                # 履约 page + 弹窗检查
                cdp.click_selector(".sidebar [data-page='fulfillment']")
                cdp.wait_until("document.getElementById('page-fulfillment')?.classList.contains('active')", timeout=5.0)
                cdp.wait_until("Boolean(document.querySelector('#ordersTableWrap .shipments-table tbody tr'))", timeout=6.0)
                _assert_layout_clean(cdp, browser_name, vw, vh, "fulfillment")
                p_ful = out_dir / f"{browser_name}_{vw}_fulfillment.png"
                cdp.screenshot(p_ful)
                saved_shots.append(p_ful)
                if vw == 1440:
                    cdp.click_selector("#ordersTableWrap .shipments-table tbody tr .ship-ops-group button")
                    cdp.wait_until("document.getElementById('stageModal')?.classList.contains('open')", timeout=5.0)
                    assert "订单净利润" in cdp.eval_js("return document.getElementById('stageModal')?.innerText || '';")
                    cdp.click_selector("#stageModal .modal-head button")

                # ERP 供应商名录与其它标签检查
                cdp.click_selector(".sidebar [data-page='erp']")
                cdp.wait_until("document.getElementById('page-erp')?.classList.contains('active')", timeout=5.0)
                cdp.wait_until(
                    "Boolean(document.querySelector('#erpHeaderControls .seg-tab')) && !(document.getElementById('erpStage')?.innerText || '').includes('加载 ERP 数据中')",
                    timeout=6.0,
                )
                cdp.click_by_text("#erpHeaderControls .seg-tab", "供应商名录")
                cdp.wait_until(
                    "document.querySelectorAll('#erpStage table tbody tr').length >= 16",
                    timeout=6.0,
                    err_msg=f"{browser_name} {vw}x{vh}: ERP 供应商名录未显示 >= 16 家工厂",
                )
                _assert_layout_clean(cdp, browser_name, vw, vh, "erp_suppliers")
                p_erp = out_dir / f"{browser_name}_{vw}_erp_suppliers.png"
                cdp.screenshot(p_erp)
                saved_shots.append(p_erp)
                cdp.click_by_text("#erpHeaderControls .seg-tab", "财务流水与盈亏")
                cdp.click_by_text("#erpHeaderControls .seg-tab", "团队与绩效")
                cdp.click_by_text("#erpHeaderControls .seg-tab", "供应链与库存")

                # 系统 page + 暗夜模式截图与复原
                cdp.click_selector(".sidebar [data-page='system']")
                cdp.wait_until("document.querySelectorAll('.dag-step-card').length === 5", timeout=6.0)
                _assert_layout_clean(cdp, browser_name, vw, vh, "system")
                if vw == 1440:
                    p_sys = out_dir / f"{browser_name}_{vw}_system.png"
                    cdp.screenshot(p_sys)
                    saved_shots.append(p_sys)

                    if browser_name == "chrome":
                        cdp.click_selector("#themeToggleBtn")
                        cdp.wait_until("document.documentElement.getAttribute('data-theme') === 'dark'", timeout=3.0)
                        cdp.click_selector(".sidebar [data-page='review']")
                        cdp.click_by_text("#detailPane .inspector-head .seg-tab", "供应链")
                        p_dark = out_dir / f"{browser_name}_{vw}_dark_review_supply.png"
                        cdp.screenshot(p_dark)
                        saved_shots.append(p_dark)
                        cdp.click_selector("#themeToggleBtn")
                        cdp.wait_until("document.documentElement.getAttribute('data-theme') !== 'dark'", timeout=3.0)

            # 独立站 /store 纯英文标签与商品图核验
            cdp.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False})
            cdp.call("Page.navigate", {"url": f"{base_url}/store"})
            cdp.wait_until("document.querySelectorAll('#storeMain .prod-card').length >= 1", timeout=8.0)
            store_chk = cdp.eval_js(
                """
                const imgs = Array.from(document.querySelectorAll('#storeMain .prod-card img'));
                const allImgsOk = imgs.length > 0 && imgs.every(im => im.complete && im.naturalWidth >= 100);
                const titles = Array.from(document.querySelectorAll('#storeMain .prod-card .prod-title-link')).map(el => el.innerText || '');
                const tags = Array.from(document.querySelectorAll('#storeMain .prod-tag-chip')).map(el => el.innerText || '');
                return { allImgsOk, titles, tags };
                """
            )
            assert store_chk["allImgsOk"], f"{browser_name}: /store 商品图片未加载完全"
            assert store_chk["titles"] and all(
                re.search(r"[A-Za-z]", t) and not re.search(r"[\u4e00-\u9fff]", t) for t in store_chk["titles"]
            ), f"{browser_name}: /store 商品标题存在中文或空串: {store_chk['titles']}"
            assert store_chk["tags"] and all(
                not re.search(r"[\u4e00-\u9fff]", tg) for tg in store_chk["tags"]
            ), f"{browser_name}: /store 标签 chips 仍含中文: {store_chk['tags']}"
            p_store = out_dir / f"{browser_name}_1440_store.png"
            cdp.screenshot(p_store)
            saved_shots.append(p_store)

            cdp.drain(0.3)
            assert not cdp.console_errors, f"{browser_name}: 控制台存在报错: {cdp.console_errors}"
            assert not cdp.page_exceptions, f"{browser_name}: 页面脚本存在未捕获异常: {cdp.page_exceptions}"
            assert not cdp.http_errors, f"{browser_name}: 网络请求存在 >= 400 错误: {cdp.http_errors}"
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
    return saved_shots


def main() -> int:
    parser = argparse.ArgumentParser(description="使用本机 Chrome/Edge 桌面浏览器全链路实测线上工作台与独立站")
    parser.add_argument("--url", default="http://127.0.0.1:8501", help="目标工作台基地址，默认 http://127.0.0.1:8501")
    parser.add_argument("--out", default="storage/verify_screenshots", help="截图输出目录")
    parser.add_argument("--browsers", default="all", help="测试浏览器列表: all|chrome|edge")
    parser.add_argument("--show", action="store_true", help="打开真实桌面浏览器可见窗口观摩交互")
    args = parser.parse_args()

    base_url = args.url.rstrip("/")
    out_dir = Path(args.out).resolve()
    show_ui = bool(args.show or os.environ.get("ECOM_SHOW_BROWSER") == "1")
    _wait_http_ok(f"{base_url}/api/system/status", timeout=15.0)

    browsers = discover_installed_browsers(args.browsers)
    if not browsers:
        print("[ERROR] 未检测到本机 Chrome / Edge 桌面浏览器", file=sys.stderr)
        return 1

    all_shots: list[Path] = []
    for idx, (b_name, b_exe) in enumerate(browsers):
        shots = verify_browser(b_name, b_exe, base_url, out_dir, show_ui=show_ui, run_interactive=(idx == 0))
        all_shots.extend(shots)
        print(f"[PASS] {b_name} 真实桌面全链路实测通过（输出 {len(shots)} 张截图）")
    print(f"[DONE] 全部浏览器核验通过，截图目录: {out_dir}")
    for s in all_shots:
        print(f"  - {s}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
