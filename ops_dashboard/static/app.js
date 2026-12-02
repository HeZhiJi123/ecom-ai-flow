const THEME_STORAGE_KEY = 'ecom_theme_v1';
const USD_TO_CNY = 7.2;
const VALID_PAGES = ['overview', 'create', 'review', 'system'];

let allProducts = [];
let sysStatus = null;
let metricsData = null;
let currentPage = 'overview';
let activeFilter = 'all';
let selectedProductId = null;
let searchQuery = '';
let displayCurrency = 'CNY';

let activeJobs = [];
let createJobId = null;
let jobPollTimer = null;
const knownFinishedJobs = new Set();

let kpiRafId = null;
let hasLoadedOnce = false;
let lastRenderedDetailPid = null;

const ICON_MOON = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>`;
const ICON_SUN = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg>`;
const ICON_IMAGE_PLACEHOLDER = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/></svg>`;
const ICON_IMAGE = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/></svg>`;
const ICON_VIDEO = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m22 8-6 4 6 4V8Z"/><rect width="14" height="12" x="2" y="6" rx="2"/></svg>`;
const ICON_CPU = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/><path d="M15 2v2"/><path d="M15 20v2"/><path d="M2 15h2"/><path d="M2 9h2"/><path d="M20 15h2"/><path d="M20 9h2"/><path d="M9 2v2"/><path d="M9 20v2"/></svg>`;
const ICON_STORE = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="m2 7 4.41-4.41A2 2 0 0 1 7.83 2h8.34a2 2 0 0 1 1.42.59L22 7"/><path d="M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8"/><path d="M15 22v-4a2 2 0 0 0-2-2h-2a2 2 0 0 0-2 2v4"/><path d="M2 7h20"/><path d="M22 7v3a2 2 0 0 1-2 2a2.7 2.7 0 0 1-1.59-.63.7.7 0 0 0-.82 0A2.7 2.7 0 0 1 16 12a2.7 2.7 0 0 1-1.59-.63.7.7 0 0 0-.82 0A2.7 2.7 0 0 1 12 12a2.7 2.7 0 0 1-1.59-.63.7.7 0 0 0-.82 0A2.7 2.7 0 0 1 8 12a2.7 2.7 0 0 1-1.59-.63.7.7 0 0 0-.82 0A2.7 2.7 0 0 1 4 12a2 2 0 0 1-2-2V7"/></svg>`;

function renderThemeIcon() {
  const btn = document.getElementById('themeToggleBtn');
  if (!btn) return;
  const isDark = document.documentElement.dataset.theme === 'dark';
  btn.innerHTML = isDark ? ICON_SUN : ICON_MOON;
  btn.title = isDark ? '切换浅色高定主题' : '切换暗夜工作室主题';
}

function initTheme() {
  let saved = 'light';
  try { saved = localStorage.getItem(THEME_STORAGE_KEY) || 'light'; } catch (_) {}
  if (saved === 'dark') document.documentElement.dataset.theme = 'dark';
  else delete document.documentElement.dataset.theme;
  renderThemeIcon();
}

function toggleTheme() {
  const isDark = document.documentElement.dataset.theme === 'dark';
  const next = isDark ? 'light' : 'dark';
  if (next === 'dark') document.documentElement.dataset.theme = 'dark';
  else delete document.documentElement.dataset.theme;
  try { localStorage.setItem(THEME_STORAGE_KEY, next); } catch (_) {}
  renderThemeIcon();
}

initTheme();

/* 光标跟随聚光效果（事件委托，零额外 DOM） */
document.addEventListener('pointermove', e => {
  const card = e.target && e.target.closest ? e.target.closest('.spot-card') : null;
  if (!card) return;
  const rect = card.getBoundingClientRect();
  card.style.setProperty('--mx', (e.clientX - rect.left) + 'px');
  card.style.setProperty('--my', (e.clientY - rect.top) + 'px');
});

const STATUS_META = {
  sourcing_done:  { label: '待生图', cls: 'badge-pending' },
  pending_review: { label: '待审核', cls: 'badge-pending' },
  draft:          { label: '草稿',   cls: 'badge-draft' },
  published:      { label: '已上架', cls: 'badge-published' },
  rejected:       { label: '已淘汰', cls: 'badge-rejected' },
  failed:         { label: '异常',   cls: 'badge-failed' },
};
const PENDING_STATUSES = new Set(['pending_review', 'sourcing_done']);

const STAGE_LABEL = {
  sourcing: '选品',
  copy: '文案',
  image: '生图',
  video: '视频',
  publish: '上架',
};
const STAGE_ORDER = ['sourcing', 'copy', 'image', 'video', 'publish'];
let activeStageModal = null;

