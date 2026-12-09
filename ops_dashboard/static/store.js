const LOCALE_KEY = 'nova_store_locale_v1';
const BAG_KEY = 'nova_store_bag_v1';
const SESSION_KEY = 'nova_store_session_v1';

const LOCALE_CONF = {
  en: {
    currency: 'USD',
    symbol: '$',
    rate: 1.0,
    decimals: 2,
    defaultCountry: 'United States',
    kicker: 'CURATED COLLECTION',
    heroTitle: 'Thoughtful Everyday Objects',
    searchPlaceholder: 'Search products...',
    bagLabel: 'Bag',
    bagTitle: 'Shopping Bag',
    quickAdd: 'Quick Add',
    addToBag: 'Add to Bag',
    backText: 'Back to Collection',
    keyHighlights: 'Highlights',
    detailsLabel: 'Product Details',
    shippingTag: 'Global Express',
    returnTag: '30-Day Returns',
    secureTag: 'Secure Checkout',
    subtotal: 'Subtotal',
    discountLabel: 'Discount',
    totalLabel: 'Total',
    couponPh: 'Promo code (e.g. WELCOME10)',
    couponApply: 'Apply',
    placeOrder: 'Place Demo Order',
    emptyBag: 'Your shopping bag is empty',
    unavailableTitle: 'Product Unavailable',
    unavailableDesc: 'This product is currently unpublished or has been taken offline.',
    namePh: 'Full name',
    emailPh: 'Email address',
    orderConfirmed: 'Order Confirmed',
    viewOpsOrders: 'View Order & ROI in OPS ↗',
    trackLabel: 'Track',
    trackTitle: 'Track Your Shipment',
    trackPlaceholder: 'Enter Order ID (ORD-...) or Tracking No. (YT...)',
    trackBtn: 'Track Package',
    trackShipmentCta: 'Track Package ↗',
    trackingNoLabel: 'Tracking No.',
    inStockFmt: '{n} in stock',
    lowStockFmt: 'Low stock · Only {n} left',
    soldOut: 'Sold Out',
  },
  de: {
    currency: 'EUR',
    symbol: '€',
    rate: 0.92,
    decimals: 2,
    defaultCountry: 'Germany',
    kicker: 'AUSGEWÄHLTE KOLLEKTION',
    heroTitle: 'Design für bewussten Alltag',
    searchPlaceholder: 'Produkte suchen...',
    bagLabel: 'Warenkorb',
    bagTitle: 'Warenkorb',
    quickAdd: 'In den Warenkorb',
    addToBag: 'In den Warenkorb',
    backText: 'Zurück zum Shop',
    keyHighlights: 'Produkt-Highlights',
    detailsLabel: 'Produktdetails',
    shippingTag: 'Weltweiter Versand',
    returnTag: '30 Tage Rückgabe',
    secureTag: 'Sicherer Checkout',
    subtotal: 'Zwischensumme',
    discountLabel: 'Rabatt',
    totalLabel: 'Gesamt',
    couponPh: 'Gutscheincode (z. B. WELCOME10)',
    couponApply: 'Einlösen',
    placeOrder: 'Bestellung aufgeben',
    emptyBag: 'Ihr Warenkorb ist leer',
    unavailableTitle: 'Produkt nicht verfügbar',
    unavailableDesc: 'Dieses Produkt ist derzeit nicht veröffentlicht oder offline.',
    namePh: 'Vollständiger Name',
    emailPh: 'E-Mail-Adresse',
    orderConfirmed: 'Bestellung bestätigt',
    viewOpsOrders: 'Bestellung & ROI im OPS ansehen ↗',
    trackLabel: 'Sendung',
    trackTitle: 'Sendungsverfolgung',
    trackPlaceholder: 'Bestell-ID (ORD-...) oder Sendungsnr. (YT...)',
    trackBtn: 'Prüfen',
    trackShipmentCta: 'Sendung verfolgen ↗',
    trackingNoLabel: 'Sendungsnr.',
    inStockFmt: '{n} auf Lager',
    lowStockFmt: 'Nur noch {n} Stück',
    soldOut: 'Ausverkauft',
  },
  ja: {
    currency: 'JPY',
    symbol: '¥',
    rate: 152.0,
    decimals: 0,
    defaultCountry: 'Japan',
    kicker: 'CURATED COLLECTION',
    heroTitle: '心地よい暮らしのプロダクト',
    searchPlaceholder: '商品を検索...',
    bagLabel: 'カート',
    bagTitle: 'ショッピングバッグ',
    quickAdd: 'カートに入れる',
    addToBag: 'ショッピングバッグに追加',
    backText: 'ストア一覧へ戻る',
    keyHighlights: '主な特徴',
    detailsLabel: '商品詳細',
    shippingTag: '海外スピード配送',
    returnTag: '30日間返品保証',
    secureTag: '安心決済',
    subtotal: '小計',
    discountLabel: '割引',
    totalLabel: '合計',
    couponPh: 'クーポンコード (例: WELCOME10)',
    couponApply: '適用',
    placeOrder: 'デモ注文を確定する',
    emptyBag: 'カートに商品がありません',
    unavailableTitle: '商品は公開されていません',
    unavailableDesc: 'この商品は現在非公開または取り下げられています。',
    namePh: 'お名前',
    emailPh: 'メールアドレス',
    orderConfirmed: 'ご注文が完了しました',
    viewOpsOrders: '管理画面で注文と ROI を確認 ↗',
    trackLabel: '配送状況',
    trackTitle: '配送状況の確認',
    trackPlaceholder: '注文番号 (ORD-...) または追跡番号 (YT...)',
    trackBtn: '照会',
    trackShipmentCta: '配送状況を見る ↗',
    trackingNoLabel: '追跡番号',
    inStockFmt: '在庫あり ({n})',
    lowStockFmt: '残りわずか ({n})',
    soldOut: '在庫切れ',
  },
};

