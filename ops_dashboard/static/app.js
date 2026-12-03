const THEME_STORAGE_KEY = 'ecom_theme_v1';
const USD_TO_CNY = 7.2;
const VALID_PAGES = ['overview', 'create', 'review', 'orders', 'erp', 'system'];

let allProducts = [];
let allOrders = [];
let erpData = null;
let erpTab = 'supply';
let erpRole = 'admin';
let erpFinFilter = 'all';
let sysStatus = null;
let activeWorkflowMeta = null;
let storeMemoryData = null;
let metricsData = null;
let currentPage = 'overview';
let activeFilter = 'all';
let selectedProductId = null;
let searchQuery = '';
let displayCurrency = 'CNY';

let activeJobs = [];
let createJobId = null;
let jobPollTimer = null;
let localizingPid = null;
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
  reworking:      { label: '返工中', cls: 'badge-draft' },
  draft:          { label: '草稿',   cls: 'badge-draft' },
  published:      { label: '已上架', cls: 'badge-published' },
  rejected:       { label: '已淘汰', cls: 'badge-rejected' },
  failed:         { label: '异常',   cls: 'badge-failed' },
};
const PENDING_STATUSES = new Set(['pending_review', 'sourcing_done', 'reworking']);

const STAGE_LABEL = {
  discover: '调研',
  sourcing: '选品',
  copy: '文案',
  image: '生图',
  video: '视频',
  localize: '多语',
  rework: '返工',
  publish: '上架',
};
const STAGE_ORDER = ['discover', 'sourcing', 'copy', 'image', 'video', 'localize', 'rework', 'publish'];
let activeStageModal = null;
let autopilotJobId = null;
let createMode = 'autopilot';
let activeReworkPid = null;
let reworkRefState = { url: '', width: 0, height: 0 };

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
    <div class="table-wrap">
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
    </div>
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
    closeReworkModal();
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

document.addEventListener('paste', e => {
  const items = (e.clipboardData && e.clipboardData.items) ? Array.from(e.clipboardData.items) : [];
  const imgItem = items.find(it => it.type && it.type.startsWith('image/'));
  if (!imgItem) return;
  const file = imgItem.getAsFile();
  if (!file) return;

  const rwModal = document.getElementById('reworkModal');
  if (rwModal && rwModal.classList.contains('open')) {
    e.preventDefault();
    uploadRefImageFile(file, 'rework', activeReworkPid || '');
    return;
  }
  const ae = document.activeElement;
  if (ae && ae.id && ae.id.startsWith('composerPrompt_')) {
    const pid = ae.id.slice('composerPrompt_'.length);
    if (pid) {
      e.preventDefault();
      uploadRefImageFile(file, 'composer', pid);
    }
  }
});

function onRefDrop(e, kind, pid = '') {
  e.preventDefault();
  const dz = e.currentTarget;
  if (dz && dz.classList) dz.classList.remove('dragover');
  const files = e.dataTransfer && e.dataTransfer.files ? Array.from(e.dataTransfer.files) : [];
  const img = files.find(f => f.type && f.type.startsWith('image/'));
  if (!img) return showToast('请拖入 PNG / JPG / WEBP 图片', 'err');
  uploadRefImageFile(img, kind, pid);
}

function onRefFileChange(input, kind, pid = '') {
  const file = input && input.files && input.files[0];
  if (!file) return;
  uploadRefImageFile(file, kind, pid);
  input.value = '';
}

async function uploadRefImageFile(file, kind, pid = '') {
  const fd = new FormData();
  fd.append('file', file);
  if (pid) fd.append('product_id', pid);
  try {
    showToast('正在上传参考效果图...', 'info');
    const res = await fetch('/api/media/upload-ref', { method: 'POST', body: fd });
    let data = null;
    try { data = await res.json(); } catch (_) {}
    if (!res.ok) {
      throw new Error((data && data.detail) ? data.detail : `上传失败（${res.status}）`);
    }
    if (kind === 'rework') {
      reworkRefState = { url: data.reference_image_url, width: data.width, height: data.height };
      renderReworkRefPreview();
    } else if (kind === 'composer' && pid) {
      const d = getComposerDraft(pid);
      d.refImageUrl = data.reference_image_url;
      d.refWidth = data.width;
      d.refHeight = data.height;
      saveDraftsToSession();
      const p = allProducts.find(x => x.product_id === pid);
      if (p && currentPage === 'review') renderProductDetail(p, false);
    }
    showToast('参考效果图已就绪（将以图生图）', 'ok');
  } catch (err) {
    showToast(err.message || '参考图上传失败', 'err');
  }
}

function renderReworkRefPreview() {
  const emptyEl = document.getElementById('reworkRefEmpty');
  const prevEl = document.getElementById('reworkRefPreview');
  const imgEl = document.getElementById('reworkRefImg');
  const dimEl = document.getElementById('reworkRefDim');
  const clrEl = document.getElementById('reworkRefClearBtn');
  if (!emptyEl || !prevEl) return;
  if (reworkRefState.url) {
    emptyEl.style.display = 'none';
    prevEl.style.display = 'flex';
    if (imgEl) imgEl.src = reworkRefState.url;
    if (dimEl) dimEl.textContent = reworkRefState.width ? `${reworkRefState.width} × ${reworkRefState.height}` : '已上传';
    if (clrEl) clrEl.style.display = 'inline-block';
  } else {
    emptyEl.style.display = 'flex';
    prevEl.style.display = 'none';
    if (imgEl) imgEl.removeAttribute('src');
    if (clrEl) clrEl.style.display = 'none';
  }
}

function clearReworkRef() {
  reworkRefState = { url: '', width: 0, height: 0 };
  renderReworkRefPreview();
}

function clearComposerRef(pid) {
  const d = getComposerDraft(pid);
  d.refImageUrl = '';
  d.refWidth = 0;
  d.refHeight = 0;
  saveDraftsToSession();
  const p = allProducts.find(x => x.product_id === pid);
  if (p && currentPage === 'review') renderProductDetail(p, false);
}

function openReworkModal(pid) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  activeReworkPid = pid;
  document.getElementById('reworkModalTitle').textContent = `打回返工 · ${p.raw_title || pid}`;
  const ta = document.getElementById('reworkFeedbackInput');
  if (ta) {
    ta.value = '';
    autoGrow(ta, 82, 180);
  }
  document.querySelectorAll('input[name="reworkTarget"]').forEach(chk => { chk.checked = false; });
  clearReworkRef();
  const btn = document.getElementById('reworkSubmitBtn');
  if (btn) {
    btn.disabled = false;
    btn.textContent = '确认打回并定向返工';
  }
  document.getElementById('reworkModal').classList.add('open');
  if (ta) ta.focus();
}

function closeReworkModal() {
  const m = document.getElementById('reworkModal');
  if (m) m.classList.remove('open');
}

async function submitRework() {
  if (!activeReworkPid) return;
  const feedback = (document.getElementById('reworkFeedbackInput')?.value || '').trim();
  const refUrl = (reworkRefState.url || '').trim();
  const targets = Array.from(document.querySelectorAll('input[name="reworkTarget"]:checked')).map(x => x.value);
  if (!feedback && !refUrl) {
    return showToast('请填写修改意见或上传一张参考效果图', 'err');
  }
  const btn = document.getElementById('reworkSubmitBtn');
  if (btn) {
    btn.disabled = true;
    btn.textContent = '提交返工中...';
  }
  try {
    const job = await apiFetch(`/api/jobs/products/${activeReworkPid}/rework`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        feedback_text: feedback,
        reference_image_url: refUrl,
        targets: targets.length ? targets : null,
      }),
    });
    activeJobs = [job, ...activeJobs.filter(x => x.job_id !== job.job_id)];
    const prod = allProducts.find(x => x.product_id === activeReworkPid);
    if (prod) prod.status = 'reworking';
    closeReworkModal();
    renderJobDock();
    if (currentPage === 'review') renderReviewPage();
    ensureJobPolling();
    showToast('已派发 AI 定向返工任务', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
    if (btn) {
      btn.disabled = false;
      btn.textContent = '确认打回并定向返工';
    }
  }
}

function setCreateMode(mode) {
  createMode = mode === 'manual' ? 'manual' : 'autopilot';
  const tabAuto = document.getElementById('createTabAutopilot');
  const tabManual = document.getElementById('createTabManual');
  const panelAuto = document.getElementById('createAutopilotPanel');
  const panelManual = document.getElementById('createManualPanel');
  if (tabAuto) tabAuto.classList.toggle('active', createMode === 'autopilot');
  if (tabManual) tabManual.classList.toggle('active', createMode === 'manual');
  if (panelAuto) panelAuto.style.display = createMode === 'autopilot' ? 'block' : 'none';
  if (panelManual) panelManual.style.display = createMode === 'manual' ? 'grid' : 'none';
  if (createMode === 'autopilot') renderAutopilotStage();
}

function startAutopilot() {
  return _runAutopilotSubmit();
}

async function _runAutopilotSubmit() {
  const niche = (document.getElementById('autoNicheInput')?.value || '').trim();
  const count = Number(document.getElementById('autoCountSelect')?.value || 1);
  const videoPolicy = document.getElementById('autoVideoPolicy')?.value || 'auto';
  const budgetLimit = Number(document.getElementById('autoBudgetInput')?.value ?? 0.5);
  const btn = document.getElementById('autopilotRunBtn');
  if (btn) {
    btn.disabled = true;
    btn.textContent = '启动中...';
  }
  try {
    const job = await apiFetch('/api/jobs/autopilot', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        niche,
        count,
        image_count: 2,
        video_policy: videoPolicy,
        budget_limit_cny: budgetLimit,
        auto_localize: true,
      }),
    });
    autopilotJobId = job.job_id;
    activeJobs = [job, ...activeJobs.filter(x => x.job_id !== job.job_id)];
    renderJobDock();
    renderAutopilotStage();
    ensureJobPolling();
    showToast('已开始 AI 自动选品', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
    if (btn) {
      btn.disabled = false;
      btn.textContent = '开始自动选品';
    }
  }
}

const NODE_LABEL_CN = {
  EcomSourcing: '全网选品',
  EcomCreative: '文案与主图',
  EcomVideo: '商品视频',
  EcomReviewRework: '审核质检',
  EcomShopifyPublish: '准备上架',
  sourcing: '全网选品',
  creative: '文案与主图',
  video: '商品视频',
  review: '审核质检',
  publish: '准备上架',
};

function pickQuickNiche(text) {
  const input = document.getElementById('autoNicheInput');
  if (input) {
    input.value = text;
    input.focus();
  }
}

function _mapStepTitle(step) {
  const rawId = String(step.component_type || step.id || '').trim();
  if (NODE_LABEL_CN[rawId]) return NODE_LABEL_CN[rawId];
  const rawLbl = String(step.label || '').replace(/^\d+\.\s*/, '').trim();
  return rawLbl.replace(/\s*\([^)]*\)/g, '').trim() || '处理中';
}

