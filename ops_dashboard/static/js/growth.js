/* ============================================================
   增长与推流模块：5 渠道投放赛马、6 级获客漏斗、CRM 客户分层与优惠券
   ============================================================ */

function setGrowthTab(tab) {
  growthTab = ['campaigns', 'funnel', 'crm'].includes(tab) ? tab : 'campaigns';
  try { localStorage.setItem('ecom_growth_tab', growthTab); } catch (_) {}
  renderGrowthPage();
}

function renderGrowthPage() {
  const ctrl = document.getElementById('growthHeaderControls');
  const stage = document.getElementById('growthStage');
  if (!ctrl || !stage) return;

  const tabs = [
    ['campaigns', '投放计划与赛马'],
    ['funnel', '获客漏斗与挽回'],
    ['crm', '客户分层与优惠券'],
  ];
  ctrl.innerHTML = `
    <div class="seg-tabs">
      ${tabs.map(([id, lbl]) => `<button type="button" class="seg-tab ${growthTab === id ? 'active' : ''}" onclick="setGrowthTab('${id}')">${lbl}</button>`).join('')}
    </div>
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
      <button type="button" class="btn btn-secondary btn-sm" onclick="recoverAbandonedCarts()">一键唤醒弃购客</button>
      <button type="button" class="btn btn-shopify btn-sm" onclick="applyGrowthRules()">执行 ROAS 自动调优</button>
    </div>
  `;

  if (!growthData || !crmData) {
    stage.innerHTML = `<div class="empty-center">加载增长数据中...</div>`;
    return;
  }

  const gSum = growthData.summary || {};
  const cSum = crmData.summary || {};
  const pendingCartsCount = Math.max(0, Number(cSum.total_carts || 0) - Number(cSum.recovered_carts || 0));
  const kpis = [
    { label: '累计广告花费', val: formatMoney(gSum.total_spend_usd || 0, 2) },
    { label: '广告归因 GMV', val: formatMoney(gSum.total_gmv_usd || 0, 2) },
    { label: '全局平均 ROAS', val: `${Number(gSum.overall_roas || 0).toFixed(2)}x` },
    { label: '高意向弃购待挽回', val: `${pendingCartsCount} 人` },
  ];

  const kpiHtml = `
    <div class="kpi-strip kpi-strip-4">
      ${kpis.map((c, idx) => renderKpiCardHtml({ ...c, idx })).join('')}
    </div>
  `;

  if (growthTab === 'campaigns') {
    const channelLabel = {
      tiktok: 'TikTok 信息流',
      meta: 'Meta 广告',
      google_shopping: 'Google 购物搜索',
      pinterest: 'Pinterest 种草',
      seo: '自然搜索 SEO',
    };
    const statusMap = {
      active: ['投放中', 'badge-published'],
      scaling: ['自动放量', 'badge-published'],
      paused_roas: ['低效熔断', 'badge-failed'],
      stopped: ['已暂停', 'badge-neutral'],
    };

    const byChannel = growthData.by_channel || [];
    const abRows = growthData.creative_ab || [];
    const camps = growthData.campaigns || [];

    const chHtml = byChannel.map(ch => `
      <div class="channel-card">
        <div style="display:flex;align-items:center;justify-content:space-between;">
          <strong>${escapeHtml(ch.channel_label || channelLabel[ch.channel] || ch.channel)}</strong>
          <span class="badge ${Number(ch.roas || 0) >= 2.5 ? 'badge-published' : 'badge-neutral'} tabular">${Number(ch.roas || 0).toFixed(2)}x</span>
        </div>
        <div class="tabular" style="font-size:12px;color:var(--text-secondary);">
          消耗 ${formatMoney(ch.spend_usd || 0, 2)} · 产出 ${formatMoney(ch.gmv_usd || 0, 2)} · ${Number(ch.conversions || 0)} 单
        </div>
      </div>
    `).join('');

    const abHtml = abRows.map(ab => {
      const label = ab.label || (ab.media_type === 'video' ? '短视频创意' : '图文卡片创意');
      return `
        <div class="ab-card">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <strong>${escapeHtml(label)}</strong>
            <span class="badge badge-neutral tabular">点击率 ${Number(ab.ctr_pct || 0).toFixed(2)}%</span>
          </div>
          <div class="tabular" style="font-size:12px;color:var(--text-secondary);">
            曝光 ${Number(ab.impressions || 0)} · 点击 ${Number(ab.clicks || 0)} · 消耗 ${formatMoney(ab.spend_usd || 0, 2)}
          </div>
        </div>
      `;
    }).join('');

    const campRows = camps.map(c => {
      const [stTxt, stCls] = statusMap[c.status] || ['投放中', 'badge-neutral'];
      const varTxt = c.creative_type === 'video' ? '视频素材' : '图文素材';
      const titleTxt = c.raw_title || c.product_title || c.product_id;
      const isStopped = c.status === 'stopped' || c.status === 'paused_roas';
      return `
        <tr>
          <td>
            <div class="prod-name" title="${escapeHtml(titleTxt)}" style="cursor:pointer;" onclick="goPage('review', {filter:'all', productId:'${escapeHtml(c.product_id)}'})">${escapeHtml(titleTxt)}</div>
            <div class="prod-id tabular">${escapeHtml(c.campaign_id)} · ${varTxt}</div>
          </td>
          <td>${escapeHtml(c.channel_label || channelLabel[c.channel] || c.channel)}</td>
          <td><span class="badge ${stCls}"><span class="badge-dot"></span>${stTxt}</span></td>
          <td class="num-col">${formatMoney(c.daily_budget_usd || 0, 0)}/日</td>
          <td class="num-col">${formatMoney(c.total_spend_usd || 0, 2)}</td>
          <td class="num-col">${formatMoney(c.gmv_usd || 0, 2)}</td>
          <td class="num-col" style="font-weight:700;color:${Number(c.roas || 0) >= 2.5 ? 'var(--accent-primary)' : (Number(c.roas || 0) < 1.2 && Number(c.total_spend_usd || 0) > 0 ? 'var(--danger)' : 'var(--text)')};">${Number(c.roas || 0).toFixed(2)}x</td>
          <td style="text-align:right;white-space:nowrap;">
            <button type="button" class="btn btn-secondary btn-sm" onclick="boostCampaignBudget('${escapeHtml(c.campaign_id)}', ${Number(c.daily_budget_usd || 30) + 15})">+15 预算</button>
            <button type="button" class="btn btn-ghost btn-sm" onclick="toggleCampaignStatus('${escapeHtml(c.campaign_id)}', '${isStopped ? 'active' : 'stopped'}')">${isStopped ? '恢复' : '暂停'}</button>
          </td>
        </tr>
      `;
    }).join('');

    stage.innerHTML = `
      ${kpiHtml}
      <div class="growth-top-split">
        <div class="card card-pad">
          <div style="font-size:13px;font-weight:700;margin-bottom:12px;">渠道投放表现</div>
          <div class="channel-grid">${chHtml || '<div style="color:var(--text-muted);font-size:12px;">暂无渠道数据</div>'}</div>
        </div>
        <div class="card card-pad">
          <div style="font-size:13px;font-weight:700;margin-bottom:12px;">图文 vs 视频创意赛马</div>
          <div class="ab-grid">${abHtml || '<div style="color:var(--text-muted);font-size:12px;">暂无对比数据</div>'}</div>
        </div>
      </div>
      <div class="card">
        <div class="card-head">
          <h2>在管投放计划</h2>
          <span class="tabular" style="font-size:12px;color:var(--text-secondary);">共 ${camps.length} 条</span>
        </div>
        <div class="table-wrap">
          <table class="table">
            <thead><tr><th>商品与素材</th><th>投放渠道</th><th>状态</th><th class="num-col">日预算</th><th class="num-col">累计消耗</th><th class="num-col">带来成交</th><th class="num-col">ROAS</th><th style="text-align:right;">操作</th></tr></thead>
            <tbody>${campRows || '<tr><td colspan="8" style="text-align:center;color:var(--text-muted);">暂无投放计划，可在总览或审核台开启投放</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    `;
    return;
  }

  if (growthTab === 'funnel') {
    const funnel = crmData.funnel || [];
    const maxCnt = Math.max(1, ...(funnel.map(f => Number(f.count || 0))));
    const funnelHtml = funnel.map((f, idx) => {
      const pct = Math.max(6, Math.round((Number(f.count || 0) / maxCnt) * 100));
      return `
        <div class="funnel-row">
          <div class="funnel-lbl">
            <span class="tabular">0${idx + 1}</span>
            <strong>${escapeHtml(f.label)}</strong>
          </div>
          <div class="funnel-track"><div class="funnel-fill" style="width:${pct}%;"></div></div>
          <div class="funnel-nums tabular">
            <strong>${Number(f.count || 0)}</strong>
            <span>步进 ${Number(f.step_rate_pct || 0).toFixed(1)}%</span>
          </div>
        </div>
      `;
    }).join('');

    stage.innerHTML = `
      ${kpiHtml}
      <div class="card card-pad">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;flex-wrap:wrap;gap:10px;">
          <div>
            <strong style="font-size:14px;">独立站 6 级全链路转化漏斗</strong>
            <span class="tabular" style="margin-left:10px;font-size:12px;color:var(--text-secondary);">弃购召回率 ${Number(cSum.recovery_rate_pct || 0).toFixed(1)}% · LTV/CAC ${Number(cSum.ltv_cac_ratio || 0).toFixed(2)}x</span>
          </div>
          <button type="button" class="btn btn-primary btn-sm" onclick="recoverAbandonedCarts()">向 ${pendingCartsCount} 位弃购客发送 RECOVER15 优惠券</button>
        </div>
        <div class="funnel-list">${funnelHtml}</div>
      </div>
    `;
    return;
  }

  const customers = crmData.customers || [];
  const coupons = crmData.coupons || [];
  const segMeta = {
    vip: ['高价值', 'badge-published'],
    repeat: ['复购忠粉', 'badge-published'],
    new: ['新客首单', 'badge-draft'],
    at_risk: ['待唤醒', 'badge-pending'],
  };

  stage.innerHTML = `
    ${kpiHtml}
    <div class="card hr-add-bar">
      <strong style="font-size:12.5px;">新建优惠券</strong>
      <input id="newCouponCode" class="input" style="width:130px;" type="text" placeholder="券码 如 FLASH20" />
      <select id="newCouponType" class="select" style="width:110px;">
        <option value="percent" selected>百分比折扣</option>
        <option value="fixed">满减金额</option>
      </select>
      <input id="newCouponVal" class="input tabular" style="width:95px;" type="number" step="1" min="1" value="15" />
      <input id="newCouponMin" class="input tabular" style="width:110px;" type="number" step="5" min="0" value="25" placeholder="门槛($)" />
      <button type="button" class="btn btn-primary btn-sm" onclick="createCouponRule()">创建券码</button>
    </div>
    <div class="growth-top-split growth-crm-split">
      <div class="card">
        <div class="card-head"><h2>优惠券台账</h2><span class="tabular" style="font-size:12px;color:var(--text-secondary);">${coupons.length} 张</span></div>
        <div class="table-wrap">
          <table class="table fixed-compact-table">
            <colgroup><col style="width:24%;"><col style="width:36%;"><col style="width:22%;"><col style="width:18%;"></colgroup>
            <thead><tr><th>券码</th><th>优惠规则</th><th class="num-col">核销/上限</th><th>状态</th></tr></thead>
            <tbody>
              ${coupons.map(cp => `
                <tr>
                  <td class="tabular"><div class="cell-main-ellipsis"><strong>${escapeHtml(cp.code)}</strong></div></td>
                  <td class="tabular"><div class="cell-main-ellipsis">${cp.discount_type === 'percent' ? `${cp.discount_value}% 折扣` : `立减 ${formatMoney(cp.discount_value, 0)}`} · 满 ${formatMoney(cp.min_order_usd, 0)}</div></td>
                  <td class="num-col">${cp.used_count}/${cp.max_uses}</td>
                  <td><span class="badge ${cp.active ? 'badge-published' : 'badge-neutral'}">${cp.active ? '生效中' : '停用'}</span></td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <div class="card-head"><h2>CRM 客户分层名录</h2><span class="tabular" style="font-size:12px;color:var(--text-secondary);">${customers.length} 位</span></div>
        <div class="table-wrap">
          <table class="table fixed-compact-table">
            <colgroup><col style="width:30%;"><col style="width:20%;"><col style="width:15%;"><col style="width:13%;"><col style="width:22%;"></colgroup>
            <thead><tr><th>客户</th><th>分层</th><th>国家</th><th class="num-col">单数</th><th class="num-col">累计消费</th></tr></thead>
            <tbody>
              ${customers.map(cu => {
                const [lbl, cls] = segMeta[cu.tier] || ['普通客户', 'badge-neutral'];
                return `
                  <tr>
                    <td>
                      <div class="cell-main-ellipsis"><strong>${escapeHtml(cu.name || cu.email)}</strong></div>
                      <div class="cell-sub-ellipsis" title="${escapeHtml(cu.email)}">${escapeHtml(cu.email)}</div>
                    </td>
                    <td><span class="badge ${cls}">${lbl}</span></td>
                    <td><div class="cell-main-ellipsis">${escapeHtml(formatCountryZh(cu.country))}</div></td>
                    <td class="num-col">${Number(cu.orders_count || 0)}</td>
                    <td class="num-col" style="font-weight:700;color:var(--text);">${formatMoney(cu.ltv_usd || 0, 2)}</td>
                  </tr>
                `;
              }).join('') || '<tr><td colspan="5" style="text-align:center;color:var(--text-muted);">暂无客户档案</td></tr>'}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;
}