const ICON_PLAY = `<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>`;
const ICON_CHECK = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>`;
const ICON_TRUCK = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2"/><path d="M15 18H9"/><path d="M19 18h2a1 1 0 0 0 1-1v-3.65a1 1 0 0 0-.22-.624l-3.48-4.35A1 1 0 0 0 17.52 8H14"/><circle cx="17" cy="18" r="2"/><circle cx="7" cy="18" r="2"/></svg>`;
const ICON_SHIELD = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/></svg>`;
const ICON_BACK = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 18-6-6 6-6"/></svg>`;

let currentLocale = 'en';
try {
  const savedLoc = localStorage.getItem(LOCALE_KEY);
  if (savedLoc && LOCALE_CONF[savedLoc]) currentLocale = savedLoc;
} catch (_) {}

let storeProducts = [];
let currentDetail = null;
let selectedMediaIdx = 0;
let pdpQty = 1;
let storeQuery = '';
let lastOrders = [];
let isSubmittingOrder = false;
let appliedCoupon = null;
let couponInputDraft = '';
let trackMode = false;
let trackQuery = '';
let trackResult = null;
let hasSentVisit = false;

function getStoreSessionId() {
  try {
    let sid = localStorage.getItem(SESSION_KEY);
    if (!sid) {
      sid = 'sess-' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
      localStorage.setItem(SESSION_KEY, sid);
    }
    return sid;
  } catch (_) {
    return 'sess-guest';
  }
}

function getAttributionMeta() {
  const qs = new URLSearchParams(location.search);
  return {
    channel: qs.get('utm_source') || 'organic_seo',
    campaign_id: qs.get('campaign_id') || '',
  };
}

function trackStoreEvent(stage, productId = '', valueUsd = 0) {
  try {
    const attr = getAttributionMeta();
    fetch('/api/store/events', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        stage,
        product_id: productId || '',
        session_id: getStoreSessionId(),
        channel: attr.channel,
        campaign_id: attr.campaign_id,
        value_usd: Number(valueUsd || 0),
      }),
    }).catch(() => {});
  } catch (_) {}
}

let bagItems = [];
try {
  const savedBag = JSON.parse(localStorage.getItem(BAG_KEY) || '[]');
  if (Array.isArray(savedBag)) bagItems = savedBag;
} catch (_) {}

function escapeHtml(str) {
  return String(str ?? '').replace(/[&<>"']/g, s => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[s]));
}

function t() {
  return LOCALE_CONF[currentLocale] || LOCALE_CONF.en;
}

function formatStorePrice(usd) {
  const c = t();
  const val = Number(usd || 0) * c.rate;
  if (c.decimals === 0) {
    return `${c.symbol}${Math.round(val).toLocaleString('en-US')}`;
  }
  return `${c.symbol}${val.toFixed(c.decimals)}`;
}

function saveBag() {
  try { localStorage.setItem(BAG_KEY, JSON.stringify(bagItems)); } catch (_) {}
  renderBagTrigger();
}

function showStoreToast(msg, isErr = false) {
  const wrap = document.getElementById('storeToastWrap');
  if (!wrap) return;
  const el = document.createElement('div');
  el.className = 'store-toast' + (isErr ? ' err' : '');
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

function getRouteProductId() {
  const m = location.pathname.match(/^\/store\/products\/([^/]+)\/?$/);
  return m ? decodeURIComponent(m[1]) : null;
}

function renderSafeHtml(rawHtml) {
  const raw = String(rawHtml || '').trim();
  if (!raw) return '';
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
        .map(x => `<li>${escapeHtml(x)}</li>`)
        .join('');
      if (items) out.push(`<ul>${items}</ul>`);
    } else {
      out.push(`<p>${escapeHtml(txt)}</p>`);
    }
  });
  return out.join('');
}