function _humanizeFeedText(txt) {
  return String(txt || '')
    .replace(/\s*\((?:Sourcing|Creative|Video|Review & Rework|Publish & ERP)\)/g, '')
    .replace(/画布全链路执行完成，已进入人工审核台/g, '选品完成，已送入审核列表')
    .replace(/（?保持\s*pending_review）?/g, '')
    .replace(/\((?:offline_fallback|live_web|url_scrape|pending_review)\)/g, '')
    .replace(/状态:\s*pending_review/g, '状态: 待审核')
    .replace(/\['de',\s*'ja'\]/g, '德语 / 日语')
    .replace(/\|\s*直达:\s*\/\?page=review[^\s|]*/g, '')
    .replace(/768P\s*标清/g, '标清')
    .replace(/2K\s*超清/g, '超清')
    .replace(/768P/g, '标清')
    .replace(/2K/g, '超清')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

function renderAutopilotStage() {
  const stageEl = document.getElementById('autopilotStage');
  if (!stageEl) return;
  const job = activeJobs.find(j => j.job_id === autopilotJobId)
    || activeJobs.find(j => j.job_type === 'autopilot')
    || null;

  const btn = document.getElementById('autopilotRunBtn');
  const isBusy = !!(job && (job.status === 'queued' || job.status === 'running'));
  if (btn) {
    btn.disabled = isBusy;
    btn.textContent = isBusy ? '自动选品中...' : '开始自动选品';
  }

  // 空闲态彻底移除工程节点说明卡与说明书，直接展示最近选品记录
  if (!job) {
    const recentItems = allProducts.slice(0, 6);
    const recentRowsHtml = recentItems.map(p => {
      const thumb = getThumbUrl(p);
      const meta = STATUS_META[p.status] || { label: '处理中', cls: 'badge-pending' };
      return `
        <tr onclick="goPage('review', {filter:'all', productId:'${escapeHtml(p.product_id)}'})">
          <td>
            <div class="prod-cell">
              ${renderThumb(thumb, 'thumb-40')}
              <div style="min-width:0;">
                <div class="prod-name" title="${escapeHtml(p.raw_title)}">${escapeHtml(p.raw_title)}</div>
                <div class="prod-id tabular">${escapeHtml(p.product_id)}</div>
              </div>
            </div>
          </td>
          <td class="tabular">${p.sourcing?.score ?? 0} 分</td>
          <td class="tabular" style="color:var(--accent-green);font-weight:600;">${p.sourcing?.estimated_margin_pct ?? 0}%</td>
          <td><span class="badge ${meta.cls}"><span class="badge-dot"></span>${meta.label}</span></td>
          <td style="text-align:right;">
            <button type="button" class="btn btn-secondary btn-sm" onclick="event.stopPropagation(); goPage('review', {filter:'all', productId:'${escapeHtml(p.product_id)}'})">去审核</button>
          </td>
        </tr>
      `;
    }).join('');
    stageEl.innerHTML = `
      <div class="card">
        <div class="card-head">
          <h2>最近选品记录</h2>
          <span class="tabular" style="font-size:12px;color:var(--text-secondary);">共 ${allProducts.length} 款</span>
        </div>
        ${recentItems.length ? `
          <div class="table-wrap">
            <table class="table">
              <thead><tr><th>商品</th><th>评分</th><th>毛利</th><th>状态</th><th style="text-align:right;">操作</th></tr></thead>
              <tbody>${recentRowsHtml}</tbody>
            </table>
          </div>
        ` : `<div class="empty-center" style="min-height:140px;"><span>暂无记录</span></div>`}
      </div>
    `;
    return;
  }

  const steps = Array.isArray(job.steps) ? job.steps : [];
  const stepsHtml = steps.map((s, idx) => {
    const cls = s.status === 'running' ? 'is-running' : s.status === 'done' ? 'is-done' : s.status === 'failed' ? 'is-failed' : '';
    const dotHtml = s.status === 'running'
      ? '<span class="pulse-dot" style="flex-shrink:0;"></span>'
      : s.status === 'done'
        ? '<span class="dot dot-ok" style="flex-shrink:0;"></span>'
        : s.status === 'failed'
          ? '<span class="dot dot-err" style="flex-shrink:0;"></span>'
          : '<span class="dot dot-muted" style="flex-shrink:0;"></span>';
    const durTxt = Number(s.duration_ms || 0) > 0 ? `${(s.duration_ms / 1000).toFixed(1)}s` : '';
    const cleanLabel = _mapStepTitle(s);
    const stepSub = _humanizeFeedText(s.summary) || (s.status === 'done' ? '已完成' : s.status === 'running' ? '进行中' : s.status === 'failed' ? '异常' : '待执行');
    return `
      <div class="step-node ${cls}">
        <div class="step-node-top">
          <span class="step-node-idx tabular">${dotHtml}<span>${idx + 1}. ${escapeHtml(cleanLabel)}</span></span>
          ${durTxt ? `<span class="tabular" style="font-size:11px;color:var(--text-secondary);flex-shrink:0;">${durTxt}</span>` : ''}
        </div>
        <div class="step-node-summary">${escapeHtml(stepSub)}</div>
      </div>
    `;
  }).join('');

  const limitCny = Math.max(0.01, Number(job.budget_limit_cny || 0.5));
  const spentCny = Number(job.spent_cny || 0);
  const budgetPct = Math.min(100, Math.round((spentCny / limitCny) * 100));
  const stateMeta = job.status === 'completed'
    ? { cls: 'badge-published', txt: '已完成' }
    : job.status === 'failed'
      ? { cls: 'badge-failed', txt: '执行失败' }
      : { cls: 'badge-draft', txt: `${escapeHtml(job.stage || '选品中')} · ${job.progress}%` };

  const eventsHtml = (job.events || []).slice().reverse().map(ev => {
    const linksHtml = (ev.links || []).length ? `
      <div class="evidence-links">
        ${ev.links.map(lk => `<a class="evidence-link" href="${escapeHtml(lk.url)}" target="_blank" rel="noopener">${escapeHtml(lk.title || lk.url)} ↗</a>`).join('')}
      </div>
    ` : '';
    const mediaHtml = (ev.media_urls || []).length ? `
      <div class="feed-media-row">
        ${ev.media_urls.map(u => String(u).endsWith('.mp4')
          ? `<video src="${escapeHtml(u)}" muted playsinline preload="metadata" class="feed-media-thumb" style="cursor:pointer;" onclick="openVideoLightbox('${escapeHtml(u)}')"></video>`
          : `<img src="${escapeHtml(u)}" class="feed-media-thumb" onclick="openLightbox('${escapeHtml(u)}')" alt="商品主图" />`).join('')}
      </div>
    ` : '';
    return `
      <div class="feed-item">
        <div class="feed-item-head">
          <span>${escapeHtml(_humanizeFeedText(ev.title))}</span>
          <span class="tabular" style="font-size:11px;color:var(--text-muted);">${escapeHtml(ev.ts || '')}</span>
        </div>
        ${ev.detail ? `<div class="feed-item-detail">${escapeHtml(_humanizeFeedText(ev.detail))}</div>` : ''}
        ${linksHtml}
        ${mediaHtml}
      </div>
    `;
  }).join('');

  const pids = Array.isArray(job.product_ids) && job.product_ids.length ? job.product_ids : (job.product_id ? [job.product_id] : []);
  const outCardsHtml = pids.map(pid => {
    const p = allProducts.find(x => x.product_id === pid);
    if (!p) {
      return `
        <div class="autopilot-prod-card">
          <div class="autopilot-prod-top">
            <strong class="tabular">${escapeHtml(pid)}</strong>
            <span class="badge badge-pending">生成中</span>
          </div>
          <div style="font-size:11.5px;color:var(--text-secondary);">正在生成文案与素材...</div>
        </div>
      `;
    }
    const vd = p.sourcing?.video_decision;
    const thumb = getThumbUrl(p);
    const meta = STATUS_META[p.status] || { label: '处理中', cls: 'badge-pending' };
    return `
      <div class="autopilot-prod-card">
        <div class="autopilot-prod-top">
          <div class="prod-cell" style="min-width:0;">
            ${renderThumb(thumb, 'thumb-40')}
            <div style="min-width:0;">
              <div class="prod-name">${escapeHtml(p.raw_title)}</div>
              <div class="prod-id tabular">${p.sourcing?.score ?? 0} 分 · 毛利 ${p.sourcing?.estimated_margin_pct ?? 0}%</div>
            </div>
          </div>
          <span class="badge ${meta.cls}"><span class="badge-dot"></span>${meta.label}</span>
        </div>
        ${vd ? `<div class="autopilot-roi-note"><strong>视频 ROI 决策：</strong>${escapeHtml(vd.reason || '')}</div>` : ''}
        <div style="display:flex;justify-content:flex-end;gap:8px;">
          <button type="button" class="btn btn-shopify btn-sm" onclick="goPage('review', {filter:'all', productId:'${escapeHtml(p.product_id)}'})">前往验收 →</button>
        </div>
      </div>
    `;
  }).join('');

  stageEl.innerHTML = `
    <div class="autopilot-summary-bar">
      <div style="display:flex;align-items:center;gap:10px;min-width:0;flex-wrap:wrap;">
        <strong style="font-size:13.5px;color:var(--text);">${escapeHtml(job.title || 'AI 自动选品')}</strong>
        <span class="badge ${stateMeta.cls}">${isBusy ? '<span class="pulse-dot"></span>' : '<span class="badge-dot"></span>'}${stateMeta.txt}</span>
        <span class="tabular" style="font-size:12px;color:var(--text-secondary);">耗时 ${job.elapsed_sec}s</span>
      </div>
      <div class="autopilot-budget-meter tabular">
        <span style="font-size:11.5px;color:var(--text-secondary);">费用 ¥${spentCny.toFixed(3)} / ¥${Number(job.budget_limit_cny || 0.5).toFixed(2)}</span>
        <div class="autopilot-budget-track"><div class="autopilot-budget-fill" style="width:${budgetPct}%;"></div></div>
      </div>
    </div>
    <div class="pipeline-stepper">${stepsHtml}</div>
    <div class="autopilot-split">
      <div class="card card-pad">
        <div style="font-size:12.5px;font-weight:700;color:var(--text);margin-bottom:8px;">执行动态与调研依据</div>
        <div class="evidence-feed">${eventsHtml || '<div style="font-size:12px;color:var(--text-muted);">等待执行...</div>'}</div>
      </div>
      <div class="card card-pad">
        <div style="font-size:12.5px;font-weight:700;color:var(--text);margin-bottom:8px;">产出商品 (${pids.length})</div>
        <div class="autopilot-output-list">${outCardsHtml || '<div style="font-size:12px;color:var(--text-muted);">生成中...</div>'}</div>
      </div>
    </div>
  `;
}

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
  if (currentPage === 'orders') renderOrdersPage();
  if (currentPage === 'erp') renderErpPage();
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

function resetLightboxVideo() {
  const vid = document.getElementById('lightboxVideo');
  if (!vid) return;
  vid.pause();
  vid.removeAttribute('src');
  vid.load();
  vid.style.display = 'none';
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
    try {
      vid.currentTime = 0;
    } catch (_) {}
    const playPromise = vid.play();
    if (playPromise && typeof playPromise.catch === 'function') {
      playPromise.catch(() => {});
    }
  }
  document.getElementById('lightbox').classList.add('open');
}

function closeLightbox() {
  document.getElementById('lightbox').classList.remove('open');
  resetLightboxVideo();
}

let discoverItems = [
  {
    title: '极简实木磁吸悬浮月光台灯',
    estimated_cost_usd: 11.5,
    suggested_price_usd: 49.99,
    score: 93,
    trend_reason: '强视觉磁悬浮差异化，欧美家居送礼溢价充足',
    image_prompt: 'Editorial luxury product photography of a minimalist walnut wood base magnetic levitating glowing moon lamp floating above a matte travertine bedside table in a sunlit Nordic bedroom, warm ambient glow, 8k, no text',
    video_prompt: 'Slow cinematic macro push-in toward a walnut levitating moon lamp spinning gently in mid-air above a stone side table with warm ambient halo, 5-second luxury product commercial, no text',
  },
  {
    title: '便携黄铜复古手压意式咖啡机',
    estimated_cost_usd: 12.0,
    suggested_price_usd: 54.99,
    score: 91,
    trend_reason: '露营+居家双场景，金属机械美学极易出爆款视频',
    image_prompt: 'High-end commercial product photography of a matte black and brushed brass manual lever espresso maker pulling rich golden crema into a double-wall glass cup on a sunlit oak counter, rising steam, 8k, no text',
    video_prompt: 'Smooth cinematic close-up orbit around a matte black and brushed brass manual espresso maker as rich golden crema pours steadily with gentle steam in warm morning sunlight, no text',
  },
  {
    title: '黑胡桃木三合一磁吸桌面充电座',
    estimated_cost_usd: 9.5,
    suggested_price_usd: 42.99,
    score: 89,
    trend_reason: '欧美桌搭刚需轻小件，高颜值易品牌化',
    image_prompt: 'Minimalist Scandinavian desk setup product photography featuring a sculptural dark walnut wood and brushed aluminum 3-in-1 magnetic wireless charging stand on a warm felt desk mat, soft window light, 8k, no text',
    video_prompt: 'Slow gliding cinematic tracking shot across a dark walnut and anodized aluminum magnetic charging stand with soft window light sweeping across chamfered edges, calm modern workspace, no text',
  },
];

function renderDiscoverList() {
  const wrap = document.getElementById('discoverList');
  if (!wrap) return;
  wrap.innerHTML = discoverItems.map((it, idx) => `
    <button type="button" class="discover-card" onclick="applyDiscoveryItem(${idx})">
      <div class="discover-top">
        <span>${escapeHtml(it.title)}</span>
        <span class="badge badge-published tabular">${Number(it.score || 88)} 分</span>
      </div>
      <div class="discover-meta tabular">
        <span>采购 ${formatMoney(it.estimated_cost_usd || 9, 1)} → 建议 ${formatMoney(it.suggested_price_usd || 39, 2)}</span>
        <span style="color:var(--accent-green);font-weight:600;">选用 →</span>
      </div>
      <div class="discover-reason">${escapeHtml(it.trend_reason || '')}</div>
    </button>
  `).join('');
}

function applyDiscoveryItem(idx) {
  const it = discoverItems[idx];
  if (!it) return;
  const srcEl = document.getElementById('sourceInput');
  const costEl = document.getElementById('costInput');
  const imgEl = document.getElementById('customImgPrompt');
  const vidEl = document.getElementById('customVidPrompt');
  const chkEl = document.getElementById('genVideoCheck');

  if (srcEl) srcEl.value = it.title || '';
  if (costEl) costEl.value = it.estimated_cost_usd || 9.0;
  if (imgEl && it.image_prompt) {
    imgEl.value = it.image_prompt;
    autoGrow(imgEl, 80, 220);
    updateCharCount('createImgCharCount', imgEl.value);
  }
  if (vidEl && it.video_prompt) {
    if (chkEl && !chkEl.checked) {
      chkEl.checked = true;
      toggleCreateVideoBox();
    }
    vidEl.value = it.video_prompt;
    autoGrow(vidEl, 64, 180);
    updateCharCount('createVidCharCount', vidEl.value);
  }
  showToast(`已填入「${it.title}」`, 'ok');
}

async function discoverProducts() {
  const btn = document.getElementById('discoverBtn');
  const niche = document.getElementById('discoverNiche')?.value || '';
  if (btn) { btn.disabled = true; btn.textContent = '推荐中...'; }
  try {
    const res = await apiFetch('/api/sourcing/discover', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ niche, count: 3 }),
    });
    if (res && Array.isArray(res.items) && res.items.length) {
      discoverItems = res.items;
      renderDiscoverList();
      showToast('已更新选品推荐', 'ok');
    }
  } catch (err) {
    showToast(err.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '换一批'; }
  }
}

