/* ============================================================
   核心基础模块：全局状态、主题与币种、纯工具、SSE 增量同步、按需分页路由
   ============================================================ */

// 全局唯一状态容器
let allProducts = [];
let productDetailCache = {};
let productsTotal = 0;
let productsPage = 1;
const PRODUCTS_PAGE_SIZE = 20;
let productsStatusCounts = {};

let allOrders = [];
let ordersTotal = 0;
let ordersSummary = null;
let erpData = null;
let erpSuppliersData = null;
let metricsData = {};
let overviewAnalytics = null;
let overviewAnalyticsReqSeq = 0;
let kpiAnimEpoch = 0;
let overviewDays = [7, 14, 30].includes(Number(localStorage.getItem('ecom_overview_days')))
  ? Number(localStorage.getItem('ecom_overview_days'))
  : 30;
let overviewTrendMetric = localStorage.getItem('ecom_overview_metric') || 'gmv';
let overviewBreakdownDim = localStorage.getItem('ecom_overview_dim') || 'category';
let sysStatus = {};
let workflowActiveData = null;
let storeMemoryData = { rules: [], summary: {} };
let activeJobs = [];
let growthData = null;
let crmData = null;
let fulfillmentData = null;
let simClock = { mode: 'paused', sim_day: 0, sim_hour: 0, sim_time_label: '第 0 天 00:00', speed_multiplier: 60 };

let currentPage = 'overview';
let selectedProductId = null;
let activeFilter = 'all';
let searchQuery = '';
let currency = localStorage.getItem('ecom_currency') || 'CNY';
let erpTab = localStorage.getItem('ecom_erp_tab') || 'supply';
let erpRole = localStorage.getItem('ecom_erp_role') || 'admin';
let erpFinFilter = 'all';
let growthTab = localStorage.getItem('ecom_growth_tab') || 'campaigns';
let fulfillmentTab = localStorage.getItem('ecom_fulfillment_tab') || 'board';
let fulfillmentStatusFilter = 'all';

let createJobId = null;
let autopilotJobId = null;
let createMode = 'autopilot';
let activeReworkPid = null;
let reworkRefState = { url: '', width: 0, height: 0 };
let stageModalPid = null;
let stageModalStage = null;
let activeOrderModalId = null;
let localizingPid = null;
let lastRenderedDetailPid = null;
let searchDebounceTimer = null;
let sseSource = null;
let sseRefreshTimer = null;
let lastStressResult = null;
let fetchedPublicSamples = [];

const USD_TO_CNY = 7.25;
const VALID_PAGES = ['overview', 'review', 'create', 'growth', 'fulfillment', 'orders', 'erp', 'system'];
const PENDING_STATUSES = new Set(['pending_review', 'reworking']);

// 1.5px 单色线性 SVG 图标集（严格禁用彩色 Emoji）
const ICON_IMAGE = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/></svg>';
const ICON_VIDEO = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><polygon points="23 7 16 12 23 17 23 7"/><rect x="1" y="5" width="15" height="14" rx="2"/></svg>';
const ICON_EYE = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/><circle cx="12" cy="12" r="3"/></svg>';
const ICON_SUN = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32l1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32l1.41-1.41"/></svg>';
const ICON_MOON = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';

const STATUS_META = {
  pending_review: { label: '待审核', cls: 'badge-pending' },
  reworking: { label: '返工中', cls: 'badge-draft' },
  draft: { label: '草稿', cls: 'badge-draft' },
  published: { label: '已上架', cls: 'badge-published' },
  rejected: { label: '已淘汰', cls: 'badge-rejected' },
  failed: { label: '异常', cls: 'badge-failed' },
};

const STAGE_LABEL = {
  sourcing: '选品',
  sourcing_research: '市场调研',
  sourcing_vision: '原图识图',
  sourcing_scoring: '综合评估',
  copywriting: '文案撰写',
  localize: '多语本地化',
  compliance: '合规风控',
  image: '主图生成',
  image_gen: '主图生成',
  video: '商品视频',
  video_gen: '商品视频',
  rework_route: '返工研判',
  publish: '商城上架',
};

const STAGE_ORDER = ['sourcing', 'sourcing_research', 'sourcing_vision', 'sourcing_scoring', 'copywriting', 'localize', 'compliance', 'image', 'image_gen', 'video', 'video_gen', 'rework_route', 'publish'];

// 主题控制
function renderThemeIcon() {
  const btn = document.getElementById('themeToggleBtn');
  if (!btn) return;
  const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
  btn.innerHTML = isDark ? ICON_SUN : ICON_MOON;
  btn.title = isDark ? '切换浅色工作台' : '切换暗夜 AI 工作室';
}

function initTheme() {
  const saved = localStorage.getItem('ecom_theme') || 'light';
  document.documentElement.setAttribute('data-theme', saved);
  renderThemeIcon();
}

