/* ============================================================
   系统、工作流引擎与压测台模块：原生 DAG 拓扑、L2 记忆反哺、100x 隔离压测
   ============================================================ */

function _cleanDagNodeTitle(raw) {
  return String(raw || '')
    .replace(/^\d+\.\s*/, '')
    .replace(/\s*\([^)]*\)$/, '')
    .trim();
}

function renderSystemPage(animate = false) {
  const s = sysStatus || {};
  const dagNodes = (workflowActiveData && workflowActiveData.nodes) || [];
  const offOn = !!s.offline_demo;

  const nodesTrackHtml = dagNodes.length ? `
    <div class="dag-stepper-grid">
      ${dagNodes.map((n, i) => `
        <div class="dag-step-card">
          <span class="dag-step-idx tabular">0${i + 1}</span>
          <strong class="dag-step-title" title="${escapeHtml(_cleanDagNodeTitle(n.display_name || n.prefix || n.id))}">${escapeHtml(_cleanDagNodeTitle(n.display_name || n.prefix || n.id))}</strong>
        </div>
      `).join('')}
    </div>
  ` : '';

  const heroEl = document.getElementById('sysHero');
  if (heroEl) {
    heroEl.innerHTML = `
      <div class="card card-pad sys-hero spot-card">
        <div class="sys-hero-head">
          <div class="sys-hero-left">
            <span style="font-size:15px;font-weight:700;color:var(--text);">运行编排与引擎</span>
            <span class="badge ${offOn ? 'badge-draft' : 'badge-published'}">${offOn ? '本地全栈仿真模式' : '混合在线模式'}</span>
          </div>
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
            <button class="btn ${offOn ? 'btn-primary' : 'btn-secondary'} btn-sm" onclick="toggleOfflineDemo(${!offOn})">${offOn ? '恢复在线模式' : '切至纯本地演示'}</button>
            <a class="btn btn-ghost btn-sm" href="/api/workflow/export" download="ecom_workflow_v2.json">导出编排配置</a>
          </div>
        </div>
        ${nodesTrackHtml}
      </div>
    `;
  }

  const cards = [
    { name: '文案与决策大模型', val: s.llm?.model || '-', ok: s.llm?.configured, extra: s.llm?.configured ? '在线连通' : '本地高保真' },
    { name: '商业主图引擎', val: s.image?.model || '-', ok: s.image?.configured, extra: s.image?.configured ? '在线连通' : '本地影棚渲染' },
    { name: '商品短视频引擎', val: s.video?.model || '-', ok: s.video?.configured, extra: s.video?.configured ? '在线连通' : '动效直出' },
    { name: '商城渠道连接', val: s.shopify?.configured ? '外部独立站 + 站内商城' : '本地自研独立站', ok: true, extra: s.self_store_url || '/store' },
  ];

  const gridEl = document.getElementById('sysGrid');
  if (gridEl) {
    gridEl.innerHTML = cards.map((c, idx) => `
      <div class="kpi-shell${animate ? ' stagger-in' : ''}" style="--i:${idx};">
        <div class="kpi-cell" style="cursor:default;">
          <div class="kpi-top-row">
            <span class="kpi-label">${escapeHtml(c.name)}</span>
            <span class="dot ${c.ok ? 'dot-ok' : 'dot-mock'}" title="${escapeHtml(c.extra)}"></span>
          </div>
          <div class="sys-card-val tabular" title="${escapeHtml(c.val)}">${escapeHtml(c.val)}</div>
          <div class="kpi-sub tabular">${escapeHtml(c.extra)}</div>
        </div>
      </div>
    `).join('');
  }

  renderStoreMemoryPanel();
  renderStressBenchPanel();
}

