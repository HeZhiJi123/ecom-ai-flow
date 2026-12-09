/* ============================================================
   跨境履约与订单售后模块（6 段跨境物流、异常核验、RMA 退货回库与业财拆解）
   ============================================================ */

const SHIPMENT_LABELS = {
  paid: '已支付待配货',
  allocated: '仓储拣货配货',
  packed: '已打包贴单',
  customs: '出口清关申报',
  in_transit: '国际干线运输',
  delivered: '已妥投签收',
  exception: '清关/派送异常',
  refunded: '已售后退款',
};

function setFulfillmentTab(tab) {
  fulfillmentTab = tab === 'orders' ? 'orders' : 'board';
  try { localStorage.setItem('ecom_fulfillment_tab', fulfillmentTab); } catch (_) {}
  renderFulfillmentPage();
}

async function setFulfillmentStatusFilter(st) {
  fulfillmentStatusFilter = st || 'all';
  const stParam = fulfillmentStatusFilter !== 'all' ? `&status=${encodeURIComponent(fulfillmentStatusFilter)}` : '';
  fulfillmentData = await apiFetch(`/api/fulfillment/shipments?limit=24${stParam}`);
  renderFulfillmentPage();
}

function renderFulfillmentPage() {
  const ctrl = document.getElementById('fulfillmentHeaderControls');
  const kpiWrap = document.getElementById('ordersKpiStrip');
  const mainWrap = document.getElementById('ordersTableWrap');
  const countEl = document.getElementById('ordersTableCount');
  if (!mainWrap) return;

  if (ctrl) {
    ctrl.innerHTML = `
      <div class="seg-tabs">
        <button type="button" class="seg-tab ${fulfillmentTab === 'board' ? 'active' : ''}" onclick="setFulfillmentTab('board')">6 段跨境物流看板</button>
        <button type="button" class="seg-tab ${fulfillmentTab === 'orders' ? 'active' : ''}" onclick="setFulfillmentTab('orders')">订单与售后明细</button>
      </div>
    `;
  }

  const shipCounts = fulfillmentData?.counts || {};
  const shipItems = fulfillmentData?.items || [];
  const totalRevenue = Number(
    ordersSummary?.total_revenue_usd ?? allOrders.reduce((s, o) => s + Number(o.total_usd || 0), 0)
  );
  const totalNet = Number(
    ordersSummary?.total_net_profit_usd ?? allOrders.reduce((s, o) => s + Number(o.net_profit_usd || 0), 0)
  );

  if (kpiWrap) {
    kpiWrap.innerHTML = [
      { label: '待处理运单', val: `${Number(shipCounts.paid || 0) + Number(shipCounts.allocated || 0) + Number(shipCounts.packed || 0)} 单` },
      { label: '在途与清关中', val: `${Number(shipCounts.customs || 0) + Number(shipCounts.in_transit || 0)} 单` },
      { label: '已妥投签收', val: `${Number(shipCounts.delivered || 0)} 单` },
      { label: '累计净利润', val: `${formatMoney(totalNet, 2)}`, sub: `累计营收 ${formatMoney(totalRevenue, 2)}` },
    ].map((c, idx) => renderKpiCardHtml({ ...c, idx })).join('');
  }

  if (fulfillmentTab === 'orders') {
    return renderOrdersPage();
  }

  const states = [
    ['all', `全部 ${Number(fulfillmentData?.total || shipItems.length)}`],
    ['paid', `待配货 ${shipCounts.paid || 0}`],
    ['allocated', `拣货 ${shipCounts.allocated || 0}`],
    ['packed', `打包 ${shipCounts.packed || 0}`],
    ['customs', `清关 ${shipCounts.customs || 0}`],
    ['in_transit', `干线 ${shipCounts.in_transit || 0}`],
    ['delivered', `妥投 ${shipCounts.delivered || 0}`],
    ['exception', `异常 ${shipCounts.exception || 0}`],
    ['refunded', `退货 ${shipCounts.refunded || 0}`],
  ];

  if (countEl) {
    countEl.textContent = `在管运单 ${fulfillmentData?.total || shipItems.length} 票`;
  }

  const pillsHtml = `
    <div class="filter-bar" style="padding:10px 14px;border-bottom:1px solid var(--border-subtle);flex-wrap:wrap;">
      ${states.map(([id, lbl]) => `
        <button type="button" class="filter-pill ${fulfillmentStatusFilter === id ? 'active' : ''}" onclick="setFulfillmentStatusFilter('${id}')">${lbl}</button>
      `).join('')}
    </div>
  `;

  const shipRows = shipItems.map(s => {
    const stLbl = s.status_label || SHIPMENT_LABELS[s.status] || s.status;
    const isErr = s.status === 'exception';
    const isDone = s.status === 'delivered';
    const isRef = s.status === 'refunded';
    const badgeCls = isDone ? 'badge-published' : (isErr ? 'badge-failed' : (isRef ? 'badge-rejected' : 'badge-draft'));
    const nextAction = isErr
      ? `<button type="button" class="btn btn-shopify btn-sm" onclick="event.stopPropagation();resolveShipmentException('${escapeHtml(s.shipment_id)}')">放行</button>`
      : (!isDone && !isRef ? `<button type="button" class="btn btn-primary btn-sm" onclick="event.stopPropagation();advanceShipment('${escapeHtml(s.shipment_id)}')">推进</button>` : '');
    const titleZh = s.raw_title || s.product_title || s.product_id;
    const countryZh = formatCountryZh(s.destination_country || s.shipping_country);
    return `
      <tr onclick="openOrderModal('${escapeHtml(s.order_id)}')">
        <td>
          <div class="tabular cell-main-ellipsis" title="${escapeHtml(s.tracking_no)}"><strong>${escapeHtml(s.tracking_no)}</strong></div>
          <div class="cell-sub-ellipsis tabular">${escapeHtml(s.carrier || '云途专线')} · 订单 ${escapeHtml(s.order_id)}</div>
        </td>
        <td>
          <div class="prod-name" title="${escapeHtml(titleZh)}">${escapeHtml(titleZh)}</div>
          <div class="cell-sub-ellipsis tabular">${escapeHtml(s.customer_name || '')} · ${escapeHtml(countryZh)}</div>
        </td>
        <td>
          <span class="badge ${badgeCls}"><span class="badge-dot"></span>${escapeHtml(stLbl)}</span>
          ${s.exception_reason ? `<div class="cell-sub-ellipsis" style="color:var(--danger);">${escapeHtml(s.exception_reason)}</div>` : ''}
        </td>
        <td>
          <div class="ship-progress-wrap">
            <div class="progress-bar" style="width:56px;"><div class="progress-fill ${isDone ? 'done' : (isErr ? 'err' : '')}" style="width:${Number(s.progress_pct || 0)}%;"></div></div>
            <span class="tabular" style="font-size:11.5px;color:var(--text-secondary);">${Number(s.progress_pct || 0)}%</span>
          </div>
        </td>
        <td class="ship-ops-cell">
          <div class="ship-ops-group">
            <button type="button" class="btn btn-secondary btn-sm" onclick="event.stopPropagation();openOrderModal('${escapeHtml(s.order_id)}')">详情</button>
            ${nextAction}
          </div>
        </td>
      </tr>
    `;
  }).join('');

  mainWrap.innerHTML = `
    ${pillsHtml}
    <div class="table-wrap">
      <table class="table shipments-table">
        <colgroup>
          <col style="width:24%;">
          <col style="width:26%;">
          <col style="width:16%;">
          <col style="width:14%;">
          <col style="width:20%;">
        </colgroup>
        <thead><tr><th>物流单号与承运</th><th>商品与目的地</th><th>当前状态</th><th>履约进度</th><th style="text-align:right;">操作</th></tr></thead>
        <tbody>${shipRows || '<tr><td colspan="5" style="text-align:center;color:var(--text-muted);">暂无履约运单</td></tr>'}</tbody>
      </table>
    </div>
  `;
}