function toggleTheme() {
  const cur = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
  const next = cur === 'dark' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', next);
  try { localStorage.setItem('ecom_theme', next); } catch (_) {}
  renderThemeIcon();
}

initTheme();

// 光斑卡片坐标追踪
document.addEventListener('pointermove', (e) => {
  const card = e.target.closest('.spot-card');
  if (!card) return;
  const rect = card.getBoundingClientRect();
  card.style.setProperty('--mx', `${e.clientX - rect.left}px`);
  card.style.setProperty('--my', `${e.clientY - rect.top}px`);
}, { passive: true });

// 安全与格式化纯函数
function escapeHtml(str) {
  return String(str || '').replace(/[&<>"']/g, s => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[s]));
}

function formatMoney(usd, decimals = 2) {
  const val = Number(usd || 0);
  if (currency === 'CNY') {
    const cny = val * USD_TO_CNY;
    return `¥${cny.toFixed(decimals)}`;
  }
  return `$${val.toFixed(decimals)}`;
}

function formatDuration(ms) {
  const n = Number(ms || 0);
  return n < 1000 ? `${n}ms` : `${(n / 1000).toFixed(1)}s`;
}

function formatShortTime(iso) {
  if (!iso) return '-';
  return String(iso).replace('T', ' ').slice(5, 16);
}

const COUNTRY_ZH_MAP = {
  'United Kingdom': '英国',
  'United States': '美国',
  USA: '美国',
  UK: '英国',
  Germany: '德国',
  France: '法国',
  Australia: '澳大利亚',
  Japan: '日本',
  Canada: '加拿大',
  Netherlands: '荷兰',
  EIRE: '爱尔兰',
  Ireland: '爱尔兰',
  Spain: '西班牙',
  Switzerland: '瑞士',
  Belgium: '比利时',
  Sweden: '瑞典',
  Norway: '挪威',
  Portugal: '葡萄牙',
  Italy: '意大利',
  Unspecified: '其他海外',
};

function formatCountryZh(country) {
  const raw = String(country || '').trim();
  if (!raw) return '海外市场';
  return COUNTRY_ZH_MAP[raw] || raw;
}

function formatLocaleZh(locale) {
  const loc = String(locale || 'en').trim().toLowerCase();
  const map = { en: '英文站', de: '德文站', ja: '日文站', fr: '法文站' };
  return map[loc] || '海外站';
}

// 涨幅专属语义徽标（仅正涨幅呈绿色，负值呈警示红，零/空为中性灰阶）
function formatDeltaBadge(deltaPct) {
  if (deltaPct === null || deltaPct === undefined || Number.isNaN(Number(deltaPct))) {
    return '<span class="delta-badge delta-flat">基线</span>';
  }
  const v = Number(deltaPct);
  if (v > 0) return `<span class="delta-badge delta-up">+${v.toFixed(1)}%</span>`;
  if (v < 0) return `<span class="delta-badge delta-down">${v.toFixed(1)}%</span>`;
  return '<span class="delta-badge delta-flat">0.0%</span>';
}

// 全局复用白卡嵌灰底托 KPI 单元（保证全站同心圆角、灰阶分层与等宽数字）
function renderKpiCardHtml(opts = {}) {
  const {
    label = '',
    val = '0',
    sub = '',
    deltaPct,
    animate = false,
    target = 0,
    prefix = '',
    suffix = '',
    decimals = 0,
    idx = 0,
    onclickAttr = '',
  } = opts;
  const showDelta = deltaPct !== undefined;
  const animAttrs = animate
    ? `data-anim="1" data-target="${Number(target || 0)}" data-prefix="${escapeHtml(prefix)}" data-suffix="${escapeHtml(suffix)}" data-decimals="${Number(decimals || 0)}"`
    : '';
  return `
    <div class="kpi-shell stagger-in" style="--i:${idx};">
      <div class="kpi-cell" ${onclickAttr}>
        <div class="kpi-top-row">
          <div class="kpi-label">${escapeHtml(label)}</div>
          ${showDelta ? formatDeltaBadge(deltaPct) : ''}
        </div>
        <div class="kpi-value tabular" ${animAttrs}>${val}</div>
        ${sub ? `<div class="kpi-sub tabular">${escapeHtml(sub)}</div>` : ''}
      </div>
    </div>
  `;
}

// 环节成本与耗时去重聚合纯函数
function aggregateStageCosts(costs) {
  const groups = {};
  (costs || []).forEach(c => {
    const st = c.stage || 'other';
    if (!groups[st]) {
      groups[st] = {
        stage: st,
        count: 0,
        totalDurationMs: 0,
        totalCostUsd: 0,
        models: new Set(),
        allMock: true,
        items: [],
      };
    }
    const g = groups[st];
    g.count += 1;
    g.totalDurationMs += Number(c.duration_ms || 0);
    g.totalCostUsd += Number(c.estimated_cost_usd ?? c.cost_usd ?? 0);
    if (c.model) g.models.add(c.model);
    if (!(c.is_mock ?? c.mock_mode)) g.allMock = false;
    g.items.push(c);
  });
  return Object.values(groups).map(g => {
    const modelArr = Array.from(g.models);
    const baseModel = modelArr.length === 1 ? modelArr[0] : (modelArr.length > 1 ? `${modelArr[0]} 等` : '-');
    return {
      stage: g.stage,
      count: g.count,
      totalDurationMs: g.totalDurationMs,
      totalCostUsd: Number(g.totalCostUsd.toFixed(6)),
      modelDisplay: g.allMock ? `${baseModel}（模拟）` : baseModel,
      modeLabel: g.allMock ? '模拟' : '在线',
      items: g.items,
    };
  }).sort((a, b) => {
    const ia = STAGE_ORDER.indexOf(a.stage);
    const ib = STAGE_ORDER.indexOf(b.stage);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  });
}

function htmlToPlainText(html) {
  return String(html || '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function renderSafeDescriptionHtml(html) {
  const raw = String(html || '').trim();
  if (!raw) return '<div style="color:var(--text-muted);font-size:12.5px;">暂无详情正文</div>';
  const doc = new DOMParser().parseFromString(raw, 'text/html');
  const blocks = [];
  Array.from(doc.body ? doc.body.childNodes : []).forEach(node => {
    const tag = node.nodeName ? node.nodeName.toUpperCase() : '';
    if (tag === 'SCRIPT' || tag === 'STYLE') return;
    const text = (node.textContent || '').trim();
    if (!text) return;
    if (/^H[1-6]$/.test(tag)) {
      blocks.push(`<h3>${escapeHtml(text)}</h3>`);
    } else if (tag === 'UL' || tag === 'OL') {
      const items = Array.from(node.querySelectorAll('li'))
        .map(li => (li.textContent || '').trim())
        .filter(Boolean)
        .map(li => `<li>${escapeHtml(li)}</li>`)
        .join('');
      if (items) blocks.push(`<ul>${items}</ul>`);
    } else {
      blocks.push(`<p>${escapeHtml(text)}</p>`);
    }
  });
  return blocks.join('') || `<p>${escapeHtml(htmlToPlainText(raw))}</p>`;
}

// 详情 / 环节耗时通用弹窗
function openStageModal(pid, stage) {
  stageModalPid = pid;
  stageModalStage = stage;
  renderStageModal();
  const m = document.getElementById('stageModal');
  if (m) m.classList.add('open');
}

function closeStageModal() {
  stageModalPid = null;
  stageModalStage = null;
  activeOrderModalId = null;
  const m = document.getElementById('stageModal');
  if (m) m.classList.remove('open');
}

function renderStageModal() {
  if (!stageModalPid || !stageModalStage) return;
  const p = productDetailCache[stageModalPid] || allProducts.find(x => x.product_id === stageModalPid);
  if (!p) return;
  const groups = aggregateStageCosts(p.costs || []);
  const g = groups.find(x => x.stage === stageModalStage);
  if (!g) return closeStageModal();
  const stageName = STAGE_LABEL[g.stage] || g.stage;
  document.getElementById('stageModalTitle').textContent = `${stageName} · 调用明细`;
  document.getElementById('stageModalKpis').innerHTML = `
    <div class="modal-kpi"><div class="modal-kpi-lbl">调用次数</div><div class="modal-kpi-val tabular">${g.count} 次</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">累计耗时</div><div class="modal-kpi-val tabular">${formatDuration(g.totalDurationMs)}</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">累计费用</div><div class="modal-kpi-val tabular">${formatMoney(g.totalCostUsd, 4)}</div></div>
  `;
  const rows = g.items.map((c, idx) => `
    <tr>
      <td class="tabular" style="color:var(--text-secondary);">#${idx + 1}</td>
      <td>${escapeHtml(c.model || '-')}</td>
      <td><span class="badge ${c.mock_mode ? 'badge-neutral' : 'badge-published'}">${c.mock_mode ? '模拟' : '在线'}</span></td>
      <td class="tabular">${formatDuration(c.duration_ms)}</td>
      <td class="tabular"><strong>${formatMoney(c.estimated_cost_usd, 4)}</strong></td>
      <td class="tabular" style="color:var(--text-secondary);">${formatShortTime(c.created_at)}</td>
    </tr>
  `).join('');
  document.getElementById('stageModalBody').innerHTML = `
    <table class="table">
      <thead><tr><th>序号</th><th>模型</th><th>模式</th><th>耗时</th><th>费用</th><th>时间</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
  `;
}

function openDescModal(pid) {
  const p = productDetailCache[pid] || allProducts.find(x => x.product_id === pid);
  if (!p) return;
  stageModalPid = null;
  stageModalStage = null;
  document.getElementById('stageModalTitle').textContent = '完整英文详情';
  document.getElementById('stageModalKpis').innerHTML = `
    <div class="modal-kpi" style="grid-column:span 3;"><div class="modal-kpi-lbl">英文标题</div><div style="font-size:13px;font-weight:600;color:var(--text);margin-top:2px;">${escapeHtml(p.listing?.title || p.raw_title)}</div></div>
  `;
  document.getElementById('stageModalBody').innerHTML = `
    <div class="desc-rich">${renderSafeDescriptionHtml(p.listing?.description_html || '')}</div>
  `;
  document.getElementById('stageModal').classList.add('open');
}

// 图文视频大屏灯箱（必须严格保留 .pause() 与顺序防回潮）
function resetLightboxVideo() {
  const vid = document.getElementById('lightboxVideo');
  if (vid) {
    try { vid.pause(); } catch (_) {}
    vid.removeAttribute('src');
    try { vid.load(); } catch (_) {}
    vid.style.display = 'none';
  }
}

function closeLightbox() {
  const lb = document.getElementById('lightbox');
  if (lb) lb.classList.remove('open');
  resetLightboxVideo();
}

function openLightbox(src) {
  resetLightboxVideo();
  const img = document.getElementById('lightboxImg');
  if (img) {
    img.src = src;
    img.style.display = 'block';
  }
  document.getElementById('lightbox').classList.add('open');
}

function openVideoLightbox(src) {
  const img = document.getElementById('lightboxImg');
  if (img) {
    img.style.display = 'none';
    img.removeAttribute('src');
  }
  const vid = document.getElementById('lightboxVideo');
  if (vid) {
    vid.src = src;
    vid.style.display = 'block';
    vid.currentTime = 0;
    const p = vid.play();
    if (p && typeof p.catch === 'function') p.catch(() => {});
  }
  document.getElementById('lightbox').classList.add('open');
}

// Toast 与通用输入框辅助
function showToast(msg, type = 'info') {
  const wrap = document.getElementById('toastWrap');
  if (!wrap) return;
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

function autoGrow(el, minH = 80, maxH = 220) {
  if (!el) return;
  el.style.height = 'auto';
  const next = Math.max(minH, Math.min(maxH, el.scrollHeight));
  el.style.height = next + 'px';
  el.style.overflowY = el.scrollHeight > maxH ? 'auto' : 'hidden';
}

function updateCharCount(targetId, text) {
  const el = document.getElementById(targetId);
  if (el) el.textContent = `${(text || '').length} 字`;
}

function getThumbUrl(p) {
  const hero = p.hero_image_url || '';
  if (hero) return hero;
  const assets = p.generated_assets || [];
  const adoptedImg = assets.find(a => a.asset_type === 'image' && a.adopted && a.preview_url);
  const firstImg = assets.find(a => a.asset_type === 'image' && a.preview_url);
  if (adoptedImg) return adoptedImg.preview_url;
  if (firstImg) return firstImg.preview_url;
  if (p.original_images && p.original_images.length) return p.original_images[0];
  return '';
}

function renderThumb(url, cls = 'thumb-40') {
  if (!url) return `<div class="${cls}-empty">图</div>`;
  return `<img src="${escapeHtml(url)}" class="${cls}" alt="商品缩略图" loading="lazy" />`;
}

function setCurrency(curr) {
  currency = curr === 'USD' ? 'USD' : 'CNY';
  try { localStorage.setItem('ecom_currency', currency); } catch (_) {}
  document.querySelectorAll('.curr-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.curr === currency);
  });
  renderActivePage();
  if (document.getElementById('stageModal')?.classList.contains('open')) {
    if (activeOrderModalId && typeof openOrderModal === 'function') openOrderModal(activeOrderModalId);
    else renderStageModal();
  }
}

function onSearchInput(val) {
  searchQuery = (val || '').trim();
  clearTimeout(searchDebounceTimer);
  searchDebounceTimer = setTimeout(async () => {
    productsPage = 1;
    if (currentPage === 'overview' || currentPage === 'review') {
      await fetchProductsSummaryPage(1, currentPage === 'review' ? activeFilter : 'all', searchQuery);
      renderActivePage();
    }
  }, 220);
}

function onSearchKey(e) {
  if (e.key === 'Enter' && currentPage !== 'overview' && currentPage !== 'review') {
    goPage('overview');
  }
}

// 网络请求与 API
async function apiFetch(url, options = {}) {
  const headers = { 'X-ERP-Role': erpRole, ...(options.headers || {}) };
  const res = await fetch(url, { ...options, headers });
  let data = null;
  try { data = await res.json(); } catch (_) {}
  if (!res.ok) {
    throw new Error((data && data.detail) ? data.detail : `请求失败（${res.status}）`);
  }
  return data;
}

function invalidateProductDetail(pid) {
  if (pid) delete productDetailCache[pid];
  else productDetailCache = {};
}

async function ensureProductDetail(pid, force = false) {
  if (!pid) return null;
  if (!force && productDetailCache[pid]) return productDetailCache[pid];
  try {
    const prod = await apiFetch(`/api/products/${encodeURIComponent(pid)}`);
    if (prod && prod.product_id) {
      productDetailCache[pid] = prod;
      return prod;
    }
  } catch (err) {
    showToast(err.message, 'err');
  }
  return null;
}

async function fetchProductsSummaryPage(page = 1, filter = 'all', q = '') {
  const statusMap = {
    all: '',
    pending: 'pending_review',
    draft: 'draft',
    published: 'published',
    rejected: 'rejected',
    failed: 'failed',
  };
  const params = new URLSearchParams({
    view: 'summary',
    page: String(page),
    page_size: String(PRODUCTS_PAGE_SIZE),
  });
  const st = statusMap[filter] || '';
  if (st) params.set('status', st);
  if (q) params.set('q', q);
  const res = await apiFetch(`/api/products?${params.toString()}`);
  allProducts = res.items || [];
  productsTotal = Number(res.total || allProducts.length);
  productsPage = Number(res.page || page);
  return res;
}

async function fetchOverviewAnalytics(days = overviewDays) {
  const targetDays = [7, 14, 30].includes(Number(days)) ? Number(days) : 30;
  const reqSeq = ++overviewAnalyticsReqSeq;
  const data = await apiFetch(`/api/analytics/overview?days=${targetDays}`);
  if (reqSeq === overviewAnalyticsReqSeq) {
    overviewAnalytics = data;
  }
  return data;
}

async function fetchCurrentPageData(page = currentPage) {
  const tasks = [];
  if (page === 'overview') {
    tasks.push(
      fetchProductsSummaryPage(productsPage, 'all', searchQuery),
      fetchOverviewAnalytics(overviewDays)
    );
  } else if (page === 'review') {
    tasks.push(fetchProductsSummaryPage(productsPage, activeFilter, searchQuery).then(async () => {
      if (!selectedProductId && allProducts.length) {
        selectedProductId = allProducts[0].product_id;
      } else if (selectedProductId && !allProducts.some(x => x.product_id === selectedProductId) && allProducts.length) {
        selectedProductId = allProducts[0].product_id;
      }
      if (selectedProductId) await ensureProductDetail(selectedProductId);
    }));
  } else if (page === 'create') {
    tasks.push(fetchProductsSummaryPage(1, 'all', ''));
  } else if (page === 'growth') {
    tasks.push(
      apiFetch('/api/growth/overview?limit=24').then(d => { growthData = d; }),
      apiFetch('/api/crm/overview?limit=20').then(d => { crmData = d; })
    );
  } else if (page === 'fulfillment' || page === 'orders') {
    const stParam = fulfillmentStatusFilter && fulfillmentStatusFilter !== 'all' ? `&status=${encodeURIComponent(fulfillmentStatusFilter)}` : '';
    tasks.push(
      apiFetch(`/api/fulfillment/shipments?limit=24${stParam}`).then(d => { fulfillmentData = d; }),
      apiFetch('/api/orders?limit=120&include_metrics=false').then(d => {
        ordersSummary = d.summary || null;
        allOrders = d.orders || [];
        ordersTotal = Number(d.summary?.total_orders ?? allOrders.length);
      })
    );
  } else if (page === 'erp') {
    tasks.push(
      apiFetch('/api/erp/overview?inventory_limit=24&finance_limit=30&po_limit=30').then(d => { erpData = d; }),
      apiFetch('/api/erp/suppliers').then(d => { erpSuppliersData = d; })
    );
  } else if (page === 'system') {
    tasks.push(
      apiFetch('/api/workflow/active').then(d => { workflowActiveData = d; }),
      apiFetch('/api/memory').then(d => { storeMemoryData = d || { rules: [], rule_count: 0 }; })
    );
  }
  await Promise.allSettled(tasks);
}

// 顶栏数字与沙盘时钟
function renderTopBadges() {
  const pendingCount = Number(metricsData.pending_review_count || 0);
  const pb = document.getElementById('pendingBadge');
  if (pb) {
    pb.textContent = String(pendingCount);
    pb.classList.toggle('show', pendingCount > 0);
  }
  const ordersCnt = Number(metricsData.orders_count || ordersTotal || 0);
  const ob = document.getElementById('ordersBadge');
  if (ob) {
    ob.textContent = String(ordersCnt);
    ob.classList.toggle('show', ordersCnt > 0);
  }
  const lowCnt = Number(erpData?.low_stock_count || 0);
  const pendPo = Number(erpData?.pending_po_count || 0);
  const badgeNum = lowCnt + pendPo;
  const eb = document.getElementById('erpBadge');
  if (eb) {
    eb.textContent = String(badgeNum);
    eb.classList.toggle('show', badgeNum > 0);
  }
}

function renderTopStorePill() {
  const pill = document.getElementById('topStorePill');
  if (!pill) return;
  const pubCount = Number(metricsData.published_count || 0);
  const isMock = !!sysStatus.mock_mode;
  const dotCls = isMock ? 'dot-mock' : 'dot-ok';
  const modeTxt = isMock ? '本地模拟' : '在线连通';
  pill.innerHTML = `<span class="dot ${dotCls}"></span><span class="tabular">${modeTxt} · ${pubCount} 在售</span>`;
}

function getSimClockLabel() {
  return simClock.sim_time_label || `第 ${simClock.sim_day || 1} 天 ${String(simClock.sim_hour || 0).padStart(2, '0')}:00`;
}

function renderSimClockBar(clk = simClock) {
  if (clk) simClock = { ...simClock, ...clk };
  const labelEl = document.getElementById('simClockLabel');
  const dotEl = document.getElementById('simClockDot');
  const toggleBtn = document.getElementById('simClockToggleBtn');
  if (labelEl) labelEl.textContent = getSimClockLabel();
  const running = simClock.mode && simClock.mode !== 'paused';
  if (dotEl) {
    dotEl.className = running ? 'pulse-dot' : 'dot dot-muted';
  }
  if (toggleBtn) {
    toggleBtn.textContent = running ? '暂停' : '加速';
    toggleBtn.title = running ? '暂停经营时钟' : '开启快速自动推演';
  }
}

async function stepSimTick() {
  try {
    const res = await apiFetch('/api/sim/tick', { method: 'POST' });
    renderSimClockBar({
      sim_day: res.sim_day ?? simClock.sim_day,
      sim_hour: res.sim_hour ?? simClock.sim_hour,
      sim_time_label: res.sim_day ? `第 ${res.sim_day} 天 ${String(res.sim_hour || 0).padStart(2, '0')}:00` : '',
    });
    await loadAll(false);
    showToast(`已推进至第 ${res.sim_day || simClock.sim_day} 天 ${String(res.sim_hour || 0).padStart(2, '0')}:00`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function toggleSimClockMode() {
  const running = simClock.mode && simClock.mode !== 'paused';
  try {
    const clk = await apiFetch('/api/sim/clock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(running ? { mode: 'paused' } : { mode: 'fast', speed_multiplier: 60 }),
    });
    renderSimClockBar(clk);
    showToast(running ? '沙盘时钟已暂停' : '已开启极速经营时钟', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function runSimAdvanceDays(days = 30) {
  try {
    showToast(`正在推演 ${days} 天全链路经营事件...`, 'info');
    const res = await apiFetch('/api/sim/advance-days', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ days, ensure_campaigns: true }),
    });
    invalidateProductDetail();
    await loadAll(false);
    showToast(`${days} 天推演完成：新增 ${res.orders_created || 0} 单，ROAS ${Number(res.blended_roas || 0).toFixed(2)}x，反哺 ${res.memory_rules_distilled || 0} 条记忆`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

function cancelKpiNumberAnimations() {
  kpiAnimEpoch += 1;
}

function animateKpiNumbers() {
  const myEpoch = ++kpiAnimEpoch;
  const els = document.querySelectorAll('.kpi-value[data-anim]');
  els.forEach(el => {
    const target = Number(el.dataset.target || 0);
    const prefix = el.dataset.prefix || '';
    const suffix = el.dataset.suffix || '';
    const decimals = Number(el.dataset.decimals || 0);
    const start = performance.now();
    const dur = 360;
    function step(now) {
      if (myEpoch !== kpiAnimEpoch || !el.isConnected) return;
      const p = Math.min(1, (now - start) / dur);
      const eased = 1 - Math.pow(1 - p, 3);
      el.textContent = `${prefix}${(target * eased).toFixed(decimals)}${suffix}`;
      if (p < 1) requestAnimationFrame(step);
      else el.textContent = `${prefix}${target.toFixed(decimals)}${suffix}`;
    }
    requestAnimationFrame(step);
  });
}

// 渲染路由与分页加载
function renderActivePage(animate = false) {
  renderTopBadges();
  renderTopStorePill();
  renderSimClockBar();
  if (typeof renderJobDock === 'function') renderJobDock();

  if (currentPage === 'overview' && typeof renderOverviewPage === 'function') {
    renderOverviewPage(animate);
  } else if (currentPage === 'review' && typeof renderReviewPage === 'function') {
    renderReviewPage();
  } else if (currentPage === 'create') {
    if (typeof renderDiscoverList === 'function') renderDiscoverList();
    if (typeof renderCreateJobProgress === 'function') renderCreateJobProgress();
    if (typeof renderAutopilotStage === 'function') renderAutopilotStage();
  } else if (currentPage === 'growth' && typeof renderGrowthPage === 'function') {
    renderGrowthPage();
  } else if ((currentPage === 'fulfillment' || currentPage === 'orders') && typeof renderFulfillmentPage === 'function') {
    renderFulfillmentPage();
  } else if (currentPage === 'erp' && typeof renderErpPage === 'function') {
    renderErpPage();
  } else if (currentPage === 'system' && typeof renderSystemPage === 'function') {
    renderSystemPage(animate);
  }
}

async function goPage(page, opts = {}) {
  let target = VALID_PAGES.includes(page) ? page : 'overview';
  if (target === 'orders') {
    fulfillmentTab = 'orders';
    target = 'fulfillment';
  }
  currentPage = target;

  document.querySelectorAll('.page-view').forEach(el => {
    el.classList.toggle('active', el.id === `page-${currentPage}`);
  });
  document.querySelectorAll('.nav-item, .sidebar-cta').forEach(btn => {
    const p = btn.dataset.page;
    btn.classList.toggle('active', p === currentPage);
  });

  if (opts.filter) activeFilter = opts.filter;
  if (opts.productId) selectedProductId = opts.productId;
  if (opts.tab && currentPage === 'fulfillment') fulfillmentTab = opts.tab;
  if (opts.tab && currentPage === 'growth') growthTab = opts.tab;
  if (opts.skipFetch) return;

  await fetchCurrentPageData(currentPage);
  renderActivePage(true);
}

// 全站刷新唯一入口（精简按需请求，不再无差别全表读取 8 接口）
async function loadAll(notify = false, animFlag = null) {
  try {
    const [statusRes, metricsRes, jobsRes, clkRes] = await Promise.all([
      apiFetch('/api/system/status'),
      apiFetch('/api/metrics'),
      apiFetch('/api/jobs'),
      apiFetch('/api/sim/clock'),
    ]);
    sysStatus = statusRes || {};
    metricsData = metricsRes || {};
    activeJobs = jobsRes.jobs || [];
    if (clkRes) simClock = clkRes;

    if (selectedProductId) invalidateProductDetail(selectedProductId);
    await fetchCurrentPageData(currentPage);

    const shouldAnim = animFlag !== null ? !!animFlag : notify;
    renderActivePage(shouldAnim);
    if (notify) showToast('已刷新实时数据', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

// SSE 增量事件流（取代高频 1.5s 全量轮询）
function connectEventStream() {
  if (typeof EventSource === 'undefined') return;
  if (sseSource) {
    try { sseSource.close(); } catch (_) {}
  }
  try {
    sseSource = new EventSource('/api/events/stream');
  } catch (_) {
    return;
  }

  const scheduleLightSync = (delayMs = 260) => {
    clearTimeout(sseRefreshTimer);
    sseRefreshTimer = setTimeout(() => loadAll(false, false), delayMs);
  };

  sseSource.addEventListener('job.created', (ev) => {
    try {
      const job = JSON.parse(ev.data);
      if (job && job.job_id) {
        activeJobs = [job, ...activeJobs.filter(x => x.job_id !== job.job_id)];
        if (typeof renderJobDock === 'function') renderJobDock();
      }
    } catch (_) {}
  });

  sseSource.addEventListener('job.progress', (ev) => {
    try {
      const job = JSON.parse(ev.data);
      if (!job || !job.job_id) return;
      const idx = activeJobs.findIndex(x => x.job_id === job.job_id);
      if (idx >= 0) activeJobs[idx] = { ...activeJobs[idx], ...job };
      else activeJobs.unshift(job);

      if (typeof renderJobDock === 'function') renderJobDock();
      if (currentPage === 'create') {
        if (typeof renderCreateJobProgress === 'function') renderCreateJobProgress();
        if (typeof renderAutopilotStage === 'function') renderAutopilotStage();
      }
      if (currentPage === 'review' && job.product_id && typeof renderGalleryGhosts === 'function') {
        renderGalleryGhosts(job.product_id);
      }
      if (job.status === 'completed' || job.status === 'failed') {
        if (job.product_id) invalidateProductDetail(job.product_id);
        scheduleLightSync(180);
      }
    } catch (_) {}
  });

  sseSource.addEventListener('sim.tick', (ev) => {
    try {
      const payload = JSON.parse(ev.data);
      if (payload.clock) renderSimClockBar(payload.clock);
      scheduleLightSync(700);
    } catch (_) {}
  });

  sseSource.addEventListener('sim.clock', (ev) => {
    try { renderSimClockBar(JSON.parse(ev.data)); } catch (_) {}
  });

  ['order.created', 'shipment.updated', 'products.batch_created', 'sim.days_completed'].forEach(evtName => {
    sseSource.addEventListener(evtName, () => scheduleLightSync(350));
  });
}

// 后台任务浮动栏与弹窗
function toggleJobPopover(e) {
  if (e) e.stopPropagation();
  document.getElementById('jobPopover')?.classList.toggle('open');
}

document.addEventListener('click', () => {
  document.getElementById('jobPopover')?.classList.remove('open');
});

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    closeLightbox();
    closeStageModal();
    if (typeof closeReworkModal === 'function') closeReworkModal();
    if (typeof closeOrderModal === 'function') closeOrderModal();
  }
});

function renderJobDock() {
  const wrap = document.getElementById('jobDockWrap');
  const dot = document.getElementById('jobDockDot');
  const text = document.getElementById('jobDockText');
  const countEl = document.getElementById('jobPopCount');
  const listEl = document.getElementById('jobPopList');
  if (!wrap || !dot || !text || !countEl || !listEl) return;

  if (!activeJobs.length) {
    wrap.classList.remove('show');
    return;
  }
  wrap.classList.add('show');

  const running = activeJobs.filter(j => j.status === 'queued' || j.status === 'running');
  if (running.length > 0) {
    dot.style.display = 'inline-block';
    const top = running[0];
    text.textContent = running.length === 1 ? `${top.stage} · ${top.progress}%` : `任务 ${running.length} · ${top.progress}%`;
  } else {
    dot.style.display = 'none';
    const latest = activeJobs[0];
    text.textContent = latest.status === 'failed' ? '任务失败' : '任务已完成';
  }

  countEl.textContent = String(activeJobs.length);
  listEl.innerHTML = activeJobs.slice(0, 10).map(j => {
    const fillCls = j.status === 'completed' ? 'done' : j.status === 'failed' ? 'err' : '';
    const statusTxt = j.status === 'failed' ? '失败' : `${j.stage} · ${j.progress}% · ${j.elapsed_sec}s`;
    const clickAttr = j.product_id ? `onclick="jumpToJobProduct('${escapeHtml(j.product_id)}')"` : '';
    return `
      <div class="job-pop-item" ${clickAttr}>
        <div class="job-pop-row">
          <span class="job-pop-title">${escapeHtml(j.title || '后台任务')}</span>
          <span class="tabular" style="font-size:11px;color:var(--text-secondary);">${j.elapsed_sec}s</span>
        </div>
        <div style="font-size:11px;color:${j.status === 'failed' ? 'var(--danger)' : 'var(--text-secondary)'};margin:4px 0 5px;">${escapeHtml(statusTxt)}</div>
        <div class="progress-bar"><div class="progress-fill ${fillCls}" style="width:${j.progress}%;"></div></div>
      </div>
    `;
  }).join('');
}

function jumpToJobProduct(pid) {
  document.getElementById('jobPopover')?.classList.remove('open');
  if (pid) goPage('review', { filter: 'all', productId: pid });
}

function ensureJobPolling() {
  // SSE 为主通道；仅作轻量单次兜底核对（不再使用周期 1.5s 轮询定时器）
  if (!sseSource || sseSource.readyState === 2) {
    connectEventStream();
  }
}

function matchesSearch(p) {
  if (!searchQuery) return true;
  const q = searchQuery.toLowerCase();
  return (p.raw_title || '').toLowerCase().includes(q)
    || (p.title || '').toLowerCase().includes(q)
    || (p.product_id || '').toLowerCase().includes(q)
    || (p.sku || '').toLowerCase().includes(q);
}

function getFilteredProducts() {
  const searched = allProducts.filter(matchesSearch);
  if (activeFilter === 'pending') return searched.filter(p => PENDING_STATUSES.has(p.status));
  if (activeFilter === 'draft') return searched.filter(p => p.status === 'draft');
  if (activeFilter === 'published') return searched.filter(p => p.status === 'published');
  if (activeFilter === 'rejected') return searched.filter(p => p.status === 'rejected');
  if (activeFilter === 'failed') return searched.filter(p => p.status === 'failed');
  return searched;
}

// 统一启动入口：待所有模块脚本就绪后触发
window.addEventListener('DOMContentLoaded', () => {
  const initParams = new URLSearchParams(location.search);
  const initHash = location.hash.replace('#', '');
  const targetPage = initParams.get('page') || initHash;
  const targetPid = initParams.get('product_id') || null;
  if (typeof renderDiscoverList === 'function') renderDiscoverList();
  if (typeof setCreateMode === 'function') setCreateMode('autopilot');
  connectEventStream();
  goPage(VALID_PAGES.includes(targetPage) ? targetPage : 'overview', {
    ...(targetPid ? { productId: targetPid } : {}),
    skipFetch: true,
  });
  loadAll(false, true);
});