async function suggestCreatePrompts() {
  const src = (document.getElementById('sourceInput')?.value || '').trim();
  if (!src) return showToast('请先输入商品名称或链接', 'err');
  const btn = document.getElementById('suggestPromptsBtn');
  if (btn) { btn.disabled = true; btn.textContent = '生成中...'; }
  try {
    const res = await apiFetch('/api/sourcing/suggest-prompts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_input: src }),
    });
    const imgEl = document.getElementById('customImgPrompt');
    const vidEl = document.getElementById('customVidPrompt');
    const chkEl = document.getElementById('genVideoCheck');
    if (imgEl && res.image_prompt) {
      imgEl.value = res.image_prompt;
      autoGrow(imgEl, 80, 220);
      updateCharCount('createImgCharCount', imgEl.value);
    }
    if (vidEl && res.video_prompt) {
      if (chkEl && !chkEl.checked) {
        chkEl.checked = true;
        toggleCreateVideoBox();
      }
      vidEl.value = res.video_prompt;
      autoGrow(vidEl, 64, 180);
      updateCharCount('createVidCharCount', vidEl.value);
    }
    showToast('已由大模型填充英文生图与视频导演词', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'AI 自动生成图/视频词'; }
  }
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
  if (location.search || location.hash !== '#' + page) {
    history.replaceState(null, '', '/#' + page);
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
  else if (page === 'create') renderAutopilotStage();
  else if (page === 'orders') renderOrdersPage();
  else if (page === 'erp') renderErpPage();
  else if (page === 'system') renderSystemPage(true);
  else if (page === 'review') renderReviewPage();
}

async function apiFetch(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (String(url).startsWith('/api/erp/')) {
    headers['X-ERP-Role'] = erpRole;
  }
  const res = await fetch(url, { ...options, headers });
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
  if (el) {
    el.textContent = count > 99 ? '99+' : String(count);
    el.classList.toggle('show', count > 0);
  }
}

function renderOrdersBadge() {
  const count = allOrders.length;
  const el = document.getElementById('ordersBadge');
  if (el) {
    el.textContent = count > 99 ? '99+' : String(count);
    el.classList.toggle('show', count > 0);
  }
}

function renderErpBadge() {
  const count = erpData ? Number(erpData.pending_po_count || 0) : 0;
  const el = document.getElementById('erpBadge');
  if (el) {
    el.textContent = count > 99 ? '99+' : String(count);
    el.classList.toggle('show', count > 0);
  }
}

function renderTopStorePill() {
  if (!sysStatus) return;
  const offline = !!sysStatus.offline_demo;
  const el = document.getElementById('topStorePill');
  if (el) {
    el.innerHTML = `<span class="dot ${offline ? 'dot-mock' : 'dot-ok'}"></span><span>${offline ? '自研商城 · 离线演示' : '自研商城已就绪'}</span>`;
  }
  const lfLink = document.getElementById('langflowLink');
  if (lfLink && sysStatus.langflow_url) lfLink.href = sysStatus.langflow_url;
  const storeLink = document.getElementById('selfStoreLink');
  if (storeLink && sysStatus.self_store_url) storeLink.href = sysStatus.self_store_url;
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
    <div class="table-wrap">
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
                      <div class="prod-name" title="${escapeHtml(p.raw_title)}">${escapeHtml(p.raw_title)}</div>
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
    </div>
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
  const keepPrefixes = ['composerPrompt_', 'title_', 'bulletsEdit_', 'priceInput_'];
  if (!keepPrefixes.some(pre => ae.id.startsWith(pre))) return null;
  const keepVal = !ae.id.startsWith('composerPrompt_');
  return {
    id: ae.id,
    val: keepVal ? ae.value : undefined,
    start: typeof ae.selectionStart === 'number' ? ae.selectionStart : null,
    end: typeof ae.selectionEnd === 'number' ? ae.selectionEnd : null,
    scrollTop: ae.scrollTop || 0,
  };
}

function restoreFocusState(snap) {
  if (!snap) return;
  const el = document.getElementById(snap.id);
  if (!el) return;
  if (snap.val !== undefined) {
    el.value = snap.val;
  }
  el.focus({ preventScroll: true });
  if (el.id.startsWith('composerPrompt_') && el.tagName === 'TEXTAREA') autoGrow(el, 82, 220);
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
      refImageUrl: '',
      refWidth: 0,
      refHeight: 0,
      videoPrompt: '',
      videoRatio: 'adaptive',
      videoSize: '768P',
      videoSourceAssetId: '',
      videoUseFirstFrame: true,
      inspectorTab: 'listing',
      previewLocale: 'en',
      editingBullets: false,
      bulletsText: '',
      pricingDraft: null,
    };
  }
  const d = composerDrafts[pid];
  if (d.videoUseFirstFrame === undefined) d.videoUseFirstFrame = true;
  if (d.videoSourceAssetId === undefined) d.videoSourceAssetId = '';
  if (!d.videoRatio) d.videoRatio = 'adaptive';
  return d;
}

function getSelectedVideoAnchor(p, d) {
  if (!p || !d || d.videoUseFirstFrame === false) return null;
  const imgAssets = (p.generated_assets || []).filter(a => a.asset_type === 'image' && a.preview_url);
  if (!imgAssets.length) return null;
  if (d.videoSourceAssetId) {
    const matched = imgAssets.find(a => a.asset_id === d.videoSourceAssetId);
    if (matched) return matched;
  }
  return imgAssets.find(a => a.adopted) || imgAssets[0];
}

function selectVideoSourceAsset(pid, assetId, useFirstFrame = true) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.videoUseFirstFrame = !!useFirstFrame;
  d.videoSourceAssetId = useFirstFrame ? String(assetId || '') : '';
  saveDraftsToSession();
  renderProductDetail(p, false);
}

function animateFromImage(pid, assetId) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.tab = 'video';
  d.videoUseFirstFrame = true;
  d.videoSourceAssetId = String(assetId || '');
  if (!d.videoRatio) d.videoRatio = 'adaptive';
  if (!String(d.videoPrompt || '').trim()) {
    d.videoPrompt = p.sourcing?.video_prompt
      || `Smooth cinematic camera push-in around ${p.raw_title || 'the product'}, gentle natural lighting reflection, 5s commercial showcase, no text, no distortion`;
  }
  saveDraftsToSession();
  renderProductDetail(p, false);
  focusComposerPrompt(pid);
  const imgs = (p.generated_assets || []).filter(a => a.asset_type === 'image');
  const idx = imgs.findIndex(a => a.asset_id === assetId);
  showToast(idx >= 0 ? `已锁定图 #${idx + 1} 为视频首帧（图生视频）` : '已锁定该图作为视频首帧', 'ok');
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
  d.inspectorTab = ['listing', 'pricing', 'obs'].includes(tab) ? tab : 'listing';
  saveDraftsToSession();
  document.getElementById('detailPane').dataset.resetRight = '1';
  renderProductDetail(p, false);
}

function setPreviewLocale(pid, loc) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.previewLocale = ['en', 'de', 'ja'].includes(loc) ? loc : 'en';
  saveDraftsToSession();
  renderProductDetail(p, false);
}

function toggleBulletsEdit(pid, forceState) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  const next = typeof forceState === 'boolean' ? forceState : !d.editingBullets;
  d.editingBullets = next;
  if (next) {
    d.bulletsText = (p.listing?.bullet_points || []).join('\n');
  }
  saveDraftsToSession();
  renderProductDetail(p, false);
}

function onBulletsDraftInput(pid, val) {
  const d = getComposerDraft(pid);
  d.bulletsText = val;
  saveDraftsToSession();
}

function getEffectivePricingDraft(p) {
  const d = getComposerDraft(p.product_id);
  const base = p.pricing || {};
  const fallbackPrice = Number(p.effective_selling_price_usd || p.sourcing?.suggested_price_usd || 29.99);
  if (!d.pricingDraft) {
    d.pricingDraft = {
      selling_price_usd: Number(base.selling_price_usd) > 0 ? Number(base.selling_price_usd) : fallbackPrice,
      shipping_cost_usd: base.shipping_cost_usd !== undefined ? Number(base.shipping_cost_usd) : 4.5,
      payment_fee_pct: base.payment_fee_pct !== undefined ? Number(base.payment_fee_pct) : 2.9,
      payment_fixed_usd: base.payment_fixed_usd !== undefined ? Number(base.payment_fixed_usd) : 0.3,
      ad_spend_pct: base.ad_spend_pct !== undefined ? Number(base.ad_spend_pct) : 20.0,
      platform_fee_pct: base.platform_fee_pct !== undefined ? Number(base.platform_fee_pct) : 0.0,
    };
  }
  return d.pricingDraft;
}

function calcProfitLocal(pricing, sourcingCostUsd) {
  const selling = Math.max(0, Number(pricing.selling_price_usd || 0));
  const sourcing = Math.max(0, Number(sourcingCostUsd || 0));
  const shipping = Math.max(0, Number(pricing.shipping_cost_usd || 0));
  const payPct = Math.max(0, Number(pricing.payment_fee_pct || 0));
  const payFix = Math.max(0, Number(pricing.payment_fixed_usd || 0));
  const adPct = Math.max(0, Number(pricing.ad_spend_pct || 0));
  const platPct = Math.max(0, Number(pricing.platform_fee_pct || 0));

  const payFee = selling > 0 ? Number((selling * payPct / 100 + payFix).toFixed(2)) : 0;
  const platFee = selling > 0 ? Number((selling * platPct / 100).toFixed(2)) : 0;
  const adSpend = selling > 0 ? Number((selling * adPct / 100).toFixed(2)) : 0;
  const totalCost = Number((sourcing + shipping + payFee + platFee + adSpend).toFixed(2));
  const netProfit = Number((selling - totalCost).toFixed(2));
  const netMarginPct = selling > 0 ? Number(((netProfit / selling) * 100).toFixed(1)) : 0;
  const preAdProfit = Number((selling - sourcing - shipping - payFee - platFee).toFixed(2));
  const breakevenRoas = (preAdProfit > 0 && selling > 0) ? Number((selling / preAdProfit).toFixed(2)) : 0;
  return { selling, sourcing, shipping, payFee, platFee, adSpend, totalCost, netProfit, netMarginPct, breakevenRoas };
}

function renderProfitPreviewHtml(p, pricing) {
  const pm = calcProfitLocal(pricing, p.sourcing?.estimated_cost_usd || 0);
  const netColor = pm.netProfit >= 0 ? 'var(--accent-green)' : 'var(--danger)';
  const roasText = pm.breakevenRoas > 0 ? `${pm.breakevenRoas.toFixed(2)}x` : '亏损';
  return `
    <div class="profit-kpis">
      <div class="profit-kpi">
        <div class="profit-kpi-lbl">单件净利润</div>
        <div class="profit-kpi-val tabular" style="color:${netColor};">${formatMoney(pm.netProfit, 2)}</div>
      </div>
      <div class="profit-kpi">
        <div class="profit-kpi-lbl">净利率</div>
        <div class="profit-kpi-val tabular" style="color:${netColor};">${pm.netMarginPct}%</div>
      </div>
      <div class="profit-kpi">
        <div class="profit-kpi-lbl">保本 ROAS</div>
        <div class="profit-kpi-val tabular">${roasText}</div>
      </div>
    </div>
    <div class="profit-breakdown tabular">
      <div class="profit-line"><span>参考采购成本</span><span>-${formatMoney(pm.sourcing, 2)}</span></div>
      <div class="profit-line"><span>物流配送成本</span><span>-${formatMoney(pm.shipping, 2)}</span></div>
      <div class="profit-line"><span>收单手续费</span><span>-${formatMoney(pm.payFee, 2)}</span></div>
      <div class="profit-line"><span>广告投放预算</span><span>-${formatMoney(pm.adSpend, 2)}</span></div>
      <div class="profit-line" style="padding-top:5px;border-top:1px dashed var(--border);font-weight:600;color:var(--text);">
        <span>实得净利 / 前台售价</span>
        <span>${formatMoney(pm.netProfit, 2)} / ${formatMoney(pm.selling, 2)}</span>
      </div>
    </div>
  `;
}