function syncNavLocaleUI() {
  const conf = t();
  document.querySelectorAll('.loc-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.loc === currentLocale);
  });
  const searchEl = document.getElementById('storeSearch');
  if (searchEl) searchEl.placeholder = conf.searchPlaceholder;
  const bagLbl = document.getElementById('bagLabel');
  if (bagLbl) bagLbl.textContent = conf.bagLabel;
  const trBtn = document.getElementById('trackOrderNavBtn');
  if (trBtn) trBtn.textContent = conf.trackLabel;
  renderBagTrigger();
}

async function setStoreLocale(loc) {
  if (!LOCALE_CONF[loc]) return;
  currentLocale = loc;
  try { localStorage.setItem(LOCALE_KEY, loc); } catch (_) {}
  syncNavLocaleUI();
  await loadCurrentRoute();
  if (document.getElementById('bagDrawer')?.classList.contains('open')) {
    renderBagDrawer();
  }
}

function navigateHome() {
  trackMode = false;
  if (location.pathname !== '/store' || location.search.includes('track=')) {
    history.pushState({}, '', '/store');
  }
  loadCurrentRoute();
}

function navigateToProduct(pid) {
  trackMode = false;
  const url = `/store/products/${encodeURIComponent(pid)}`;
  if (location.pathname !== url) {
    history.pushState({}, '', url);
  }
  selectedMediaIdx = 0;
  pdpQty = 1;
  loadCurrentRoute();
}

function navigateTrack(initialQuery = '') {
  trackMode = true;
  if (initialQuery) trackQuery = initialQuery;
  toggleBagDrawer(false);
  const url = trackQuery ? `/store?track=${encodeURIComponent(trackQuery)}` : '/store?track=1';
  history.pushState({}, '', url);
  renderTrackView();
  if (initialQuery) fetchTrackLookup(initialQuery);
}

window.addEventListener('popstate', () => {
  selectedMediaIdx = 0;
  pdpQty = 1;
  loadCurrentRoute();
});

function onStoreSearch(val) {
  storeQuery = val.trim();
  if (!getRouteProductId() && !trackMode) {
    loadStoreList();
  }
}

function onStoreSearchKey(e) {
  if (e.key === 'Enter' && (getRouteProductId() || trackMode)) {
    navigateHome();
  }
}

async function loadCurrentRoute() {
  const qs = new URLSearchParams(location.search);
  const trParam = qs.get('track');
  if (trParam) {
    trackMode = true;
    if (trParam !== '1') trackQuery = trParam;
    renderTrackView();
    if (trackQuery) await fetchTrackLookup(trackQuery);
    return;
  }
  trackMode = false;
  const pid = getRouteProductId();
  if (pid) await loadStoreDetail(pid);
  else await loadStoreList();
}

async function loadStoreList() {
  const main = document.getElementById('storeMain');
  const conf = t();
  try {
    const qs = new URLSearchParams({ locale: currentLocale });
    if (storeQuery) qs.set('q', storeQuery);
    const res = await fetch(`/api/store/products?${qs.toString()}`);
    const data = await res.json();
    storeProducts = data.products || [];
    if (!hasSentVisit) {
      hasSentVisit = true;
      trackStoreEvent('click', '');
    }
    renderStoreGrid(conf);
  } catch (err) {
    main.innerHTML = `<div class="empty-store"><h2>Error</h2><p>${escapeHtml(err.message)}</p></div>`;
  }
}