function escapeHtml(str) {
  return String(str ?? '').replace(/[&<>"']/g, s => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[s]));
}

function formatMoney(usd, decimals = 2) {
  const val = Number(usd || 0);
  if (displayCurrency === 'USD') {
    return `$${val.toFixed(decimals)}`;
  }
  return `¥${(val * USD_TO_CNY).toFixed(decimals)}`;
}

function formatDuration(ms) {
  return `${(Number(ms || 0) / 1000).toFixed(2)}s`;
}

function formatShortTime(iso) {
  const m = String(iso || '').match(/[0-9]{4}-([0-9]{2}-[0-9]{2})[T ]([0-9]{2}:[0-9]{2}:[0-9]{2})/);
  return m ? `${m[1]} ${m[2]}` : '--';
}

function aggregateStageCosts(costs) {
  const map = new Map();
  (costs || []).forEach(c => {
    const stage = c.stage || 'unknown';
    if (!map.has(stage)) {
      map.set(stage, {
        stage,
        count: 0,
        totalDurationMs: 0,
        totalCostUsd: 0,
        models: [],
        allMock: true,
        hasTokens: false,
        items: [],
      });
    }
    const g = map.get(stage);
    g.count += 1;
    g.totalDurationMs += Number(c.duration_ms || 0);
    g.totalCostUsd += Number(c.cost_usd || 0);
    const mName = String(c.model || c.provider || '-').trim() || '-';
    if (!g.models.includes(mName)) g.models.push(mName);
    if (!c.is_mock) g.allMock = false;
    if (Number(c.input_tokens || 0) > 0 || Number(c.output_tokens || 0) > 0) g.hasTokens = true;
    g.items.push({ ...c, seq: g.count });
  });

  const groups = Array.from(map.values()).map(g => {
    const modelDisplay = g.models.length <= 1
      ? `${g.models[0] || '-'}${g.allMock ? '（模拟）' : ''}`
      : `${g.models[0]} 等 ${g.models.length} 个`;
    return {
      ...g,
      totalCostUsd: Number(g.totalCostUsd.toFixed(6)),
      avgDurationMs: g.count > 0 ? Math.round(g.totalDurationMs / g.count) : 0,
      modelDisplay,
    };
  });

  groups.sort((a, b) => {
    const ia = STAGE_ORDER.indexOf(a.stage);
    const ib = STAGE_ORDER.indexOf(b.stage);
    if (ia === -1 && ib === -1) return a.stage.localeCompare(b.stage);
    if (ia === -1) return 1;
    if (ib === -1) return -1;
    return ia - ib;
  });
  return groups;
}

function renderMediaObsPills(pid) {
  const wrap = document.getElementById('mediaObsPills_' + pid);
  if (!wrap) return;
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;

  const imgCnt = (p.generated_assets || []).filter(a => a.asset_type === 'image').length;
  const vidCnt = (p.generated_assets || []).filter(a => a.asset_type === 'video').length;
  const groups = aggregateStageCosts(p.costs || []);
  const imgAgg = groups.find(g => g.stage === 'image');
  const vidAgg = groups.find(g => g.stage === 'video');

  const runRedraw = activeJobs.find(
    j => j.product_id === pid && j.job_type === 'redraw' && (j.status === 'queued' || j.status === 'running')
  );
  const runVideo = activeJobs.find(
    j => j.product_id === pid && j.job_type === 'video' && (j.status === 'queued' || j.status === 'running')
  );

  let imgPill = '';
  if (runRedraw) {
    imgPill = `<button type="button" class="obs-pill running" onclick="openStageModal('${pid}', 'image')" title="查看生图调用明细"><span class="pulse-dot"></span><span>生图 ${escapeHtml(runRedraw.stage)} · ${runRedraw.progress}% · ${runRedraw.elapsed_sec}s</span></button>`;
  } else if (imgAgg) {
    imgPill = `<button type="button" class="obs-pill" onclick="openStageModal('${pid}', 'image')" title="点击查看生图调用明细"><span class="dot dot-ok"></span><span class="tabular">生图 ${imgCnt} 张 · ${formatDuration(imgAgg.totalDurationMs)} · ${formatMoney(imgAgg.totalCostUsd, 3)}</span></button>`;
  } else {
    imgPill = `<button type="button" class="obs-pill" onclick="openStageModal('${pid}', 'image')"><span class="dot dot-muted"></span><span class="tabular">生图 ${imgCnt} 张</span></button>`;
  }

  let vidPill = '';
  if (runVideo) {
    vidPill = `<button type="button" class="obs-pill running" onclick="openStageModal('${pid}', 'video')" title="查看视频调用明细"><span class="pulse-dot"></span><span>视频 ${escapeHtml(runVideo.stage)} · ${runVideo.progress}% · ${runVideo.elapsed_sec}s</span></button>`;
  } else if (vidAgg) {
    vidPill = `<button type="button" class="obs-pill" onclick="openStageModal('${pid}', 'video')" title="点击查看视频调用明细"><span class="dot dot-ok"></span><span class="tabular">视频 ${vidCnt} 条 · ${formatDuration(vidAgg.totalDurationMs)} · ${formatMoney(vidAgg.totalCostUsd, 3)}</span></button>`;
  } else {
    vidPill = `<button type="button" class="obs-pill" onclick="openStageModal('${pid}', 'video')"><span class="dot dot-muted"></span><span>视频 未生成</span></button>`;
  }

  wrap.innerHTML = imgPill + vidPill;
}

function openStageModal(pid, stage) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const groups = aggregateStageCosts(p.costs || []);
  const group = groups.find(g => g.stage === stage);
  if (!group || !group.items.length) {
    return showToast('该环节暂无调用记录', 'info');
  }
  activeStageModal = { pid, stage };
  renderStageModal();
  document.getElementById('stageModal').classList.add('open');
}

function closeStageModal() {
  activeStageModal = null;
  const el = document.getElementById('stageModal');
  if (el) el.classList.remove('open');
}

function renderStageModal() {
  if (!activeStageModal) return;
  const { pid, stage } = activeStageModal;
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return closeStageModal();

  const group = aggregateStageCosts(p.costs || []).find(g => g.stage === stage);
  if (!group) return closeStageModal();

  const stageTitle = STAGE_LABEL[stage] || stage;
  document.getElementById('stageModalTitle').textContent = `${stageTitle} · 调用明细（${p.raw_title}）`;
  const kpiEl = document.getElementById('stageModalKpis');
  kpiEl.style.display = 'grid';
  kpiEl.innerHTML = `
    <div class="modal-kpi"><div class="modal-kpi-lbl">调用次数</div><div class="modal-kpi-val tabular">${group.count} 次</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">总耗时</div><div class="modal-kpi-val tabular">${formatDuration(group.totalDurationMs)}</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">单次均耗时</div><div class="modal-kpi-val tabular">${formatDuration(group.avgDurationMs)}</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">总费用</div><div class="modal-kpi-val tabular">${formatMoney(group.totalCostUsd, 3)}</div></div>
  `;

  const rowsHtml = [...group.items].reverse().map(c => {
    const pct = group.totalDurationMs > 0 ? Math.max(4, Math.round((Number(c.duration_ms || 0) / group.totalDurationMs) * 100)) : 0;
    const modelText = `${c.model || c.provider || '-'}${c.is_mock ? '（模拟）' : ''}`;
    return `
      <tr>
        <td class="tabular">#${c.seq}</td>
        <td class="tabular" style="color:var(--text-secondary);">${formatShortTime(c.created_at)}</td>
        <td>${escapeHtml(modelText)}</td>
        ${group.hasTokens ? `<td class="tabular">${Number(c.input_tokens || 0)} / ${Number(c.output_tokens || 0)}</td>` : ''}
        <td>
          <div class="obs-dur-cell">
            <span class="tabular">${formatDuration(c.duration_ms)}</span>
            <div class="obs-bar-track"><div class="obs-bar-fill" style="width:${pct}%;"></div></div>
          </div>
        </td>
        <td class="tabular"><strong>${formatMoney(c.cost_usd, 3)}</strong></td>
      </tr>
    `;
  }).join('');

  document.getElementById('stageModalBody').innerHTML = `
    <table class="table">
      <thead>
        <tr>
          <th>序号</th>
          <th>调用时间</th>
          <th>模型</th>
          ${group.hasTokens ? '<th>Token (输入/输出)</th>' : ''}
          <th>耗时</th>
          <th>费用</th>
        </tr>
      </thead>
      <tbody>${rowsHtml}</tbody>
    </table>
  `;
}

function htmlToPlainText(html) {
  if (!html) return '';
  if (typeof DOMParser !== 'undefined') {
    const doc = new DOMParser().parseFromString(String(html), 'text/html');
    doc.querySelectorAll('script, style').forEach(el => el.remove());
    return (doc.body && doc.body.textContent ? doc.body.textContent : '').replace(/\s+/g, ' ').trim();
  }
  return String(html).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
}

function renderSafeDescriptionHtml(html) {
  const raw = String(html || '').trim();
  if (!raw) return '<p style="color:var(--text-muted);">暂无详情正文</p>';
  if (typeof DOMParser === 'undefined') {
    return `<p>${escapeHtml(htmlToPlainText(raw))}</p>`;
  }
  const doc = new DOMParser().parseFromString(raw, 'text/html');
  const out = [];
  Array.from(doc.body ? doc.body.childNodes : []).forEach(node => {
    const tag = node.nodeName ? node.nodeName.toUpperCase() : '';
    if (tag === 'SCRIPT' || tag === 'STYLE') return;
    const txt = (node.textContent || '').trim();
    if (!txt) return;
    if (/^H[1-6]$/.test(tag)) {
      out.push(`<h4>${escapeHtml(txt)}</h4>`);
    } else if (tag === 'UL' || tag === 'OL') {
      const items = Array.from(node.querySelectorAll('li'))
        .map(li => (li.textContent || '').trim())
        .filter(Boolean)
        .map(t => `<li>${escapeHtml(t)}</li>`)
        .join('');
      if (items) out.push(`<ul>${items}</ul>`);
    } else {
      out.push(`<p>${escapeHtml(txt)}</p>`);
    }
  });
  return out.length ? out.join('') : `<p>${escapeHtml(htmlToPlainText(raw))}</p>`;
}

function openDescModal(pid) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  activeStageModal = null;
  document.getElementById('stageModalTitle').textContent = `商品详情正文（${p.raw_title}）`;
  const kpiEl = document.getElementById('stageModalKpis');
  kpiEl.style.display = 'none';
  kpiEl.innerHTML = '';

  const cnList = (p.sourcing?.selling_points || [])
    .map(s => `<li class="cn-point">${escapeHtml(s)}</li>`)
    .join('');
  const enList = (p.listing?.bullet_points || [])
    .map(b => `<li>${escapeHtml(b)}</li>`)
    .join('');
  const audience = (p.sourcing?.target_audience || '').trim();

  document.getElementById('stageModalBody').innerHTML = `
    <div class="desc-modal-body">
      ${audience ? `<h4>目标客群</h4><p>${escapeHtml(audience)}</p>` : ''}
      ${cnList ? `<h4>中文核心卖点</h4><ul class="cn-points" style="margin:0 0 12px 0;list-style:none;">${cnList}</ul>` : ''}
      ${p.listing?.title ? `<h4>前台英文标题</h4><p>${escapeHtml(p.listing.title)}</p>` : ''}
      ${enList ? `<h4>英文五点卖点</h4><ul>${enList}</ul>` : ''}
      <h4>商品详情正文</h4>
      ${renderSafeDescriptionHtml(p.listing?.description_html || '')}
    </div>
  `;
  document.getElementById('stageModal').classList.add('open');
}

