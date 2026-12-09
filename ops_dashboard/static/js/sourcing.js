/* ============================================================
   选品建档与双栏审核工作台模块（全链路图文/视频协同创作、ROI 定价与打回返工）
   ============================================================ */

const DISCOVER_CATALOG = [
  { raw_title: '磁吸桌面悬浮小夜灯（触摸三色无极调光）', estimated_cost_usd: 9.8, tag: '家居爆品' },
  { raw_title: '便携式超声波眼镜首饰清洗机（USB Type-C）', estimated_cost_usd: 7.2, tag: '个护黑马' },
  { raw_title: '车载无线高压折叠吸尘器（吹吸一体无刷电机）', estimated_cost_usd: 11.5, tag: '车载高频' },
  { raw_title: '智能恒温陶瓷办公加热杯垫（自动断电保护）', estimated_cost_usd: 6.4, tag: '办公礼物' },
  { raw_title: '可折叠磁吸无线充三合一旅行充电座（Qi2 快充）', estimated_cost_usd: 10.6, tag: '数码配件' },
  { raw_title: '宠物恒温自动循环饮水机（超静音三层过滤）', estimated_cost_usd: 8.9, tag: '宠物刚需' },
];
let currentDiscoverItems = DISCOVER_CATALOG.slice(0, 4);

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

const DRAFT_STORAGE_KEY = 'ecom_composer_drafts_v1';
const INSPECTOR_TABS = ['listing', 'supply', 'pricing', 'obs'];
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
      showCustomSupplier: false,
    };
  }
  const d = composerDrafts[pid];
  if (d.videoUseFirstFrame === undefined) d.videoUseFirstFrame = true;
  if (d.videoSourceAssetId === undefined) d.videoSourceAssetId = '';
  if (!d.videoRatio) d.videoRatio = 'adaptive';
  return d;
}

function _getFullOrSummaryProduct(pid) {
  return productDetailCache[pid] || allProducts.find(x => x.product_id === pid) || null;
}

function renderDiscoverList() {
  const wrap = document.getElementById('discoverList');
  if (!wrap) return;
  wrap.innerHTML = currentDiscoverItems.map((it, idx) => `
    <div class="chip-item" onclick="applyDiscoveryItem(${idx})">
      <div class="chip-title">${escapeHtml(it.raw_title)}</div>
      <div class="chip-meta tabular">
        <span>预估采购 $${Number(it.estimated_cost_usd || 0).toFixed(2)}</span>
        <span style="color:var(--accent-primary);font-weight:600;">${escapeHtml(it.tag || '选品推荐')}</span>
      </div>
    </div>
  `).join('');
}

function applyDiscoveryItem(idx) {
  const it = currentDiscoverItems[idx];
  if (!it) return;
  const srcEl = document.getElementById('sourceInput');
  const costEl = document.getElementById('costInput');
  const imgPromptEl = document.getElementById('customImgPrompt');
  const vidPromptEl = document.getElementById('customVidPrompt');
  if (srcEl) srcEl.value = it.raw_title || '';
  if (costEl) costEl.value = it.estimated_cost_usd || 8.5;
  if (imgPromptEl) {
    imgPromptEl.value = it.suggested_image_prompt || '';
    autoGrow(imgPromptEl, 80, 220);
    updateCharCount('createImgCharCount', imgPromptEl.value);
  }
  if (vidPromptEl) {
    vidPromptEl.value = it.suggested_video_prompt || '';
    autoGrow(vidPromptEl, 64, 180);
    updateCharCount('createVidCharCount', vidPromptEl.value);
  }
  showToast('已填入推荐选品及提示词', 'ok');
}

async function discoverProducts() {
  const btn = document.getElementById('discoverBtn');
  const niche = (document.getElementById('discoverNiche')?.value || '家居氛围').trim();
  if (btn) {
    btn.disabled = true;
    btn.textContent = '搜寻中...';
  }
  try {
    const data = await apiFetch('/api/sourcing/discover', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ niche }),
    });
    currentDiscoverItems = data.items || [];
    renderDiscoverList();
    showToast(`已发现 ${currentDiscoverItems.length} 款高毛利选品`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = '换一批';
    }
  }
}

async function fetchPublicSourcingPreview() {
  const niche = (document.getElementById('autoNicheInput')?.value || '').trim();
  const count = Math.max(4, Number(document.getElementById('batchGenCount')?.value || 6));
  const btn = document.getElementById('fetchPublicBtn');
  if (btn) { btn.disabled = true; btn.textContent = '抓取中...'; }
  try {
    const res = await apiFetch('/api/sourcing/fetch-public', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ niche, count, allow_live: true }),
    });
    fetchedPublicSamples = res.items || [];
    const stats = res.source_stats || {};
    showToast(`已获取 ${stats.total || fetchedPublicSamples.length} 款（公开抓取 ${stats.live_count || 0} / 仿真 ${stats.sim_count || 0}）`, 'ok');
    renderAutopilotStage();
  } catch (err) {
    showToast(err.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '混合选品预览'; }
  }
}

async function runBatchSourcingImport() {
  const niche = (document.getElementById('autoNicheInput')?.value || '').trim();
  const count = Math.max(2, Number(document.getElementById('batchGenCount')?.value || 12));
  const btn = document.getElementById('batchGenBtn');
  if (btn) { btn.disabled = true; btn.textContent = '批量生成中...'; }
  try {
    const res = await apiFetch('/api/sourcing/batch-generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ count, niche, auto_publish: true, auto_campaign: true }),
    });
    await loadAll(false);
    showToast(`已生成 ${res.created_count} 款并上架 ${res.published_count} 款、开启 ${res.campaigns_created} 组投放`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '一键批量入库上架'; }
  }
}

async function suggestCreatePrompts() {
  const sourceInput = (document.getElementById('sourceInput')?.value || '').trim();
  const cost = parseFloat(document.getElementById('costInput')?.value || '8.5');
  if (!sourceInput) return showToast('请先输入商品名称或链接', 'err');
  const btn = document.getElementById('suggestPromptsBtn');
  if (btn) { btn.disabled = true; btn.textContent = '生成中...'; }
  try {
    const res = await apiFetch('/api/sourcing/suggest-prompts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_input: sourceInput, estimated_cost_usd: cost }),
    });
    const imgEl = document.getElementById('customImgPrompt');
    const vidEl = document.getElementById('customVidPrompt');
    if (imgEl && res.image_prompt) {
      imgEl.value = res.image_prompt;
      autoGrow(imgEl, 80, 220);
      updateCharCount('createImgCharCount', imgEl.value);
    }
    if (vidEl && res.video_prompt) {
      vidEl.value = res.video_prompt;
      autoGrow(vidEl, 64, 180);
      updateCharCount('createVidCharCount', vidEl.value);
    }
    showToast('已生成 AI 提示词，可按需修改后提交', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'AI 生成提示词'; }
  }
}