function renderTrackView() {
  const main = document.getElementById('storeMain');
  const conf = t();
  const r = trackResult;
  const resultHtml = r ? (
    r.error ? `<div class="empty-store" style="padding:36px 20px;"><p style="color:var(--s-danger);">${escapeHtml(r.error)}</p></div>` : `
      <div class="track-card">
        <div class="track-head">
          <div>
            <div style="font-size:12px;color:var(--s-muted);">${escapeHtml(r.carrier || 'Express')} · ${escapeHtml(r.order_id)}</div>
            <h2 style="margin:4px 0 0;font-size:18px;">${escapeHtml(r.tracking_no)}</h2>
            <div style="font-size:13px;color:var(--s-text-soft);margin-top:4px;">${escapeHtml(r.product_title)} × ${Number(r.quantity || 1)} · ${escapeHtml(r.destination_country || r.shipping_country || '')}</div>
          </div>
          <div style="text-align:right;">
            <span class="stock-pill ok">${escapeHtml(r.status_label || r.status)}</span>
            <div class="tabular" style="font-size:13px;font-weight:700;margin-top:6px;">${Number(r.progress_pct || 0)}%</div>
          </div>
        </div>
        <div class="track-bar"><div class="track-bar-fill" style="width:${Number(r.progress_pct || 0)}%;"></div></div>
        <div class="track-timeline">
          ${(r.events || []).slice().reverse().map(ev => `
            <div class="track-step">
              <div class="track-step-dot"></div>
              <div class="track-step-body">
                <div style="display:flex;justify-content:space-between;gap:8px;">
                  <strong>${escapeHtml(ev.status_label || ev.status)}</strong>
                  <span class="tabular" style="font-size:11.5px;color:var(--s-muted);">${escapeHtml(String(ev.created_at || ev.ts || '').replace('T', ' ').slice(0, 16))}</span>
                </div>
                ${ev.location ? `<div style="font-size:12px;color:var(--s-accent);margin-top:2px;">${escapeHtml(ev.location)}</div>` : ''}
                ${ev.memo ? `<div style="font-size:12px;color:var(--s-text-soft);margin-top:2px;">${escapeHtml(ev.memo)}</div>` : ''}
              </div>
            </div>
          `).join('')}
        </div>
      </div>
    `
  ) : '';

  main.innerHTML = `
    <div class="breadcrumb">
      <a class="back-link" href="/store" onclick="event.preventDefault(); navigateHome()">${ICON_BACK}<span>${conf.backText}</span></a>
    </div>
    <section class="store-hero">
      <div>
        <div class="hero-kicker"><span class="hero-dot"></span><span>LOGISTICS TRACKING</span></div>
        <h1 class="hero-title">${conf.trackTitle}</h1>
      </div>
    </section>
    <div class="track-search-bar">
      <input id="trackLookupInput" class="ck-input" type="text" value="${escapeHtml(trackQuery)}" placeholder="${conf.trackPlaceholder}" onkeydown="if(event.key==='Enter') submitTrackLookup()" />
      <button type="button" class="quick-add-btn" style="padding:0 20px;height:38px;" onclick="submitTrackLookup()">${conf.trackBtn}</button>
    </div>
    ${resultHtml}
  `;
}

async function submitTrackLookup() {
  const val = (document.getElementById('trackLookupInput')?.value || '').trim();
  if (!val) return showStoreToast('Please enter Order ID or Tracking No.', true);
  trackQuery = val;
  await fetchTrackLookup(val);
}

async function fetchTrackLookup(q) {
  try {
    const res = await fetch(`/api/store/track?q=${encodeURIComponent(q)}`);
    const data = await res.json();
    if (!res.ok) {
      trackResult = { error: data.detail || 'Shipment not found' };
    } else {
      trackResult = data;
    }
  } catch (err) {
    trackResult = { error: err.message };
  }
  renderTrackView();
}

function renderStockBadge(p) {
  const conf = t();
  const qty = Number(p.stock_qty ?? 0);
  if (qty <= 0) {
    return `<span class="stock-pill out tabular"><span class="stock-dot"></span>${conf.soldOut}</span>`;
  }
  if (p.low_stock) {
    return `<span class="stock-pill low tabular"><span class="stock-dot"></span>${conf.lowStockFmt.replace('{n}', String(qty))}</span>`;
  }
  return `<span class="stock-pill ok tabular"><span class="stock-dot"></span>${conf.inStockFmt.replace('{n}', String(qty))}</span>`;
}