function renderStoreMemoryPanel() {
  const wrap = document.getElementById('sysMemoryWrap');
  if (!wrap) return;
  const rules = Array.isArray(storeMemoryData?.rules) ? storeMemoryData.rules : [];
  const totalRules = Number(storeMemoryData?.rule_count || rules.length);
  const scopeLabel = {
    sourcing: '选品',
    copy: '文案',
    visual: '主图',
    video: '视频',
  };

  const rowsHtml = rules.length ? rules.map(r => {
    const isPinned = !!r.pinned;
    const isAuto = r.source !== 'manual';
    return `
      <div class="memory-rule-item ${isPinned ? 'is-pinned' : ''}">
        <div style="display:flex;align-items:center;gap:8px;min-width:0;flex:1;">
          <span class="badge ${isPinned ? 'badge-published' : 'badge-neutral'}">${escapeHtml(scopeLabel[r.rule_type] || '视觉')}</span>
          <span class="badge ${isAuto ? 'badge-draft' : 'badge-neutral'}">${isAuto ? '自动沉淀' : '人工锁定'}</span>
          <span style="font-size:12.5px;color:var(--text);word-break:break-word;">${escapeHtml(r.content)}</span>
        </div>
        <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
          <span class="tabular" style="font-size:11px;color:var(--text-muted);">${formatShortTime(r.updated_at)}</span>
          <button type="button" class="btn btn-ghost btn-sm" onclick="toggleStoreMemoryPin('${escapeHtml(r.rule_id)}', ${!isPinned})">${isPinned ? '取消置顶' : '置顶'}</button>
          <button type="button" class="btn btn-danger-ghost btn-sm" onclick="deleteStoreMemoryRule('${escapeHtml(r.rule_id)}')">删除</button>
        </div>
      </div>
    `;
  }).join('') : `<div style="font-size:12px;color:var(--text-muted);padding:12px 0;">暂无规则，可从左侧经营或审稿记录提炼记忆</div>`;

  wrap.innerHTML = `
    <div class="card card-pad memory-panel">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
        <div>
          <strong style="font-size:14px;color:var(--text);">AI 店群记忆（L2 长效规则 · ${totalRules} 条）</strong>
          <div style="font-size:12px;color:var(--text-secondary);margin-top:2px;">置顶规则与盈利反馈规则将自动注入下次选品、文案、生图与视频决策。</div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <button type="button" class="btn btn-shopify btn-sm" onclick="syncMemoryFromPerformance()">从盈利经营反哺记忆</button>
          <button type="button" class="btn btn-secondary btn-sm" onclick="distillStoreMemory()">从审稿提炼</button>
          <button type="button" class="btn btn-ghost btn-sm" onclick="clearAiStoreMemory()">清空自动沉淀</button>
        </div>
      </div>
      <div class="memory-add-row">
        <select id="memoryScopeSelect" class="select" style="width:110px;">
          <option value="visual" selected>视觉主图</option>
          <option value="sourcing">选品</option>
          <option value="video">视频</option>
          <option value="copy">文案</option>
        </select>
        <input id="memoryRuleInput" class="input" style="flex:1;min-width:220px;" type="text" placeholder="输入店群规则（例：主图保留暖色自然光与桌面木纹质感）" />
        <label style="display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--text-secondary);cursor:pointer;">
          <input id="memoryPinCheck" type="checkbox" checked /> 置顶常驻
        </label>
        <button type="button" class="btn btn-primary btn-sm" onclick="addStoreMemoryRule()">写入记忆</button>
      </div>
      <div class="memory-rule-list">${rowsHtml}</div>
    </div>
  `;
}

function renderStressBenchPanel() {
  const wrap = document.getElementById('sysStressWrap');
  if (!wrap) return;
  const r = lastStressResult;
  const t = r?.timings_ms || {};
  const metricsHtml = r ? `
    <div class="kpi-strip kpi-strip-4" style="margin-top:16px;margin-bottom:12px;">
      ${renderKpiCardHtml({ idx: 0, label: '全链路吞吐量', val: `${Number(r.throughput_sku_per_sec || 0).toFixed(1)} SKU/s` })}
      ${renderKpiCardHtml({ idx: 1, label: `总耗时（${r.sku_count} SKU）`, val: `${Number(t.total_ms || 0).toFixed(1)} ms` })}
      ${renderKpiCardHtml({ idx: 2, label: '真实成交与反哺', val: `${Number(r.orders_created || 0)} 单 · ${Number(r.memory_distilled || 0)} 记忆` })}
      ${renderKpiCardHtml({ idx: 3, label: '规则调优命中', val: `${Number(r.roas_rules_triggered || 0)} 条计划` })}
    </div>
    <div class="tabular" style="font-size:12px;color:var(--text-secondary);margin-top:10px;">
      分阶段耗能拆解：选品建库存开投放 <strong>${Number(t.batch_build_and_campaigns || 0).toFixed(1)} ms</strong> · 8 段仿真与记忆反哺 <strong>${Number(t.eight_stage_ticks_and_feedback || 0).toFixed(1)} ms</strong> · 全台聚合查询 <strong>${Number(t.dashboard_full_query || 0).toFixed(1)} ms</strong>
    </div>
  ` : `<div style="font-size:12px;color:var(--text-muted);margin-top:8px;">点击右侧按钮在临时隔离事务库运行完整 8 段闭环压测（绝不污染当前演示库）。</div>`;

  wrap.innerHTML = `
    <div class="card card-pad">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
        <div>
          <strong style="font-size:14px;color:var(--text);">100× 性能极限隔离压测控制台</strong>
          <div style="font-size:12px;color:var(--text-secondary);margin-top:2px;">一键验证批量选品写库、库存扣减、投放规则调优、履约签收与财务精确对账的真实极限耗时。</div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <button type="button" id="stressBtn500" class="btn btn-primary btn-sm" onclick="runStressBenchmark(500)">运行 500 SKU 隔离压测</button>
          <button type="button" id="stressBtn1000" class="btn btn-secondary btn-sm" onclick="runStressBenchmark(1000)">运行 1000 SKU 压测</button>
        </div>
      </div>
      ${metricsHtml}
    </div>
  `;
}