async function applyGrowthRules() {
  try {
    const res = await apiFetch('/api/growth/apply-rules', { method: 'POST' });
    await loadAll(false);
    showToast(`规则调优完成：放量 ${res.scaled_count} 个，熔断 ${res.paused_count} 个`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function boostCampaignBudget(cid, nextBudget) {
  try {
    await apiFetch(`/api/growth/campaigns/${encodeURIComponent(cid)}/budget`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ daily_budget_usd: nextBudget }),
    });
    await loadAll(false);
    showToast('已上调日预算', 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function toggleCampaignStatus(cid, nextStatus) {
  try {
    await apiFetch(`/api/growth/campaigns/${encodeURIComponent(cid)}/toggle`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status: nextStatus }),
    });
    await loadAll(false);
    showToast(nextStatus === 'active' ? '已恢复投放' : '已暂停投放', 'info');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function recoverAbandonedCarts() {
  try {
    const res = await apiFetch('/api/crm/recover-carts', { method: 'POST' });
    await loadAll(false);
    showToast(`已触发唤醒：已向 ${res.dispatched_count || 0} 位弃购客户发送 ${res.coupon_code || 'RECOVER15'}`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}

async function createCouponRule() {
  const code = (document.getElementById('newCouponCode')?.value || '').trim().toUpperCase();
  const discount_type = document.getElementById('newCouponType')?.value || 'percent';
  const discount_value = Number(document.getElementById('newCouponVal')?.value || 10);
  const min_order_usd = Number(document.getElementById('newCouponMin')?.value || 0);
  if (!code) return showToast('请输入优惠券代码', 'err');
  try {
    await apiFetch('/api/coupons', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code, discount_type, discount_value, min_order_usd, max_uses: 500 }),
    });
    await loadAll(false);
    showToast(`优惠券 ${code} 已生效`, 'ok');
  } catch (err) {
    showToast(err.message, 'err');
  }
}
