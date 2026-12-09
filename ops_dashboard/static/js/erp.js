/* ============================================================
   业财一体 ERP 模块：供应链库存、全科目真实 P&L 流水账与团队绩效
   ============================================================ */

function setErpTab(tab) {
  erpTab = ['supply', 'suppliers', 'finance', 'hr'].includes(tab) ? tab : 'supply';
  try { localStorage.setItem('ecom_erp_tab', erpTab); } catch (_) {}
  renderErpPage();
}

async function setErpRole(role) {
  erpRole = ['admin', 'ops', 'supply_chain', 'finance'].includes(role) ? role : 'admin';
  try { localStorage.setItem('ecom_erp_role', erpRole); } catch (_) {}
  await loadAll(false);
  showToast(`已切换为「${{ admin: '管理员', ops: '运营', supply_chain: '供应链', finance: '财务' }[erpRole]}」权限视角`, 'info');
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
    ['suppliers', '供应商名录'],
    ['finance', '财务流水与盈亏'],
    ['hr', '团队与绩效'],
  ];
  ctrl.innerHTML = `
    <div class="erp-role-pill">
      <span>当前视角</span>
      <div class="seg-mini">${roles.map(([id, lbl]) => `<button type="button" class="seg-mini-btn ${erpRole === id ? 'active' : ''}" onclick="setErpRole('${id}')">${lbl}</button>`).join('')}</div>
    </div>
    <div class="seg-tabs">${tabs.map(([id, lbl]) => `<button type="button" class="seg-tab ${erpTab === id ? 'active' : ''}" onclick="setErpTab('${id}')">${lbl}</button>`).join('')}</div>
  `;

  if (!erpData) {
    stage.innerHTML = `<div class="empty-center">加载 ERP 数据中...</div>`;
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
      const triggerTag = po.trigger_type === 'auto_low_stock' ? `<span class="badge badge-pending">低库存触发</span>` : `<span class="badge badge-neutral">人工补货</span>`;
      const statusBadge = isPending ? `<span class="badge badge-draft"><span class="badge-dot"></span>待入库</span>` : `<span class="badge badge-published"><span class="badge-dot"></span>已入库</span>`;
      return `
        <tr>
          <td class="tabular"><strong>${escapeHtml(po.po_id)}</strong></td>
          <td><div class="prod-name" title="${escapeHtml(po.product_title)}">${escapeHtml(po.product_title)}</div><div class="prod-id tabular">${escapeHtml(po.sku)} · ${escapeHtml(po.supplier_name)}</div></td>
          <td>${triggerTag}</td>
          <td class="num-col"><strong>+${Number(po.qty || 0)} 件</strong></td>
          <td class="num-col">${formatMoney(po.total_cost_usd || 0, 2)}</td>
          <td>${statusBadge}</td>
          <td class="tabular" style="color:var(--text-secondary);">${isPending ? escapeHtml(po.created_by) : `${escapeHtml(po.received_by)} · ${formatShortTime(po.received_at)}`}</td>
          <td style="text-align:right;">${isPending ? `<button type="button" class="btn btn-shopify btn-sm" onclick="receiveErpPo('${escapeHtml(po.po_id)}')">确认入库</button>` : `<span style="font-size:11.5px;color:var(--text-muted);">已入账</span>`}</td>
        </tr>
      `;
    }).join('');

    const invRowsHtml = invList.map(item => {
      const stockCls = item.is_out_of_stock ? 'badge-failed' : (item.is_low_stock ? 'badge-pending' : 'badge-published');
      const stockTxt = item.is_out_of_stock ? '售罄 0' : (item.is_low_stock ? `预警 ${item.stock_qty} 件` : `正常 ${item.stock_qty} 件`);
      const ownerOpts = empList.map(e => `<option value="${escapeHtml(e.emp_id)}" ${e.emp_id === item.owner_id ? 'selected' : ''}>${escapeHtml(e.name)} (${escapeHtml(e.department)})</option>`).join('');
      const linkedProd = (allProducts || []).find(p => p.product_id === item.product_id);
      const priSup = linkedProd?.primary_supplier_name ? escapeHtml(linkedProd.primary_supplier_name) : '待确认主厂';
      return `
        <tr>
          <td class="tabular"><strong>${escapeHtml(item.sku)}</strong></td>
          <td><div class="prod-name" title="${escapeHtml(item.raw_title)}" style="cursor:pointer;" onclick="goPage('review', {filter:'all', productId:'${escapeHtml(item.product_id)}'})">${escapeHtml(item.raw_title)}</div><div class="cell-sub-ellipsis tabular">${priSup} · ${escapeHtml(item.warehouse)} · 安全线 ${item.safety_stock} 件</div></td>
          <td><select class="owner-select" onchange="updateErpOwner('${escapeHtml(item.product_id)}', this.value)">${ownerOpts}</select></td>
          <td><span class="badge ${stockCls} tabular"><span class="badge-dot"></span>${stockTxt}</span></td>
          <td class="num-col">${formatMoney(item.unit_cost_usd || 0, 2)}</td>
          <td style="text-align:right;"><button type="button" class="btn btn-secondary btn-sm" onclick="createErpPo('${escapeHtml(item.product_id)}', 20)">+20 补货</button></td>
        </tr>
      `;
    }).join('');

    stage.innerHTML = `
      <div class="kpi-strip kpi-strip-4">${kpis.map((c, idx) => renderKpiCardHtml({ ...c, idx })).join('')}</div>
      <div class="card">
        <div class="card-head"><h2>采购补货单</h2><span class="tabular" style="font-size:12px;color:var(--text-secondary);">展示近期 ${poList.length} 单</span></div>
        <div class="table-wrap"><table class="table"><thead><tr><th>采购单号</th><th>SKU 与供应商</th><th>触发方式</th><th class="num-col">补货量</th><th class="num-col">采购总额</th><th>状态</th><th>经办与时间</th><th style="text-align:right;">操作</th></tr></thead><tbody>${poRowsHtml || '<tr><td colspan="8" style="text-align:center;color:var(--text-muted);">暂无采购单</td></tr>'}</tbody></table></div>
      </div>
      <div class="card">
        <div class="card-head"><h2>SKU 库存台账</h2><span class="tabular" style="font-size:12px;color:var(--text-secondary);">共 ${erpData.sku_count || invList.length} 个 SKU（当前展示 ${invList.length} 条）</span></div>
        <div class="table-wrap"><table class="table"><thead><tr><th>SKU 编码</th><th>商品与仓库</th><th>负责人</th><th>实时库存</th><th class="num-col">采购单价</th><th style="text-align:right;">操作</th></tr></thead><tbody>${invRowsHtml || '<tr><td colspan="6" style="text-align:center;color:var(--text-muted);">暂无库存记录</td></tr>'}</tbody></table></div>
      </div>
    `;
    return;
  }

  if (erpTab === 'suppliers') {
    const dir = erpSuppliersData || { summary: {}, suppliers: [] };
    const sSum = dir.summary || {};
    const supList = dir.suppliers || [];
    const supKpis = [
      { label: '合作源头工厂', val: `${Number(sSum.supplier_count ?? supList.length)} 家` },
      { label: '平均准时交付率', val: `${Number(sSum.avg_on_time_rate_pct || 0).toFixed(1)}%` },
      { label: '已锁厂 SKU 数', val: `${Number(sSum.confirmed_sku_count || 0)} 款` },
      { label: '累计采购单总额', val: formatMoney(sSum.total_po_usd || 0, 2) },
    ];
    const supRowsHtml = supList.map(s => `
      <tr>
        <td>
          <div class="cell-main-ellipsis"><strong>${escapeHtml(s.name)}</strong></div>
          <div class="cell-sub-ellipsis tabular">${escapeHtml(s.region)} · ${escapeHtml(s.contact_channel || '直联')}</div>
        </td>
        <td>
          <div class="cell-main-ellipsis">${escapeHtml(s.specialty_category)}</div>
          <div class="cell-sub-ellipsis tabular">${escapeHtml(s.certifications || 'ISO9001')}</div>
        </td>
        <td class="tabular">${Number(s.moq || 50)} 件 · ${Number(s.lead_time_days || 7)} 天</td>
        <td class="num-col">${Number(s.on_time_rate_pct || 0).toFixed(1)}% · ${Number(s.rating || 4.8).toFixed(1)} 分</td>
        <td class="num-col">
          <div class="tabular" style="font-weight:700;color:var(--text);">${Number(s.primary_sku_count || 0)} 主供 · ${Number(s.po_count || 0)} 单</div>
          <div class="cell-sub-ellipsis tabular">${formatMoney(s.po_total_usd || 0, 2)}</div>
        </td>
      </tr>
    `).join('');

    stage.innerHTML = `
      <div class="kpi-strip kpi-strip-4">${supKpis.map((c, idx) => renderKpiCardHtml({ ...c, idx })).join('')}</div>
      <div class="card hr-add-bar">
        <strong style="font-size:12.5px;">新增合作工厂</strong>
        <input id="supNewName" class="input" style="width:165px;" type="text" placeholder="工厂全称" />
        <input id="supNewRegion" class="input" style="width:120px;" type="text" placeholder="产业带 如 浙江义乌" />
        <select id="supNewCat" class="select" style="width:110px;">
          <option value="智能家居">智能家居</option>
          <option value="便携咖啡">便携咖啡</option>
          <option value="桌面效率">桌面效率</option>
          <option value="宠物科技">宠物科技</option>
          <option value="户外露营">户外露营</option>
          <option value="运动康复">运动康复</option>
          <option value="车载数码">车载数码</option>
          <option value="居家收纳" selected>居家收纳</option>
        </select>
        <input id="supNewCert" class="input" style="width:120px;" type="text" value="CE / RoHS" placeholder="认证资质" />
        <input id="supNewMoq" class="input tabular" style="width:82px;" type="number" min="1" value="50" title="起订量" />
        <input id="supNewLead" class="input tabular" style="width:74px;" type="number" min="1" value="6" title="交期(天)" />
        <button type="button" class="btn btn-primary btn-sm" onclick="createErpSupplier()">加入名录</button>
      </div>
      <div class="card">
        <div class="card-head"><h2>合作工厂与资质名录</h2><span class="tabular" style="font-size:12px;color:var(--text-secondary);">共 ${supList.length} 家认证工厂</span></div>
        <div class="table-wrap">
          <table class="table fixed-compact-table">
            <colgroup><col style="width:28%;"><col style="width:22%;"><col style="width:15%;"><col style="width:15%;"><col style="width:20%;"></colgroup>
            <thead><tr><th>工厂与产业带</th><th>主营与认证</th><th>起订与交期</th><th class="num-col">准时与评分</th><th class="num-col">主供与采购额</th></tr></thead>
            <tbody>${supRowsHtml || '<tr><td colspan="5" style="text-align:center;color:var(--text-muted);">暂无合作供应商</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    `;
    return;
  }

  if (erpTab === 'finance') {
    const kpis = [
      { label: '销售总收入', val: formatMoney(fin.revenue_usd || 0, 2) },
      { label: '真实经营净利润', val: formatMoney(fin.operating_net_profit_usd || 0, 2) },
      { label: '广告推流投入', val: formatMoney(fin.ad_spend_usd || 0, 2) },
      { label: '退款与红字冲账', val: formatMoney(fin.refund_usd || 0, 2) },
    ];
    const entries = (fin.entries || []).filter(e => erpFinFilter === 'all' || e.category === erpFinFilter);
    const finTabs = [
      ['all', '全部'],
      ['revenue', '销售收入'],
      ['cogs', '已售成本'],
      ['ad_spend', '广告投放'],
      ['shipping', '物流'],
      ['payment_fee', '收单费'],
      ['coupon_discount', '优惠折扣'],
      ['refund', '售后退款'],
      ['procurement', '采购支出'],
    ];

    stage.innerHTML = `
      <div class="kpi-strip kpi-strip-4">${kpis.map((c, idx) => renderKpiCardHtml({ ...c, idx })).join('')}</div>
      <div class="pnl-formula-bar tabular">
        <div>
          原价营收 <strong>${formatMoney(fin.revenue_usd || 0, 2)}</strong>
          − 优惠券 <strong>${formatMoney(fin.coupon_discount_usd || 0, 2)}</strong>
          − 退款 <strong>${formatMoney(fin.refund_usd || 0, 2)}</strong>
          − 净货值 <strong>${formatMoney(fin.cogs_usd || 0, 2)}</strong>
          − 广告 <strong>${formatMoney(fin.ad_spend_usd || 0, 2)}</strong>
          − 物流 <strong>${formatMoney(fin.shipping_usd || 0, 2)}</strong>
          − 收单费 <strong>${formatMoney(fin.payment_fee_usd || 0, 2)}</strong>
          − AI 费 <strong>${formatMoney(fin.ai_cost_usd || 0, 2)}</strong>
          = 真实经营净利 <strong style="color:${Number(fin.operating_net_profit_usd || 0) >= 0 ? 'var(--accent-primary)' : 'var(--danger)'};">${formatMoney(fin.operating_net_profit_usd || 0, 2)}</strong>
        </div>
      </div>
      <div class="card">
        <div class="card-head">
          <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;">
            <h2>全科目财务总账流水</h2>
            <div class="seg-mini">${finTabs.map(([id, lbl]) => `<button type="button" class="seg-mini-btn ${erpFinFilter === id ? 'active' : ''}" onclick="setErpFinFilter('${id}')">${lbl}</button>`).join('')}</div>
          </div>
          <button type="button" class="btn btn-primary btn-sm" onclick="exportErpFinanceCsv()">导出对账单</button>
        </div>
        <div class="table-wrap">
          <table class="table">
            <thead><tr><th>流水号</th><th>记账时间</th><th>科目</th><th>业务单据</th><th class="num-col">收支金额</th><th>备注</th></tr></thead>
            <tbody>
              ${entries.map(e => `
                <tr>
                  <td class="tabular">${escapeHtml(e.entry_id)}</td>
                  <td class="tabular" style="color:var(--text-secondary);">${formatShortTime(e.created_at)}</td>
                  <td><span class="badge ${e.direction === 'in' ? 'badge-published' : (e.category === 'procurement' ? 'badge-draft' : 'badge-neutral')}">${escapeHtml(e.category_label)}</span></td>
                  <td class="tabular">${escapeHtml(e.ref_id)}</td>
                  <td class="num-col" style="font-weight:700;color:${e.direction === 'in' ? 'var(--accent-primary)' : 'var(--text)'};">${e.direction === 'in' ? '+' : '-'}${formatMoney(Math.abs(e.amount_usd || 0), 2)}${Number(e.amount_usd) < 0 ? '（红字冲回）' : ''}</td>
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
      <select id="hrNewRole" class="select" style="width:130px;"><option value="ops" selected>运营</option><option value="supply_chain">供应链</option><option value="finance">财务</option></select>
      <input id="hrNewPct" class="input tabular" style="width:110px;" type="number" step="0.5" min="0" max="50" value="6" title="提成比例" />
      <button type="button" class="btn btn-primary btn-sm" onclick="createErpEmployee()">添加</button>
      <span class="tabular" style="margin-left:auto;font-size:12px;color:var(--text-secondary);">团队累计提成：<strong style="color:var(--text);">${formatMoney(totalComm, 2)}</strong></span>
    </div>
    <div class="card">
      <div class="card-head"><h2>团队绩效</h2><span class="tabular" style="font-size:12px;color:var(--text-secondary);">共 ${empList.length} 人</span></div>
      <div class="table-wrap">
        <table class="table">
          <thead><tr><th>成员</th><th>角色权限</th><th class="num-col">负责 SKU</th><th class="num-col">出单数</th><th class="num-col">贡献营收</th><th class="num-col">贡献净利</th><th class="num-col">预估提成</th></tr></thead>
          <tbody>
            ${empList.map(e => `
              <tr>
                <td><strong>${escapeHtml(e.name)}</strong><div class="prod-id tabular">${escapeHtml(e.emp_id)} · ${escapeHtml(e.department)}</div></td>
                <td><span class="badge badge-neutral">${escapeHtml(e.role_label)}</span></td>
                <td class="num-col">${Number(e.sku_count || 0)}</td>
                <td class="num-col">${Number(e.orders_count || 0)} 单</td>
                <td class="num-col">${formatMoney(e.revenue_usd || 0, 2)}</td>
                <td class="num-col">${formatMoney(e.net_profit_usd || 0, 2)}</td>
                <td class="num-col"><div class="tabular" style="font-weight:700;color:var(--text);">${formatMoney(e.estimated_commission_usd || 0, 2)}</div><div class="prod-id tabular">提成 ${Number(e.commission_pct || 0)}%</div></td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

async function createErpPo(pid, qty = 20) {
  try {
    const po = await apiFetch('/api/erp/purchase-orders', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ product_id: pid, qty }),
    });
    await loadAll(false);
    showToast(`已生成采购补货单 ${po.po_id} (+${qty} 件)`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function receiveErpPo(poId) {
  try {
    const po = await apiFetch(`/api/erp/purchase-orders/${poId}/receive`, { method: 'POST' });
    await loadAll(false);
    showToast(`采购单 ${po.po_id} 已入库（+${po.qty} 件已回补）`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function updateErpOwner(pid, ownerId) {
  try {
    await apiFetch(`/api/erp/inventory/${pid}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner_id: ownerId }),
    });
    await loadAll(false);
    showToast('已更新商品负责人与绩效归属', 'ok');
  } catch (err) {
    await loadAll(false);
    showToast(err.message, 'err');
  }
}