async function runStressBenchmark(skuCount = 500) {
  const b500 = document.getElementById('stressBtn500');
  const b1000 = document.getElementById('stressBtn1000');
  if (b500) b500.disabled = true;
  if (b1000) b1000.disabled = true;
  showToast(`正在独立隔离沙箱运行 ${skuCount} SKU 全链路压测...`, 'info');
  try {
    const res = await apiFetch('/api/sim/stress-test', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sku_count: skuCount, persist_to_live: false }),
    });
    lastStressResult = res;
    renderStressBenchPanel();
    showToast(`${skuCount} SKU 压测通过！耗时 ${Number(res.timings_ms?.total_ms || 0).toFixed(0)}ms`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  } finally {
    if (b500) b500.disabled = false;
    if (b1000) b1000.disabled = false;
  }
}

async function syncMemoryFromPerformance() {
  try {
    const res = await apiFetch('/api/sim/feedback-memory', { method: 'POST' });
    await loadAll(false);
    showToast(`已从真实投放与销售净利提炼 ${res.distilled_count || 0} 条高转化选品记忆`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function addStoreMemoryRule() {
  const rule_type = document.getElementById('memoryScopeSelect')?.value || 'visual';
  const content = (document.getElementById('memoryRuleInput')?.value || '').trim();
  const pinned = !!document.getElementById('memoryPinCheck')?.checked;
  if (!content) return showToast('请输入记忆规则内容', 'err');
  try {
    await apiFetch('/api/memory/rules', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ content, rule_type, pinned }),
    });
    const inp = document.getElementById('memoryRuleInput');
    if (inp) inp.value = '';
    await loadAll(false);
    showToast('已写入店群长效记忆', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function toggleStoreMemoryPin(ruleId, pinned) {
  try {
    await apiFetch(`/api/memory/rules/${encodeURIComponent(ruleId)}/pin`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pinned }),
    });
    await loadAll(false);
    showToast(pinned ? '已置顶规则' : '已取消置顶', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function deleteStoreMemoryRule(ruleId) {
  try {
    await apiFetch(`/api/memory/rules/${encodeURIComponent(ruleId)}`, { method: 'DELETE' });
    await loadAll(false);
    showToast('已删除该规则', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function distillStoreMemory() {
  try {
    const res = await apiFetch('/api/memory/distill', { method: 'POST' });
    await loadAll(false);
    showToast(`已从历史经营与返工提炼记忆，现有 ${res.rule_count || 0} 条规则`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function clearAiStoreMemory() {
  if (!confirm('确认清空非置顶的自动沉淀规则？')) return;
  try {
    const res = await apiFetch('/api/memory/clear', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ include_pinned: false }),
    });
    await loadAll(false);
    showToast(`已清理 ${res.removed || 0} 条规则`, 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function toggleOfflineDemo(enabled) {
  try {
    await apiFetch('/api/system/offline-demo', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled }),
    });
    await loadAll(false);
    showToast(enabled ? '已开启离线演示' : '已恢复在线模式', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}