document.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    closeStageModal();
    closeLightbox();
    const s = document.getElementById('globalSearch');
    if (s && document.activeElement === s) s.blur();
    return;
  }
  if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const tag = (document.activeElement && document.activeElement.tagName) || '';
    if (!['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) {
      e.preventDefault();
      const s = document.getElementById('globalSearch');
      if (s) s.focus();
    }
  }
});

function getThumbUrl(p) {
  const adopted = (p.generated_assets || []).find(a => a.asset_type === 'image' && a.adopted);
  if (adopted && adopted.preview_url) return adopted.preview_url;
  const anyImg = (p.generated_assets || []).find(a => a.asset_type === 'image');
  if (anyImg && anyImg.preview_url) return anyImg.preview_url;
  if (p.original_images && p.original_images[0]) return p.original_images[0];
  return '';
}

function renderThumb(url, cls = 'thumb-40') {
  if (url) {
    return `<img src="${escapeHtml(url)}" class="${cls}" alt="" />`;
  }
  return `<span class="thumb-placeholder">${ICON_IMAGE_PLACEHOLDER}</span>`;
}

function setCurrency(curr) {
  displayCurrency = curr === 'USD' ? 'USD' : 'CNY';
  document.querySelectorAll('.curr-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.curr === displayCurrency);
  });
  renderOverviewPage(true);
  if (currentPage === 'review') renderReviewPage();
  if (activeStageModal) renderStageModal();
}

function onSearchInput(val) {
  searchQuery = val.trim().toLowerCase();
  renderOverviewPage(false);
  if (currentPage === 'review') renderReviewPage();
}

function onSearchKey(e) {
  if (e.key === 'Enter' && currentPage !== 'review') {
    goPage('review', { filter: 'all' });
  }
}

function showToast(msg, type = 'info') {
  const wrap = document.getElementById('toastWrap');
  const el = document.createElement('div');
  el.className = 'toast ' + (type === 'ok' ? 'toast-ok' : type === 'err' ? 'toast-err' : '');
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

function openLightbox(src) {
  document.getElementById('lightboxImg').src = src;
  document.getElementById('lightbox').classList.add('open');
}

function closeLightbox() {
  document.getElementById('lightbox').classList.remove('open');
}

function fillExample(text, cost) {
  document.getElementById('sourceInput').value = text;
  document.getElementById('costInput').value = cost;
}

function autoGrow(el, minH = 80, maxH = 220) {
  if (!el) return;
  el.style.height = 'auto';
  const next = Math.min(Math.max(el.scrollHeight, minH), maxH);
  el.style.height = next + 'px';
}

function updateCharCount(targetId, text) {
  const el = document.getElementById(targetId);
  if (el) el.textContent = `${String(text || '').length} 字`;
}

function toggleCreateVideoBox() {
  const checked = document.getElementById('genVideoCheck')?.checked;
  const box = document.getElementById('createVideoBox');
  if (!box) return;
  box.style.display = checked ? 'flex' : 'none';
  if (checked) {
    const vp = document.getElementById('customVidPrompt');
    if (vp) autoGrow(vp, 64, 180);
  }
}

function goPage(page, opts = {}) {
  if (!VALID_PAGES.includes(page)) page = 'overview';
  currentPage = page;
  if (location.hash !== '#' + page) {
    history.replaceState(null, '', '#' + page);
  }
  if (opts.filter) activeFilter = opts.filter;
  if (opts.productId) selectedProductId = opts.productId;

  document.querySelectorAll('.page-view').forEach(el => el.classList.remove('active'));
  const target = document.getElementById('page-' + page);
  if (target) target.classList.add('active');

  document.querySelectorAll('.sidebar [data-page]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.page === page);
  });

  if (page === 'overview') renderOverviewPage(true);
  else if (page === 'system') renderSystemPage(true);
  else if (page === 'review') renderReviewPage();
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  let data = null;
  try { data = await res.json(); } catch (_) {}
  if (!res.ok) {
    throw new Error((data && data.detail) ? data.detail : `请求失败（${res.status}）`);
  }
  return data;
}

function matchesSearch(p) {
  if (!searchQuery) return true;
  const hay = `${p.raw_title || ''} ${p.product_id || ''} ${p.listing?.title || ''}`.toLowerCase();
  return hay.includes(searchQuery);
}

function getFilteredProducts() {
  return allProducts.filter(p => {
    if (!matchesSearch(p)) return false;
    if (activeFilter === 'all') return true;
    if (activeFilter === 'pending') return PENDING_STATUSES.has(p.status);
    return p.status === activeFilter;
  });
}

function renderPendingBadge() {
  const count = allProducts.filter(p => PENDING_STATUSES.has(p.status)).length;
  const el = document.getElementById('pendingBadge');
  el.textContent = count > 99 ? '99+' : String(count);
  el.classList.toggle('show', count > 0);
}

function renderTopStorePill() {
  if (!sysStatus) return;
  const ok = sysStatus.shopify && sysStatus.shopify.ready;
  const el = document.getElementById('topStorePill');
  el.innerHTML = `<span class="dot ${ok ? 'dot-ok' : 'dot-mock'}"></span><span>${ok ? 'Shopify 已连' : '模拟店铺'}</span>`;
  const lfLink = document.getElementById('langflowLink');
  if (lfLink && sysStatus.langflow_url) lfLink.href = sysStatus.langflow_url;
}

function animateKpiNumbers() {
  if (kpiRafId) cancelAnimationFrame(kpiRafId);
  const nodes = Array.from(document.querySelectorAll('#kpiStrip .kpi-value[data-anim-val]'));
  if (!nodes.length) return;
  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const startTs = performance.now();
  const duration = 420;
  function step(now) {
    const t = Math.min(1, (now - startTs) / duration);
    const eased = t === 1 ? 1 : 1 - Math.pow(2, -10 * t);
    nodes.forEach(el => {
      const kind = el.dataset.animType;
      const target = Number(el.dataset.animVal || 0);
      const cur = target * eased;
      if (kind === 'money') el.textContent = formatMoney(cur, 2);
      else if (kind === 'pct') el.textContent = `${(t === 1 ? target : cur).toFixed(1)}%`;
      else el.textContent = String(Math.round(cur));
    });
    if (t < 1) kpiRafId = requestAnimationFrame(step);
    else kpiRafId = null;
  }
  kpiRafId = requestAnimationFrame(step);
}