function renderStoreGrid(conf) {
  const main = document.getElementById('storeMain');
  const gridHtml = storeProducts.length ? `
    <div class="product-grid">
      ${storeProducts.map(p => {
        const imgUrl = p.primary_image || '';
        const tags = (p.seo_tags || []).slice(0, 2).map(tg => `<span class="prod-tag-chip">${escapeHtml(tg)}</span>`).join('');
        const out = Number(p.stock_qty ?? 0) <= 0;
        return `
          <article class="prod-card">
            <a class="prod-media-wrap" href="/store/products/${encodeURIComponent(p.product_id)}" onclick="event.preventDefault(); navigateToProduct('${escapeHtml(p.product_id)}')">
              ${imgUrl ? `<img src="${escapeHtml(imgUrl)}" alt="${escapeHtml(p.title)}" />` : ''}
              ${p.has_video ? `<span class="video-pill">${ICON_PLAY}<span>AI VIDEO</span></span>` : ''}
            </a>
            <div class="prod-info">
              <div class="pdp-sku-row">
                ${p.sku ? `<span class="sku-code tabular">${escapeHtml(p.sku)}</span>` : ''}
                ${renderStockBadge(p)}
              </div>
              ${tags ? `<div class="prod-tags">${tags}</div>` : ''}
              <a class="prod-title-link" href="/store/products/${encodeURIComponent(p.product_id)}" onclick="event.preventDefault(); navigateToProduct('${escapeHtml(p.product_id)}')">${escapeHtml(p.title)}</a>
              <div class="prod-foot">
                <div class="price-row">
                  <span class="price-now tabular">${formatStorePrice(p.price_usd)}</span>
                  <span class="price-was tabular">${formatStorePrice(p.compare_at_price_usd)}</span>
                </div>
                <button type="button" class="quick-add-btn" ${out ? 'disabled' : ''} onclick="quickAddById('${escapeHtml(p.product_id)}')">${out ? conf.soldOut : conf.quickAdd}</button>
              </div>
            </div>
          </article>
        `;
      }).join('')}
    </div>
  ` : `
    <div class="empty-store">
      <h2>No Published Products</h2>
      <p>Publish products from the OPS workbench to see them live here.</p>
    </div>
  `;

  main.innerHTML = `
    <section class="store-hero">
      <div>
        <div class="hero-kicker"><span class="hero-dot"></span><span>${conf.kicker}</span></div>
        <h1 class="hero-title">${conf.heroTitle}</h1>
      </div>
      <div class="hero-meta tabular">${storeProducts.length} Products · ${conf.currency}</div>
    </section>
    ${gridHtml}
  `;
}

async function loadStoreDetail(pid) {
  const main = document.getElementById('storeMain');
  const conf = t();
  try {
    const res = await fetch(`/api/store/products/${encodeURIComponent(pid)}?locale=${encodeURIComponent(currentLocale)}`);
    if (!res.ok) {
      currentDetail = null;
      main.innerHTML = `
        <div class="empty-store">
          <h2>${conf.unavailableTitle}</h2>
          <p>${conf.unavailableDesc}</p>
          <a href="/store" class="quick-add-btn" onclick="event.preventDefault(); navigateHome()">${conf.backText}</a>
        </div>
      `;
      return;
    }
    currentDetail = await res.json();
    if (selectedMediaIdx >= (currentDetail.media || []).length) selectedMediaIdx = 0;
    trackStoreEvent('view', currentDetail.product_id, currentDetail.price_usd || 0);
    renderStoreDetail();
  } catch (err) {
    main.innerHTML = `<div class="empty-store"><h2>Error</h2><p>${escapeHtml(err.message)}</p></div>`;
  }
}

function selectPdpMedia(idx) {
  selectedMediaIdx = idx;
  renderStoreDetail();
}

function changePdpQty(delta) {
  pdpQty = Math.max(1, Math.min(99, pdpQty + delta));
  const el = document.getElementById('pdpQtyVal');
  if (el) el.textContent = String(pdpQty);
}