async function createErpSupplier() {
  const name = (document.getElementById('supNewName')?.value || '').trim();
  const region = (document.getElementById('supNewRegion')?.value || '').trim();
  const specialty_category = document.getElementById('supNewCat')?.value || '居家收纳';
  const certifications = (document.getElementById('supNewCert')?.value || '').trim() || 'ISO9001';
  const moq = Number(document.getElementById('supNewMoq')?.value || 50);
  const lead_time_days = Number(document.getElementById('supNewLead')?.value || 6);
  if (!name || !region) return showToast('请填写工厂名称与所在产业带地区', 'err');
  try {
    erpSuppliersData = await apiFetch('/api/erp/suppliers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, region, specialty_category, certifications, moq, lead_time_days }),
    });
    renderErpPage();
    showToast(`已将「${name}」加入合作工厂名录`, 'ok');
  } catch (err) {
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
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, department, role, commission_pct }),
    });
    const nameEl = document.getElementById('hrNewName');
    if (nameEl) nameEl.value = '';
    await loadAll(false);
    showToast(`已新增成员「${name}」`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function exportErpFinanceCsv() {
  try {
    const res = await fetch('/api/erp/finance/export.csv', { headers: { 'X-ERP-Role': erpRole } });
    if (!res.ok) {
      let msg = `导出失败（${res.status}）`;
      try { const d = await res.json(); if (d && d.detail) msg = d.detail; } catch (_) {}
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