// 必须保留严格契约：只渲染订单明细行并调用 openOrderModal，绝不跳转审核台
function renderOrdersPage() {
  const totalOrders = Number(ordersSummary?.total_orders ?? allOrders.length);
  const countEl = document.getElementById('ordersTableCount');
  if (countEl) countEl.textContent = `共 ${totalOrders} 单`;

  const wrap = document.getElementById('ordersTableWrap');
  if (!wrap) return;
  if (!allOrders.length) {
    wrap.innerHTML = `<div class="empty-center"><span>暂无订单</span></div>`;
    return;
  }

  const rowsHtml = allOrders.map(o => {
    const thumb = o.hero_image_url || '';
    const netCls = Number(o.net_profit_usd || 0) >= 0 ? 'var(--text)' : 'var(--danger)';
    const stLbl = o.status === 'refunded' ? '已退货退款' : (SHIPMENT_LABELS[o.fulfillment_status || o.status] || '已付款');
    const badgeCls = o.status === 'refunded' ? 'badge-rejected' : 'badge-published';
    const titleZh = o.raw_title || o.product_title;
    const countryZh = formatCountryZh(o.shipping_country);
    return `
      <tr onclick="openOrderModal('${escapeHtml(o.order_id)}')">
        <td>
          <div class="tabular" style="font-weight:700;">${escapeHtml(o.order_id)}</div>
          <div class="prod-id tabular">${escapeHtml(o.tracking_no || formatShortTime(o.created_at))}</div>
        </td>
        <td>
          <div class="prod-cell">
            ${renderThumb(thumb, 'thumb-40')}
            <div style="min-width:0;">
              <div class="prod-name" title="${escapeHtml(titleZh)}">${escapeHtml(titleZh)}</div>
              <div class="prod-id tabular">×${o.quantity}${o.coupon_code ? ` · 券 ${escapeHtml(o.coupon_code)}` : ''}</div>
            </div>
          </div>
        </td>
        <td>
          <div>${escapeHtml(o.customer_name || '-')}</div>
          <div class="prod-id">${escapeHtml(countryZh)}</div>
        </td>
        <td class="num-col" style="font-weight:700;">${formatMoney(o.total_usd || 0, 2)}</td>
        <td class="num-col" style="font-weight:700;color:${netCls};">${formatMoney(o.net_profit_usd || 0, 2)}</td>
        <td><span class="badge ${badgeCls}"><span class="badge-dot"></span>${escapeHtml(stLbl)}</span></td>
        <td class="num-col" style="color:var(--text-secondary);">${formatShortTime(o.created_at)}</td>
      </tr>
    `;
  }).join('');

  wrap.innerHTML = `
    <div class="table-wrap">
      <table class="table">
        <thead><tr><th>订单 / 运单号</th><th>商品信息</th><th>买家与地区</th><th class="num-col">实付金额</th><th class="num-col">估算净利</th><th>履约状态</th><th class="num-col">下单时间</th></tr></thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
  `;
}