function renderStoreDetail() {
  const p = currentDetail;
  if (!p) return;
  const conf = t();
  const main = document.getElementById('storeMain');
  const mediaList = p.media || [];
  const activeMedia = mediaList[selectedMediaIdx] || mediaList[0] || null;

  const stageHtml = activeMedia
    ? (activeMedia.asset_type === 'video'
      ? `<video src="${escapeHtml(activeMedia.preview_url)}" controls autoplay muted playsinline loop class="pdp-video"></video>`
      : `<img src="${escapeHtml(activeMedia.preview_url)}" alt="${escapeHtml(p.title)}" />`)
    : `<div style="color:var(--s-muted);">No Media</div>`;

  const thumbsHtml = mediaList.map((m, idx) => {
    const isAct = idx === selectedMediaIdx ? 'active' : '';
    if (m.asset_type === 'video') {
      return `
        <button type="button" class="pdp-thumb pdp-thumb-video ${isAct}" onclick="selectPdpMedia(${idx})">
          ${ICON_PLAY}
          <span>VIDEO</span>
        </button>
      `;
    }
    return `
      <button type="button" class="pdp-thumb ${isAct}" onclick="selectPdpMedia(${idx})">
        <img src="${escapeHtml(m.preview_url)}" alt="" />
      </button>
    `;
  }).join('');

  const savePct = p.compare_at_price_usd > p.price_usd
    ? Math.round((1 - p.price_usd / p.compare_at_price_usd) * 100)
    : 20;

  const tagsHtml = (p.seo_tags || []).map(tg => `<span class="prod-tag-chip">${escapeHtml(tg)}</span>`).join('');
  const bulletsHtml = (p.bullet_points || []).map(b => `
    <li class="pdp-bullet">${ICON_CHECK}<span>${escapeHtml(b)}</span></li>
  `).join('');
  const descHtml = renderSafeHtml(p.description_html || '');

  main.innerHTML = `
    <div class="breadcrumb">
      <a class="back-link" href="/store" onclick="event.preventDefault(); navigateHome()">
        ${ICON_BACK}<span>${conf.backText}</span>
      </a>
    </div>
    <section class="pdp-layout">
      <div class="pdp-gallery">
        <div class="pdp-stage">${stageHtml}</div>
        ${mediaList.length > 1 ? `<div class="pdp-thumbs">${thumbsHtml}</div>` : ''}
      </div>
      <div class="pdp-panel">
        <div class="pdp-sku-row">
          ${p.sku ? `<span class="sku-code tabular">${escapeHtml(p.sku)}</span>` : ''}
          ${renderStockBadge(p)}
        </div>
        ${tagsHtml ? `<div class="prod-tags">${tagsHtml}</div>` : ''}
        <h1 class="pdp-title">${escapeHtml(p.title)}</h1>
        <div class="pdp-price-bar">
          <span class="pdp-price tabular">${formatStorePrice(p.price_usd)}</span>
          <span class="price-was tabular">${formatStorePrice(p.compare_at_price_usd)}</span>
          <span class="pdp-save-pill tabular">-${savePct}%</span>
        </div>
        <div class="pdp-buy-row">
          <div class="qty-stepper">
            <button type="button" class="qty-btn" onclick="changePdpQty(-1)">-</button>
            <span id="pdpQtyVal" class="qty-val tabular">${pdpQty}</span>
            <button type="button" class="qty-btn" onclick="changePdpQty(1)">+</button>
          </div>
          <button type="button" class="add-bag-btn" ${Number(p.stock_qty ?? 0) <= 0 ? 'disabled' : ''} onclick="addDetailToBag()">${Number(p.stock_qty ?? 0) <= 0 ? conf.soldOut : conf.addToBag}</button>
        </div>
        ${bulletsHtml ? `
          <div>
            <div style="font-size:12px;font-weight:700;color:var(--s-muted);margin-bottom:8px;text-transform:uppercase;letter-spacing:.05em;">${conf.keyHighlights}</div>
            <ul class="pdp-bullets">${bulletsHtml}</ul>
          </div>
        ` : ''}
        ${descHtml ? `<div class="pdp-desc-box">${descHtml}</div>` : ''}
        <div class="trust-row">
          <div class="trust-item">${ICON_TRUCK}<span>${conf.shippingTag}</span></div>
          <div class="trust-item">${ICON_CHECK}<span>${conf.returnTag}</span></div>
          <div class="trust-item">${ICON_SHIELD}<span>${conf.secureTag}</span></div>
        </div>
      </div>
    </section>
  `;
}

function addItemToBag(prod, qty) {
  if (!prod) return;
  lastOrders = [];
  const existing = bagItems.find(x => x.product_id === prod.product_id);
  if (existing) {
    existing.quantity = Math.min(99, existing.quantity + qty);
    existing.price_usd = prod.price_usd;
    existing.title = prod.title;
    existing.primary_image = prod.primary_image;
  } else {
    bagItems.push({
      product_id: prod.product_id,
      title: prod.title,
      price_usd: prod.price_usd,
      primary_image: prod.primary_image || '',
      quantity: qty,
    });
  }
  saveBag();
  trackStoreEvent('add_to_cart', prod.product_id, Number(prod.price_usd || 0) * qty);
  renderBagDrawer();
  toggleBagDrawer(true);
}

function quickAddById(pid) {
  const prod = storeProducts.find(x => x.product_id === pid);
  if (prod) addItemToBag(prod, 1);
}

function addDetailToBag() {
  if (currentDetail) addItemToBag(currentDetail, pdpQty);
}

function updateBagQty(pid, delta) {
  const it = bagItems.find(x => x.product_id === pid);
  if (!it) return;
  const next = it.quantity + delta;
  if (next <= 0) {
    bagItems = bagItems.filter(x => x.product_id !== pid);
  } else {
    it.quantity = Math.min(99, next);
  }
  saveBag();
  renderBagDrawer();
}

