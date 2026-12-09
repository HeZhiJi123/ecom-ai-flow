/* ============================================================
   总览模块：4 联嵌套 KPI、2/3 趋势图 + 1/3 收入构成、8 段沙盘与商品表
   ============================================================ */

function _fmtAxisMoney(usd) {
  const n = Number(usd || 0) * (currency === 'CNY' ? USD_TO_CNY : 1);
  const sym = currency === 'CNY' ? '¥' : '$';
  if (Math.abs(n) >= 10000) return `${sym}${(n / 1000).toFixed(1)}k`;
  if (Math.abs(n) >= 100) return `${sym}${Math.round(n)}`;
  return `${sym}${n.toFixed(0)}`;
}

function _buildOverviewHeaderHtml() {
  const dayOpts = [
    [7, '7 天'],
    [14, '14 天'],
    [30, '30 天'],
  ];
  return `
    <div class="seg-tabs" id="overviewDaysTabs" title="统计周期">
      ${dayOpts.map(([d, lbl]) => `
        <button type="button" class="seg-tab ${overviewDays === d ? 'active' : ''}" onclick="setOverviewDays(${d})">${lbl}</button>
      `).join('')}
    </div>
    <button type="button" id="importPublicDatasetBtn" class="btn btn-secondary" onclick="importPublicDatasetDemo()">导入公开数据</button>
    <button type="button" id="overviewAdvanceBtn" class="btn btn-primary" onclick="runSimAdvanceDays(30)">一键推演 30 天</button>
  `;
}