function renderOverviewPage(animate = false) {
  if (!metricsData) return;
  const m = metricsData;
  const pctVal = Number(m.asset_adoption_rate_pct || 0);
  const cells = [
    { label: '商品总数', txt: `${m.total_products}`, type: 'int', val: m.total_products, filter: 'all', meter: null },
    { label: '待审核', txt: `${m.pending_review_count}`, type: 'int', val: m.pending_review_count, filter: 'pending', meter: null },
    { label: '已上架', txt: `${m.published_count}`, type: 'int', val: m.published_count, filter: 'published', meter: null },
    { label: '单品均价', txt: formatMoney(m.avg_cost_per_product_usd || 0, 2), type: 'money', val: Number(m.avg_cost_per_product_usd || 0), filter: 'all', meter: null },
    { label: '采纳率', txt: `${pctVal}%`, type: 'pct', val: pctVal, filter: 'all', meter: Math.min(100, Math.max(0, pctVal)) },
  ];
  document.getElementById('kpiStrip').innerHTML = cells.map((c, idx) => `
    <div class="card kpi-cell spot-card${animate ? ' stagger-in' : ''}" style="--i:${idx};" onclick="goPage('review', {filter:'${c.filter}'})">
      <div class="kpi-label">${c.label}</div>
      <div class="kpi-value tabular" data-anim-type="${c.type}" data-anim-val="${c.val}">${c.txt}</div>
      ${c.meter !== null ? `<div class="kpi-meter"><div class="kpi-meter-fill" style="width:${c.meter}%;"></div></div>` : ''}
    </div>
  `).join('');
  if (animate) animateKpiNumbers();

  const matched = allProducts.filter(matchesSearch);
  const recent = matched.slice(0, 8);
  const rcEl = document.getElementById('recentCount');
  if (rcEl) rcEl.textContent = `共 ${matched.length} 项`;
  const wrap = document.getElementById('recentWrap');
  if (!recent.length) {
    wrap.innerHTML = `<div class="empty-center" style="min-height:160px;"><span>暂无商品，请点击左侧「新建商品」开始</span></div>`;
    return;
  }
  wrap.innerHTML = `
    <table class="table">
      <thead><tr><th>商品</th><th>评分</th><th>采购 / 建议价</th><th>毛利</th><th>单品成本</th><th>状态</th></tr></thead>
      <tbody>
        ${recent.map(p => {
          const meta = STATUS_META[p.status] || { label: '处理中', cls: 'badge-pending' };
          const thumb = getThumbUrl(p);
          const costP = formatMoney(p.sourcing?.estimated_cost_usd || 0, 1);
          const sellP = formatMoney(p.sourcing?.suggested_price_usd || 0, 1);
          return `
            <tr onclick="goPage('review', {filter:'all', productId:'${p.product_id}'})">
              <td>
                <div class="prod-cell">
                  ${renderThumb(thumb, 'thumb-40')}
                  <div style="min-width:0;">
                    <div class="prod-name">${escapeHtml(p.raw_title)}</div>
                    <div class="prod-id tabular">${escapeHtml(p.product_id)}</div>
                  </div>
                </div>
              </td>
              <td class="tabular">${p.sourcing?.score ?? 0} 分</td>
              <td class="tabular">${costP} / <strong>${sellP}</strong></td>
              <td class="tabular" style="color:var(--accent-green);font-weight:600;">${p.sourcing?.estimated_margin_pct ?? 0}%</td>
              <td class="tabular">${formatMoney(p.total_cost_usd, 2)}</td>
              <td><span class="badge ${meta.cls}"><span class="badge-dot"></span>${meta.label}</span></td>
            </tr>
          `;
        }).join('')}
      </tbody>
    </table>
  `;
}

function renderReviewPage() {
  const searched = allProducts.filter(matchesSearch);
  const counts = {
    all: searched.length,
    pending: searched.filter(p => PENDING_STATUSES.has(p.status)).length,
    draft: searched.filter(p => p.status === 'draft').length,
    published: searched.filter(p => p.status === 'published').length,
    rejected: searched.filter(p => p.status === 'rejected').length,
    failed: searched.filter(p => p.status === 'failed').length,
  };
  const filters = [
    ['all', `全部 ${counts.all}`],
    ['pending', `待审核 ${counts.pending}`],
    ['draft', `草稿 ${counts.draft}`],
    ['published', `已上架 ${counts.published}`],
    ['rejected', `淘汰 ${counts.rejected}`],
    ['failed', `异常 ${counts.failed}`],
  ];
  document.getElementById('filterBar').innerHTML = filters.map(([id, label]) => `
    <button class="filter-pill ${activeFilter === id ? 'active' : ''}" onclick="setFilter('${id}')">${label}</button>
  `).join('');

  const filtered = getFilteredProducts();
  if (!filtered.length) {
    selectedProductId = null;
    document.getElementById('queueList').innerHTML = `<div class="empty-center">暂无记录</div>`;
    document.getElementById('detailPane').innerHTML = `<div class="empty-center"><span>当前筛选下暂无商品</span></div>`;
    return;
  }

  if (!filtered.some(p => p.product_id === selectedProductId)) {
    selectedProductId = filtered[0].product_id;
  }

  document.getElementById('queueList').innerHTML = filtered.map(p => {
    const meta = STATUS_META[p.status] || { label: '处理中', cls: 'badge-pending' };
    const isSel = p.product_id === selectedProductId;
    const thumb = getThumbUrl(p);
    return `
      <div class="queue-item ${isSel ? 'selected' : ''}" onclick="selectProduct('${p.product_id}')">
        ${renderThumb(thumb, 'thumb-40')}
        <div class="q-body">
          <div class="q-title" title="${escapeHtml(p.raw_title)}">${escapeHtml(p.raw_title)}</div>
          <div class="q-meta">
            <span class="tabular">${p.sourcing?.score ?? 0} 分 · ${p.sourcing?.estimated_margin_pct ?? 0}%</span>
            <span class="badge ${meta.cls}"><span class="badge-dot"></span>${meta.label}</span>
          </div>
        </div>
      </div>
    `;
  }).join('');

  const focusSnap = captureFocusState();
  const current = filtered.find(p => p.product_id === selectedProductId);
  const animGallery = !!(current && current.product_id !== lastRenderedDetailPid);
  renderProductDetail(current, animGallery);
  if (current) lastRenderedDetailPid = current.product_id;
  restoreFocusState(focusSnap);
}

function captureFocusState() {
  const ae = document.activeElement;
  if (!ae || !ae.id) return null;
  if (!ae.id.startsWith('composerPrompt_') && !ae.id.startsWith('title_')) return null;
  return {
    id: ae.id,
    val: ae.id.startsWith('title_') ? ae.value : undefined,
    start: typeof ae.selectionStart === 'number' ? ae.selectionStart : null,
    end: typeof ae.selectionEnd === 'number' ? ae.selectionEnd : null,
    scrollTop: ae.scrollTop || 0,
  };
}

function restoreFocusState(snap) {
  if (!snap) return;
  const el = document.getElementById(snap.id);
  if (!el) return;
  if (snap.val !== undefined && snap.id.startsWith('title_')) {
    el.value = snap.val;
  }
  el.focus({ preventScroll: true });
  if (el.tagName === 'TEXTAREA') autoGrow(el, 82, 220);
  if (snap.start !== null && snap.end !== null && typeof el.setSelectionRange === 'function') {
    try { el.setSelectionRange(snap.start, snap.end); } catch (_) {}
  }
  el.scrollTop = snap.scrollTop;
}

function setFilter(f) {
  activeFilter = f;
  renderReviewPage();
}

function selectProduct(pid) {
  selectedProductId = pid;
  renderReviewPage();
}

const DRAFT_STORAGE_KEY = 'ecom_composer_drafts_v1';
let composerDrafts = {};
try {
  composerDrafts = JSON.parse(sessionStorage.getItem(DRAFT_STORAGE_KEY) || '{}') || {};
} catch (_) {
  composerDrafts = {};
}

function saveDraftsToSession() {
  try { sessionStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(composerDrafts)); } catch (_) {}
}

function getComposerDraft(pid) {
  if (!composerDrafts[pid]) {
    composerDrafts[pid] = {
      tab: 'image',
      imagePrompt: '',
      imageMode: 'direct',
      imageCount: 1,
      videoPrompt: '',
      videoRatio: '16:9',
      videoSize: '768P',
      inspectorTab: 'listing',
    };
  }
  return composerDrafts[pid];
}

function focusComposerPrompt(pid) {
  const el = document.getElementById('composerPrompt_' + pid);
  if (!el) return;
  autoGrow(el, 82, 220);
  el.focus();
  const len = el.value.length;
  if (typeof el.setSelectionRange === 'function') {
    try { el.setSelectionRange(len, len); } catch (_) {}
  }
}

function setComposerTab(pid, tab) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.tab = tab === 'video' ? 'video' : 'image';
  saveDraftsToSession();
  renderProductDetail(p, false);
  focusComposerPrompt(pid);
}