function removeBagItem(pid) {
  bagItems = bagItems.filter(x => x.product_id !== pid);
  saveBag();
  renderBagDrawer();
}

function renderBagTrigger() {
  const totalQty = bagItems.reduce((s, it) => s + Number(it.quantity || 0), 0);
  const badge = document.getElementById('bagCountBadge');
  if (badge) badge.textContent = String(totalQty);
}

function toggleBagDrawer(open) {
  const drawer = document.getElementById('bagDrawer');
  const backdrop = document.getElementById('bagBackdrop');
  if (!drawer || !backdrop) return;
  if (open) {
    renderBagDrawer();
    drawer.classList.add('open');
    backdrop.classList.add('open');
    drawer.setAttribute('aria-hidden', 'false');
  } else {
    drawer.classList.remove('open');
    backdrop.classList.remove('open');
    drawer.setAttribute('aria-hidden', 'true');
  }
}

function renderBagDrawer() {
  const conf = t();
  const titleEl = document.getElementById('bagDrawerTitle');
  const subEl = document.getElementById('bagDrawerSub');
  const bodyEl = document.getElementById('bagBody');
  const footEl = document.getElementById('bagFoot');
  if (!bodyEl || !footEl) return;

  const totalQty = bagItems.reduce((s, it) => s + Number(it.quantity || 0), 0);
  if (titleEl) titleEl.textContent = conf.bagTitle;
  if (subEl) subEl.textContent = `${totalQty} items`;

  if (lastOrders.length > 0 && !bagItems.length) {
    bodyEl.innerHTML = lastOrders.map(o => `
      <div class="order-success-card">
        <div style="display:flex;align-items:center;gap:6px;font-weight:700;color:var(--s-accent);">
          ${ICON_CHECK}<span>${conf.orderConfirmed}</span>
        </div>
        <div class="tabular" style="font-size:12.5px;color:var(--s-text);">Order ID: <strong>${escapeHtml(o.order_id)}</strong></div>
        ${o.tracking_no ? `<div class="tabular" style="font-size:12.5px;color:var(--s-accent);">${conf.trackingNoLabel}: <strong>${escapeHtml(o.tracking_no)}</strong></div>` : ''}
        <div style="font-size:12.5px;color:var(--s-text-soft);">${escapeHtml(o.product_title)} × ${o.quantity}</div>
        <div class="tabular" style="font-size:13px;font-weight:700;">${formatStorePrice(o.total_usd)}</div>
        ${o.tracking_no ? `<button type="button" class="quick-add-btn" style="align-self:flex-start;margin-top:4px;" onclick="navigateTrack('${escapeHtml(o.tracking_no)}')">${conf.trackShipmentCta}</button>` : ''}
      </div>
    `).join('');
    footEl.innerHTML = `
      <a href="/#orders" target="_blank" class="checkout-btn" style="display:flex;align-items:center;justify-content:center;text-decoration:none;">
        ${conf.viewOpsOrders}
      </a>
    `;
    return;
  }

  if (!bagItems.length) {
    appliedCoupon = null;
    bodyEl.innerHTML = `<div style="padding:48px 10px;text-align:center;color:var(--s-muted);">${conf.emptyBag}</div>`;
    footEl.innerHTML = '';
    return;
  }

  bodyEl.innerHTML = bagItems.map(it => `
    <div class="bag-item">
      ${it.primary_image ? `<img src="${escapeHtml(it.primary_image)}" alt="" />` : ''}
      <div class="bag-item-info">
        <div class="bag-item-title">${escapeHtml(it.title)}</div>
        <div class="tabular" style="font-size:13px;font-weight:700;">${formatStorePrice(it.price_usd * it.quantity)}</div>
        <div class="bag-item-row">
          <div class="mini-qty">
            <button type="button" onclick="updateBagQty('${escapeHtml(it.product_id)}', -1)">-</button>
            <span class="tabular" style="font-size:12px;">${it.quantity}</span>
            <button type="button" onclick="updateBagQty('${escapeHtml(it.product_id)}', 1)">+</button>
          </div>
          <button type="button" class="bag-remove" onclick="removeBagItem('${escapeHtml(it.product_id)}')">Remove</button>
        </div>
      </div>
    </div>
  `).join('');

  const subtotalUsd = bagItems.reduce((s, it) => s + Number(it.price_usd || 0) * Number(it.quantity || 0), 0);
  const discountUsd = (appliedCoupon && appliedCoupon.valid) ? Number(appliedCoupon.discount_usd || 0) : 0;
  const finalUsd = Math.max(0.5, subtotalUsd - discountUsd);
  const countries = ['United States', 'Germany', 'Japan', 'United Kingdom', 'Canada'];
  const cOpts = countries.map(c => `<option value="${c}" ${c === conf.defaultCountry ? 'selected' : ''}>${c}</option>`).join('');

  footEl.innerHTML = `
    <div class="coupon-bar">
      <input id="ckCouponCode" class="ck-input" type="text" value="${escapeHtml(couponInputDraft)}" placeholder="${conf.couponPh}" oninput="couponInputDraft = this.value" />
      <button type="button" class="quick-add-btn" onclick="applyStoreCoupon()">${conf.couponApply}</button>
    </div>
    <div class="subtotal-row">
      <span>${conf.subtotal}</span>
      <span class="tabular">${formatStorePrice(subtotalUsd)}</span>
    </div>
    ${discountUsd > 0 ? `
      <div class="subtotal-row" style="font-size:13px;color:var(--s-accent);">
        <span>${conf.discountLabel} (${escapeHtml(appliedCoupon.code)})</span>
        <span class="tabular">-${formatStorePrice(discountUsd)}</span>
      </div>
      <div class="subtotal-row">
        <span>${conf.totalLabel}</span>
        <span class="tabular">${formatStorePrice(finalUsd)}</span>
      </div>
    ` : ''}
    <div class="checkout-grid">
      <input id="ckName" class="ck-input" type="text" value="Alex Morgan" placeholder="${conf.namePh}" />
      <select id="ckCountry" class="ck-input">${cOpts}</select>
      <input id="ckEmail" class="ck-input full" type="email" value="alex.morgan@example.com" placeholder="${conf.emailPh}" />
    </div>
    <button type="button" id="placeOrderBtn" class="checkout-btn" ${isSubmittingOrder ? 'disabled' : ''} onclick="submitStoreOrder()">
      ${isSubmittingOrder ? '...' : conf.placeOrder}
    </button>
  `;
}