function _buildTrendChartHtml(analytics) {
  const aSum = analytics?.summary || {};
  const series = Array.isArray(analytics?.series) ? analytics.series : [];
  const dispDays = Number(analytics?.days || overviewDays);
  const metricMeta = {
    gmv: { label: '营收 GMV 趋势', sumVal: formatMoney(aSum.gmv_usd || 0, 2), delta: aSum.gmv_delta_pct, isMoney: true },
    orders: { label: '成交订单趋势', sumVal: `${Number(aSum.orders_count || 0)} 单`, delta: aSum.orders_delta_pct, isMoney: false },
    net_profit: { label: '经营净利趋势', sumVal: formatMoney(aSum.net_profit_usd || 0, 2), delta: aSum.net_profit_delta_pct, isMoney: true },
  };
  const cfg = metricMeta[overviewTrendMetric] || metricMeta.gmv;
  const activeDays = Number(analytics?.active_days || 0);

  const values = series.map(pt => {
    if (overviewTrendMetric === 'orders') return Number(pt.orders_count || 0);
    if (overviewTrendMetric === 'net_profit') return Number(pt.net_profit_usd || 0);
    return Number(pt.gmv_usd || 0);
  });

  const w = 680;
  const h = 216;
  const padL = 56;
  const padR = 14;
  const padT = 14;
  const padB = 28;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;

  const rawMax = values.length ? Math.max(...values, 0) : 0;
  const rawMin = values.length ? Math.min(...values, 0) : 0;
  const minVal = rawMin < 0 ? rawMin * 1.1 : 0;
  const maxVal = rawMax > minVal ? rawMax * 1.15 : minVal + 10;
  const span = Math.max(1e-6, maxVal - minVal);

  const pts = series.map((pt, i) => {
    const x = series.length <= 1 ? padL + plotW / 2 : padL + (i / (series.length - 1)) * plotW;
    const val = values[i] ?? 0;
    const y = padT + (1 - (val - minVal) / span) * plotH;
    return { x, y, val, date: pt.date, label: pt.label };
  });

  const gridLevels = [0, 0.33, 0.66, 1];
  const gridSvg = gridLevels.map(t => {
    const gy = (padT + (1 - t) * plotH).toFixed(1);
    const axisNum = minVal + t * (maxVal - minVal);
    const axisText = cfg.isMoney ? _fmtAxisMoney(axisNum) : String(Math.round(axisNum));
    return `
      <line x1="${padL}" y1="${gy}" x2="${w - padR}" y2="${gy}" stroke="var(--chart-grid)" stroke-width="1" />
      <text x="${padL - 8}" y="${Number(gy) + 4}" text-anchor="end" fill="var(--text-muted)" font-size="10.5" class="svg-mono">${escapeHtml(axisText)}</text>
    `;
  }).join('');

  let lineSvg = '';
  if (pts.length >= 2) {
    const lineD = pts.map((p, idx) => `${idx === 0 ? 'M' : 'L'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
    const baseY = (padT + plotH).toFixed(1);
    const areaD = `${lineD} L${pts[pts.length - 1].x.toFixed(1)},${baseY} L${pts[0].x.toFixed(1)},${baseY} Z`;
    lineSvg = `
      <path d="${areaD}" fill="url(#overviewTrendGrad)" />
      <path d="${lineD}" fill="none" stroke="var(--accent-primary)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
    `;
  }

  const xTickStep = pts.length <= 8 ? 1 : (pts.length <= 15 ? 3 : 5);
  const lastX = pts.length ? pts[pts.length - 1].x : 0;
  const xLabelsSvg = pts.map((p, idx) => {
    const isEdge = idx === 0 || idx === pts.length - 1;
    if (!isEdge) {
      if (idx % xTickStep !== 0) return '';
      if (lastX - p.x < 54) return '';
    }
    const anchor = idx === 0 ? 'start' : (idx === pts.length - 1 ? 'end' : 'middle');
    return `<text x="${p.x.toFixed(1)}" y="${h - 6}" text-anchor="${anchor}" fill="var(--text-muted)" font-size="10.5" class="svg-mono x-axis-tick">${escapeHtml(p.label)}</text>`;
  }).join('');

  const dotsSvg = pts.map((p, idx) => {
    const dispVal = cfg.isMoney ? formatMoney(p.val, 2) : `${p.val} 单`;
    const isLast = idx === pts.length - 1;
    const bandW = pts.length > 1 ? Math.max(12, plotW / pts.length) : 32;
    return `
      <g class="trend-pt-group"
         onmouseenter="showTrendTooltip(event, '${escapeHtml(p.date)}', '${escapeHtml(dispVal)}', ${p.x.toFixed(1)}, ${p.y.toFixed(1)})"
         onmouseleave="hideTrendTooltip()">
        <rect x="${(p.x - bandW / 2).toFixed(1)}" y="${padT}" width="${bandW.toFixed(1)}" height="${plotH}" fill="transparent" />
        <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${isLast ? 4 : 2.5}" fill="var(--card-solid)" stroke="var(--accent-primary)" stroke-width="2" />
      </g>
    `;
  }).join('');

  const footRight = activeDays <= 1
    ? `<button type="button" class="link-btn" onclick="importPublicDatasetDemo()">载入 30 天公开交叉数据集 →</button>`
    : `<span class="tabular">有效交易日 ${activeDays} / ${dispDays} 天 · 广告投放 ${formatMoney(aSum.ad_spend_usd || 0, 2)}</span>`;

  return `
    <div id="overviewTrendCard" class="card chart-card" data-days="${dispDays}">
      <div class="chart-head">
        <div>
          <h2 class="chart-title">${cfg.label}（近 ${dispDays} 天）</h2>
          <div class="chart-kpi-line">
            <span class="chart-kpi-val tabular">${cfg.sumVal}</span>
            ${formatDeltaBadge(cfg.delta)}
          </div>
        </div>
        <div class="seg-mini">
          <button type="button" class="seg-mini-btn ${overviewTrendMetric === 'gmv' ? 'active' : ''}" onclick="setOverviewTrendMetric('gmv')">营收</button>
          <button type="button" class="seg-mini-btn ${overviewTrendMetric === 'orders' ? 'active' : ''}" onclick="setOverviewTrendMetric('orders')">订单</button>
          <button type="button" class="seg-mini-btn ${overviewTrendMetric === 'net_profit' ? 'active' : ''}" onclick="setOverviewTrendMetric('net_profit')">净利</button>
        </div>
      </div>
      <div class="chart-body">
        <div class="trend-svg-wrap" id="trendSvgWrap">
          <div id="trendTooltip" class="chart-tooltip tabular"></div>
          <svg class="trend-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="经营趋势图">
            <defs>
              <linearGradient id="overviewTrendGrad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="var(--accent-primary)" stop-opacity="0.22" />
                <stop offset="100%" stop-color="var(--accent-primary)" stop-opacity="0.01" />
              </linearGradient>
            </defs>
            ${gridSvg}
            ${lineSvg}
            ${xLabelsSvg}
            ${dotsSvg}
          </svg>
        </div>
        <div class="chart-foot-bar">
          <span>周期前半段 vs 后半段环比变化</span>
          ${footRight}
        </div>
      </div>
    </div>
  `;
}

function _buildBreakdownCardHtml(analytics) {
  const bd = analytics?.breakdown || {};
  const dispDays = Number(analytics?.days || overviewDays);
  const list = overviewBreakdownDim === 'channel' ? (bd.by_channel || []) : (bd.by_category || []);
  const totalRev = Number(bd.total_revenue_usd || 0);
  const ds = analytics?.dataset_summary || {};

  const r = 46;
  const c = 2 * Math.PI * r;
  let offset = 0;
  const segmentsSvg = list.length ? list.map((item, idx) => {
    const pct = Math.max(0, Number(item.share_pct || 0));
    const segLen = (pct / 100.0) * c;
    const swCls = `chart-swatch-${Math.min(idx + 1, 5)}`;
    const seg = `
      <circle cx="60" cy="60" r="${r}" fill="none" class="${swCls}"
              stroke-width="14"
              stroke-dasharray="${segLen.toFixed(2)} ${(c - segLen).toFixed(2)}"
              stroke-dashoffset="${(-offset).toFixed(2)}"
              transform="rotate(-90 60 60)" />
    `;
    offset += segLen;
    return seg;
  }).join('') : `<circle cx="60" cy="60" r="${r}" fill="none" stroke="var(--chart-grid)" stroke-width="14" />`;

  const rowsHtml = list.length ? list.map((item, idx) => `
    <div class="breakdown-row">
      <span class="breakdown-swatch chart-swatch-${Math.min(idx + 1, 5)}"></span>
      <span class="breakdown-name" title="${escapeHtml(item.label)}">${escapeHtml(item.label)}</span>
      <span class="breakdown-val tabular">${formatMoney(item.revenue_usd || 0, 0)}</span>
      <span class="breakdown-pct tabular">${Number(item.share_pct || 0).toFixed(1)}%</span>
    </div>
  `).join('') : `<div style="font-size:12px;color:var(--text-muted);text-align:center;padding:12px 0;">暂无有效订单构成</div>`;

  const srcBadge = Number(ds.public_products_count || 0) > 0
    ? `公开跨境样本 ${ds.public_products_count} 款`
    : `快照储备 ${ds.snapshot_products_count || 0} 款`;

  return `
    <div id="overviewBreakdownCard" class="card chart-card">
      <div class="chart-head">
        <div>
          <h2 class="chart-title">收入构成（近 ${dispDays} 天）</h2>
          <div class="chart-kpi-line">
            <span class="chart-kpi-val tabular">${formatMoney(totalRev, 2)}</span>
          </div>
        </div>
        <div class="seg-mini">
          <button type="button" class="seg-mini-btn ${overviewBreakdownDim === 'category' ? 'active' : ''}" onclick="setOverviewBreakdownDim('category')">品类</button>
          <button type="button" class="seg-mini-btn ${overviewBreakdownDim === 'channel' ? 'active' : ''}" onclick="setOverviewBreakdownDim('channel')">渠道</button>
        </div>
      </div>
      <div class="chart-body">
        <div class="donut-wrap">
          <div class="donut-svg-box">
            <svg viewBox="0 0 120 120" width="132" height="132" role="img" aria-label="收入构成环形图">
              <circle cx="60" cy="60" r="${r}" fill="none" stroke="var(--chart-grid)" stroke-width="14" />
              ${segmentsSvg}
            </svg>
            <div class="donut-center">
              <span class="donut-center-lbl">${overviewBreakdownDim === 'channel' ? '按渠道' : '按品类'}</span>
              <span class="donut-center-val tabular">${list.length} 项</span>
            </div>
          </div>
        </div>
        <div class="breakdown-list">${rowsHtml}</div>
        <div class="chart-foot-bar">
          <span>UCI/Kaggle · DummyJSON</span>
          <span class="tabular">${escapeHtml(srcBadge)}</span>
        </div>
      </div>
    </div>
  `;
}

function showTrendTooltip(ev, dateStr, valStr, svgX, svgY) {
  const wrap = document.getElementById('trendSvgWrap');
  const tip = document.getElementById('trendTooltip');
  if (!wrap || !tip) return;
  const pctX = (Number(svgX) / 680) * 100;
  const pctY = (Number(svgY) / 216) * 100;
  tip.style.left = `${Math.max(12, Math.min(88, pctX))}%`;
  tip.style.top = `${Math.max(18, pctY)}%`;
  tip.innerHTML = `<div style="opacity:0.72;">${escapeHtml(dateStr)}</div><div style="font-weight:700;margin-top:2px;">${escapeHtml(valStr)}</div>`;
  tip.classList.add('show');
}

function hideTrendTooltip() {
  document.getElementById('trendTooltip')?.classList.remove('show');
}

function renderOverviewPage(animate = false) {
  if (typeof cancelKpiNumberAnimations === 'function') cancelKpiNumberAnimations();
  const m = metricsData || {};
  const a = overviewAnalytics || {};
  const aSum = a.summary || {};
  const dispDays = Number(a.days || overviewDays);
  const revFactor = currency === 'CNY' ? USD_TO_CNY : 1;
  const prefix = currency === 'CNY' ? '¥' : '$';

  const headerCtrl = document.getElementById('overviewHeaderControls');
  if (headerCtrl) {
    headerCtrl.innerHTML = _buildOverviewHeaderHtml();
  }

  const periodNetMargin = Number(aSum.net_margin_pct ?? (aSum.gmv_usd > 0 ? ((aSum.net_profit_usd || 0) / aSum.gmv_usd) * 100 : 0));
  const periodRoas = Number(aSum.period_roas ?? (aSum.ad_spend_usd > 0 ? (aSum.gmv_usd || 0) / aSum.ad_spend_usd : 0));
  const profitSub = periodRoas > 0
    ? `净利率 ${periodNetMargin.toFixed(1)}% · ROAS ${periodRoas.toFixed(1)}×`
    : `净利率 ${periodNetMargin.toFixed(1)}%`;

  const kpiCards = [
    {
      label: `独立站营收（${dispDays} 天）`,
      val: formatMoney(aSum.gmv_usd || 0, 2),
      target: Number(aSum.gmv_usd || 0) * revFactor,
      prefix,
      decimals: 2,
      deltaPct: aSum.gmv_delta_pct,
      sub: `累计总营收 ${formatMoney(m.total_revenue_usd || 0, 0)}`,
    },
    {
      label: `成交订单（${dispDays} 天）`,
      val: `${aSum.orders_count ?? 0} 单`,
      target: Number(aSum.orders_count ?? 0),
      prefix: '',
      suffix: ' 单',
      decimals: 0,
      deltaPct: aSum.orders_delta_pct,
      sub: `累计总订单 ${m.orders_count ?? 0} 单`,
    },
    {
      label: `经营净利（${dispDays} 天）`,
      val: formatMoney(aSum.net_profit_usd || 0, 2),
      target: Number(aSum.net_profit_usd || 0) * revFactor,
      prefix,
      decimals: 2,
      deltaPct: aSum.net_profit_delta_pct,
      sub: profitSub,
    },
    {
      label: '已在售独立站 SKU',
      val: `${m.published_count ?? 0}`,
      target: Number(m.published_count ?? 0),
      prefix: '',
      decimals: 0,
      sub: `近 ${dispDays} 天动销 ${aSum.active_sku_count ?? 0} 款 · ${aSum.units_sold ?? 0} 件`,
    },
  ];

  const kpiStrip = document.getElementById('kpiStrip');
  if (kpiStrip) {
    kpiStrip.innerHTML = kpiCards.map((c, idx) => renderKpiCardHtml({ ...c, idx, animate })).join('');
  }
  if (animate) animateKpiNumbers();

  const chartsRow = document.getElementById('overviewChartsRow');
  if (chartsRow) {
    chartsRow.innerHTML = `${_buildTrendChartHtml(a)}${_buildBreakdownCardHtml(a)}`;
  }

  const chainStrip = document.getElementById('overviewChainStrip');
  if (chainStrip) {
    const confirmedSupCnt = allProducts.filter(x => x.supplier_status === 'confirmed').length;
    const chainStages = [
      { idx: 1, title: '全网选品', meta: `${m.total_products ?? 0} 款`, page: 'create' },
      { idx: 2, title: '寻源找厂', meta: `${confirmedSupCnt}/${allProducts.length || m.total_products || 0} 锁厂`, page: 'review' },
      { idx: 3, title: '图文视频', meta: `${m.total_assets ?? 0} 项`, page: 'review' },
      { idx: 4, title: '站内上架', meta: `${m.published_count ?? 0} 在售`, page: 'review' },
      { idx: 5, title: '投流推流', meta: '5 渠道赛马', page: 'growth' },
      { idx: 6, title: '获客成交', meta: `${m.orders_count ?? 0} 单`, page: 'growth' },
      { idx: 7, title: '跨境履约', meta: '6 段直邮', page: 'fulfillment' },
      { idx: 8, title: '业财反哺', meta: periodRoas > 0 ? `ROAS ${periodRoas.toFixed(1)}×` : `净利率 ${periodNetMargin.toFixed(1)}%`, page: 'erp' },
    ];
    chainStrip.innerHTML = `
      <div class="card-head">
        <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;">
          <h2>八段全链路经营实时沙盘</h2>
          <span class="badge badge-neutral tabular">${escapeHtml(typeof getSimClockLabel === 'function' ? getSimClockLabel() : '第 1 天 08:00')}</span>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <button type="button" class="btn btn-secondary btn-sm" onclick="quickBatchImport(12)">混合入库 12 款</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="stepSimTick()">推进 1 小时</button>
        </div>
      </div>
      <div class="chain-grid">
        ${chainStages.map(st => `
          <button type="button" class="chain-node" onclick="goPage('${st.page}')">
            <div class="chain-node-top"><span class="chain-idx tabular">0${st.idx}</span><span>${st.title}</span></div>
            <div class="chain-node-meta tabular">${st.meta}</div>
          </button>
        `).join('')}
      </div>
    `;
  }

  const list = allProducts.filter(matchesSearch);
  const totalPages = Math.max(1, Math.ceil((productsTotal || list.length || 1) / PRODUCTS_PAGE_SIZE));
  const countEl = document.getElementById('recentCount');
  if (countEl) {
    countEl.textContent = `共 ${productsTotal} 款（第 ${productsPage} / ${totalPages} 页）`;
  }

  const wrap = document.getElementById('recentWrap');
  if (!wrap) return;
  if (!list.length) {
    wrap.innerHTML = `<div class="empty-center"><span>暂无商品档案</span></div>`;
    return;
  }

  const rowsHtml = list.map(p => {
    const meta = STATUS_META[p.status] || { label: '处理中', cls: 'badge-pending' };
    const thumb = getThumbUrl(p);
    const titleTxt = p.raw_title || p.title || p.product_id;
    const sellPrice = p.effective_selling_price_usd || p.selling_price_usd || 0;
    const roasVal = Number(p.roas || 0);
    return `
      <tr onclick="goPage('review', {filter:'all', productId:'${escapeHtml(p.product_id)}'})">
        <td>
          <div class="prod-cell">
            ${renderThumb(thumb, 'thumb-40')}
            <div style="min-width:0;">
              <div class="prod-name" title="${escapeHtml(titleTxt)}">${escapeHtml(titleTxt)}</div>
              <div class="prod-id tabular">${escapeHtml(p.sku || p.product_id)}${p.category ? ` · ${escapeHtml(p.category)}` : ''}</div>
            </div>
          </div>
        </td>
        <td><span class="badge ${meta.cls}"><span class="badge-dot"></span>${meta.label}</span></td>
        <td class="num-col">${p.sourcing_score ?? p.sourcing?.score ?? 0} 分</td>
        <td class="num-col">${Number(p.gross_margin_pct || 0).toFixed(1)}%</td>
        <td class="num-col">${formatMoney(sellPrice, 2)}</td>
        <td class="num-col">${roasVal > 0 ? `${roasVal.toFixed(2)}x` : '-'}</td>
        <td class="num-col">${Number(p.sold_qty || 0)} 件 · ${formatMoney(p.gmv_usd || 0, 0)}</td>
        <td class="num-col" style="color:var(--text-secondary);">${formatShortTime(p.updated_at)}</td>
      </tr>
    `;
  }).join('');

  wrap.innerHTML = `
    <div class="table-wrap">
      <table class="table">
        <thead>
          <tr>
            <th>商品信息</th>
            <th>状态</th>
            <th class="num-col">选品分</th>
            <th class="num-col">净利率</th>
            <th class="num-col">商城售价</th>
            <th class="num-col">投放 ROAS</th>
            <th class="num-col">销量与 GMV</th>
            <th class="num-col">更新时间</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    ${totalPages > 1 ? `
      <div class="pager-bar tabular">
        <button type="button" class="btn btn-ghost btn-sm" ${productsPage <= 1 ? 'disabled' : ''} onclick="changeOverviewPage(${productsPage - 1})">上一页</button>
        <span>第 ${productsPage} / ${totalPages} 页 · 共 ${productsTotal} 条</span>
        <button type="button" class="btn btn-ghost btn-sm" ${productsPage >= totalPages ? 'disabled' : ''} onclick="changeOverviewPage(${productsPage + 1})">下一页</button>
      </div>
    ` : ''}
  `;
}

async function setOverviewDays(days) {
  const nextDays = [7, 14, 30].includes(Number(days)) ? Number(days) : 30;
  overviewDays = nextDays;
  try { localStorage.setItem('ecom_overview_days', String(overviewDays)); } catch (_) {}
  const headerCtrl = document.getElementById('overviewHeaderControls');
  if (headerCtrl) headerCtrl.innerHTML = _buildOverviewHeaderHtml();
  await fetchOverviewAnalytics(nextDays);
  if (overviewDays === nextDays && currentPage === 'overview') {
    renderOverviewPage(false);
  }
}

function setOverviewTrendMetric(metric) {
  overviewTrendMetric = ['gmv', 'orders', 'net_profit'].includes(metric) ? metric : 'gmv';
  try { localStorage.setItem('ecom_overview_metric', overviewTrendMetric); } catch (_) {}
  renderOverviewPage(false);
}

function setOverviewBreakdownDim(dim) {
  overviewBreakdownDim = dim === 'channel' ? 'channel' : 'category';
  try { localStorage.setItem('ecom_overview_dim', overviewBreakdownDim); } catch (_) {}
  renderOverviewPage(false);
}

async function importPublicDatasetDemo() {
  const btn = document.getElementById('importPublicDatasetBtn');
  if (btn) { btn.disabled = true; btn.textContent = '导入中...'; }
  try {
    const res = await apiFetch('/api/sourcing/import-public-dataset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ product_count: 16, days: 30 }),
    });
    await loadAll(false);
    if (res.already_synced) {
      showToast(`公开跨境数据集已同步（共 ${res.total_public_products || 0} 款样本）`, 'info');
    } else {
      showToast(`已导入 ${res.imported_products || 0} 款真实跨境商品与 ${res.orders_created || 0} 笔历史订单`, 'ok');
    }
  } catch (err) {
    showToast(err.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '导入公开数据'; }
  }
}

async function changeOverviewPage(nextPage) {
  productsPage = Math.max(1, nextPage);
  await fetchProductsSummaryPage(productsPage, 'all', searchQuery);
  renderOverviewPage(false);
}

async function quickBatchImport(count = 12) {
  try {
    showToast(`正在混合抓取与批量生成 ${count} 款商品...`, 'info');
    const res = await apiFetch('/api/sourcing/batch-generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ count, auto_publish: true, auto_campaign: true }),
    });
    await loadAll(false);
    showToast(`已入库 ${res.created_count} 款，上架 ${res.published_count} 款并开启 ${res.campaigns_created} 组投放`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}