function closeOrderModal() {
  activeOrderModalId = null;
  if (typeof closeStageModal === 'function') closeStageModal();
}

function openOrderModal(orderId) {
  const ship = (fulfillmentData?.items || []).find(s => s.order_id === orderId);
  let o = allOrders.find(x => x.order_id === orderId);
  if (!o && ship) {
    const qty = Math.max(1, Number(ship.quantity || 1));
    const total = Number(ship.total_usd || 0);
    o = {
      order_id: ship.order_id,
      product_id: ship.product_id,
      product_title: ship.raw_title || ship.product_title || ship.product_id,
      raw_title: ship.raw_title || ship.product_title || ship.product_id,
      quantity: qty,
      total_usd: total,
      unit_price_usd: total / qty,
      shipping_country: ship.destination_country || '',
      tracking_no: ship.tracking_no || '',
      status: ship.status === 'refunded' ? 'refunded' : 'paid',
      locale: 'en',
      net_profit_usd: Number((total * 0.55 - 4.5).toFixed(2)),
      profit_breakdown: {
        cogs_usd: Number((total * 0.27).toFixed(2)),
        shipping_usd: Number(ship.shipping_cost_usd || 4.5),
        payment_fee_usd: Number((total * 0.029 + 0.3).toFixed(2)),
      },
    };
  }
  if (!o) return;
  stageModalPid = null;
  stageModalStage = null;
  activeOrderModalId = orderId;
  const bd = o.profit_breakdown || {};
  const thumb = o.hero_image_url || '';
  const unitPrice = Number(bd.unit_price_usd ?? o.unit_price_usd ?? (Number(o.total_usd || 0) / Math.max(1, Number(o.quantity || 1))));
  const netProfit = Number(bd.net_profit_usd ?? o.net_profit_usd ?? 0);
  const netCls = netProfit >= 0 ? 'var(--text)' : 'var(--danger)';
  const titleZh = o.raw_title || o.product_title;
  const countryZh = formatCountryZh(o.shipping_country);

  const shipBtns = ship && ship.status !== 'refunded'
    ? `
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:12px;flex-wrap:wrap;">
        ${ship.status === 'exception' ? `<button type="button" class="btn btn-shopify btn-sm" onclick="resolveShipmentException('${escapeHtml(ship.shipment_id)}')">核验放行</button>` : ''}
        ${ship.status !== 'delivered' && ship.status !== 'exception' ? `<button type="button" class="btn btn-primary btn-sm" onclick="advanceShipment('${escapeHtml(ship.shipment_id)}')">推进履约状态</button>` : ''}
        ${ship.status !== 'delivered' && ship.status !== 'exception' ? `<button type="button" class="btn btn-ghost btn-sm" onclick="flagShipmentException('${escapeHtml(ship.shipment_id)}')">标记异常</button>` : ''}
        <button type="button" class="btn btn-danger-ghost btn-sm" onclick="refundFulfillmentOrder('${escapeHtml(o.order_id)}')">RMA 退货退款并回库</button>
      </div>
    `
    : '';

  document.getElementById('stageModalTitle').textContent = `订单与业财拆解 · ${o.order_id}`;
  document.getElementById('stageModalKpis').innerHTML = `
    <div class="modal-kpi"><div class="modal-kpi-lbl">订单实收</div><div class="modal-kpi-val tabular">${formatMoney(o.total_usd || 0, 2)}</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">订单净利润</div><div class="modal-kpi-val tabular" style="color:${netCls};">${formatMoney(netProfit, 2)}</div></div>
    <div class="modal-kpi"><div class="modal-kpi-lbl">买家国家</div><div class="modal-kpi-val">${escapeHtml(countryZh)}</div></div>
  `;
  document.getElementById('stageModalBody').innerHTML = `
    <div style="display:flex;align-items:center;gap:12px;padding:12px;border-radius:10px;background:var(--surface-sub);border:1px solid var(--border);">
      ${renderThumb(thumb, 'thumb-48')}
      <div style="min-width:0;flex:1;">
        <div style="font-weight:700;color:var(--text);word-break:break-word;">${escapeHtml(titleZh)}</div>
        <div class="tabular" style="font-size:11.5px;color:var(--text-secondary);margin-top:3px;">
          ${escapeHtml(o.sku || o.product_id)} · 数量 ×${o.quantity} · 单价 ${formatMoney(unitPrice, 2)}
          ${o.tracking_no ? ` · 运单 ${escapeHtml(o.tracking_no)}` : ''}
        </div>
      </div>
      <span class="badge badge-published">${o.status === 'refunded' ? '已退货' : formatLocaleZh(o.locale)}</span>
    </div>
    <div class="profit-breakdown tabular" style="padding:12px;border-radius:10px;background:var(--surface-sub);border:1px solid var(--border);margin-top:10px;">
      <div class="profit-line"><span>已售货值成本</span><span>-${formatMoney(bd.cogs_usd || 0, 2)}</span></div>
      <div class="profit-line"><span>履约运费成本</span><span>-${formatMoney(bd.shipping_usd || 0, 2)}</span></div>
      <div class="profit-line"><span>收单通道手续费</span><span>-${formatMoney(bd.payment_fee_usd || 0, 2)}</span></div>
      ${Number(o.discount_usd || 0) > 0 ? `<div class="profit-line"><span>优惠券抵扣 (${escapeHtml(o.coupon_code || '')})</span><span>-${formatMoney(o.discount_usd || 0, 2)}</span></div>` : ''}
      <div class="profit-line" style="padding-top:6px;border-top:1px dashed var(--border);color:var(--text);font-weight:700;">
        <span>该单实际净利润</span>
        <span style="color:${netCls};">${formatMoney(netProfit, 2)}</span>
      </div>
    </div>
    ${shipBtns}
  `;
  document.getElementById('stageModal')?.classList.add('open');
}