async function applyStoreCoupon() {
  const code = (document.getElementById('ckCouponCode')?.value || couponInputDraft || '').trim().toUpperCase();
  couponInputDraft = code;
  if (!code) {
    appliedCoupon = null;
    renderBagDrawer();
    return;
  }
  const subtotalUsd = bagItems.reduce((s, it) => s + Number(it.price_usd || 0) * Number(it.quantity || 0), 0);
  try {
    const res = await fetch('/api/store/coupons/validate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code, subtotal_usd: subtotalUsd }),
    });
    const data = await res.json();
    if (!data.valid) {
      appliedCoupon = null;
      showStoreToast(data.reason || 'Invalid coupon code', true);
    } else {
      appliedCoupon = data;
      showStoreToast(`${data.code} applied (-$${Number(data.discount_usd || 0).toFixed(2)})`);
    }
  } catch (err) {
    appliedCoupon = null;
    showStoreToast(err.message, true);
  }
  renderBagDrawer();
}

async function submitStoreOrder() {
  if (isSubmittingOrder || !bagItems.length) return;
  const name = (document.getElementById('ckName')?.value || '').trim();
  const email = (document.getElementById('ckEmail')?.value || '').trim();
  const country = (document.getElementById('ckCountry')?.value || 'United States').trim();
  if (!name || !email) {
    return showStoreToast('Please enter customer name and email', true);
  }
  isSubmittingOrder = true;
  renderBagDrawer();
  const attr = getAttributionMeta();
  const sessId = getStoreSessionId();
  const couponToUse = (appliedCoupon && appliedCoupon.valid) ? appliedCoupon.code : '';
  const created = [];
  try {
    trackStoreEvent('checkout', bagItems[0].product_id, 0);
    for (let idx = 0; idx < bagItems.length; idx += 1) {
      const it = bagItems[idx];
      const res = await fetch('/api/store/orders', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          product_id: it.product_id,
          quantity: it.quantity,
          locale: currentLocale,
          customer_name: name,
          customer_email: email,
          shipping_country: country,
          coupon_code: idx === 0 ? couponToUse : '',
          session_id: sessId,
          channel: attr.channel,
          campaign_id: attr.campaign_id,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || 'Order failed');
      }
      created.push(data);
    }
    lastOrders = created;
    bagItems = [];
    appliedCoupon = null;
    couponInputDraft = '';
    saveBag();
    isSubmittingOrder = false;
    renderBagDrawer();
    await loadCurrentRoute();
    showStoreToast(t().orderConfirmed);
  } catch (err) {
    isSubmittingOrder = false;
    renderBagDrawer();
    showStoreToast(err.message, true);
  }
}

syncNavLocaleUI();
loadCurrentRoute();