function setInspectorTab(pid, tab) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.inspectorTab = tab === 'obs' ? 'obs' : 'listing';
  saveDraftsToSession();
  document.getElementById('detailPane').dataset.resetRight = '1';
  renderProductDetail(p, false);
}

function setImageMode(pid, mode) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.imageMode = mode === 'append' ? 'append' : 'direct';
  saveDraftsToSession();
  renderProductDetail(p, false);
  focusComposerPrompt(pid);
}

function updateComposerOpt(pid, field, value) {
  const d = getComposerDraft(pid);
  d[field] = value;
  saveDraftsToSession();
}

function onComposerInput(pid, el) {
  const d = getComposerDraft(pid);
  if (d.tab === 'video') d.videoPrompt = el.value;
  else d.imagePrompt = el.value;
  saveDraftsToSession();
  autoGrow(el, 82, 220);
  updateCharCount('composerCount_' + pid, el.value);
}

function onComposerKey(e, pid) {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
    e.preventDefault();
    submitComposer(pid);
  }
}

function setComposerPromptValue(pid, val) {
  const d = getComposerDraft(pid);
  if (d.tab === 'video') d.videoPrompt = val;
  else d.imagePrompt = val;
  saveDraftsToSession();
  const el = document.getElementById('composerPrompt_' + pid);
  if (el) {
    el.value = val;
    autoGrow(el, 82, 220);
    el.focus();
  }
  updateCharCount('composerCount_' + pid, val);
}

function fillDefaultPrompt(pid) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  const val = d.tab === 'video'
    ? `商业产品展示：${p.raw_title || ''}，镜头缓慢推近环绕，柔和影棚布光，细节质感清晰`
    : (p.sourcing?.image_prompt || p.raw_title || '');
  setComposerPromptValue(pid, val);
}

function clearComposerPrompt(pid) {
  setComposerPromptValue(pid, '');
}

function reuseAssetPrompt(pid, aid) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const asset = (p.generated_assets || []).find(a => a.asset_id === aid);
  if (!asset || !asset.prompt_used) return showToast('该素材无提示词记录', 'info');
  const d = getComposerDraft(pid);
  if (asset.asset_type === 'video') {
    d.tab = 'video';
    d.videoPrompt = asset.prompt_used;
  } else {
    d.tab = 'image';
    d.imageMode = 'direct';
    d.imagePrompt = asset.prompt_used;
  }
  saveDraftsToSession();
  renderProductDetail(p, false);
  focusComposerPrompt(pid);
  showToast('已填入创作栏', 'ok');
}