function onPricingInput(pid, field, rawVal) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const pricing = getEffectivePricingDraft(p);
  pricing[field] = Number(rawVal || 0);
  saveDraftsToSession();
  const box = document.getElementById('profitPreview_' + pid);
  if (box) box.innerHTML = renderProfitPreviewHtml(p, pricing);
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
    ? (p.sourcing?.video_prompt || `Smooth cinematic commercial product showcase of ${p.raw_title || ''}, slow camera orbit, soft studio lighting, no text`)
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

  const imgIdxMap = {};
  let imgSeq = 0;
  (p.generated_assets || []).forEach(a => {
    if (a.asset_type === 'image') {
      imgSeq += 1;
      imgIdxMap[a.asset_id] = imgSeq;
    }
  });

  const assetsHtml = (p.generated_assets || []).map((a, idx) => {
    const isVideo = a.asset_type === 'video';
    const rawPreviewUrl = String(a.preview_url || '');
    const isI2v = isVideo && (a.generation_mode === 'i2v_first_frame' || !!a.source_asset_id);
    const srcNum = a.source_asset_id ? imgIdxMap[a.source_asset_id] : 0;
    const vidOriginTag = isVideo
      ? `<span class="vframe-tag ${isI2v ? 'is-i2v' : ''}">${isI2v ? (srcNum ? `图生·图#${srcNum}` : '图生首帧') : '文生'}</span>`
      : '';
    const imgModeLabel = !isVideo
      ? (a.generation_mode === 't2i_anchor'
        ? '母版'
        : (a.generation_mode === 'img2img_series'
          ? '同款'
          : (a.generation_mode === 'img2img_ref'
            ? '参图'
            : (a.generation_mode === 't2i_rework' ? '重绘' : ''))))
      : '';
    const imgOriginTag = imgModeLabel
      ? `<span class="vframe-tag ${a.generation_mode === 'img2img_series' || a.generation_mode === 'img2img_ref' ? 'is-i2v' : ''}">${imgModeLabel}</span>`
      : '';
    return `
      <div class="asset-card spot-card ${a.adopted ? 'adopted' : ''}${animateGallery ? ' stagger-in' : ''}" style="--i:${idx + 1};">
        <div class="asset-tag">
          <span>${isVideo ? '视频' : `图 #${imgIdxMap[a.asset_id] || idx + 1}`}</span>
          <span style="display:inline-flex;align-items:center;gap:4px;">
            ${Number(a.duration_ms || 0) > 0 ? `<span class="asset-dur tabular">${formatDuration(a.duration_ms)}</span>` : ''}
            <span>${a.adopted ? '已选' : '未选'}</span>
          </span>
        </div>
        ${isVideo
          ? `<div class="asset-video-box" onclick="openVideoLightbox('${escapeHtml(rawPreviewUrl)}')" title="点击大屏播放视频">
              ${vidOriginTag}
              <video src="${escapeHtml(rawPreviewUrl)}" muted playsinline preload="auto" class="asset-video"></video>
              <div class="video-play-overlay">
                <span class="video-play-btn" aria-label="播放视频">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" stroke="none"><polygon points="7 4 20 12 7 20 7 4"/></svg>
                </span>
              </div>
            </div>`
          : `<div class="asset-thumb-box">${imgOriginTag}<img src="${escapeHtml(rawPreviewUrl)}" class="asset-thumb" onclick="openLightbox('${escapeHtml(rawPreviewUrl)}')" alt="生成图" /></div>`}
        <div class="asset-foot">
          <label class="adopt-label" style="margin-top:0;">
            <input type="checkbox" ${a.adopted ? 'checked' : ''} onchange="toggleAdopt('${p.product_id}', '${a.asset_id}', this.checked)" />
            <span>采纳</span>
          </label>
          <span style="display:inline-flex;align-items:center;gap:2px;flex-shrink:0;">
            ${!isVideo ? `<button type="button" class="link-btn" style="padding:2px 4px;" title="以这张主图为首帧生成商品一致短视频" onclick="animateFromImage('${p.product_id}', '${a.asset_id}')">生视频</button>` : ''}
            ${a.prompt_used ? `<button type="button" class="link-btn" style="padding:2px 4px;" title="${escapeHtml(a.prompt_used)}" onclick="reuseAssetPrompt('${p.product_id}', '${a.asset_id}')">复用词</button>` : ''}
          </span>
        </div>
      </div>
    `;
  }).join('');

  const d = getComposerDraft(p.product_id);
  const isVidTab = d.tab === 'video';
  const promptVal = isVidTab ? (d.videoPrompt || '') : (d.imagePrompt || '');
  const curBusy = isVidTab ? hasRunningVideo : hasRunningRedraw;
  const imgListForVideo = (p.generated_assets || []).filter(a => a.asset_type === 'image' && a.preview_url);
  const videoAnchor = getSelectedVideoAnchor(p, d);
  const videoFrameSelectorHtml = isVidTab ? (
    imgListForVideo.length ? `
      <div class="vframe-bar">
        <span class="vframe-lbl ${videoAnchor ? 'is-locked' : ''}">
          ${videoAnchor ? `首帧 · 图 #${imgIdxMap[videoAnchor.asset_id]}` : '不绑主图'}
        </span>
        <div class="vframe-list">
          ${imgListForVideo.map(img => {
            const isSel = !!(videoAnchor && videoAnchor.asset_id === img.asset_id);
            return `
              <button type="button" class="vframe-chip ${isSel ? 'active' : ''}" title="以图 #${imgIdxMap[img.asset_id]} 为首帧" onclick="selectVideoSourceAsset('${p.product_id}', '${img.asset_id}', true)">
                <img src="${escapeHtml(img.preview_url)}" alt="图 #${imgIdxMap[img.asset_id]}" />
                <span>图 #${imgIdxMap[img.asset_id]}</span>
              </button>
            `;
          }).join('')}
          <button type="button" class="vframe-chip vframe-chip-text ${!d.videoUseFirstFrame ? 'active' : ''}" onclick="selectVideoSourceAsset('${p.product_id}', '', false)">不用主图</button>
        </div>
      </div>
    ` : `
      <div class="vframe-bar">
        <span class="vframe-lbl">暂无主图，直接生成视频</span>
      </div>
    `
  ) : '';
  const placeholderTxt = isVidTab
    ? (videoAnchor ? `输入视频运镜词` : '输入视频画面描述')
    : '输入生图提示词';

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

  const inspectorTab = ['listing', 'pricing', 'obs'].includes(d.inspectorTab) ? d.inspectorTab : 'listing';
  const compStatus = p.sourcing?.compliance_status || 'green';
  const compHits = p.sourcing?.compliance_hits || [];
  const compReason = p.sourcing?.compliance_reason || '无侵权及违禁词风险';
  const compCls = compStatus === 'red' ? 'is-red' : compStatus === 'yellow' ? 'is-yellow' : 'is-green';
  const compLabel = compStatus === 'red' ? '高危拦截 · 禁止上架' : compStatus === 'yellow' ? '合规提醒' : '合规通过 · 可上架';
  const compHitsHtml = compHits.length
    ? `<div class="hit-chip-list">${compHits.map(h => `<span class="hit-chip">${escapeHtml(h)}</span>`).join('')}</div>`
    : '';

  const locMap = p.localized_listings || {};
  const previewLocale = ['en', 'de', 'ja'].includes(d.previewLocale) ? d.previewLocale : 'en';
  const hasDe = !!locMap.de;
  const hasJa = !!locMap.ja;
  const curLocCopy = previewLocale !== 'en' ? locMap[previewLocale] : null;
  const isLocalizing = localizingPid === p.product_id;

  const storeUrl = p.shopify_storefront_url || `/store/products/${p.product_id}`;
  const storeLinkHtml = (p.status === 'published')
    ? `<a href="${escapeHtml(storeUrl)}" target="_blank" style="color:var(--accent-green);font-weight:600;">${p.publish_channel === 'shopify' ? '外部店铺 ↗' : '商城主页 ↗'}</a>`
    : ((p.status === 'draft' && p.shopify_admin_url)
      ? `<span style="color:var(--accent-blue);font-weight:600;">已存草稿</span>`
      : '<span style="color:var(--text-muted);">未上架</span>');

  const locBullets = curLocCopy ? (curLocCopy.bullet_points || []) : [];
  const locBulletsHtml = locBullets.map((b, i) => `
    <li class="bullet-item">
      <span class="bullet-idx tabular">${i + 1}</span>
      <span>${escapeHtml(b)}</span>
    </li>
  `).join('');

  const listingContentHtml = curLocCopy ? `
    <div>
      <div class="sub-lbl"><span>${previewLocale === 'de' ? '德语标题' : '日语标题'}</span><button type="button" class="link-btn" onclick="setPreviewLocale('${p.product_id}', 'en')">切回英语</button></div>
      <div style="font-size:13px;font-weight:600;color:var(--text);padding:8px 10px;border-radius:8px;background:var(--surface-sub);border:1px solid var(--border);">${escapeHtml(curLocCopy.title || '')}</div>
    </div>
    <div>
      <div class="sub-lbl"><span>五点卖点</span><span class="tabular">${locBullets.length} 条</span></div>
      <ul class="bullet-list">${locBulletsHtml}</ul>
    </div>
    <div>
      <div class="sub-lbl"><span>详情正文</span></div>
      <div class="desc-preview">${escapeHtml(htmlToPlainText(curLocCopy.description_html || ''))}</div>
    </div>
  ` : (previewLocale !== 'en' ? `
    <div style="padding:14px;border-radius:9px;border:1px dashed var(--border-strong);text-align:center;color:var(--text-secondary);font-size:12px;">
      暂无该语种文案
    </div>
  ` : `
    <div>
      <div class="sub-lbl"><span>英文标题</span></div>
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
      <div class="sub-lbl">
        <span>英文五点卖点</span>
        <span style="display:inline-flex;align-items:center;gap:8px;">
          <span class="tabular">${bulletItems.length} 条</span>
          <button type="button" class="link-btn" onclick="toggleBulletsEdit('${p.product_id}')">${d.editingBullets ? '取消' : '编辑卖点'}</button>
        </span>
      </div>
      ${d.editingBullets ? `
        <div style="display:flex;flex-direction:column;gap:8px;">
          <textarea id="bulletsEdit_${p.product_id}" class="bullets-textarea" placeholder="每行一条卖点" oninput="onBulletsDraftInput('${p.product_id}', this.value)">${escapeHtml(d.bulletsText || '')}</textarea>
          <div style="display:flex;justify-content:flex-end;gap:6px;">
            <button type="button" class="btn btn-ghost btn-sm" onclick="toggleBulletsEdit('${p.product_id}', false)">取消</button>
            <button type="button" class="btn btn-primary btn-sm" onclick="saveBullets('${p.product_id}')">保存</button>
          </div>
        </div>
      ` : (bulletsHtml ? `<ul class="bullet-list">${bulletsHtml}</ul>` : '<div style="font-size:12px;color:var(--text-muted);">暂无英文卖点</div>')}
    </div>
    ${targetAudience ? `<div><div class="sub-lbl"><span>目标客群</span></div><div style="font-size:12.5px;color:var(--text-soft);line-height:1.5;">${escapeHtml(targetAudience)}</div></div>` : ''}
    ${seoTagsHtml ? `<div><div class="sub-lbl"><span>搜索标签</span></div><div class="tag-list">${seoTagsHtml}</div></div>` : ''}
    ${descPlain ? `<div><div class="sub-lbl"><span>详情正文</span><button type="button" class="link-btn" onclick="openDescModal('${p.product_id}')">完整详情</button></div><div class="desc-preview">${escapeHtml(descPlain)}</div></div>` : ''}
  `);

  const listingBodyHtml = `
    <div class="compliance-box ${compCls}">
      <div class="compliance-head">
        <span style="display:inline-flex;align-items:center;gap:6px;"><span class="dot ${compDot}"></span>${compLabel}</span>
        ${compHits.length ? `<span class="tabular" style="color:var(--danger);">命中 ${compHits.length} 项</span>` : ''}
      </div>
      <div class="compliance-reason">${escapeHtml(compReason)}</div>
      ${compHitsHtml}
    </div>
    <div class="locale-box">
      <div class="locale-row">
        <div class="locale-pills">
          <button type="button" class="locale-pill ${previewLocale === 'en' ? 'active' : 'ready'}" onclick="setPreviewLocale('${p.product_id}', 'en')">英语</button>
          <button type="button" class="locale-pill ${previewLocale === 'de' ? 'active' : (hasDe ? 'ready' : '')}" onclick="setPreviewLocale('${p.product_id}', 'de')">德语 ${hasDe ? '✓' : '待生成'}</button>
          <button type="button" class="locale-pill ${previewLocale === 'ja' ? 'active' : (hasJa ? 'ready' : '')}" onclick="setPreviewLocale('${p.product_id}', 'ja')">日语 ${hasJa ? '✓' : '待生成'}</button>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" ${isLocalizing ? 'disabled' : ''} onclick="localizeProduct('${p.product_id}')">${isLocalizing ? '生成中...' : '生成德语 / 日语'}</button>
      </div>
    </div>
    ${listingContentHtml}
  `;

  const pricingDraft = getEffectivePricingDraft(p);
  const pricingBodyHtml = `
    <div class="pricing-grid">
      <div class="pricing-field">
        <label for="priceInput_sell_${p.product_id}">商城售价（美元）</label>
        <input id="priceInput_sell_${p.product_id}" class="input tabular" type="number" step="0.5" min="1" value="${pricingDraft.selling_price_usd}" oninput="onPricingInput('${p.product_id}', 'selling_price_usd', this.value)" />
      </div>
      <div class="pricing-field">
        <label for="priceInput_ship_${p.product_id}">物流运费（美元）</label>
        <input id="priceInput_ship_${p.product_id}" class="input tabular" type="number" step="0.5" min="0" value="${pricingDraft.shipping_cost_usd}" oninput="onPricingInput('${p.product_id}', 'shipping_cost_usd', this.value)" />
      </div>
      <div class="pricing-field">
        <label for="priceInput_pay_${p.product_id}">收单费率（%）</label>
        <input id="priceInput_pay_${p.product_id}" class="input tabular" type="number" step="0.1" min="0" value="${pricingDraft.payment_fee_pct}" oninput="onPricingInput('${p.product_id}', 'payment_fee_pct', this.value)" />
      </div>
      <div class="pricing-field">
        <label for="priceInput_ad_${p.product_id}">广告占比（%）</label>
        <input id="priceInput_ad_${p.product_id}" class="input tabular" type="number" step="1" min="0" max="80" value="${pricingDraft.ad_spend_pct}" oninput="onPricingInput('${p.product_id}', 'ad_spend_pct', this.value)" />
      </div>
    </div>
    <div id="profitPreview_${p.product_id}" class="profit-card">${renderProfitPreviewHtml(p, pricingDraft)}</div>
    <div style="display:flex;justify-content:flex-end;">
      <button type="button" class="btn btn-primary btn-sm" onclick="savePricing('${p.product_id}')">保存定价</button>
    </div>
  `;

  const evidences = p.sourcing?.market_evidences || [];
  const videoDec = p.sourcing?.video_decision;
  const reworks = p.rework_history || [];
  const researchLabel = p.sourcing?.research_mode === 'live_web'
    ? '全网搜索'
    : p.sourcing?.research_mode === 'url_scrape'
      ? '链接抓取'
      : '本地缓存';

  const wfMem = p.workflow_memory || {};
  const vb = wfMem.visual_brief || {};
  const briefRows = [
    vb.product_form ? ['核心造型', vb.product_form] : null,
    vb.materials ? ['主体材质', vb.materials] : null,
    vb.color_palette ? ['色系光线', vb.color_palette] : null,
    vb.scene_style ? ['场景氛围', vb.scene_style] : null,
    vb.motion_cue ? ['动态焦点', vb.motion_cue] : null,
  ].filter(Boolean);
  const handoffNotes = Array.isArray(wfMem.handoff_notes) ? wfMem.handoff_notes : [];
  const reviewConstraints = Array.isArray(wfMem.review_constraints) ? wfMem.review_constraints : [];
  const appliedRules = Array.isArray(wfMem.applied_store_rules) ? wfMem.applied_store_rules : [];
  const hasWfMemory = !!(
    briefRows.length ||
    handoffNotes.length ||
    reviewConstraints.length ||
    appliedRules.length ||
    wfMem.anchor_image_asset_id
  );
  const handoffNodeLabel = {
    sourcing: '选品大脑',
    creative: '图文母版',
    video: '短视频制作',
    rework: '打回返工',
    localize: '多语本地化',
  };
  const anchorImgNum = wfMem.anchor_image_asset_id ? imgIdxMap[wfMem.anchor_image_asset_id] : 0;

  const obsExtraHtml = `
    ${videoDec ? `
      <div class="meta-insight-card">
        <div class="sub-lbl" style="margin-bottom:0;">
          <span>短视频 ROI 决策</span>
          <span class="badge ${videoDec.action === 'generate' ? 'badge-published' : 'badge-neutral'} tabular">${videoDec.action === 'generate' ? `${escapeHtml(videoDec.size)} · ¥${Number(videoDec.estimated_cost_cny || 0).toFixed(2)}` : '已跳过'}</span>
        </div>
        <div style="font-size:12px;color:var(--text-secondary);line-height:1.45;">${escapeHtml(videoDec.reason || '')}</div>
      </div>
    ` : ''}
    ${hasWfMemory ? `
      <div class="meta-insight-card">
        <div class="sub-lbl" style="margin-bottom:0;">
          <span>工作流上下文交接链</span>
          <span class="badge badge-neutral tabular">${anchorImgNum ? `母版 图 #${anchorImgNum}` : (wfMem.anchor_image_asset_id ? '已锁锚点' : `${handoffNotes.length} 节点`)}</span>
        </div>
        ${briefRows.length ? `
          <div class="handoff-kv">
            ${briefRows.map(([k, v]) => `<div class="handoff-kv-item"><span>${k}</span><strong>${escapeHtml(v)}</strong></div>`).join('')}
          </div>
        ` : ''}
        ${appliedRules.length ? `
          <div style="font-size:11.5px;color:var(--text-secondary);line-height:1.45;">
            <strong style="color:var(--text);">店群记忆约束：</strong>${appliedRules.map(r => escapeHtml(r)).join('；')}
          </div>
        ` : ''}
        ${reviewConstraints.length ? `
          <div style="font-size:11.5px;color:var(--text-secondary);line-height:1.45;">
            <strong style="color:var(--text);">累计审稿要求：</strong>${reviewConstraints.map((c, ci) => `${ci + 1}. ${escapeHtml(c)}`).join(' · ')}
          </div>
        ` : ''}
        ${handoffNotes.length ? `
          <div class="handoff-timeline">
            ${handoffNotes.map(n => `
              <div class="handoff-step">
                <div class="handoff-step-head">
                  <span>${handoffNodeLabel[n.node] || escapeHtml(n.node || '节点')}</span>
                  <span class="tabular" style="font-weight:400;color:var(--text-muted);font-size:11px;">${escapeHtml((n.created_at || '').slice(11, 19) || n.created_at || '')}</span>
                </div>
                <div class="handoff-step-summary">${escapeHtml(n.summary || '')}</div>
              </div>
            `).join('')}
          </div>
        ` : ''}
      </div>
    ` : ''}
    ${evidences.length ? `
      <div class="meta-insight-card">
        <div class="sub-lbl" style="margin-bottom:0;">
          <span>市场调研依据</span>
          <span class="tabular">${researchLabel} · ${evidences.length} 条</span>
        </div>
        <div class="evidence-links">
          ${evidences.map(ev => `<a class="evidence-link" href="${escapeHtml(ev.url)}" target="_blank" rel="noopener">${escapeHtml(ev.title || ev.url)} ↗</a>`).join('')}
        </div>
      </div>
    ` : ''}
    ${reworks.length ? `
      <div class="meta-insight-card">
        <div class="sub-lbl" style="margin-bottom:0;">
          <span>打回返工历史</span>
          <span class="tabular">共 ${reworks.length} 轮</span>
        </div>
        ${reworks.slice().reverse().map(rw => {
          const rwTargetCn = { copy: '文案', image: '主图', video: '视频' };
          const rwTargetsTxt = (rw.routed_targets || []).map(t => rwTargetCn[t] || t).join(' / ');
          return `
            <div class="rework-history-item">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
                <strong class="tabular">第 ${rw.round_no} 轮 · ${escapeHtml(rwTargetsTxt)}</strong>
                <span class="badge ${rw.status === 'completed' ? 'badge-published' : rw.status === 'failed' ? 'badge-failed' : 'badge-draft'}">${rw.status === 'completed' ? '已完成' : rw.status === 'failed' ? '失败' : '返工中'}</span>
              </div>
              ${rw.feedback_text ? `<div style="color:var(--text);">${escapeHtml(rw.feedback_text)}</div>` : ''}
              ${rw.routing_reason ? `<div style="font-size:11px;color:var(--text-secondary);">${escapeHtml(rw.routing_reason)}</div>` : ''}
              ${rw.reference_image_url ? `
                <div style="display:flex;align-items:center;gap:8px;margin-top:2px;">
                  <img src="${escapeHtml(rw.reference_image_url)}" style="width:42px;height:42px;border-radius:6px;object-fit:cover;cursor:zoom-in;border:1px solid var(--border);" onclick="openLightbox('${escapeHtml(rw.reference_image_url)}')" alt="参考图" />
                  <span style="font-size:11px;color:var(--text-secondary);">参考图</span>
                </div>
              ` : ''}
            </div>
          `;
        }).join('')}
      </div>
    ` : ''}
  `;

  const obsBodyHtml = `
    <div class="obs-summary-bar tabular">
      <span>累计费用 <strong>${formatMoney(p.total_cost_usd, 3)}</strong></span>
      <span>总耗时 <strong>${formatDuration(grandTotalMs)}</strong></span>
    </div>
    <table class="table">
      <thead><tr><th>环节</th><th>模型</th><th>总耗时</th><th>总费用</th><th></th></tr></thead>
      <tbody>${aggRowsHtml || '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">暂无记录</td></tr>'}</tbody>
    </table>
    ${obsExtraHtml}
  `;

  const isReworking = p.status === 'reworking' || activeJobs.some(j => j.product_id === p.product_id && j.job_type === 'rework' && (j.status === 'queued' || j.status === 'running'));
  const actionButtonsHtml = (p.status === 'published')
    ? `
      <button class="btn btn-secondary btn-sm" onclick="rejectProduct('${p.product_id}')">淘汰</button>
      <button class="btn btn-danger-ghost btn-sm" onclick="deleteProduct('${p.product_id}')">删除</button>
      <button class="btn btn-secondary btn-sm" onclick="unpublishProduct('${p.product_id}')">下架</button>
      <a class="btn btn-shopify btn-sm" href="${escapeHtml(storeUrl)}" target="_blank">查看商城页 ↗</a>
    `
    : `
      <button class="btn btn-secondary btn-sm" ${isReworking ? 'disabled' : ''} onclick="rejectProduct('${p.product_id}')">淘汰</button>
      <button class="btn btn-danger-ghost btn-sm" onclick="deleteProduct('${p.product_id}')">删除</button>
      <button type="button" class="btn btn-secondary btn-sm" ${isReworking ? 'disabled' : ''} onclick="openReworkModal('${p.product_id}')">打回返工</button>
      <button class="btn btn-ghost btn-sm" ${isReworking ? 'disabled' : ''} onclick="publishProduct('${p.product_id}', true, 'shopify')">同步外部店</button>
      <button class="btn btn-shopify-soft btn-sm" ${isReworking ? 'disabled' : ''} onclick="publishProduct('${p.product_id}', false, 'self_hosted')">存草稿</button>
      <button class="btn btn-shopify btn-sm" ${isReworking ? 'disabled' : ''} onclick="publishProduct('${p.product_id}', true, 'self_hosted')">上架商城</button>
    `;

  const effPrice = p.effective_selling_price_usd || p.sourcing?.suggested_price_usd || 0;
  const netMarginPct = p.profit_metrics?.net_margin_pct ?? p.sourcing?.estimated_margin_pct ?? 0;

  pane.innerHTML = `
    <div class="detail-top">
      <div class="detail-top-row">
        <div class="detail-title">
          <span class="detail-title-txt" title="${escapeHtml(p.raw_title)}">${escapeHtml(p.raw_title)}</span>
          <span class="badge ${meta.cls}"><span class="badge-dot"></span>${meta.label}</span>
          <span class="badge badge-neutral tabular">${p.sourcing?.score ?? 0} 分</span>
        </div>
        <div class="action-bar">${actionButtonsHtml}</div>
      </div>
      <div class="detail-meta-strip tabular">
        <span>采购 <strong>${formatMoney(p.sourcing?.estimated_cost_usd || 0, 2)}</strong> → 售价 <strong>${formatMoney(effPrice, 2)}</strong>（净利 <strong style="color:${netMarginPct >= 0 ? 'var(--accent-green)' : 'var(--danger)'};">${netMarginPct}%</strong>）</span>
        <span class="meta-sep">|</span>
        <span title="${escapeHtml(compReason)}" style="display:inline-flex;align-items:center;gap:5px;">
          <span class="dot ${compDot}"></span>${compText}
        </span>
        <span class="meta-sep">|</span>
        <span>${storeLinkHtml}</span>
      </div>
      ${(() => {
        const activePendingVideos = (p.pending_video_tasks || []).filter(t => t.status !== 'completed' && t.status !== 'failed');
        const hasRecoverableVideo = activePendingVideos.length > 0 || (p.human_error_message || '').includes('task_id=');
        const syncBtnHtml = hasRecoverableVideo
          ? `<button type="button" class="btn btn-secondary btn-sm" onclick="syncPendingVideoTasks('${p.product_id}')">同步云端视频</button>`
          : '';
        if (p.human_error_message) {
          return `<div class="error-box error-box-row" style="margin:8px 0 0;"><span class="error-box-msg">${escapeHtml(p.human_error_message)}</span>${syncBtnHtml}</div>`;
        }
        if (activePendingVideos.length) {
          const latest = activePendingVideos[activePendingVideos.length - 1];
          const pctTxt = Number(latest.progress || 0) > 0 ? ` ${latest.progress}%` : '';
          return `<div class="pending-video-box"><span class="error-box-msg">云端视频处理中（${escapeHtml(latest.task_id)}${pctTxt}）</span>${syncBtnHtml}</div>`;
        }
        return '';
      })()}
    </div>

    <div class="workbench-split">
      <div class="wb-left">
        <div id="composerCard_${p.product_id}" class="composer-card spot-card${(hasRunningRedraw || hasRunningVideo || isReworking) ? ' is-busy' : ''}">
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
            placeholder="${isVidTab ? placeholderTxt : '输入生图提示词'}"
            oninput="onComposerInput('${p.product_id}', this)"
            onkeydown="onComposerKey(event, '${p.product_id}')"
          >${escapeHtml(promptVal)}</textarea>
          ${videoFrameSelectorHtml}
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
                <input id="composerRefFile_${p.product_id}" type="file" accept="image/png,image/jpeg,image/webp" style="display:none;" onchange="onRefFileChange(this, 'composer', '${p.product_id}')" />
                <button type="button" class="btn btn-ghost btn-sm" title="上传参考图" onclick="document.getElementById('composerRefFile_${p.product_id}').click()">参考图</button>
                ${d.refImageUrl ? `
                  <span class="composer-ref-chip">
                    <img src="${escapeHtml(d.refImageUrl)}" onclick="openLightbox('${escapeHtml(d.refImageUrl)}')" alt="参考图" />
                    <span>参考图</span>
                    <button type="button" class="composer-ref-clear" title="移除" onclick="clearComposerRef('${p.product_id}')">×</button>
                  </span>
                ` : ''}
              ` : `
                <select class="mini-select" onchange="updateComposerOpt('${p.product_id}', 'videoRatio', this.value)">
                  <option value="adaptive" ${d.videoRatio === 'adaptive' ? 'selected' : ''}>跟随首帧</option>
                  <option value="16:9" ${d.videoRatio === '16:9' ? 'selected' : ''}>16:9 横屏</option>
                  <option value="9:16" ${d.videoRatio === '9:16' ? 'selected' : ''}>9:16 竖屏</option>
                  <option value="1:1" ${d.videoRatio === '1:1' ? 'selected' : ''}>1:1 方形</option>
                  <option value="4:3" ${d.videoRatio === '4:3' ? 'selected' : ''}>4:3</option>
                  <option value="3:4" ${d.videoRatio === '3:4' ? 'selected' : ''}>3:4</option>
                </select>
                <select class="mini-select" onchange="updateComposerOpt('${p.product_id}', 'videoSize', this.value)">
                  <option value="768P" ${d.videoSize === '768P' ? 'selected' : ''}>标清 ¥0.09</option>
                  <option value="2K" ${d.videoSize === '2K' ? 'selected' : ''}>超清 ¥0.22</option>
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
            <button type="button" class="seg-tab ${inspectorTab === 'listing' ? 'active' : ''}" onclick="setInspectorTab('${p.product_id}', 'listing')">文案与多语</button>
            <button type="button" class="seg-tab ${inspectorTab === 'pricing' ? 'active' : ''}" onclick="setInspectorTab('${p.product_id}', 'pricing')">定价与利润</button>
            <button type="button" class="seg-tab ${inspectorTab === 'obs' ? 'active' : ''}" onclick="setInspectorTab('${p.product_id}', 'obs')">执行观测</button>
          </div>
        </div>
        <div class="inspector-body">${inspectorTab === 'obs' ? obsBodyHtml : (inspectorTab === 'pricing' ? pricingBodyHtml : listingBodyHtml)}</div>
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
          const doneMsg = j.job_type === 'autopilot'
            ? 'AI 全自动选品已完成，可前往验收'
            : j.job_type === 'rework'
              ? '定向返工已完成，商品已回到待审核'
              : j.job_type === 'video'
                ? '视频已生成'
                : j.job_type === 'redraw'
                  ? '图片已生成'
                  : '生成完成';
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
    if (currentPage === 'create') renderAutopilotStage();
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

const LOCALE_NAME_CN = { en: '英语', de: '德语', ja: '日语' };
const CURRENCY_NAME_CN = { USD: '美元', EUR: '欧元', JPY: '日元', CNY: '人民币' };

function renderOrdersPage() {
  const kpiWrap = document.getElementById('ordersKpiStrip');
  const tableWrap = document.getElementById('ordersTableWrap');
  const cntEl = document.getElementById('ordersTableCount');
  if (!kpiWrap || !tableWrap) return;

  const m = metricsData || {};
  const ordCnt = Number(m.orders_count ?? allOrders.length);
  const revUsd = Number(m.total_revenue_usd ?? allOrders.reduce((s, o) => s + Number(o.total_usd || 0), 0));
  const aiCostUsd = Number(m.total_cost_usd ?? 0);
  const roi = aiCostUsd > 0 ? (revUsd / aiCostUsd).toFixed(1) + 'x' : '--';

  kpiWrap.innerHTML = [
    { label: '累计订单', val: `${ordCnt} 单` },
    { label: '商城总营收', val: formatMoney(revUsd, 2) },
    { label: 'AI 制作成本', val: formatMoney(aiCostUsd, 2) },
    { label: '投入回报 ROI', val: roi },
  ].map((c, idx) => `
    <div class="card kpi-cell spot-card stagger-in" style="--i:${idx};">
      <div class="kpi-label">${c.label}</div>
      <div class="kpi-value tabular">${c.val}</div>
    </div>
  `).join('');

  if (cntEl) cntEl.textContent = `共 ${allOrders.length} 笔`;
  if (!allOrders.length) {
    tableWrap.innerHTML = `
      <div class="empty-center" style="min-height:180px;">
        <span>暂无订单</span>
        <a href="/store" target="_blank" class="btn btn-shopify btn-sm">前往自研商城 ↗</a>
      </div>
    `;
    return;
  }

  tableWrap.innerHTML = `
    <div class="table-wrap">
      <table class="table">
        <thead>
          <tr>
            <th>订单</th>
            <th>商品</th>
            <th>客户</th>
            <th>金额</th>
            <th>下单时间</th>
            <th>状态</th>
            <th style="text-align:right;">操作</th>
          </tr>
        </thead>
        <tbody>
          ${allOrders.map(o => {
            const locTxt = LOCALE_NAME_CN[String(o.locale || 'en').toLowerCase()] || '英语';
            const currTxt = CURRENCY_NAME_CN[String(o.currency || 'USD').toUpperCase()] || '美元';
            return `
            <tr onclick="openOrderModal('${escapeHtml(o.order_id)}')">
              <td style="white-space:nowrap;">
                <div class="tabular"><strong>${escapeHtml(o.order_id)}</strong></div>
                <div class="prod-id tabular">${locTxt} · ${currTxt}</div>
              </td>
              <td>
                <div class="prod-name" title="${escapeHtml(o.product_title)}">${escapeHtml(o.product_title)}</div>
                <div class="prod-id tabular">${escapeHtml(o.product_id)} · ${Number(o.quantity || 1)} 件</div>
              </td>
              <td>
                <div>${escapeHtml(o.customer_name)}</div>
                <div class="cell-sub-ellipsis" title="${escapeHtml(o.shipping_country)} · ${escapeHtml(o.customer_email)}">${escapeHtml(o.shipping_country)} · ${escapeHtml(o.customer_email)}</div>
              </td>
              <td class="tabular" style="white-space:nowrap;"><strong>${formatMoney(o.total_usd || 0, 2)}</strong></td>
              <td class="tabular" style="color:var(--text-secondary);white-space:nowrap;">${formatShortTime(o.created_at)}</td>
              <td style="white-space:nowrap;"><span class="badge badge-published"><span class="badge-dot"></span>已支付</span></td>
              <td style="text-align:right;white-space:nowrap;">
                <button type="button" class="btn btn-secondary btn-sm" onclick="event.stopPropagation(); openOrderModal('${escapeHtml(o.order_id)}')">详情</button>
              </td>
            </tr>
          `;
          }).join('')}
        </tbody>
      </table>
    </div>
  `;
}

function openOrderModal(orderId) {
  const o = allOrders.find(x => x.order_id === orderId);
  if (!o) return;
  activeStageModal = null;

  const prod = allProducts.find(x => x.product_id === o.product_id);
  const inv = (erpData && Array.isArray(erpData.inventory))
    ? erpData.inventory.find(x => x.product_id === o.product_id)
    : null;
  const emp = (inv && erpData && Array.isArray(erpData.employees))
    ? erpData.employees.find(e => e.emp_id === inv.owner_id)
    : null;
  const entries = (erpData && erpData.finance && Array.isArray(erpData.finance.entries))
    ? erpData.finance.entries.filter(e => e.ref_id === o.order_id)
    : [];

  let orderNetUsd = 0;
  if (entries.length) {
    const finMap = {};
    entries.forEach(e => { finMap[e.category] = Number(e.amount_usd || 0); });
    orderNetUsd = (finMap.revenue || Number(o.total_usd || 0))
      - (finMap.cogs || 0)
      - (finMap.shipping || 0)
      - (finMap.payment_fee || 0);
  } else {
    const qty = Math.max(1, Number(o.quantity || 1));
    const unitCost = Number(prod?.sourcing?.estimated_cost_usd || 8.0);
    const ship = Number(prod?.pricing?.shipping_cost_usd ?? 4.5);
    const payFee = Number(o.total_usd || 0) * Number(prod?.pricing?.payment_fee_pct ?? 2.9) / 100 + Number(prod?.pricing?.payment_fixed_usd ?? 0.3);
    orderNetUsd = Number(o.total_usd || 0) - unitCost * qty - ship * qty - payFee;
  }
  const commPct = Number(emp?.commission_pct || 0);
  const commUsd = Math.max(0, orderNetUsd) * commPct / 100;
  const locTxt = LOCALE_NAME_CN[String(o.locale || 'en').toLowerCase()] || '英语';
  const currTxt = CURRENCY_NAME_CN[String(o.currency || 'USD').toUpperCase()] || '美元';

  document.getElementById('stageModalTitle').textContent = `订单详情 · ${o.order_id}`;
  const kpiEl = document.getElementById('stageModalKpis');
  kpiEl.style.display = 'grid';
  kpiEl.innerHTML = `
    <div class="modal-kpi"><div class="modal-kpi-lbl">订单实付</div><div class="modal-kpi-val tabular">${formatMoney(o.total_usd || 0, 2)}</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">购买数量</div><div class="modal-kpi-val tabular">${Number(o.quantity || 1)} 件</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">本单净利</div><div class="modal-kpi-val tabular" style="color:${orderNetUsd >= 0 ? 'var(--accent-green)' : 'var(--danger)'};">${formatMoney(orderNetUsd, 2)}</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">${emp ? escapeHtml(emp.name) + '提成' : '归属提成'}</div><div class="modal-kpi-val tabular">${formatMoney(commUsd, 2)}</div></div>
  `;

  const ledgerRows = entries.map(e => `
    <tr>
      <td><span class="badge ${e.direction === 'in' ? 'badge-published' : 'badge-neutral'}">${escapeHtml(e.category_label || e.category)}</span></td>
      <td class="tabular" style="font-weight:700;color:${e.direction === 'in' ? 'var(--accent-green)' : 'var(--text)'};">${e.direction === 'in' ? '+' : '-'}${formatMoney(e.amount_usd || 0, 2)}</td>
      <td style="color:var(--text-secondary);">${escapeHtml(e.memo)}</td>
    </tr>
  `).join('');

  document.getElementById('stageModalBody').innerHTML = `
    <div class="desc-modal-body" style="padding:12px 18px 14px;display:flex;flex-direction:column;gap:10px;">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px 14px;padding:8px 12px;border-radius:9px;background:var(--surface-sub);border:1px solid var(--border);font-size:12px;">
        <div><span style="color:var(--text-secondary);">商品：</span><strong>${escapeHtml(o.product_title)}</strong></div>
        <div><span style="color:var(--text-secondary);">SKU 与仓库：</span><span class="tabular">${escapeHtml(inv?.sku || o.product_id)} · ${escapeHtml(inv?.warehouse || '深圳总仓')}</span></div>
        <div><span style="color:var(--text-secondary);">客户：</span>${escapeHtml(o.customer_name)}（${escapeHtml(o.customer_email)}）</div>
        <div><span style="color:var(--text-secondary);">国家与站点：</span>${escapeHtml(o.shipping_country)} · ${locTxt} / ${currTxt}</div>
        <div><span style="color:var(--text-secondary);">下单时间：</span><span class="tabular">${escapeHtml(o.created_at || '--')}</span></div>
        <div><span style="color:var(--text-secondary);">负责人：</span>${emp ? `${escapeHtml(emp.name)}（${escapeHtml(emp.department)} · ${commPct}%）` : '未分配'}</div>
      </div>

      <div>
        <h4 style="margin:0 0 6px;">财务拆账明细</h4>
        <div class="table-wrap">
          <table class="table order-modal-table">
            <thead><tr><th>科目</th><th>金额</th><th>说明</th></tr></thead>
            <tbody>${ledgerRows || '<tr><td colspan="3" style="text-align:center;color:var(--text-muted);">暂无财务分录</td></tr>'}</tbody>
          </table>
        </div>
      </div>

      <div style="display:flex;justify-content:flex-end;gap:8px;padding-top:8px;border-top:1px solid var(--border-subtle);">
        <button type="button" class="btn btn-secondary btn-sm" onclick="closeStageModal(); goPage('erp');">去 ERP 核对</button>
        <button type="button" class="btn btn-secondary btn-sm" onclick="closeStageModal(); goPage('review', {filter:'all', productId:'${escapeHtml(o.product_id)}'});">查看商品</button>
        <a class="btn btn-shopify btn-sm" href="/store/products/${encodeURIComponent(o.product_id)}" target="_blank">打开商城页 ↗</a>
      </div>
    </div>
  `;
  document.getElementById('stageModal').classList.add('open');
}

function setErpTab(tab) {
  erpTab = ['supply', 'finance', 'hr'].includes(tab) ? tab : 'supply';
  renderErpPage();
}

function setErpRole(role) {
  erpRole = ['admin', 'ops', 'supply_chain', 'finance'].includes(role) ? role : 'admin';
  renderErpPage();
  const roleNames = { admin: '管理员', ops: '运营视角', supply_chain: '供应链视角', finance: '财务视角' };
  showToast(`已切换为「${roleNames[erpRole] || erpRole}」`, 'info');
}

function setErpFinFilter(cat) {
  erpFinFilter = cat || 'all';
  renderErpPage();
}

function renderErpPage() {
  const ctrl = document.getElementById('erpHeaderControls');
  const stage = document.getElementById('erpStage');
  if (!ctrl || !stage) return;

  const roles = [
    ['admin', '管理员'],
    ['ops', '运营'],
    ['supply_chain', '供应链'],
    ['finance', '财务'],
  ];
  const tabs = [
    ['supply', '供应链与库存'],
    ['finance', '财务流水与盈亏'],
    ['hr', '团队与绩效'],
  ];
  ctrl.innerHTML = `
    <div class="erp-role-pill">
      <span>当前视角</span>
      <div class="seg-mini">
        ${roles.map(([id, lbl]) => `<button type="button" class="seg-mini-btn ${erpRole === id ? 'active' : ''}" onclick="setErpRole('${id}')">${lbl}</button>`).join('')}
      </div>
    </div>
    <div class="seg-tabs">
      ${tabs.map(([id, lbl]) => `<button type="button" class="seg-tab ${erpTab === id ? 'active' : ''}" onclick="setErpTab('${id}')">${lbl}</button>`).join('')}
    </div>
  `;

  if (!erpData) {
    stage.innerHTML = `<div class="empty-center">加载中...</div>`;
    return;
  }

  const invList = erpData.inventory || [];
  const poList = erpData.purchase_orders || [];
  const fin = erpData.finance || {};
  const empList = erpData.employees || [];

  if (erpTab === 'supply') {
    const kpis = [
      { label: '在管 SKU 数', val: `${erpData.sku_count || invList.length}` },
      { label: '可用库存', val: `${erpData.total_stock_units || 0} 件` },
      { label: '低库存预警', val: `${erpData.low_stock_count || 0} 项` },
      { label: '待入库采购单', val: `${erpData.pending_po_count || 0} 单` },
    ];
    const poRowsHtml = poList.map(po => {
      const isPending = po.status === 'pending';
      const triggerTag = po.trigger_type === 'auto_low_stock'
        ? `<span class="badge badge-pending">低库存触发</span>`
        : `<span class="badge badge-neutral">人工补货</span>`;
      const statusBadge = isPending
        ? `<span class="badge badge-draft"><span class="badge-dot"></span>待入库</span>`
        : `<span class="badge badge-published"><span class="badge-dot"></span>已入库</span>`;
      return `
        <tr>
          <td class="tabular"><strong>${escapeHtml(po.po_id)}</strong></td>
          <td>
            <div class="prod-name" title="${escapeHtml(po.product_title)}">${escapeHtml(po.product_title)}</div>
            <div class="prod-id tabular">${escapeHtml(po.sku)} · ${escapeHtml(po.supplier_name)}</div>
          </td>
          <td>${triggerTag}</td>
          <td class="tabular"><strong>+${Number(po.qty || 0)} 件</strong></td>
          <td class="tabular">${formatMoney(po.total_cost_usd || 0, 2)}</td>
          <td>${statusBadge}</td>
          <td class="tabular" style="color:var(--text-secondary);">${isPending ? escapeHtml(po.created_by) : `${escapeHtml(po.received_by)} · ${formatShortTime(po.received_at)}`}</td>
          <td style="text-align:right;">
            ${isPending
              ? `<button type="button" class="btn btn-shopify btn-sm" onclick="receiveErpPo('${escapeHtml(po.po_id)}')">确认入库</button>`
              : `<span style="font-size:11.5px;color:var(--text-muted);">已入账</span>`}
          </td>
        </tr>
      `;
    }).join('');

    const invRowsHtml = invList.map(item => {
      const stockCls = item.is_out_of_stock ? 'badge-failed' : (item.is_low_stock ? 'badge-pending' : 'badge-published');
      const stockTxt = item.is_out_of_stock ? '售罄 0' : (item.is_low_stock ? `预警 ${item.stock_qty} 件` : `正常 ${item.stock_qty} 件`);
      const ownerOpts = empList.map(e => `<option value="${escapeHtml(e.emp_id)}" ${e.emp_id === item.owner_id ? 'selected' : ''}>${escapeHtml(e.name)} (${escapeHtml(e.department)})</option>`).join('');
      return `
        <tr>
          <td class="tabular"><strong>${escapeHtml(item.sku)}</strong></td>
          <td>
            <div class="prod-name" title="${escapeHtml(item.raw_title)}" style="cursor:pointer;" onclick="goPage('review', {filter:'all', productId:'${escapeHtml(item.product_id)}'})">${escapeHtml(item.raw_title)}</div>
            <div class="prod-id tabular">${escapeHtml(item.warehouse)} · 安全线 ${item.safety_stock} 件</div>
          </td>
          <td>
            <select class="owner-select" onchange="updateErpOwner('${escapeHtml(item.product_id)}', this.value)">${ownerOpts}</select>
          </td>
          <td><span class="badge ${stockCls} tabular"><span class="badge-dot"></span>${stockTxt}</span></td>
          <td class="tabular">${formatMoney(item.unit_cost_usd || 0, 2)}</td>
          <td style="text-align:right;">
            <button type="button" class="btn btn-secondary btn-sm" onclick="createErpPo('${escapeHtml(item.product_id)}', 20)">+20 补货</button>
          </td>
        </tr>
      `;
    }).join('');

    stage.innerHTML = `
      <div class="kpi-strip kpi-strip-4">
        ${kpis.map((c, idx) => `
          <div class="card kpi-cell spot-card stagger-in" style="--i:${idx};">
            <div class="kpi-label">${c.label}</div>
            <div class="kpi-value tabular">${c.val}</div>
          </div>
        `).join('')}
      </div>
      <div class="card">
        <div class="card-head">
          <h2>采购补货单</h2>
          <span class="tabular" style="font-size:12px;color:var(--text-secondary);">共 ${poList.length} 单</span>
        </div>
        <div class="table-wrap">
          <table class="table">
            <thead><tr><th>采购单号</th><th>SKU 与供应商</th><th>触发方式</th><th>补货量</th><th>采购总额</th><th>状态</th><th>经办与时间</th><th style="text-align:right;">操作</th></tr></thead>
            <tbody>${poRowsHtml || '<tr><td colspan="8" style="text-align:center;color:var(--text-muted);">暂无采购单</td></tr>'}</tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <div class="card-head">
          <h2>SKU 库存台账</h2>
          <span class="tabular" style="font-size:12px;color:var(--text-secondary);">共 ${invList.length} 个 SKU</span>
        </div>
        <div class="table-wrap">
          <table class="table">
            <thead><tr><th>SKU 编码</th><th>商品与仓库</th><th>负责人</th><th>实时库存</th><th>采购单价</th><th style="text-align:right;">操作</th></tr></thead>
            <tbody>${invRowsHtml || '<tr><td colspan="6" style="text-align:center;color:var(--text-muted);">暂无库存记录</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    `;
    return;
  }

  if (erpTab === 'finance') {
    const kpis = [
      { label: '销售总收入', val: formatMoney(fin.revenue_usd || 0, 2) },
      { label: '经营净利润', val: formatMoney(fin.operating_net_profit_usd || 0, 2) },
      { label: '采购现金支出', val: formatMoney(fin.procurement_cash_usd || 0, 2) },
      { label: 'AI 制作投入', val: formatMoney(fin.ai_cost_usd || 0, 2) },
    ];
    const entries = (fin.entries || []).filter(e => erpFinFilter === 'all' || e.category === erpFinFilter);
    const finTabs = [
      ['all', '全部'],
      ['revenue', '销售收入'],
      ['cogs', '已售成本'],
      ['shipping', '物流'],
      ['payment_fee', '收单费'],
      ['procurement', '采购支出'],
    ];

    stage.innerHTML = `
      <div class="kpi-strip kpi-strip-4">
        ${kpis.map((c, idx) => `
          <div class="card kpi-cell spot-card stagger-in" style="--i:${idx};">
            <div class="kpi-label">${c.label}</div>
            <div class="kpi-value tabular">${c.val}</div>
          </div>
        `).join('')}
      </div>
      <div class="pnl-formula-bar tabular">
        <div>
          收入 <strong>${formatMoney(fin.revenue_usd || 0, 2)}</strong>
          − 已售成本 <strong>${formatMoney(fin.cogs_usd || 0, 2)}</strong>
          − 物流 <strong>${formatMoney(fin.shipping_usd || 0, 2)}</strong>
          − 收单费 <strong>${formatMoney(fin.payment_fee_usd || 0, 2)}</strong>
          − AI 费 <strong>${formatMoney(fin.ai_cost_usd || 0, 2)}</strong>
          = 经营净利 <strong style="color:${Number(fin.operating_net_profit_usd || 0) >= 0 ? 'var(--accent-green)' : 'var(--danger)'};">${formatMoney(fin.operating_net_profit_usd || 0, 2)}</strong>
        </div>
      </div>
      <div class="card">
        <div class="card-head">
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
            <h2>财务流水</h2>
            <div class="seg-mini">
              ${finTabs.map(([id, lbl]) => `<button type="button" class="seg-mini-btn ${erpFinFilter === id ? 'active' : ''}" onclick="setErpFinFilter('${id}')">${lbl}</button>`).join('')}
            </div>
          </div>
          <button type="button" class="btn btn-primary btn-sm" onclick="exportErpFinanceCsv()">导出对账单</button>
        </div>
        <div class="table-wrap">
          <table class="table">
            <thead><tr><th>流水号</th><th>记账时间</th><th>科目</th><th>业务单据</th><th>收支金额</th><th>备注</th></tr></thead>
            <tbody>
              ${entries.map(e => `
                <tr>
                  <td class="tabular">${escapeHtml(e.entry_id)}</td>
                  <td class="tabular" style="color:var(--text-secondary);">${formatShortTime(e.created_at)}</td>
                  <td><span class="badge ${e.direction === 'in' ? 'badge-published' : (e.category === 'procurement' ? 'badge-draft' : 'badge-neutral')}">${escapeHtml(e.category_label)}</span></td>
                  <td class="tabular">${escapeHtml(e.ref_id)}</td>
                  <td class="tabular" style="font-weight:700;color:${e.direction === 'in' ? 'var(--accent-green)' : 'var(--text)'};">${e.direction === 'in' ? '+' : '-'}${formatMoney(e.amount_usd || 0, 2)}</td>
                  <td style="color:var(--text-secondary);">${escapeHtml(e.memo)}</td>
                </tr>
              `).join('') || '<tr><td colspan="6" style="text-align:center;color:var(--text-muted);">暂无流水记录</td></tr>'}
            </tbody>
          </table>
        </div>
      </div>
    `;
    return;
  }

  const totalComm = empList.reduce((s, e) => s + Number(e.estimated_commission_usd || 0), 0);
  stage.innerHTML = `
    <div class="card hr-add-bar">
      <strong style="font-size:12.5px;">新增成员</strong>
      <input id="hrNewName" class="input" style="width:140px;" type="text" placeholder="姓名" />
      <input id="hrNewDept" class="input" style="width:130px;" type="text" value="运营部" placeholder="部门" />
      <select id="hrNewRole" class="select" style="width:130px;">
        <option value="ops" selected>运营</option>
        <option value="supply_chain">供应链</option>
        <option value="finance">财务</option>
      </select>
      <input id="hrNewPct" class="input tabular" style="width:110px;" type="number" step="0.5" min="0" max="50" value="6" title="提成比例" />
      <button type="button" class="btn btn-primary btn-sm" onclick="createErpEmployee()">添加</button>
      <span class="tabular" style="margin-left:auto;font-size:12px;color:var(--text-secondary);">团队累计提成：<strong style="color:var(--accent-green);">${formatMoney(totalComm, 2)}</strong></span>
    </div>
    <div class="card">
      <div class="card-head">
        <h2>团队绩效</h2>
        <span class="tabular" style="font-size:12px;color:var(--text-secondary);">共 ${empList.length} 人</span>
      </div>
      <div class="table-wrap">
        <table class="table">
          <thead><tr><th>成员</th><th>角色权限</th><th>负责 SKU</th><th>出单数</th><th>贡献营收</th><th>贡献净利</th><th>预估提成</th></tr></thead>
          <tbody>
            ${empList.map(e => `
              <tr>
                <td>
                  <strong>${escapeHtml(e.name)}</strong>
                  <div class="prod-id tabular">${escapeHtml(e.emp_id)} · ${escapeHtml(e.department)}</div>
                </td>
                <td><span class="badge badge-neutral">${escapeHtml(e.role_label)}</span></td>
                <td class="tabular">${Number(e.sku_count || 0)}</td>
                <td class="tabular">${Number(e.orders_count || 0)} 单</td>
                <td class="tabular">${formatMoney(e.revenue_usd || 0, 2)}</td>
                <td class="tabular">${formatMoney(e.net_profit_usd || 0, 2)}</td>
                <td>
                  <div class="tabular" style="font-weight:700;color:var(--accent-green);">${formatMoney(e.estimated_commission_usd || 0, 2)}</div>
                  <div class="prod-id tabular">提成 ${Number(e.commission_pct || 0)}%</div>
                </td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function renderSystemPage(animate = false) {
  if (!sysStatus) return;
  const st = sysStatus;
  const wf = st.workflow || activeWorkflowMeta || {};
  const items = [
    { name: '大脑模型', ok: st.llm.ready, val: st.llm.model, icon: ICON_CPU },
    { name: '生图模型', ok: st.image.ready, val: st.image.model, icon: ICON_IMAGE },
    { name: '视频模型', ok: st.video.ready, val: st.video.model, icon: ICON_VIDEO },
    { name: '自研商城', ok: true, val: '本地商城（运行中）', icon: ICON_STORE },
    { name: '工作流引擎', ok: true, val: `流程引擎（${wf.node_count || 0} 节点）`, icon: ICON_CPU },
  ];
  const liveCount = items.filter(x => x.ok).length;
  const heroEl = document.getElementById('sysHero');
  if (heroEl) {
    const offline = !!st.offline_demo;
    const modeTxt = offline ? '离线演示' : (st.mock_mode ? '模拟运行' : '自动连接');
    heroEl.innerHTML = `
      <div class="card sys-hero spot-card${animate ? ' stagger-in' : ''}" style="--i:0;">
        <div class="sys-hero-left">
          <span class="${liveCount > 0 && !offline ? 'pulse-dot' : 'dot dot-mock'}"></span>
          <span class="tabular">已连接引擎 ${liveCount} / ${items.length}</span>
          <span class="badge badge-neutral">${modeTxt}</span>
        </div>
        <div class="sys-hero-actions">
          <button id="offlineDemoToggle" type="button" class="btn ${offline ? 'btn-shopify' : 'btn-secondary'} btn-sm" onclick="toggleOfflineDemo(${!offline})">
            ${offline ? '恢复在线模式' : '开启离线演示'}
          </button>
        </div>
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
  renderStoreMemoryPanel();
}

function renderStoreMemoryPanel() {
  const wrap = document.getElementById('sysMemoryWrap');
  if (!wrap) return;
  const mem = storeMemoryData || {
    rules: [],
    rule_count: 0,
    max_rules: 12,
    dedup_count: 0,
    dedup_titles: [],
    published_sample_count: 0,
    rejected_sample_count: 0,
  };
  const rules = Array.isArray(mem.rules) ? mem.rules : [];
  const typeLabelMap = {
    visual: '视觉规范',
    sourcing: '选品避坑',
    copy: '文案风格',
    video: '视频运镜',
  };
  const srcLabel = (r) => (r.source === 'manual' ? '人工置顶' : (r.source === 'feedback' ? '返工沉淀' : '历史提炼'));
  const rulesHtml = rules.length
    ? rules.map(r => `
      <div class="mem-rule-item">
        <div class="mem-rule-main">
          <span class="badge badge-neutral">${typeLabelMap[r.rule_type] || '通用偏好'}</span>
          <span class="badge ${r.pinned ? 'badge-published' : 'badge-neutral'}">${srcLabel(r)}</span>
          <span class="mem-rule-text">${escapeHtml(r.content || '')}</span>
        </div>
        <div class="mem-rule-ops">
          <button type="button" class="btn btn-secondary btn-sm" onclick="toggleStoreMemoryPin('${escapeHtml(r.rule_id)}', ${!r.pinned})">${r.pinned ? '取消置顶' : '置顶'}</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="deleteStoreMemoryRule('${escapeHtml(r.rule_id)}')">删除</button>
        </div>
      </div>
    `).join('')
    : `<div style="font-size:12px;color:var(--text-muted);padding:6px 2px;">暂无规则</div>`;

  wrap.innerHTML = `
    <div class="card mem-card">
      <div class="mem-head">
        <div class="mem-head-left">
          <span style="font-size:14px;font-weight:600;color:var(--text);">AI 店群记忆</span>
          <span class="badge badge-neutral tabular">精选规则 ${Number(mem.rule_count || 0)} / ${Number(mem.max_rules || 12)}</span>
          <span class="badge badge-neutral tabular">去重款 ${Number(mem.dedup_count || 0)}</span>
        </div>
        <div class="mem-head-actions">
          <button type="button" class="btn btn-secondary btn-sm" onclick="distillStoreMemory()">AI 提炼历史经验</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="clearAiStoreMemory()">清空 AI 规则</button>
        </div>
      </div>
      <div class="mem-stat-row tabular">
        <span>自动防撞款 <strong>${Number(mem.dedup_count || 0)}</strong> 款</span>
        <span>已上架样本 <strong>${Number(mem.published_sample_count || 0)}</strong></span>
        <span>已淘汰避坑 <strong>${Number(mem.rejected_sample_count || 0)}</strong></span>
      </div>
      <div class="mem-add-row">
        <select id="memRuleTypeSelect" class="mem-select" aria-label="记忆规则类别">
          <option value="visual">视觉规范</option>
          <option value="sourcing">选品避坑</option>
          <option value="copy">文案风格</option>
          <option value="video">视频运镜</option>
        </select>
        <input id="memRuleInput" type="text" class="mem-input" maxlength="120" placeholder="输入通用规则" onkeydown="if(event.key==='Enter'){event.preventDefault();addStoreMemoryRule();}" />
        <button type="button" class="btn btn-primary btn-sm" onclick="addStoreMemoryRule()">添加并置顶</button>
      </div>
      <div class="mem-rule-list">${rulesHtml}</div>
    </div>
  `;
}

async function addStoreMemoryRule() {
  const input = document.getElementById('memRuleInput');
  const sel = document.getElementById('memRuleTypeSelect');
  const content = (input ? input.value : '').trim();
  const ruleType = sel ? sel.value : 'visual';
  if (!content) return showToast('请输入规则内容', 'err');
  try {
    const res = await apiFetch('/api/memory/rules', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, rule_type: ruleType, pinned: true }),
    });
    if (input) input.value = '';
    storeMemoryData = res.overview || storeMemoryData;
    renderStoreMemoryPanel();
    showToast('已添加并置顶店群规则', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function toggleStoreMemoryPin(ruleId, pinned) {
  try {
    const res = await apiFetch(`/api/memory/rules/${encodeURIComponent(ruleId)}/pin`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pinned: !!pinned }),
    });
    storeMemoryData = res.overview || storeMemoryData;
    renderStoreMemoryPanel();
    showToast(pinned ? '已置顶规则' : '已取消置顶', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function deleteStoreMemoryRule(ruleId) {
  try {
    const res = await apiFetch(`/api/memory/rules/${encodeURIComponent(ruleId)}`, { method: 'DELETE' });
    storeMemoryData = res.overview || storeMemoryData;
    renderStoreMemoryPanel();
    showToast('已删除规则', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function distillStoreMemory() {
  try {
    storeMemoryData = await apiFetch('/api/memory/distill', { method: 'POST' });
    renderStoreMemoryPanel();
    showToast('已从历史商品提炼店群经验', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function clearAiStoreMemory() {
  try {
    const res = await apiFetch('/api/memory/clear', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ include_pinned: false }),
    });
    storeMemoryData = res.overview || storeMemoryData;
    renderStoreMemoryPanel();
    showToast(`已清理 ${Number(res.removed || 0)} 条非置顶 AI 规则`, 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function loadAll(notify = false, animFlag = null) {
  try {
    const [st, m, products, jobs, ordersRes, erpRes, wfMeta, memRes] = await Promise.all([
      apiFetch('/api/system/status'),
      apiFetch('/api/metrics'),
      apiFetch('/api/products'),
      apiFetch('/api/jobs'),
      apiFetch('/api/orders'),
      apiFetch('/api/erp/overview'),
      apiFetch('/api/workflow/active').catch(() => null),
      apiFetch('/api/memory').catch(() => null),
    ]);
    sysStatus = st;
    activeWorkflowMeta = wfMeta;
    storeMemoryData = memRes;
    metricsData = m;
    allProducts = products;
    activeJobs = jobs;
    allOrders = (ordersRes && Array.isArray(ordersRes.orders)) ? ordersRes.orders : [];
    erpData = erpRes || null;
    for (const j of jobs) {
      if (j.status === 'completed' || j.status === 'failed') {
        knownFinishedJobs.add(j.job_id);
      }
    }
    const doAnim = animFlag !== null ? animFlag : (!hasLoadedOnce || notify);
    hasLoadedOnce = true;

    renderTopStorePill();
    renderPendingBadge();
    renderOrdersBadge();
    renderErpBadge();
    renderJobDock();
    renderOverviewPage(doAnim && currentPage === 'overview');
    renderSystemPage(doAnim && currentPage === 'system');
    if (currentPage === 'create') renderAutopilotStage();
    if (currentPage === 'orders') renderOrdersPage();
    if (currentPage === 'erp') renderErpPage();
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
  const titleEl = document.getElementById('title_' + pid);
  const title = titleEl ? titleEl.value : '';
  const payload = { title };
  const bulletsEl = document.getElementById('bulletsEdit_' + pid);
  if (bulletsEl) {
    payload.bullet_points = bulletsEl.value.split('\n').map(s => s.trim()).filter(Boolean);
    getComposerDraft(pid).editingBullets = false;
    saveDraftsToSession();
  }
  try {
    const updated = await apiFetch(`/api/products/${pid}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    await loadAll();
    showToast(updated.sourcing?.compliance_status === 'green' ? '已保存并合规通过' : '已保存', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function saveBullets(pid) {
  const bulletsEl = document.getElementById('bulletsEdit_' + pid);
  if (!bulletsEl) return;
  const titleEl = document.getElementById('title_' + pid);
  const payload = {
    bullet_points: bulletsEl.value.split('\n').map(s => s.trim()).filter(Boolean),
  };
  if (titleEl) payload.title = titleEl.value;
  try {
    const updated = await apiFetch(`/api/products/${pid}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    getComposerDraft(pid).editingBullets = false;
    saveDraftsToSession();
    await loadAll();
    showToast(updated.sourcing?.compliance_status === 'green' ? '卖点已保存，合规检查通过' : '卖点已保存', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function savePricing(pid) {
  const p = allProducts.find(x => x.product_id === pid);
  if (!p) return;
  const pricing = getEffectivePricingDraft(p);
  try {
    await apiFetch(`/api/products/${pid}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pricing }),
    });
    getComposerDraft(pid).pricingDraft = null;
    saveDraftsToSession();
    await loadAll();
    showToast('定价已保存并同步前台售价', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function localizeProduct(pid) {
  if (localizingPid) return;
  localizingPid = pid;
  const p = allProducts.find(x => x.product_id === pid);
  if (p && currentPage === 'review') renderProductDetail(p, false);
  try {
    await apiFetch(`/api/products/${pid}/localize`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ locales: ['de', 'ja'] }),
    });
    getComposerDraft(pid).previewLocale = 'de';
    saveDraftsToSession();
    localizingPid = null;
    await loadAll();
    showToast('已生成德语与日语文案', 'ok');
  } catch (err) {
    localizingPid = null;
    await loadAll();
    showToast(err.message, 'err');
  }
}

async function toggleOfflineDemo(enabled) {
  try {
    await apiFetch('/api/system/offline-demo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    });
    await loadAll();
    showToast(enabled ? '已开启离线演示' : '已恢复在线模式', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function createErpPo(pid, qty = 20) {
  try {
    const po = await apiFetch('/api/erp/purchase-orders', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ product_id: pid, qty }),
    });
    await loadAll();
    showToast(`已生成采购补货单 ${po.po_id} (+${qty} 件)`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function receiveErpPo(poId) {
  try {
    const po = await apiFetch(`/api/erp/purchase-orders/${poId}/receive`, { method: 'POST' });
    await loadAll();
    showToast(`采购单 ${po.po_id} 已入库（+${po.qty} 件已回补）`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function updateErpOwner(pid, ownerId) {
  try {
    await apiFetch(`/api/erp/inventory/${pid}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ owner_id: ownerId }),
    });
    await loadAll();
    showToast('已更新商品负责人与绩效归属', 'ok');
  } catch (err) {
    await loadAll();
    showToast(err.message, 'err');
  }
}

async function createErpEmployee() {
  const name = (document.getElementById('hrNewName')?.value || '').trim();
  const department = (document.getElementById('hrNewDept')?.value || '').trim();
  const role = document.getElementById('hrNewRole')?.value || 'ops';
  const commission_pct = Number(document.getElementById('hrNewPct')?.value || 5);
  if (!name) return showToast('请输入成员姓名', 'err');
  try {
    await apiFetch('/api/erp/employees', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, department, role, commission_pct }),
    });
    const nameEl = document.getElementById('hrNewName');
    if (nameEl) nameEl.value = '';
    await loadAll();
    showToast(`已新增成员「${name}」`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function exportErpFinanceCsv() {
  try {
    const res = await fetch('/api/erp/finance/export.csv', {
      headers: { 'X-ERP-Role': erpRole },
    });
    if (!res.ok) {
      let msg = `导出失败（${res.status}）`;
      try {
        const d = await res.json();
        if (d && d.detail) msg = d.detail;
      } catch (_) {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'erp_finance_ledger.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showToast('已导出 UTF-8 BOM 财务对账单 CSV', 'ok');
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
    return job;
  } catch (err) {
    showToast(err.message, 'err');
    return null;
  }
}

async function submitComposer(pid) {
  const d = getComposerDraft(pid);
  if (d.tab === 'video') {
    const p = allProducts.find(x => x.product_id === pid);
    const anchor = getSelectedVideoAnchor(p, d);
    return enqueueProductJob(`/api/jobs/products/${pid}/video`, {
      prompt: (d.videoPrompt || '').trim(),
      ratio: d.videoRatio || (anchor ? 'adaptive' : '16:9'),
      size: d.videoSize || '768P',
      source_image_asset_id: anchor ? anchor.asset_id : '',
      use_first_frame: !!(d.videoUseFirstFrame && anchor),
    }, pid);
  }
  const iPrompt = (d.imagePrompt || '').trim();
  const refUrl = (d.refImageUrl || '').trim();
  if (!iPrompt && !refUrl) return showToast('请输入生图提示词或上传参考图', 'err');
  const job = await enqueueProductJob(`/api/jobs/products/${pid}/redraw`, {
    feedback_prompt: iPrompt,
    mode: d.imageMode || 'direct',
    count: Number(d.imageCount || 1),
    reference_image_url: refUrl,
  }, pid);
  if (job && refUrl) {
    d.refImageUrl = '';
    d.refWidth = 0;
    d.refHeight = 0;
    saveDraftsToSession();
    const p = allProducts.find(x => x.product_id === pid);
    if (p && currentPage === 'review') renderProductDetail(p, false);
  }
  return job;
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

async function unpublishProduct(pid) {
  try {
    await apiFetch(`/api/products/${pid}/unpublish`, { method: 'POST' });
    await loadAll();
    showToast('已从自研商城下架', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function publishProduct(pid, immediate, channel = 'self_hosted') {
  try {
    await apiFetch(`/api/products/${pid}/publish`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ publish_immediately: immediate, channel }),
    });
    await loadAll();
    showToast(immediate ? (channel === 'shopify' ? '已推送 Shopify' : '已上架自研商城') : '已存草稿', 'ok');
  } catch (err) {
    await loadAll();
    showToast(err.message, 'err');
  }
}

async function syncPendingVideoTasks(pid) {
  try {
    const data = await apiFetch(`/api/products/${pid}/sync-video-tasks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    const res = (data && data.result) || {};
    await loadAll(false);
    if (Number(res.completed || 0) > 0) {
      showToast(`已从云端取回 ${res.completed} 条成品视频`, 'ok');
    } else if (Number(res.failed || 0) > 0) {
      showToast((res.messages && res.messages[0]) || '云端视频任务已失败', 'err');
    } else {
      showToast((res.messages && res.messages[0]) || '云端仍在转存中，请稍后再试', 'info');
    }
  } catch (err) {
    showToast(err.message, 'err');
  }
}

const initParams = new URLSearchParams(location.search);
const initHash = location.hash.replace('#', '');
const targetPage = initParams.get('page') || initHash;
const targetPid = initParams.get('product_id') || null;
renderDiscoverList();
setCreateMode('autopilot');
goPage(VALID_PAGES.includes(targetPage) ? targetPage : 'overview', targetPid ? { productId: targetPid } : {});
loadAll(false, true);