function toggleCreateVideoBox() {
  const chk = document.getElementById('genVideoCheck');
  const box = document.getElementById('createVideoBox');
  if (!chk || !box) return;
  box.style.display = chk.checked ? 'flex' : 'none';
  if (chk.checked) {
    autoGrow(document.getElementById('customVidPrompt'), 64, 180);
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

function pickQuickNiche(text) {
  const input = document.getElementById('autoNicheInput');
  if (input) {
    input.value = text;
    input.focus();
  }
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
  if (btn) { btn.disabled = true; btn.textContent = '启动中...'; }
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
    if (btn) { btn.disabled = false; btn.textContent = '开始自动选品'; }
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

  const samplesHtml = fetchedPublicSamples.length ? `
    <div class="card card-pad" style="margin-bottom:14px;">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
        <strong style="font-size:13px;">公开站点抓取与混合选品预览 (${fetchedPublicSamples.length})</strong>
        <button type="button" class="btn btn-shopify btn-sm" onclick="runBatchSourcingImport()">一键将这批商品全部入库上架</button>
      </div>
      <div class="discover-samples-grid">
        ${fetchedPublicSamples.slice(0, 8).map(it => `
          <div class="sample-mini-card">
            <div class="prod-name">${escapeHtml(it.raw_title)}</div>
            <div class="tabular" style="font-size:11.5px;color:var(--text-secondary);">
              成本 $${Number(it.estimated_cost_usd || 0).toFixed(2)} → 建议 $${Number(it.suggested_price_usd || 0).toFixed(2)} · 评分 ${it.score || 85}
            </div>
          </div>
        `).join('')}
      </div>
    </div>
  ` : '';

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
                <div class="prod-id tabular">${escapeHtml(p.sku || p.product_id)}</div>
              </div>
            </div>
          </td>
          <td class="num-col">${p.sourcing_score ?? p.sourcing?.score ?? 0} 分</td>
          <td class="num-col" style="font-weight:600;">${Number(p.gross_margin_pct || p.sourcing?.estimated_margin_pct || 0).toFixed(1)}%</td>
          <td><span class="badge ${meta.cls}"><span class="badge-dot"></span>${meta.label}</span></td>
          <td style="text-align:right;">
            <button type="button" class="btn btn-secondary btn-sm" onclick="event.stopPropagation(); goPage('review', {filter:'all', productId:'${escapeHtml(p.product_id)}'})">去审核</button>
          </td>
        </tr>
      `;
    }).join('');
    stageEl.innerHTML = `
      ${samplesHtml}
      <div class="card">
        <div class="card-head">
          <h2>最近选品记录</h2>
          <span class="tabular" style="font-size:12px;color:var(--text-secondary);">共 ${productsTotal || allProducts.length} 款</span>
        </div>
        ${recentItems.length ? `
          <div class="table-wrap">
            <table class="table">
              <thead><tr><th>商品</th><th class="num-col">评分</th><th class="num-col">毛利</th><th>状态</th><th style="text-align:right;">操作</th></tr></thead>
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
    const p = _getFullOrSummaryProduct(pid);
    if (!p) {
      return `
        <div class="autopilot-prod-card">
          <div class="autopilot-prod-top"><strong class="tabular">${escapeHtml(pid)}</strong><span class="badge badge-pending">生成中</span></div>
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
              <div class="prod-id tabular">${p.sourcing_score ?? p.sourcing?.score ?? 0} 分 · 毛利 ${Number(p.gross_margin_pct || p.sourcing?.estimated_margin_pct || 0).toFixed(1)}%</div>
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
    ${samplesHtml}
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

function renderCreateJobProgress() {
  const banner = document.getElementById('runningBanner');
  const runBtn = document.getElementById('runBtn');
  if (!banner || !runBtn) return;
  const job = activeJobs.find(j => j.job_id === createJobId) || null;
  if (!job) {
    banner.classList.remove('show');
    runBtn.disabled = false;
    runBtn.textContent = '开始生成';
    return;
  }
  const running = job.status === 'queued' || job.status === 'running';
  if (running) {
    banner.classList.add('show');
    document.getElementById('createSpinner').style.display = 'inline-block';
    document.getElementById('runningText').textContent = job.stage;
    document.getElementById('createProgressMeta').textContent = `${job.progress}% · ${job.elapsed_sec}s`;
    const fill = document.getElementById('createProgressFill');
    fill.style.width = `${job.progress}%`;
    fill.classList.remove('done', 'err');
    runBtn.disabled = true;
    runBtn.textContent = '生成中...';
  } else if (job.status === 'completed') {
    banner.classList.add('show');
    document.getElementById('createSpinner').style.display = 'none';
    document.getElementById('runningText').innerHTML = `生成完成 <button class="link-btn" style="margin-left:8px;" onclick="goPage('review', {filter:'pending', productId:'${escapeHtml(job.product_id)}'})">查看详情 →</button>`;
    document.getElementById('createProgressMeta').textContent = `100% · ${job.elapsed_sec}s`;
    const fill = document.getElementById('createProgressFill');
    fill.style.width = '100%';
    fill.classList.add('done');
    runBtn.disabled = false;
    runBtn.textContent = '开始生成';
  } else {
    banner.classList.add('show');
    document.getElementById('createSpinner').style.display = 'none';
    document.getElementById('runningText').textContent = job.error_message || '执行失败';
    document.getElementById('createProgressMeta').textContent = `${job.elapsed_sec}s`;
    const fill = document.getElementById('createProgressFill');
    fill.style.width = '100%';
    fill.classList.add('err');
    runBtn.disabled = false;
    runBtn.textContent = '开始生成';
  }
}

// ---------- 参考图上传与打回返工 ----------
document.addEventListener('paste', (e) => {
  const modalOpen = document.getElementById('reworkModal')?.classList.contains('open');
  const activeEl = document.activeElement;
  const onReworkInput = activeEl && activeEl.id === 'reworkFeedbackInput';
  const onComposerInputEl = activeEl && activeEl.id && activeEl.id.startsWith('composerPrompt_');
  if (!modalOpen && !onComposerInputEl) return;
  const items = (e.clipboardData && e.clipboardData.items) || [];
  for (const item of items) {
    if (item.kind === 'file' && item.type.startsWith('image/')) {
      const file = item.getAsFile();
      if (!file) continue;
      e.preventDefault();
      if (modalOpen || onReworkInput) {
        uploadRefImageFile(file, 'rework');
      } else if (onComposerInputEl) {
        const pid = activeEl.id.replace('composerPrompt_', '');
        uploadRefImageFile(file, 'composer', pid);
      }
      return;
    }
  }
});

function onRefDrop(e, kind, pid = '') {
  e.preventDefault();
  e.currentTarget.classList.remove('dragover');
  const files = (e.dataTransfer && e.dataTransfer.files) || [];
  const img = Array.from(files).find(f => f.type.startsWith('image/'));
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
    if (!res.ok) throw new Error((data && data.detail) ? data.detail : `上传失败（${res.status}）`);
    if (kind === 'rework') {
      reworkRefState = { url: data.reference_image_url, width: data.width, height: data.height };
      renderReworkRefPreview();
    } else if (kind === 'composer' && pid) {
      const d = getComposerDraft(pid);
      d.refImageUrl = data.reference_image_url;
      d.refWidth = data.width;
      d.refHeight = data.height;
      saveDraftsToSession();
      const p = _getFullOrSummaryProduct(pid);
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
  const p = _getFullOrSummaryProduct(pid);
  if (p && currentPage === 'review') renderProductDetail(p, false);
}

function openReworkModal(pid) {
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  activeReworkPid = pid;
  document.getElementById('reworkModalTitle').textContent = `打回返工 · ${p.raw_title || pid}`;
  const ta = document.getElementById('reworkFeedbackInput');
  if (ta) { ta.value = ''; autoGrow(ta, 82, 180); }
  document.querySelectorAll('input[name="reworkTarget"]').forEach(chk => { chk.checked = false; });
  clearReworkRef();
  const btn = document.getElementById('reworkSubmitBtn');
  if (btn) { btn.disabled = false; btn.textContent = '确认打回并定向返工'; }
  document.getElementById('reworkModal').classList.add('open');
  if (ta) ta.focus();
}

function closeReworkModal() {
  document.getElementById('reworkModal')?.classList.remove('open');
}

async function submitRework() {
  if (!activeReworkPid) return;
  const feedback = (document.getElementById('reworkFeedbackInput')?.value || '').trim();
  const refUrl = (reworkRefState.url || '').trim();
  const targets = Array.from(document.querySelectorAll('input[name="reworkTarget"]:checked')).map(x => x.value);
  if (!feedback && !refUrl) return showToast('请填写修改意见或上传一张参考效果图', 'err');
  const btn = document.getElementById('reworkSubmitBtn');
  if (btn) { btn.disabled = true; btn.textContent = '提交返工中...'; }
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
    const prod = _getFullOrSummaryProduct(activeReworkPid);
    if (prod) prod.status = 'reworking';
    closeReworkModal();
    renderJobDock();
    if (currentPage === 'review') renderReviewPage();
    ensureJobPolling();
    showToast('已派发 AI 定向返工任务', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
    if (btn) { btn.disabled = false; btn.textContent = '确认打回并定向返工'; }
  }
}

// ---------- 双栏审核工作台（左侧分页列表 + 右侧按需完整详情） ----------
function renderReviewPage() {
  const m = metricsData || {};
  const counts = {
    all: Number(m.total_products ?? productsTotal ?? allProducts.length),
    pending: Number(m.pending_review_count ?? allProducts.filter(p => PENDING_STATUSES.has(p.status)).length),
    draft: Number(m.draft_count ?? allProducts.filter(p => p.status === 'draft').length),
    published: Number(m.published_count ?? allProducts.filter(p => p.status === 'published').length),
    rejected: Number(allProducts.filter(p => p.status === 'rejected').length),
    failed: Number(m.failed_count ?? allProducts.filter(p => p.status === 'failed').length),
  };
  const filters = [
    ['all', `全部 ${counts.all}`],
    ['pending', `待审核 ${counts.pending}`],
    ['draft', `草稿 ${counts.draft}`],
    ['published', `已上架 ${counts.published}`],
    ['rejected', `淘汰 ${counts.rejected}`],
    ['failed', `异常 ${counts.failed}`],
  ];
  const filterBar = document.getElementById('filterBar');
  if (filterBar) {
    filterBar.innerHTML = filters.map(([id, label]) => `
      <button class="filter-pill ${activeFilter === id ? 'active' : ''}" onclick="setFilter('${id}')">${label}</button>
    `).join('');
  }

  const filtered = getFilteredProducts();
  const queueList = document.getElementById('queueList');
  const detailPane = document.getElementById('detailPane');
  if (!filtered.length) {
    selectedProductId = null;
    if (queueList) queueList.innerHTML = `<div class="empty-center">暂无记录</div>`;
    if (detailPane) detailPane.innerHTML = `<div class="empty-center"><span>当前筛选下暂无商品</span></div>`;
    return;
  }

  if (!filtered.some(p => p.product_id === selectedProductId)) {
    selectedProductId = filtered[0].product_id;
  }

  const totalPages = Math.max(1, Math.ceil((productsTotal || filtered.length) / PRODUCTS_PAGE_SIZE));
  const pagerHtml = totalPages > 1 ? `
    <div class="queue-pager tabular">
      <button type="button" class="btn btn-ghost btn-sm" ${productsPage <= 1 ? 'disabled' : ''} onclick="changeReviewPage(${productsPage - 1})">上页</button>
      <span>${productsPage} / ${totalPages}</span>
      <button type="button" class="btn btn-ghost btn-sm" ${productsPage >= totalPages ? 'disabled' : ''} onclick="changeReviewPage(${productsPage + 1})">下页</button>
    </div>
  ` : '';

  if (queueList) {
    queueList.innerHTML = filtered.map(p => {
      const meta = STATUS_META[p.status] || { label: '处理中', cls: 'badge-pending' };
      const isSel = p.product_id === selectedProductId;
      const thumb = getThumbUrl(p);
      const score = p.sourcing_score ?? p.sourcing?.score ?? 0;
      const margin = Number(p.gross_margin_pct ?? p.sourcing?.estimated_margin_pct ?? 0).toFixed(1);
      return `
        <div class="queue-item ${isSel ? 'selected' : ''}" onclick="selectProduct('${escapeHtml(p.product_id)}')">
          ${renderThumb(thumb, 'thumb-40')}
          <div class="q-body">
            <div class="q-title" title="${escapeHtml(p.raw_title)}">${escapeHtml(p.raw_title)}</div>
            <div class="q-meta">
              <span class="tabular">${score} 分 · ${margin}%</span>
              <span class="badge ${meta.cls}"><span class="badge-dot"></span>${meta.label}</span>
            </div>
          </div>
        </div>
      `;
    }).join('') + pagerHtml;
  }

  const focusSnap = captureFocusState();
  const fullProd = productDetailCache[selectedProductId];
  if (fullProd) {
    const animGallery = !!(fullProd.product_id !== lastRenderedDetailPid);
    renderProductDetail(fullProd, animGallery);
    lastRenderedDetailPid = fullProd.product_id;
    restoreFocusState(focusSnap);
  } else {
    if (detailPane) detailPane.innerHTML = `<div class="empty-center"><span>加载商品详情中...</span></div>`;
    ensureProductDetail(selectedProductId).then(loaded => {
      if (loaded && currentPage === 'review' && selectedProductId === loaded.product_id) {
        renderProductDetail(loaded, true);
        lastRenderedDetailPid = loaded.product_id;
      }
    });
  }
}

async function setFilter(f) {
  activeFilter = f;
  productsPage = 1;
  await fetchProductsSummaryPage(1, activeFilter, searchQuery);
  selectedProductId = allProducts[0]?.product_id || null;
  if (selectedProductId) await ensureProductDetail(selectedProductId);
  renderReviewPage();
}

async function changeReviewPage(nextPage) {
  productsPage = Math.max(1, nextPage);
  await fetchProductsSummaryPage(productsPage, activeFilter, searchQuery);
  selectedProductId = allProducts[0]?.product_id || null;
  if (selectedProductId) await ensureProductDetail(selectedProductId);
  renderReviewPage();
}

async function selectProduct(pid) {
  selectedProductId = pid;
  renderReviewPage();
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
  if (snap.val !== undefined) el.value = snap.val;
  el.focus({ preventScroll: true });
  if (el.id.startsWith('composerPrompt_') && el.tagName === 'TEXTAREA') autoGrow(el, 82, 220);
  if (snap.start !== null && snap.end !== null && typeof el.setSelectionRange === 'function') {
    try { el.setSelectionRange(snap.start, snap.end); } catch (_) {}
  }
  el.scrollTop = snap.scrollTop;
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
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.videoUseFirstFrame = !!useFirstFrame;
  d.videoSourceAssetId = useFirstFrame ? String(assetId || '') : '';
  saveDraftsToSession();
  renderProductDetail(p, false);
}

function buildDefaultVideoPrompt(rawTitle) {
  return `围绕${rawTitle || '该商品'}的5秒商业短视频，缓慢平稳推进并微幅环绕运镜，柔和自然影棚光影掠过主体材质细节，画面干净无文字无畸变`;
}

function animateFromImage(pid, assetId) {
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.tab = 'video';
  d.videoUseFirstFrame = true;
  d.videoSourceAssetId = String(assetId || '');
  if (!d.videoRatio) d.videoRatio = 'adaptive';
  if (!String(d.videoPrompt || '').trim()) {
    d.videoPrompt = p.sourcing?.video_prompt || buildDefaultVideoPrompt(p.raw_title);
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
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.tab = tab === 'video' ? 'video' : 'image';
  saveDraftsToSession();
  renderProductDetail(p, false);
  focusComposerPrompt(pid);
}

function setInspectorTab(pid, tab) {
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.inspectorTab = INSPECTOR_TABS.includes(tab) ? tab : 'listing';
  saveDraftsToSession();
  const pane = document.getElementById('detailPane');
  if (pane) pane.dataset.resetRight = '1';
  renderProductDetail(p, false);
}

function toggleCustomSupplierForm(pid, forceState) {
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.showCustomSupplier = typeof forceState === 'boolean' ? forceState : !d.showCustomSupplier;
  saveDraftsToSession();
  renderProductDetail(p, false);
}

function renderSupplyChainTabHtml(p, d) {
  const sc = p.supply_chain || {
    supplier_status: p.supplier_status || 'unconfirmed',
    quotes: [],
    sourcing_1688_url: 'https://s.1688.com/',
  };
  const quotes = Array.isArray(sc.quotes) ? sc.quotes : [];
  const pri = sc.primary_supplier || null;
  const bkp = sc.backup_supplier || null;
  const isConfirmed = sc.supplier_status === 'confirmed' && !!pri;

  const summaryHtml = `
    <div class="sup-summary-box ${isConfirmed ? 'is-confirmed' : 'is-pending'}">
      <div class="sup-sum-head">
        <span class="sup-sum-title">
          <span class="dot ${isConfirmed ? 'dot-ok' : 'dot-err'}"></span>
          <strong>${isConfirmed ? `主厂已锁 · ${escapeHtml(pri.supplier_name)}` : '尚未确认主供应商（上架硬门禁拦截中）'}</strong>
        </span>
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <a class="btn btn-ghost btn-sm" href="${escapeHtml(sc.sourcing_1688_url || 'https://s.1688.com/')}" target="_blank" rel="noopener">1688 比价 ↗</a>
          <button type="button" class="btn btn-secondary btn-sm" onclick="toggleCustomSupplierForm('${p.product_id}')">${d.showCustomSupplier ? '收起录入' : '+ 录入工厂'}</button>
        </div>
      </div>
      <div class="sup-sum-meta tabular">
        ${isConfirmed
          ? `拿货单价 <strong>${formatMoney(pri.unit_cost_usd, 2)}</strong> · 起订 ${pri.moq} 件 · 交期 ${pri.lead_time_days} 天${bkp ? ` · 备厂：${escapeHtml(bkp.supplier_name)}` : ''}`
          : '请从下方 AI 匹配的产业带工厂核验样品并设为主供应商，确认后将自动同步采购成本与 ERP 采购单。'}
      </div>
    </div>
  `;

  const customFormHtml = d.showCustomSupplier ? `
    <div class="sup-custom-form">
      <div class="pricing-grid">
        <div class="pricing-field"><label>工厂名称</label><input id="customSupName_${p.product_id}" class="input" type="text" placeholder="例：东莞精密智造厂" /></div>
        <div class="pricing-field"><label>产业带地区</label><input id="customSupRegion_${p.product_id}" class="input" type="text" placeholder="例：广东·东莞" /></div>
        <div class="pricing-field"><label>拿货单价（美元）</label><input id="customSupCost_${p.product_id}" class="input tabular" type="number" step="0.1" min="0.5" value="${Number(p.sourcing?.estimated_cost_usd || 8.0)}" /></div>
        <div class="pricing-field"><label>起订量 MOQ</label><input id="customSupMoq_${p.product_id}" class="input tabular" type="number" min="1" value="50" /></div>
        <div class="pricing-field"><label>交期（天）</label><input id="customSupLead_${p.product_id}" class="input tabular" type="number" min="1" value="6" /></div>
        <div class="pricing-field"><label>认证资质</label><input id="customSupCert_${p.product_id}" class="input" type="text" value="CE / RoHS" /></div>
      </div>
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:8px;">
        <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--text-secondary);cursor:pointer;">
          <input id="customSupPrimary_${p.product_id}" type="checkbox" checked /> 录入并直接设为主供应商
        </label>
        <div style="display:flex;gap:6px;">
          <button type="button" class="btn btn-ghost btn-sm" onclick="toggleCustomSupplierForm('${p.product_id}', false)">取消</button>
          <button type="button" class="btn btn-primary btn-sm" onclick="submitCustomSupplierQuote('${p.product_id}')">保存报价</button>
        </div>
      </div>
    </div>
  ` : '';

  const sampleMeta = {
    unrequested: ['未寄样', 'badge-neutral'],
    sampling: ['寄样中', 'badge-draft'],
    passed: ['样品合格', 'badge-published'],
    failed: ['不通过', 'badge-failed'],
  };

  const cardsHtml = quotes.map(q => {
    const isPri = q.role === 'primary';
    const isBkp = q.role === 'backup';
    const [sLbl, sCls] = sampleMeta[q.sample_status] || ['未寄样', 'badge-neutral'];
    const tiersTxt = (q.tiers || []).map(tr => `${tr.min_qty}+ 件 ${formatMoney(tr.unit_cost_usd, 2)}`).join(' · ');
    return `
      <div class="sup-quote-card ${isPri ? 'is-primary' : (isBkp ? 'is-backup' : '')}">
        <div class="sup-quote-head">
          <div style="min-width:0;flex:1;">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <strong style="font-size:13px;color:var(--text);">${escapeHtml(q.supplier_name)}</strong>
              ${isPri ? `<span class="badge badge-published">主供应商</span>` : (isBkp ? `<span class="badge badge-draft">备用厂</span>` : '')}
            </div>
            <div class="cell-sub-ellipsis tabular" style="margin-top:3px;">${escapeHtml(q.region)} · 认证 ${escapeHtml(q.certifications || 'ISO9001')} · 准时率 ${Number(q.on_time_rate_pct || 96).toFixed(1)}% · ${Number(q.rating || 4.8).toFixed(1)} 分</div>
          </div>
          <div style="text-align:right;flex-shrink:0;">
            <div class="tabular" style="font-size:15px;font-weight:700;color:var(--text);">${formatMoney(q.unit_cost_usd, 2)}</div>
            <div class="tabular" style="font-size:11px;color:var(--text-secondary);">MOQ ${q.moq} · ${q.lead_time_days} 天达</div>
          </div>
        </div>
        ${tiersTxt ? `<div class="sup-tier-row tabular">阶梯价：${escapeHtml(tiersTxt)}</div>` : ''}
        <div class="sup-actions-row">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <span class="badge ${sCls}">${sLbl}</span>
            ${q.sample_status !== 'sampling' && q.sample_status !== 'passed' ? `<button type="button" class="btn btn-ghost btn-sm" onclick="updateSupplierSample('${p.product_id}', '${escapeHtml(q.quote_id)}', 'sampling')">寄样</button>` : ''}
            ${q.sample_status !== 'passed' ? `<button type="button" class="btn btn-ghost btn-sm" onclick="updateSupplierSample('${p.product_id}', '${escapeHtml(q.quote_id)}', 'passed')">样品合格</button>` : ''}
          </div>
          <div style="display:flex;align-items:center;gap:6px;">
            ${!isBkp && !isPri ? `<button type="button" class="btn btn-secondary btn-sm" onclick="confirmProductSupplier('${p.product_id}', '${escapeHtml(q.quote_id)}', 'backup')">设为备厂</button>` : ''}
            ${!isPri ? `<button type="button" class="btn btn-primary btn-sm" onclick="confirmProductSupplier('${p.product_id}', '${escapeHtml(q.quote_id)}', 'primary')">设为主厂</button>` : ''}
          </div>
        </div>
      </div>
    `;
  }).join('');

  return `
    ${summaryHtml}
    ${customFormHtml}
    <div class="sup-quote-list">${cardsHtml || '<div style="font-size:12px;color:var(--text-muted);text-align:center;padding:16px 0;">暂无候选供应商报价</div>'}</div>
  `;
}

function setPreviewLocale(pid, loc) {
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  d.previewLocale = ['en', 'de', 'ja'].includes(loc) ? loc : 'en';
  saveDraftsToSession();
  renderProductDetail(p, false);
}

function toggleBulletsEdit(pid, forceState) {
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  const next = typeof forceState === 'boolean' ? forceState : !d.editingBullets;
  d.editingBullets = next;
  if (next) d.bulletsText = (p.listing?.bullet_points || []).join('\n');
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
  const netColor = pm.netProfit >= 0 ? 'var(--accent-primary)' : 'var(--danger)';
  const roasText = pm.breakevenRoas > 0 ? `${pm.breakevenRoas.toFixed(2)}x` : '亏损';
  return `
    <div class="profit-kpis">
      <div class="profit-kpi"><div class="profit-kpi-lbl">单件净利润</div><div class="profit-kpi-val tabular" style="color:${netColor};">${formatMoney(pm.netProfit, 2)}</div></div>
      <div class="profit-kpi"><div class="profit-kpi-lbl">净利率</div><div class="profit-kpi-val tabular" style="color:${netColor};">${pm.netMarginPct}%</div></div>
      <div class="profit-kpi"><div class="profit-kpi-lbl">保本 ROAS</div><div class="profit-kpi-val tabular">${roasText}</div></div>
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
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const pricing = getEffectivePricingDraft(p);
  pricing[field] = Number(rawVal || 0);
  saveDraftsToSession();
  const box = document.getElementById('profitPreview_' + pid);
  if (box) box.innerHTML = renderProfitPreviewHtml(p, pricing);
}

function setImageMode(pid, mode) {
  const p = _getFullOrSummaryProduct(pid);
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
  if (el) { el.value = val; autoGrow(el, 82, 220); el.focus(); }
  updateCharCount('composerCount_' + pid, val);
}

function fillDefaultPrompt(pid) {
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const d = getComposerDraft(pid);
  const val = d.tab === 'video'
    ? (p.sourcing?.video_prompt || buildDefaultVideoPrompt(p.raw_title))
    : (p.sourcing?.image_prompt || p.raw_title || '');
  setComposerPromptValue(pid, val);
}

function clearComposerPrompt(pid) {
  setComposerPromptValue(pid, '');
}

function reuseAssetPrompt(pid, aid) {
  const p = _getFullOrSummaryProduct(pid);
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

function renderMediaObsPills(pid) {
  const el = document.getElementById('mediaObsPills_' + pid);
  if (!el) return;
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const groups = aggregateStageCosts(p.costs || []);
  const imgGroup = groups.find(g => g.stage === 'image_gen');
  const vidGroup = groups.find(g => g.stage === 'video_gen');
  const parts = [];
  if (imgGroup) {
    parts.push(`<button type="button" class="obs-pill tabular" onclick="openStageModal('${pid}', 'image_gen')" title="点击查看主图调用明细">主图 ${imgGroup.count}次 · ${formatDuration(imgGroup.totalDurationMs)} · ${formatMoney(imgGroup.totalCostUsd, 3)}</button>`);
  }
  if (vidGroup) {
    parts.push(`<button type="button" class="obs-pill tabular" onclick="openStageModal('${pid}', 'video_gen')" title="点击查看视频调用明细">视频 ${vidGroup.count}次 · ${formatDuration(vidGroup.totalDurationMs)} · ${formatMoney(vidGroup.totalCostUsd, 3)}</button>`);
  }
  el.innerHTML = parts.join('');
}

function renderGalleryGhosts(pid) {
  const wrap = document.getElementById('ghostWrap_' + pid);
  const jobs = activeJobs.filter(j => j.product_id === pid && (j.status === 'queued' || j.status === 'running') && (j.job_type === 'redraw' || j.job_type === 'video' || j.job_type === 'rework'));
  const card = document.getElementById('composerCard_' + pid);
  if (card) card.classList.toggle('is-busy', jobs.length > 0);
  const subBtn = document.getElementById('composerSubmit_' + pid);
  const draft = getComposerDraft(pid);
  if (subBtn) {
    const busyForTab = jobs.some(j => (draft.tab === 'video' ? j.job_type === 'video' : j.job_type === 'redraw') || j.job_type === 'rework');
    subBtn.disabled = busyForTab;
    subBtn.textContent = busyForTab ? '生成中...' : (draft.tab === 'video' ? '生成视频' : '生成图片');
  }
  if (!wrap) return;
  if (!jobs.length) {
    wrap.innerHTML = '';
    renderMediaObsPills(pid);
    return;
  }
  wrap.innerHTML = jobs.map(j => {
    const typeLabel = j.job_type === 'video' ? '视频生成' : (j.job_type === 'rework' ? '定向返工' : '主图生成');
    return `
      <div class="asset-card ghost-card">
        <div class="asset-tag"><span>${typeLabel}</span><span class="tabular">${j.progress}%</span></div>
        <div class="ghost-box">
          <div class="spinner"></div>
          <div class="ghost-stage">${escapeHtml(j.stage)}</div>
          <div class="ghost-meta tabular">${j.elapsed_sec}s</div>
        </div>
        <div class="progress-bar"><div class="progress-fill" style="width:${j.progress}%;"></div></div>
      </div>
    `;
  }).join('');
  renderMediaObsPills(pid);
}

function renderProductDetail(p, animateGallery = false) {
  const pane = document.getElementById('detailPane');
  if (!pane) return;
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
        <span class="vframe-lbl ${videoAnchor ? 'is-locked' : ''}">${videoAnchor ? `首帧 · 图 #${imgIdxMap[videoAnchor.asset_id]}` : '不绑主图'}</span>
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
    ` : `<div class="vframe-bar"><span class="vframe-lbl">暂无主图，直接生成视频</span></div>`
  ) : '';
  const placeholderTxt = isVidTab ? (videoAnchor ? '输入视频运镜词' : '输入视频画面描述') : '输入生图提示词';

  const aggGroups = aggregateStageCosts(p.costs || []);
  const grandTotalMs = aggGroups.reduce((sum, g) => sum + g.totalDurationMs, 0);
  const aggRowsHtml = aggGroups.map(g => {
    const pct = grandTotalMs > 0 ? Math.max(4, Math.round((g.totalDurationMs / grandTotalMs) * 100)) : 0;
    return `
      <tr class="obs-row" onclick="openStageModal('${p.product_id}', '${escapeHtml(g.stage)}')" title="点击查看调用明细">
        <td><strong>${escapeHtml(STAGE_LABEL[g.stage] || g.stage)}</strong>${g.count > 1 ? `<span class="stage-count tabular">×${g.count}</span>` : ''}</td>
        <td>${escapeHtml(g.modelDisplay)}</td>
        <td><div class="obs-dur-cell"><span class="tabular">${formatDuration(g.totalDurationMs)}</span><div class="obs-bar-track"><div class="obs-bar-fill" style="width:${pct}%;"></div></div></div></td>
        <td class="num-col"><strong>${formatMoney(g.totalCostUsd, 3)}</strong></td>
        <td class="row-chevron">›</td>
      </tr>
    `;
  }).join('');

  const bulletItems = p.listing?.bullet_points || [];
  const bulletsHtml = bulletItems.map((b, i) => `<li class="bullet-item"><span class="bullet-idx tabular">${i + 1}</span><span>${escapeHtml(b)}</span></li>`).join('');
  const cnPoints = p.sourcing?.selling_points || [];
  const cnPointsHtml = cnPoints.map(pt => `<li class="cn-point">${escapeHtml(pt)}</li>`).join('');
  const seoTagsHtml = (p.listing?.seo_tags || []).map(t => `<span class="tag-chip">${escapeHtml(t)}</span>`).join('');
  const targetAudience = (p.sourcing?.target_audience || '').trim();
  const descPlain = htmlToPlainText(p.listing?.description_html || '');

  const prevSame = pane.dataset.pid === p.product_id;
  const resetRight = pane.dataset.resetRight === '1';
  pane.dataset.resetRight = '';
  const prevLeftTop = prevSame ? ((pane.querySelector('.wb-left') || {}).scrollTop || 0) : 0;
  const prevRightTop = (prevSame && !resetRight) ? ((pane.querySelector('.inspector-body') || {}).scrollTop || 0) : 0;

  const inspectorTab = INSPECTOR_TABS.includes(d.inspectorTab) ? d.inspectorTab : 'listing';
  const compStatus = p.sourcing?.compliance_status || 'green';
  const compHits = p.sourcing?.compliance_hits || [];
  const compReason = p.sourcing?.compliance_reason || '无侵权及违禁词风险';
  const compCls = compStatus === 'red' ? 'is-red' : compStatus === 'yellow' ? 'is-yellow' : 'is-green';
  const compLabel = compStatus === 'red' ? '高危拦截 · 禁止上架' : compStatus === 'yellow' ? '合规提醒' : '合规通过 · 可上架';
  const compHitsHtml = compHits.length ? `<div class="hit-chip-list">${compHits.map(h => `<span class="hit-chip">${escapeHtml(h)}</span>`).join('')}</div>` : '';

  const locMap = p.localized_listings || {};
  const previewLocale = ['en', 'de', 'ja'].includes(d.previewLocale) ? d.previewLocale : 'en';
  const hasDe = !!locMap.de;
  const hasJa = !!locMap.ja;
  const curLocCopy = previewLocale !== 'en' ? locMap[previewLocale] : null;
  const isLocalizing = localizingPid === p.product_id;

  const storeUrl = p.shopify_storefront_url || `/store/products/${p.product_id}`;
  const storeLinkHtml = (p.status === 'published')
    ? `<a href="${escapeHtml(storeUrl)}" target="_blank" style="color:var(--accent-primary);font-weight:600;">${p.publish_channel === 'shopify' ? '外部店铺 ↗' : '商城主页 ↗'}</a>`
    : ((p.status === 'draft' && p.shopify_admin_url) ? `<span style="color:var(--accent-blue);font-weight:600;">已存草稿</span>` : '<span style="color:var(--text-muted);">未上架</span>');

  const locBullets = curLocCopy ? (curLocCopy.bullet_points || []) : [];
  const locBulletsHtml = locBullets.map((b, i) => `<li class="bullet-item"><span class="bullet-idx tabular">${i + 1}</span><span>${escapeHtml(b)}</span></li>`).join('');

  const listingContentHtml = curLocCopy ? `
    <div>
      <div class="sub-lbl"><span>${previewLocale === 'de' ? '德语标题' : '日语标题'}</span><button type="button" class="link-btn" onclick="setPreviewLocale('${p.product_id}', 'en')">切回英语</button></div>
      <div style="font-size:13px;font-weight:600;color:var(--text);padding:8px 10px;border-radius:8px;background:var(--surface-sub);border:1px solid var(--border);">${escapeHtml(curLocCopy.title || '')}</div>
    </div>
    <div><div class="sub-lbl"><span>五点卖点</span><span class="tabular">${locBullets.length} 条</span></div><ul class="bullet-list">${locBulletsHtml}</ul></div>
    <div><div class="sub-lbl"><span>详情正文</span></div><div class="desc-preview">${escapeHtml(htmlToPlainText(curLocCopy.description_html || ''))}</div></div>
  ` : (previewLocale !== 'en' ? `<div style="padding:14px;border-radius:9px;border:1px dashed var(--border-strong);text-align:center;color:var(--text-secondary);font-size:12px;">暂无该语种文案</div>` : `
    <div>
      <div class="sub-lbl"><span>英文标题</span></div>
      <div class="inline-row" style="margin-top:0;"><input id="title_${p.product_id}" class="input" value="${escapeHtml(p.listing?.title || '')}" /><button class="btn btn-primary btn-sm" onclick="saveTitle('${p.product_id}')">保存</button></div>
    </div>
    <div><div class="sub-lbl"><span>中文核心卖点</span><span class="tabular">${cnPoints.length} 条</span></div>${cnPointsHtml ? `<ul class="cn-points">${cnPointsHtml}</ul>` : '<div style="font-size:12px;color:var(--text-muted);">暂无中文卖点</div>'}</div>
    <div>
      <div class="sub-lbl"><span>英文五点卖点</span><span style="display:inline-flex;align-items:center;gap:8px;"><span class="tabular">${bulletItems.length} 条</span><button type="button" class="link-btn" onclick="toggleBulletsEdit('${p.product_id}')">${d.editingBullets ? '取消' : '编辑卖点'}</button></span></div>
      ${d.editingBullets ? `
        <div style="display:flex;flex-direction:column;gap:8px;">
          <textarea id="bulletsEdit_${p.product_id}" class="bullets-textarea" placeholder="每行一条卖点" oninput="onBulletsDraftInput('${p.product_id}', this.value)">${escapeHtml(d.bulletsText || '')}</textarea>
          <div style="display:flex;justify-content:flex-end;gap:6px;"><button type="button" class="btn btn-ghost btn-sm" onclick="toggleBulletsEdit('${p.product_id}', false)">取消</button><button type="button" class="btn btn-primary btn-sm" onclick="saveBullets('${p.product_id}')">保存</button></div>
        </div>
      ` : (bulletsHtml ? `<ul class="bullet-list">${bulletsHtml}</ul>` : '<div style="font-size:12px;color:var(--text-muted);">暂无英文卖点</div>')}
    </div>
    ${targetAudience ? `<div><div class="sub-lbl"><span>目标客群</span></div><div style="font-size:12.5px;color:var(--text-soft);line-height:1.5;">${escapeHtml(targetAudience)}</div></div>` : ''}
    ${seoTagsHtml ? `<div><div class="sub-lbl"><span>搜索标签</span></div><div class="tag-list">${seoTagsHtml}</div></div>` : ''}
    ${descPlain ? `<div><div class="sub-lbl"><span>详情正文</span><button type="button" class="link-btn" onclick="openDescModal('${p.product_id}')">完整详情</button></div><div class="desc-preview">${escapeHtml(descPlain)}</div></div>` : ''}
  `);

  const listingBodyHtml = `
    <div class="compliance-box ${compCls}">
      <div class="compliance-head"><span style="display:inline-flex;align-items:center;gap:6px;"><span class="dot ${compDot}"></span>${compLabel}</span>${compHits.length ? `<span class="tabular" style="color:var(--danger);">命中 ${compHits.length} 项</span>` : ''}</div>
      <div class="compliance-reason">${escapeHtml(compReason)}</div>${compHitsHtml}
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
      <div class="pricing-field"><label for="priceInput_sell_${p.product_id}">商城售价（美元）</label><input id="priceInput_sell_${p.product_id}" class="input tabular" type="number" step="0.5" min="1" value="${pricingDraft.selling_price_usd}" oninput="onPricingInput('${p.product_id}', 'selling_price_usd', this.value)" /></div>
      <div class="pricing-field"><label for="priceInput_ship_${p.product_id}">物流运费（美元）</label><input id="priceInput_ship_${p.product_id}" class="input tabular" type="number" step="0.5" min="0" value="${pricingDraft.shipping_cost_usd}" oninput="onPricingInput('${p.product_id}', 'shipping_cost_usd', this.value)" /></div>
      <div class="pricing-field"><label for="priceInput_pay_${p.product_id}">收单费率（%）</label><input id="priceInput_pay_${p.product_id}" class="input tabular" type="number" step="0.1" min="0" value="${pricingDraft.payment_fee_pct}" oninput="onPricingInput('${p.product_id}', 'payment_fee_pct', this.value)" /></div>
      <div class="pricing-field"><label for="priceInput_ad_${p.product_id}">广告占比（%）</label><input id="priceInput_ad_${p.product_id}" class="input tabular" type="number" step="1" min="0" max="80" value="${pricingDraft.ad_spend_pct}" oninput="onPricingInput('${p.product_id}', 'ad_spend_pct', this.value)" /></div>
    </div>
    <div id="profitPreview_${p.product_id}" class="profit-card">${renderProfitPreviewHtml(p, pricingDraft)}</div>
    <div style="display:flex;justify-content:flex-end;"><button type="button" class="btn btn-primary btn-sm" onclick="savePricing('${p.product_id}')">保存定价</button></div>
  `;

  const evidences = p.sourcing?.market_evidences || [];
  const videoDec = p.sourcing?.video_decision;
  const reworks = p.rework_history || [];
  const researchLabel = p.sourcing?.research_mode === 'live_web' ? '全网搜索' : p.sourcing?.research_mode === 'url_scrape' ? '链接抓取' : '本地缓存';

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
  const hasWfMemory = !!(briefRows.length || handoffNotes.length || reviewConstraints.length || appliedRules.length || wfMem.anchor_image_asset_id);
  const handoffNodeLabel = { sourcing: '选品大脑', creative: '图文母版', video: '短视频制作', rework: '打回返工', localize: '多语本地化' };
  const anchorImgNum = wfMem.anchor_image_asset_id ? imgIdxMap[wfMem.anchor_image_asset_id] : 0;

  const obsExtraHtml = `
    ${videoDec ? `<div class="meta-insight-card"><div class="sub-lbl" style="margin-bottom:0;"><span>短视频 ROI 决策</span><span class="badge ${videoDec.action === 'generate' ? 'badge-published' : 'badge-neutral'} tabular">${videoDec.action === 'generate' ? `${escapeHtml(videoDec.size)} · ¥${Number(videoDec.estimated_cost_cny || 0).toFixed(2)}` : '已跳过'}</span></div><div style="font-size:12px;color:var(--text-secondary);line-height:1.45;">${escapeHtml(videoDec.reason || '')}</div></div>` : ''}
    ${hasWfMemory ? `
      <div class="meta-insight-card">
        <div class="sub-lbl" style="margin-bottom:0;"><span>工作流上下文交接链</span><span class="badge badge-neutral tabular">${anchorImgNum ? `母版 图 #${anchorImgNum}` : (wfMem.anchor_image_asset_id ? '已锁锚点' : `${handoffNotes.length} 节点`)}</span></div>
        ${briefRows.length ? `<div class="handoff-kv">${briefRows.map(([k, v]) => `<div class="handoff-kv-item"><span>${k}</span><strong>${escapeHtml(v)}</strong></div>`).join('')}</div>` : ''}
        ${appliedRules.length ? `<div style="font-size:11.5px;color:var(--text-secondary);line-height:1.45;"><strong style="color:var(--text);">店群记忆约束：</strong>${appliedRules.map(r => escapeHtml(r)).join('；')}</div>` : ''}
        ${reviewConstraints.length ? `<div style="font-size:11.5px;color:var(--text-secondary);line-height:1.45;"><strong style="color:var(--text);">累计审稿要求：</strong>${reviewConstraints.map((c, ci) => `${ci + 1}. ${escapeHtml(c)}`).join(' · ')}</div>` : ''}
        ${handoffNotes.length ? `<div class="handoff-timeline">${handoffNotes.map(n => `<div class="handoff-step"><div class="handoff-step-head"><span>${handoffNodeLabel[n.node] || escapeHtml(n.node || '节点')}</span><span class="tabular" style="font-weight:400;color:var(--text-muted);font-size:11px;">${escapeHtml((n.created_at || '').slice(11, 19) || n.created_at || '')}</span></div><div class="handoff-step-summary">${escapeHtml(n.summary || '')}</div></div>`).join('')}</div>` : ''}
      </div>
    ` : ''}
    ${evidences.length ? `<div class="meta-insight-card"><div class="sub-lbl" style="margin-bottom:0;"><span>市场调研依据</span><span class="tabular">${researchLabel} · ${evidences.length} 条</span></div><div class="evidence-links">${evidences.map(ev => `<a class="evidence-link" href="${escapeHtml(ev.url)}" target="_blank" rel="noopener">${escapeHtml(ev.title || ev.url)} ↗</a>`).join('')}</div></div>` : ''}
    ${reworks.length ? `
      <div class="meta-insight-card">
        <div class="sub-lbl" style="margin-bottom:0;"><span>打回返工历史</span><span class="tabular">共 ${reworks.length} 轮</span></div>
        ${reworks.slice().reverse().map(rw => {
          const rwTargetCn = { copy: '文案', image: '主图', video: '视频' };
          const rwTargetsTxt = (rw.routed_targets || []).map(t => rwTargetCn[t] || t).join(' / ');
          return `
            <div class="rework-history-item">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;"><strong class="tabular">第 ${rw.round_no} 轮 · ${escapeHtml(rwTargetsTxt)}</strong><span class="badge ${rw.status === 'completed' ? 'badge-published' : rw.status === 'failed' ? 'badge-failed' : 'badge-draft'}">${rw.status === 'completed' ? '已完成' : rw.status === 'failed' ? '失败' : '返工中'}</span></div>
              ${rw.feedback_text ? `<div style="color:var(--text);">${escapeHtml(rw.feedback_text)}</div>` : ''}
              ${rw.routing_reason ? `<div style="font-size:11px;color:var(--text-secondary);">${escapeHtml(rw.routing_reason)}</div>` : ''}
              ${rw.reference_image_url ? `<div style="display:flex;align-items:center;gap:8px;margin-top:2px;"><img src="${escapeHtml(rw.reference_image_url)}" style="width:42px;height:42px;border-radius:6px;object-fit:cover;cursor:zoom-in;border:1px solid var(--border);" onclick="openLightbox('${escapeHtml(rw.reference_image_url)}')" alt="参考图" /><span style="font-size:11px;color:var(--text-secondary);">参考图</span></div>` : ''}
            </div>
          `;
        }).join('')}
      </div>
    ` : ''}
  `;

  const obsBodyHtml = `
    <div class="obs-summary-bar tabular"><span>累计费用 <strong>${formatMoney(p.total_cost_usd, 3)}</strong></span><span>总耗时 <strong>${formatDuration(grandTotalMs)}</strong></span></div>
    <table class="table"><thead><tr><th>环节</th><th>模型</th><th>总耗时</th><th class="num-col">总费用</th><th></th></tr></thead><tbody>${aggRowsHtml || '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">暂无记录</td></tr>'}</tbody></table>
    ${obsExtraHtml}
  `;

  const isReworking = p.status === 'reworking' || activeJobs.some(j => j.product_id === p.product_id && j.job_type === 'rework' && (j.status === 'queued' || j.status === 'running'));
  const actionButtonsHtml = (p.status === 'published')
    ? `
      <button class="btn btn-secondary btn-sm" onclick="rejectProduct('${p.product_id}')">淘汰</button>
      <button class="btn btn-danger-ghost btn-sm" onclick="deleteProduct('${p.product_id}')">删除</button>
      <button class="btn btn-secondary btn-sm" onclick="unpublishProduct('${p.product_id}')">下架</button>
      <button class="btn btn-secondary btn-sm" onclick="quickLaunchAdCampaign('${p.product_id}')">推流投广</button>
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
  const scInfo = p.supply_chain || {};
  const supPriName = scInfo.primary_supplier?.supplier_name || p.primary_supplier_name || '';
  const supConfirmed = (scInfo.supplier_status || p.supplier_status) === 'confirmed' && !!supPriName;
  const supStripHtml = supConfirmed
    ? `<span title="已锁定主供应商"><span class="dot dot-ok"></span> 主厂 · ${escapeHtml(supPriName)}</span>`
    : `<button type="button" class="sup-pending-link" onclick="setInspectorTab('${p.product_id}', 'supply')">待确认主供应商</button>`;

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
        <span>采购 <strong>${formatMoney(p.sourcing?.estimated_cost_usd || 0, 2)}</strong> → 售价 <strong>${formatMoney(effPrice, 2)}</strong>（净利 <strong style="color:${netMarginPct >= 0 ? 'var(--accent-primary)' : 'var(--danger)'};">${netMarginPct}%</strong>）</span>
        <span class="meta-sep">|</span>
        ${supStripHtml}
        <span class="meta-sep">|</span>
        <span title="${escapeHtml(compReason)}" style="display:inline-flex;align-items:center;gap:5px;"><span class="dot ${compDot}"></span>${compText}</span>
        <span class="meta-sep">|</span>
        <span>${storeLinkHtml}</span>
      </div>
      ${(() => {
        const activePendingVideos = (p.pending_video_tasks || []).filter(t => t.status !== 'completed' && t.status !== 'failed');
        const hasRecoverableVideo = activePendingVideos.length > 0 || (p.human_error_message || '').includes('task_id=');
        const syncBtnHtml = hasRecoverableVideo ? `<button type="button" class="btn btn-secondary btn-sm" onclick="syncPendingVideoTasks('${p.product_id}')">同步云端视频</button>` : '';
        if (p.human_error_message) return `<div class="error-box error-box-row" style="margin:8px 0 0;"><span class="error-box-msg">${escapeHtml(p.human_error_message)}</span>${syncBtnHtml}</div>`;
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
              <button type="button" class="seg-tab ${!isVidTab ? 'active' : ''}" onclick="setComposerTab('${p.product_id}', 'image')">${ICON_IMAGE}<span>生图</span>${hasRunningRedraw ? '<span class="pulse-dot"></span>' : ''}</button>
              <button type="button" class="seg-tab ${isVidTab ? 'active' : ''}" onclick="setComposerTab('${p.product_id}', 'video')">${ICON_VIDEO}<span>生视频</span>${hasRunningVideo ? '<span class="pulse-dot"></span>' : ''}</button>
            </div>
            <span id="composerCount_${p.product_id}" class="char-count tabular">${promptVal.length} 字</span>
          </div>
          <textarea id="composerPrompt_${p.product_id}" class="composer-textarea" rows="3" placeholder="${isVidTab ? placeholderTxt : '输入生图提示词'}" oninput="onComposerInput('${p.product_id}', this)" onkeydown="onComposerKey(event, '${p.product_id}')">${escapeHtml(promptVal)}</textarea>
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
                ${d.refImageUrl ? `<span class="composer-ref-chip"><img src="${escapeHtml(d.refImageUrl)}" onclick="openLightbox('${escapeHtml(d.refImageUrl)}')" alt="参考图" /><span>参考图</span><button type="button" class="composer-ref-clear" title="移除" onclick="clearComposerRef('${p.product_id}')">×</button></span>` : ''}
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
            <div style="display:flex;align-items:center;gap:8px;"><h2>素材对比</h2><span class="tabular" style="font-size:12px;color:var(--text-secondary);">${(p.generated_assets || []).length} 项</span></div>
            <div id="mediaObsPills_${p.product_id}" class="obs-pills"></div>
          </div>
          <div class="gallery">
            <div class="asset-card spot-card"><div class="asset-tag"><span>原图</span></div>${origImg}</div>
            ${assetsHtml}
            <div id="ghostWrap_${p.product_id}" style="display:contents;"></div>
          </div>
        </div>
      </div>
      <div class="wb-right">
        <div class="inspector-head">
          <div class="seg-tabs">
            <button type="button" class="seg-tab ${inspectorTab === 'listing' ? 'active' : ''}" title="文案与多语" onclick="setInspectorTab('${p.product_id}', 'listing')">文案</button>
            <button type="button" class="seg-tab ${inspectorTab === 'supply' ? 'active' : ''}" title="供应链选厂与打样" onclick="setInspectorTab('${p.product_id}', 'supply')">供应链</button>
            <button type="button" class="seg-tab ${inspectorTab === 'pricing' ? 'active' : ''}" title="定价与利润" onclick="setInspectorTab('${p.product_id}', 'pricing')">定价</button>
            <button type="button" class="seg-tab ${inspectorTab === 'obs' ? 'active' : ''}" title="执行观测" onclick="setInspectorTab('${p.product_id}', 'obs')">观测</button>
          </div>
        </div>
        <div class="inspector-body">${inspectorTab === 'obs' ? obsBodyHtml : (inspectorTab === 'pricing' ? pricingBodyHtml : (inspectorTab === 'supply' ? renderSupplyChainTabHtml(p, d) : listingBodyHtml))}</div>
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

// ---------- 审核写操作 API ----------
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
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    });
    invalidateProductDetail(pid);
    await loadAll(false);
    showToast(updated.sourcing?.compliance_status === 'green' ? '已保存并合规通过' : '已保存', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function saveBullets(pid) {
  const bulletsEl = document.getElementById('bulletsEdit_' + pid);
  if (!bulletsEl) return;
  const titleEl = document.getElementById('title_' + pid);
  const payload = { bullet_points: bulletsEl.value.split('\n').map(s => s.trim()).filter(Boolean) };
  if (titleEl) payload.title = titleEl.value;
  try {
    const updated = await apiFetch(`/api/products/${pid}/review`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    });
    getComposerDraft(pid).editingBullets = false;
    saveDraftsToSession();
    invalidateProductDetail(pid);
    await loadAll(false);
    showToast(updated.sourcing?.compliance_status === 'green' ? '卖点已保存，合规检查通过' : '卖点已保存', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function savePricing(pid) {
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const pricing = getEffectivePricingDraft(p);
  try {
    await apiFetch(`/api/products/${pid}/review`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pricing }),
    });
    getComposerDraft(pid).pricingDraft = null;
    saveDraftsToSession();
    invalidateProductDetail(pid);
    await loadAll(false);
    showToast('定价已保存并同步前台售价', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function localizeProduct(pid) {
  if (localizingPid) return;
  localizingPid = pid;
  const p = _getFullOrSummaryProduct(pid);
  if (p && currentPage === 'review') renderProductDetail(p, false);
  try {
    await apiFetch(`/api/products/${pid}/localize`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ locales: ['de', 'ja'] }),
    });
    getComposerDraft(pid).previewLocale = 'de';
    saveDraftsToSession();
    localizingPid = null;
    invalidateProductDetail(pid);
    await loadAll(false);
    showToast('已生成德语与日语文案', 'ok');
  } catch (err) {
    localizingPid = null;
    await loadAll(false);
    showToast(err.message, 'err');
  }
}

async function toggleAdopt(pid, aid, checked) {
  const p = _getFullOrSummaryProduct(pid);
  if (!p) return;
  const ids = (p.generated_assets || []).filter(a => a.asset_id === aid ? checked : a.adopted).map(a => a.asset_id);
  try {
    await apiFetch(`/api/products/${pid}/review`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ adopted_asset_ids: ids }),
    });
    invalidateProductDetail(pid);
    await loadAll(false);
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function enqueueProductJob(url, body, pid) {
  try {
    const job = await apiFetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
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
    const p = _getFullOrSummaryProduct(pid);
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
    const p = _getFullOrSummaryProduct(pid);
    if (p && currentPage === 'review') renderProductDetail(p, false);
  }
  return job;
}

async function rejectProduct(pid) {
  try {
    await apiFetch(`/api/products/${pid}/reject`, { method: 'POST' });
    invalidateProductDetail(pid);
    await loadAll(false);
    showToast('已淘汰', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function deleteProduct(pid) {
  if (!confirm('确认删除该记录？')) return;
  try {
    await apiFetch(`/api/products/${pid}`, { method: 'DELETE' });
    invalidateProductDetail(pid);
    await loadAll(false);
    showToast('已删除', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function unpublishProduct(pid) {
  try {
    await apiFetch(`/api/products/${pid}/unpublish`, { method: 'POST' });
    invalidateProductDetail(pid);
    await loadAll(false);
    showToast('已从自研商城下架', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function confirmProductSupplier(pid, quoteId, role = 'primary') {
  try {
    const res = await apiFetch(`/api/products/${pid}/suppliers/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ quote_id: quoteId, role }),
    });
    if (res && res.product && res.product.product_id) {
      productDetailCache[pid] = res.product;
    } else {
      invalidateProductDetail(pid);
    }
    await loadAll(false);
    showToast(role === 'primary' ? '已锁定主供应商并同步更新采购成本' : '已设为备用供应商', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function updateSupplierSample(pid, quoteId, sampleStatus) {
  try {
    const note = sampleStatus === 'passed' ? '实物打样质检通过' : '已登记寄样并跟进品质';
    const res = await apiFetch(`/api/products/${pid}/suppliers/${encodeURIComponent(quoteId)}/sample`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sample_status: sampleStatus, sample_note: note }),
    });
    if (res && res.product && res.product.product_id) {
      productDetailCache[pid] = res.product;
    } else {
      invalidateProductDetail(pid);
    }
    renderReviewPage();
    showToast(sampleStatus === 'passed' ? '已确认样品合格' : '已更新为寄样核验中', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function submitCustomSupplierQuote(pid) {
  const name = (document.getElementById('customSupName_' + pid)?.value || '').trim();
  const region = (document.getElementById('customSupRegion_' + pid)?.value || '').trim();
  const unit_cost_usd = Number(document.getElementById('customSupCost_' + pid)?.value || 0);
  const moq = Number(document.getElementById('customSupMoq_' + pid)?.value || 50);
  const lead_time_days = Number(document.getElementById('customSupLead_' + pid)?.value || 7);
  const certifications = (document.getElementById('customSupCert_' + pid)?.value || '').trim() || 'CE / RoHS';
  const set_primary = !!document.getElementById('customSupPrimary_' + pid)?.checked;
  if (!name || !region || unit_cost_usd <= 0) {
    return showToast('请完整填写工厂名称、产业带与有效拿货价', 'err');
  }
  try {
    const res = await apiFetch(`/api/products/${pid}/suppliers/custom`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, region, unit_cost_usd, moq, lead_time_days, certifications, set_primary }),
    });
    getComposerDraft(pid).showCustomSupplier = false;
    saveDraftsToSession();
    if (res && res.product && res.product.product_id) {
      productDetailCache[pid] = res.product;
    } else {
      invalidateProductDetail(pid);
    }
    await loadAll(false);
    showToast(set_primary ? `已录入「${name}」并锁定为主供应商` : `已录入候选报价「${name}」`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function publishProduct(pid, immediate, channel = 'self_hosted') {
  try {
    await apiFetch(`/api/products/${pid}/publish`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ publish_immediately: immediate, channel }),
    });
    invalidateProductDetail(pid);
    await loadAll(false);
    showToast(immediate ? (channel === 'shopify' ? '已推送 Shopify' : '已上架自研商城') : '已存草稿', 'ok');
  } catch (err) {
    await loadAll(false);
    const msg = String(err.message || '');
    if (msg.includes('供应链')) {
      setInspectorTab(pid, 'supply');
    }
    showToast(msg, 'err');
  }
}

async function quickLaunchAdCampaign(pid) {
  try {
    const res = await apiFetch('/api/growth/campaigns', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ product_id: pid, daily_budget_usd: 40, target_roas: 2.5 }),
    });
    const cnt = Number(res.created || (res.campaigns || []).length);
    showToast(`已为商品创建 ${cnt} 组推流投放计划`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function syncPendingVideoTasks(pid) {
  try {
    const data = await apiFetch(`/api/products/${pid}/sync-video-tasks`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}),
    });
    const res = (data && data.result) || {};
    invalidateProductDetail(pid);
    await loadAll(false);
    if (Number(res.completed || 0) > 0) showToast(`已从云端取回 ${res.completed} 条成品视频`, 'ok');
    else if (Number(res.failed || 0) > 0) showToast((res.messages && res.messages[0]) || '云端视频任务已失败', 'err');
    else showToast((res.messages && res.messages[0]) || '云端仍在转存中，请稍后再试', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}