function renderProductDetail(p, animateGallery = false) {
  const pane = document.getElementById('detailPane');
  if (!p) {
    pane.innerHTML = `<div class="empty-center">请选择左侧商品</div>`;
    return;
  }
  const hasRunningVideo = activeJobs.some(j => j.product_id === p.product_id && j.job_type === 'video' && (j.status === 'queued' || j.status === 'running'));
  const hasRunningRedraw = activeJobs.some(j => j.product_id === p.product_id && j.job_type === 'redraw' && (j.status === 'queued' || j.status === 'running'));
  const meta = STATUS_META[p.status] || { label: '处理中', cls: 'badge-pending' };
  const complianceMap = {
    green: ['dot-ok', '低风险'],
    yellow: ['dot-mock', '待复核'],
    red: ['dot-err', '高风险'],
  };
  const [compDot, compText] = complianceMap[p.sourcing?.compliance_status || 'green'];
  const origImg = (p.original_images && p.original_images[0])
    ? `<div class="asset-thumb-box"><img src="${escapeHtml(p.original_images[0])}" class="asset-thumb" onclick="openLightbox('${escapeHtml(p.original_images[0])}')" alt="原图" /></div>`
    : `<div class="asset-empty">无原图</div>`;

  const assetsHtml = (p.generated_assets || []).map((a, idx) => {
    const isVideo = a.asset_type === 'video';
    return `
      <div class="asset-card spot-card ${a.adopted ? 'adopted' : ''}${animateGallery ? ' stagger-in' : ''}" style="--i:${idx + 1};">
        <div class="asset-tag">
          <span>${isVideo ? '视频' : `图 #${idx + 1}`}</span>
          <span style="display:inline-flex;align-items:center;gap:5px;">
            ${Number(a.duration_ms || 0) > 0 ? `<span class="asset-dur tabular">${formatDuration(a.duration_ms)}</span>` : ''}
            <span>${a.adopted ? '已选' : '未选'}</span>
          </span>
        </div>
        ${isVideo
          ? `<video src="${escapeHtml(a.preview_url)}" controls class="asset-video"></video>`
          : `<div class="asset-thumb-box"><img src="${escapeHtml(a.preview_url)}" class="asset-thumb" onclick="openLightbox('${escapeHtml(a.preview_url)}')" alt="生成图" /></div>`}
        <div class="asset-foot">
          <label class="adopt-label" style="margin-top:0;">
            <input type="checkbox" ${a.adopted ? 'checked' : ''} onchange="toggleAdopt('${p.product_id}', '${a.asset_id}', this.checked)" />
            <span>采纳</span>
          </label>
          ${a.prompt_used
            ? `<button type="button" class="link-btn" title="${escapeHtml(a.prompt_used)}" onclick="reuseAssetPrompt('${p.product_id}', '${a.asset_id}')">复用词</button>`
            : ''}
        </div>
      </div>
    `;
  }).join('');

  const d = getComposerDraft(p.product_id);
  const isVidTab = d.tab === 'video';
  const promptVal = isVidTab ? (d.videoPrompt || '') : (d.imagePrompt || '');
  const curBusy = isVidTab ? hasRunningVideo : hasRunningRedraw;
  const placeholderTxt = isVidTab
    ? '输入视频镜头运动与画面描述，留空按商品默认生成（Ctrl+Enter 生成）'
    : '输入生图完整提示词，支持长段多行粘贴自适应显示（Ctrl+Enter 生成）';

  const aggGroups = aggregateStageCosts(p.costs || []);
  const grandTotalMs = aggGroups.reduce((sum, g) => sum + g.totalDurationMs, 0);
  const aggRowsHtml = aggGroups.map(g => {
    const pct = grandTotalMs > 0 ? Math.max(4, Math.round((g.totalDurationMs / grandTotalMs) * 100)) : 0;
    return `
      <tr class="obs-row" onclick="openStageModal('${p.product_id}', '${escapeHtml(g.stage)}')" title="点击查看调用明细">
        <td>
          <strong>${escapeHtml(STAGE_LABEL[g.stage] || g.stage)}</strong>
          ${g.count > 1 ? `<span class="stage-count tabular">×${g.count}</span>` : ''}
        </td>
        <td>${escapeHtml(g.modelDisplay)}</td>
        <td>
          <div class="obs-dur-cell">
            <span class="tabular">${formatDuration(g.totalDurationMs)}</span>
            <div class="obs-bar-track"><div class="obs-bar-fill" style="width:${pct}%;"></div></div>
          </div>
        </td>
        <td class="tabular"><strong>${formatMoney(g.totalCostUsd, 3)}</strong></td>
        <td class="row-chevron">›</td>
      </tr>
    `;
  }).join('');

  const bulletItems = (p.listing?.bullet_points || []);
  const bulletsHtml = bulletItems.map((b, i) => `
    <li class="bullet-item">
      <span class="bullet-idx tabular">${i + 1}</span>
      <span>${escapeHtml(b)}</span>
    </li>
  `).join('');
  const cnPoints = (p.sourcing?.selling_points || []);
  const cnPointsHtml = cnPoints.map(pt => `<li class="cn-point">${escapeHtml(pt)}</li>`).join('');
  const seoTagsHtml = (p.listing?.seo_tags || []).map(t => `<span class="tag-chip">${escapeHtml(t)}</span>`).join('');
  const targetAudience = (p.sourcing?.target_audience || '').trim();
  const descPlain = htmlToPlainText(p.listing?.description_html || '');

  const prevSame = pane.dataset.pid === p.product_id;
  const resetRight = pane.dataset.resetRight === '1';
  pane.dataset.resetRight = '';
  const prevLeftTop = prevSame ? ((pane.querySelector('.wb-left') || {}).scrollTop || 0) : 0;
  const prevRightTop = (prevSame && !resetRight) ? ((pane.querySelector('.inspector-body') || {}).scrollTop || 0) : 0;

  const inspectorTab = d.inspectorTab === 'obs' ? 'obs' : 'listing';
  const storeLinkHtml = (p.status === 'published' && p.shopify_admin_url)
    ? `<a href="${escapeHtml(p.shopify_admin_url)}" target="_blank" style="color:var(--accent-green);font-weight:600;">后台 ↗</a><a href="${escapeHtml(p.shopify_storefront_url)}" target="_blank" style="color:var(--accent-green);font-weight:600;margin-left:8px;">前台 ↗</a>`
    : ((p.status === 'draft' && p.shopify_admin_url)
      ? `<a href="${escapeHtml(p.shopify_admin_url)}" target="_blank" style="color:var(--accent-blue);font-weight:600;">后台草稿 ↗</a>`
      : '<span style="color:var(--text-muted);">未上架</span>');

  const listingBodyHtml = `
    <div>
      <div class="sub-lbl"><span>前台英文标题</span></div>
      <div class="inline-row" style="margin-top:0;">
        <input id="title_${p.product_id}" class="input" value="${escapeHtml(p.listing?.title || '')}" />
        <button class="btn btn-primary btn-sm" onclick="saveTitle('${p.product_id}')">保存</button>
      </div>
    </div>
    <div>
      <div class="sub-lbl"><span>中文核心卖点</span><span class="tabular">${cnPoints.length} 条</span></div>
      ${cnPointsHtml ? `<ul class="cn-points">${cnPointsHtml}</ul>` : '<div style="font-size:12px;color:var(--text-muted);">暂无中文卖点</div>'}
    </div>
    <div>
      <div class="sub-lbl"><span>英文五点卖点</span><span class="tabular">${bulletItems.length} 条</span></div>
      ${bulletsHtml ? `<ul class="bullet-list">${bulletsHtml}</ul>` : '<div style="font-size:12px;color:var(--text-muted);">暂无英文卖点</div>'}
    </div>
    ${targetAudience ? `<div><div class="sub-lbl"><span>目标客群</span></div><div style="font-size:12.5px;color:var(--text-soft);line-height:1.5;">${escapeHtml(targetAudience)}</div></div>` : ''}
    ${seoTagsHtml ? `<div><div class="sub-lbl"><span>SEO 标签</span></div><div class="tag-list">${seoTagsHtml}</div></div>` : ''}
    ${descPlain ? `<div><div class="sub-lbl"><span>详情正文</span><button type="button" class="link-btn" onclick="openDescModal('${p.product_id}')">完整详情</button></div><div class="desc-preview">${escapeHtml(descPlain)}</div></div>` : ''}
  `;
  const obsBodyHtml = `
    <table class="table">
      <thead><tr><th>环节</th><th>模型</th><th>总耗时</th><th>总费用</th><th></th></tr></thead>
      <tbody>${aggRowsHtml || '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">暂无调用记录</td></tr>'}</tbody>
    </table>
  `;

  pane.innerHTML = `
    <div class="detail-top">
      <div class="detail-top-row">
        <div class="detail-title">
          <span class="detail-title-txt" title="${escapeHtml(p.raw_title)}">${escapeHtml(p.raw_title)}</span>
          <span class="badge ${meta.cls}"><span class="badge-dot"></span>${meta.label}</span>
          <span class="badge badge-neutral tabular">${p.sourcing?.score ?? 0} 分</span>
        </div>
        <div class="action-bar">
          <button class="btn btn-secondary btn-sm" onclick="rejectProduct('${p.product_id}')">淘汰</button>
          <button class="btn btn-danger-ghost btn-sm" onclick="deleteProduct('${p.product_id}')">删除</button>
          <button class="btn btn-shopify-soft btn-sm" onclick="publishProduct('${p.product_id}', false)">存草稿</button>
          <button class="btn btn-shopify btn-sm" onclick="publishProduct('${p.product_id}', true)">上架</button>
        </div>
      </div>
      <div class="detail-meta-strip tabular">
        <span>成本 <strong>${formatMoney(p.sourcing?.estimated_cost_usd || 0, 2)}</strong> → 售价 <strong>${formatMoney(p.sourcing?.suggested_price_usd || 0, 2)}</strong>（<strong style="color:var(--accent-green);">${p.sourcing?.estimated_margin_pct ?? 0}%</strong>）</span>
        <span class="meta-sep">|</span>
        <span title="${escapeHtml(p.sourcing?.compliance_reason || '')}" style="display:inline-flex;align-items:center;gap:5px;">
          <span class="dot ${compDot}"></span>${compText}
        </span>
        <span class="meta-sep">|</span>
        <span>${storeLinkHtml}</span>
      </div>
      ${p.human_error_message ? `<div class="error-box" style="margin:8px 0 0;">${escapeHtml(p.human_error_message)}</div>` : ''}
    </div>

    <div class="workbench-split">
      <div class="wb-left">
        <div id="composerCard_${p.product_id}" class="composer-card spot-card${(hasRunningRedraw || hasRunningVideo) ? ' is-busy' : ''}">
          <div class="composer-beam"></div>
          <div class="composer-head">
            <div class="seg-tabs">
              <button type="button" class="seg-tab ${!isVidTab ? 'active' : ''}" onclick="setComposerTab('${p.product_id}', 'image')">
                ${ICON_IMAGE}<span>生图</span>${hasRunningRedraw ? '<span class="pulse-dot"></span>' : ''}
              </button>
              <button type="button" class="seg-tab ${isVidTab ? 'active' : ''}" onclick="setComposerTab('${p.product_id}', 'video')">
                ${ICON_VIDEO}<span>生视频</span>${hasRunningVideo ? '<span class="pulse-dot"></span>' : ''}
              </button>
            </div>
            <span id="composerCount_${p.product_id}" class="char-count tabular">${promptVal.length} 字</span>
          </div>
          <textarea
            id="composerPrompt_${p.product_id}"
            class="composer-textarea"
            rows="3"
            placeholder="${placeholderTxt}"
            oninput="onComposerInput('${p.product_id}', this)"
            onkeydown="onComposerKey(event, '${p.product_id}')"
          >${escapeHtml(promptVal)}</textarea>
          <div class="composer-foot">
            <div class="composer-opts">
              ${!isVidTab ? `
                <div class="seg-mini">
                  <button type="button" class="seg-mini-btn ${d.imageMode === 'direct' ? 'active' : ''}" onclick="setImageMode('${p.product_id}', 'direct')">按词直出</button>
                  <button type="button" class="seg-mini-btn ${d.imageMode === 'append' ? 'active' : ''}" onclick="setImageMode('${p.product_id}', 'append')">原图微调</button>
                </div>
                <select class="mini-select" onchange="updateComposerOpt('${p.product_id}', 'imageCount', Number(this.value))">
                  <option value="1" ${Number(d.imageCount) === 1 ? 'selected' : ''}>1 张</option>
                  <option value="2" ${Number(d.imageCount) === 2 ? 'selected' : ''}>2 张</option>
                  <option value="3" ${Number(d.imageCount) === 3 ? 'selected' : ''}>3 张</option>
                  <option value="4" ${Number(d.imageCount) === 4 ? 'selected' : ''}>4 张</option>
                </select>
              ` : `
                <select class="mini-select" onchange="updateComposerOpt('${p.product_id}', 'videoRatio', this.value)">
                  <option value="16:9" ${d.videoRatio === '16:9' ? 'selected' : ''}>16:9 横屏</option>
                  <option value="9:16" ${d.videoRatio === '9:16' ? 'selected' : ''}>9:16 竖屏</option>
                  <option value="1:1" ${d.videoRatio === '1:1' ? 'selected' : ''}>1:1 方图</option>
                  <option value="4:3" ${d.videoRatio === '4:3' ? 'selected' : ''}>4:3</option>
                  <option value="3:4" ${d.videoRatio === '3:4' ? 'selected' : ''}>3:4</option>
                </select>
                <select class="mini-select" onchange="updateComposerOpt('${p.product_id}', 'videoSize', this.value)">
                  <option value="768P" ${d.videoSize === '768P' ? 'selected' : ''}>768P</option>
                  <option value="2K" ${d.videoSize === '2K' ? 'selected' : ''}>2K</option>
                </select>
              `}
            </div>
            <div class="composer-actions">
              <button type="button" class="btn btn-ghost btn-sm" onclick="fillDefaultPrompt('${p.product_id}')">填默认词</button>
              <button type="button" class="btn btn-ghost btn-sm" onclick="clearComposerPrompt('${p.product_id}')">清空</button>
              <button type="button" id="composerSubmit_${p.product_id}" class="btn btn-primary btn-sm" ${curBusy ? 'disabled' : ''} onclick="submitComposer('${p.product_id}')">${curBusy ? '生成中...' : (isVidTab ? '生成视频' : '生成图片')}</button>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="card-head">
            <div style="display:flex;align-items:center;gap:8px;">
              <h2>素材对比</h2>
              <span class="tabular" style="font-size:12px;color:var(--text-secondary);">${(p.generated_assets || []).length} 项</span>
            </div>
            <div id="mediaObsPills_${p.product_id}" class="obs-pills"></div>
          </div>
          <div class="gallery">
            <div class="asset-card spot-card">
              <div class="asset-tag"><span>原图</span></div>
              ${origImg}
            </div>
            ${assetsHtml}
            <div id="ghostWrap_${p.product_id}" style="display:contents;"></div>
          </div>
        </div>
      </div>
      <div class="wb-right">
        <div class="inspector-head">
          <div class="seg-tabs">
            <button type="button" class="seg-tab ${inspectorTab === 'listing' ? 'active' : ''}" onclick="setInspectorTab('${p.product_id}', 'listing')">文案与卖点</button>
            <button type="button" class="seg-tab ${inspectorTab === 'obs' ? 'active' : ''}" onclick="setInspectorTab('${p.product_id}', 'obs')">执行观测 · ${formatMoney(p.total_cost_usd, 3)}</button>
          </div>
          <span class="char-count tabular">${inspectorTab === 'obs' ? `总耗时 ${formatDuration(grandTotalMs)}` : `中文 ${cnPoints.length} · 英文 ${bulletItems.length}`}</span>
        </div>
        <div class="inspector-body">${inspectorTab === 'obs' ? obsBodyHtml : listingBodyHtml}</div>
      </div>
    </div>
  `;
  const promptEl = document.getElementById('composerPrompt_' + p.product_id);
  if (promptEl) autoGrow(promptEl, 82, 220);
  renderGalleryGhosts(p.product_id);
  pane.dataset.pid = p.product_id;
  const leftEl = pane.querySelector('.wb-left');
  if (leftEl) leftEl.scrollTop = prevLeftTop;
  const rightEl = pane.querySelector('.inspector-body');
  if (rightEl) rightEl.scrollTop = prevRightTop;
}

function toggleJobPopover(e) {
  if (e) e.stopPropagation();
  document.getElementById('jobPopover').classList.toggle('open');
}

document.addEventListener('click', () => {
  const pop = document.getElementById('jobPopover');
  if (pop) pop.classList.remove('open');
});

function renderJobDock() {
  const wrap = document.getElementById('jobDockWrap');
  const dot = document.getElementById('jobDockDot');
  const text = document.getElementById('jobDockText');
  const countEl = document.getElementById('jobPopCount');
  const listEl = document.getElementById('jobPopList');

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
    const clickAttr = j.product_id ? `onclick="jumpToJobProduct('${j.product_id}')"` : '';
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
  document.getElementById('jobPopover').classList.remove('open');
  goPage('review', { filter: 'all', productId: pid });
}

function renderGalleryGhosts(pid) {
  const wrap = document.getElementById('ghostWrap_' + pid);
  if (!wrap) return;
  const runningForProd = activeJobs.filter(
    j => j.product_id === pid && (j.job_type === 'redraw' || j.job_type === 'video') && (j.status === 'queued' || j.status === 'running')
  );
  wrap.innerHTML = runningForProd.map(j => {
    const label = j.job_type === 'video' ? '视频生成中' : '图片生成中';
    return `
      <div class="ghost-card">
        <div class="asset-tag">
          <span>${label}</span>
          <span class="tabular">${j.elapsed_sec}s</span>
        </div>
        <div class="ghost-thumb">
          <div class="ghost-stage">${escapeHtml(j.stage)}</div>
          <div class="ghost-meta tabular">${j.progress}%</div>
        </div>
        <div class="progress-bar">
          <div class="progress-fill" style="width:${j.progress}%;"></div>
        </div>
      </div>
    `;
  }).join('');

  const cardEl = document.getElementById('composerCard_' + pid);
  if (cardEl) cardEl.classList.toggle('is-busy', runningForProd.length > 0);

  const submitBtn = document.getElementById('composerSubmit_' + pid);
  if (submitBtn) {
    const d = getComposerDraft(pid);
    const isVid = d.tab === 'video';
    const busy = runningForProd.some(j => j.job_type === (isVid ? 'video' : 'redraw'));
    submitBtn.disabled = busy;
    submitBtn.textContent = busy ? '生成中...' : (isVid ? '生成视频' : '生成图片');
  }
  renderMediaObsPills(pid);
}

function renderCreateJobProgress() {
  if (!createJobId) return;
  const job = activeJobs.find(j => j.job_id === createJobId);
  if (!job) return;
  const btn = document.getElementById('runBtn');
  const banner = document.getElementById('runningBanner');
  const textEl = document.getElementById('runningText');
  const metaEl = document.getElementById('createProgressMeta');
  const fillEl = document.getElementById('createProgressFill');
  const spinEl = document.getElementById('createSpinner');

  banner.style.display = 'flex';
  textEl.textContent = job.stage;
  metaEl.textContent = `${job.progress}% · ${job.elapsed_sec}s`;
  fillEl.style.width = `${job.progress}%`;
  fillEl.className = 'progress-fill' + (job.status === 'completed' ? ' done' : job.status === 'failed' ? ' err' : '');
  spinEl.style.display = (job.status === 'queued' || job.status === 'running') ? 'block' : 'none';

  if (job.status === 'completed' || job.status === 'failed') {
    btn.disabled = false;
    btn.textContent = '开始生成';
  }
}

async function pollJobsOnce() {
  try {
    const jobs = await apiFetch('/api/jobs');
    activeJobs = jobs;

    let needReloadData = false;
    for (const j of jobs) {
      if ((j.status === 'completed' || j.status === 'failed') && !knownFinishedJobs.has(j.job_id)) {
        knownFinishedJobs.add(j.job_id);
        needReloadData = true;
        if (j.status === 'completed') {
          const doneMsg = j.job_type === 'video' ? '视频已生成' : j.job_type === 'redraw' ? '图片已生成' : '生成完成';
          showToast(doneMsg, 'ok');
          if (j.job_id === createJobId && j.product_id) {
            createJobId = null;
            document.getElementById('runningBanner').style.display = 'none';
            document.getElementById('sourceInput').value = '';
            const ci = document.getElementById('customImgPrompt');
            if (ci) { ci.value = ''; autoGrow(ci, 80, 220); updateCharCount('createImgCharCount', ''); }
            const cv = document.getElementById('customVidPrompt');
            if (cv) { cv.value = ''; autoGrow(cv, 64, 180); updateCharCount('createVidCharCount', ''); }
            const chk = document.getElementById('genVideoCheck');
            if (chk) { chk.checked = false; toggleCreateVideoBox(); }
            await loadAll(false);
            goPage('review', { filter: 'all', productId: j.product_id });
            return;
          }
        } else {
          showToast(j.error || '任务执行失败', 'err');
          if (j.job_id === createJobId) {
            renderCreateJobProgress();
            createJobId = null;
          }
        }
      }
    }

    renderJobDock();
    renderCreateJobProgress();
    if (currentPage === 'review' && selectedProductId) {
      renderGalleryGhosts(selectedProductId);
    }

    if (needReloadData) {
      await loadAll(false);
    }

    const hasActive = jobs.some(j => j.status === 'queued' || j.status === 'running');
    if (!hasActive && jobPollTimer) {
      clearInterval(jobPollTimer);
      jobPollTimer = null;
    }
  } catch (_) {}
}

function ensureJobPolling() {
  if (!jobPollTimer) {
    jobPollTimer = setInterval(pollJobsOnce, 1500);
  }
}

function renderSystemPage(animate = false) {
  if (!sysStatus) return;
  const st = sysStatus;
  const items = [
    { name: '大脑模型', ok: st.llm.ready, val: st.llm.model, icon: ICON_CPU },
    { name: '生图模型', ok: st.image.ready, val: st.image.model, icon: ICON_IMAGE },
    { name: '视频模型', ok: st.video.ready, val: st.video.model, icon: ICON_VIDEO },
    { name: '独立站店铺', ok: st.shopify.ready, val: st.shopify.domain || '未配置', icon: ICON_STORE },
  ];
  const liveCount = items.filter(x => x.ok).length;
  const heroEl = document.getElementById('sysHero');
  if (heroEl) {
    const modeTxt = st.mock_mode ? '强制模拟' : '按模块自动感知';
    heroEl.innerHTML = `
      <div class="card sys-hero spot-card${animate ? ' stagger-in' : ''}" style="--i:0;">
        <div class="sys-hero-left">
          <span class="${liveCount > 0 ? 'pulse-dot' : 'dot dot-mock'}"></span>
          <span class="tabular">已连接引擎 ${liveCount} / ${items.length}</span>
        </div>
        <span class="badge badge-neutral">${modeTxt}</span>
      </div>
    `;
  }
  document.getElementById('sysGrid').innerHTML = items.map((it, idx) => `
    <div class="card sys-card spot-card${animate ? ' stagger-in' : ''}" style="--i:${idx + 1};">
      <div class="sys-row">
        <span class="sys-title-wrap">
          <span class="sys-icon">${it.icon}</span>
          <span class="sys-name">${it.name}</span>
        </span>
        <span class="badge ${it.ok ? 'badge-published' : 'badge-pending'}">
          <span class="badge-dot"></span>${it.ok ? '已连接' : '模拟'}
        </span>
      </div>
      <div class="sys-val">${escapeHtml(it.val)}</div>
    </div>
  `).join('');
}

async function loadAll(notify = false, animFlag = null) {
  try {
    const [st, m, products, jobs] = await Promise.all([
      apiFetch('/api/system/status'),
      apiFetch('/api/metrics'),
      apiFetch('/api/products'),
      apiFetch('/api/jobs'),
    ]);
    sysStatus = st;
    metricsData = m;
    allProducts = products;
    activeJobs = jobs;
    for (const j of jobs) {
      if (j.status === 'completed' || j.status === 'failed') {
        knownFinishedJobs.add(j.job_id);
      }
    }
    const doAnim = animFlag !== null ? animFlag : (!hasLoadedOnce || notify);
    hasLoadedOnce = true;

    renderTopStorePill();
    renderPendingBadge();
    renderJobDock();
    renderOverviewPage(doAnim && currentPage === 'overview');
    renderSystemPage(doAnim && currentPage === 'system');
    if (currentPage === 'review') renderReviewPage();
    if (activeStageModal) renderStageModal();
    if (jobs.some(j => j.status === 'queued' || j.status === 'running')) {
      ensureJobPolling();
    }
    if (notify) showToast('已刷新', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function runNewTask() {
  const input = document.getElementById('sourceInput').value.trim();
  const customImgPrompt = (document.getElementById('customImgPrompt')?.value || '').trim();
  const cost = parseFloat(document.getElementById('costInput').value || '8.5');
  const imgCount = parseInt(document.getElementById('imgCountInput').value || '2', 10);
  const genVideo = document.getElementById('genVideoCheck').checked;
  const customVidPrompt = genVideo ? (document.getElementById('customVidPrompt')?.value || '').trim() : '';
  const vidRatio = genVideo ? (document.getElementById('createVidRatio')?.value || '16:9') : null;
  const vidSize = genVideo ? (document.getElementById('createVidSize')?.value || '768P') : null;
  if (!input) return showToast('请输入商品名称或链接', 'err');

  const btn = document.getElementById('runBtn');
  btn.disabled = true;
  btn.textContent = '提交中...';

  try {
    const job = await apiFetch('/api/jobs/pipeline', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source_input: input,
        estimated_cost_usd: cost,
        image_count: imgCount,
        generate_video: genVideo,
        custom_image_prompt: customImgPrompt,
        custom_video_prompt: customVidPrompt,
        video_ratio: vidRatio,
        video_size: vidSize,
      }),
    });
    createJobId = job.job_id;
    activeJobs = [job, ...activeJobs.filter(x => x.job_id !== job.job_id)];
    btn.textContent = '生成中...';
    renderJobDock();
    renderCreateJobProgress();
    ensureJobPolling();
  } catch (err) {
    showToast(err.message, 'err');
    btn.disabled = false;
    btn.textContent = '开始生成';
  }
}

async function saveTitle(pid) {
  const title = document.getElementById('title_' + pid).value;
  try {
    await apiFetch(`/api/products/${pid}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title }),
    });
    await loadAll();
    showToast('已保存', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function toggleAdopt(pid, aid, checked) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const ids = p.generated_assets.filter(a => a.asset_id === aid ? checked : a.adopted).map(a => a.asset_id);
  try {
    await apiFetch(`/api/products/${pid}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ adopted_asset_ids: ids }),
    });
    await loadAll();
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function enqueueProductJob(url, body, pid) {
  try {
    const job = await apiFetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    activeJobs = [job, ...activeJobs.filter(x => x.job_id !== job.job_id)];
    renderJobDock();
    renderGalleryGhosts(pid);
    ensureJobPolling();
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function submitComposer(pid) {
  const d = getComposerDraft(pid);
  if (d.tab === 'video') {
    return enqueueProductJob(`/api/jobs/products/${pid}/video`, {
      prompt: (d.videoPrompt || '').trim(),
      ratio: d.videoRatio || '16:9',
      size: d.videoSize || '768P',
    }, pid);
  }
  const iPrompt = (d.imagePrompt || '').trim();
  if (!iPrompt) return showToast('请输入生图提示词', 'err');
  return enqueueProductJob(`/api/jobs/products/${pid}/redraw`, {
    feedback_prompt: iPrompt,
    mode: d.imageMode || 'direct',
    count: Number(d.imageCount || 1),
  }, pid);
}

async function rejectProduct(pid) {
  try {
    await apiFetch(`/api/products/${pid}/reject`, { method: 'POST' });
    await loadAll();
    showToast('已淘汰', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function deleteProduct(pid) {
  if (!confirm('确认删除该记录？')) return;
  try {
    await apiFetch(`/api/products/${pid}`, { method: 'DELETE' });
    await loadAll();
    showToast('已删除', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function publishProduct(pid, immediate) {
  try {
    await apiFetch(`/api/products/${pid}/publish`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ publish_immediately: immediate }),
    });
    await loadAll();
    showToast(immediate ? '已上架' : '已存草稿', 'ok');
  } catch (err) {
    showToast('上架失败：' + err.message, 'err');
  }
}

const initHash = location.hash.replace('#', '');
goPage(VALID_PAGES.includes(initHash) ? initHash : 'overview');
loadAll(false, true);