async function advanceShipment(shipmentId) {
  try {
    const res = await apiFetch(`/api/fulfillment/shipments/${encodeURIComponent(shipmentId)}/advance`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}),
    });
    await loadAll(false);
    if (activeOrderModalId) openOrderModal(activeOrderModalId);
    showToast(`运单已推进至「${res.status_label || res.status}」`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function flagShipmentException(shipmentId) {
  try {
    await apiFetch(`/api/fulfillment/shipments/${encodeURIComponent(shipmentId)}/advance`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trigger_exception: true, exception_reason: '清关申报资料待补正' }),
    });
    await loadAll(false);
    showToast('已标记物流异常件，请核验后放行', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function resolveShipmentException(shipmentId) {
  try {
    const res = await apiFetch(`/api/fulfillment/shipments/${encodeURIComponent(shipmentId)}/resolve`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ memo: '已核验电子清关单证并放行' }),
    });
    await loadAll(false);
    showToast(`异常解除，继续派送（${res.status_label || ''}）`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function refundFulfillmentOrder(orderId) {
  if (!confirm('确认对该订单执行 RMA 退货退款，并将库存回补与财务红字冲账？')) return;
  try {
    const res = await apiFetch(`/api/fulfillment/orders/${encodeURIComponent(orderId)}/refund`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason: '买家申请退换货', restock: true }),
    });
    closeOrderModal();
    await loadAll(false);
    showToast(`已退货退款 ${formatMoney(res.refund_usd || 0, 2)}，库存已回补 +${res.restock_qty || 0} 件`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}
