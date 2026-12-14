/* Easy Go Easy Come — frontend. Vanilla JS, no build step. All business rules are enforced by the server. */
(() => {
'use strict';
const app = document.getElementById('app');
const S = {
  user: null, meta: null, cartCount: 0, routeId: 0, cleanups: [],
  recent: JSON.parse(localStorage.getItem('egec_recent') || '[]'),
  compare: JSON.parse(localStorage.getItem('egec_compare') || '[]'),
  sharing: null,   // { kind:'customer'|'rider', orderId, watchId }
};
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const money = p => 'GH₵' + (Number(p || 0) / 100).toLocaleString('en-GH', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const when = s => s ? new Date(s).toLocaleString('en-GH', { dateStyle: 'medium', timeStyle: 'short' }) : '';
const EMOJI = { 'Groceries': '🛒', 'Ghana Food': '🍛', 'Hotels & Restaurants': '🍽️', 'Electronics & TVs': '📺', 'Home & Kitchen': '🏠', 'Fashion': '👗', 'Beauty & Health': '💄', 'Baby & Kids': '🧸', 'Sports & Fitness': '⚽' };
const STATUS = { awaiting_payment: 'Awaiting payment', confirmed: 'Confirmed', preparing: 'Being prepared', ready: 'Ready', assigned: 'Rider assigned', picked_up: 'Picked up', on_the_way: 'On the way', delivered: 'Delivered', cancelled: 'Cancelled' };
const TRACK_STEPS = ['confirmed', 'preparing', 'ready', 'assigned', 'picked_up', 'on_the_way', 'delivered'];
const ACTIVE = ['confirmed', 'preparing', 'ready', 'assigned', 'picked_up', 'on_the_way'];

// ---------- plumbing
async function api(method, path, body) {
  const opt = { method, headers: {}, credentials: 'same-origin' };
  if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  let r;
  try { r = await fetch(path, opt); } catch (e) {
    if (location.protocol === 'file:') throw new Error('This copy is opened as a file, so it cannot reach the shop server. Open the live site address instead.');
    throw new Error('Cannot reach the shop server right now. Check your internet connection, then try again.');
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { const err = new Error(data.error || 'Something went wrong'); err.status = r.status; throw err; }
  return data;
}
function toast(msg, kind = 'ok') {
  const t = document.createElement('div'); t.className = 'toast ' + kind; t.textContent = msg; document.body.appendChild(t);
  requestAnimationFrame(() => t.classList.add('show'));
  setTimeout(() => { t.classList.remove('show'); setTimeout(() => t.remove(), 300); }, 3200);
}
function msg(el, text, kind = 'err') { if (!el) return; el.className = 'msg ' + kind; el.textContent = text; el.style.display = text ? 'block' : 'none'; }
function errBox(text) { return `<div class="panel"><div class="msg err" style="display:block">${esc(text)}</div><p><a class="btn ghost sm" href="#/">Back to home</a></p></div>`; }
function onLeave(fn) { S.cleanups.push(fn); }
function clearLeave() { const f = S.cleanups; S.cleanups = []; f.forEach(fn => { try { fn(); } catch (e) { /* ignore */ } }); }
function view(rid, html) { if (rid !== S.routeId) return false; app.innerHTML = html; window.scrollTo(0, 0); return true; }
function requireUser(rid, roles) {
  if (!S.user) { location.hash = '#/login?next=' + encodeURIComponent(location.hash.slice(1)); return false; }
  if (roles && !roles.includes(S.user.role)) { view(rid, errBox('This area is for ' + roles.join(' or ') + ' accounts. You are signed in as ' + S.user.role + '.')); return false; }
  return true;
}
function stars(r) { const n = Math.round(r || 0); return '<span class="stars" aria-label="' + (r || 0) + ' out of 5">' + '★'.repeat(n) + '☆'.repeat(5 - n) + '</span>'; }
function emojiFor(cat) { return EMOJI[cat] || '🛍️'; }

function productCard(p) {
  const off = p.old_price > p.price ? Math.round((1 - p.price / p.old_price) * 100) : 0;
  const img = p.image ? `<img src="${esc(p.image)}" alt="${esc(p.name)}" loading="lazy">` : `<div class="ph">${emojiFor(p.category)}</div>`;
  const cta = p.is_affiliate
    ? `<a class="btn ghost sm" href="#/product/${esc(p.id)}">View on ${esc(p.retailer_name)} ↗</a>`
    : `<button class="btn sm" data-add="${esc(p.id)}" ${p.in_stock ? '' : 'disabled'}>${p.in_stock ? '🛒 Add to cart' : 'Out of stock'}</button>`;
  return `<div class="card">
    ${S.user && S.user.role === 'customer' && !p.is_affiliate ? `<button class="wish-btn" data-wish="${esc(p.id)}" aria-label="Save to wishlist">♡</button>` : ''}
    <a class="thumb" href="#/product/${esc(p.id)}">${img}
      ${off ? `<span class="tag sale">-${off}%</span>` : ''}
      ${p.is_affiliate ? '<span class="tag aff">Affiliate</span>' : ''}
      ${p.is_demo ? '<span class="tag demo">Demo</span>' : ''}
    </a>
    <div class="cbody">
      <span class="small muted">${esc(p.is_affiliate ? 'Sold by ' + p.retailer_name : (p.store_name || 'EGEC'))}</span>
      <a class="ctitle" href="#/product/${esc(p.id)}">${esc(p.name)}</a>
      <div>${stars(p.rating)} <span class="small muted">(${p.review_count})</span></div>
      <div class="price">${money(p.price)}${p.old_price > p.price ? `<s>${money(p.old_price)}</s>` : ''}</div>
      <div class="small ${p.in_stock ? 'ok' : 'bad'}">${p.is_affiliate ? 'Buy on ' + esc(p.retailer_name) : p.in_stock ? (p.stock <= 5 ? 'Only ' + p.stock + ' left' : 'In stock') : 'Out of stock'}</div>
      ${cta}
    </div></div>`;
}
function grid(list, empty = 'No products found') {
  if (!list || !list.length) return `<div class="empty"><b>${esc(empty)}</b>Try another search or category.</div>`;
  return `<div class="grid">${list.map(productCard).join('')}</div>`;
}
function bindProductActions(root) {
  if (root.dataset.bound) return; root.dataset.bound = '1';   // bind once: the app element is reused across pages
  root.addEventListener('click', async e => {
    const add = e.target.closest('[data-add]');
    const wish = e.target.closest('[data-wish]');
    if (add) { e.preventDefault(); await addToCart(add.dataset.add, 1); }
    if (wish) {
      e.preventDefault();
      if (!S.user) { location.hash = '#/login'; return; }
      const on = wish.textContent.trim() !== '♥';
      try { await api('PUT', '/api/wishlist/' + wish.dataset.wish, { on }); wish.textContent = on ? '♥' : '♡'; toast(on ? 'Saved to wishlist' : 'Removed from wishlist'); }
      catch (err) { toast(err.message, 'err'); }
    }
  });
}
async function addToCart(pid, qty) {
  if (!S.user) { toast('Sign in to add items to your cart'); location.hash = '#/login?next=' + encodeURIComponent(location.hash.slice(1)); return; }
  if (S.user.role !== 'customer') { toast('Only customer accounts can shop', 'err'); return; }
  try {
    const cart = await api('PUT', '/api/cart/' + pid, { qty: qty });
    S.cartCount = cart.count; updateBadges(); toast('Added to cart ✓');
  } catch (err) { toast(err.message, 'err'); }
}
function updateBadges() {
  const b = $('#cartCount'); b.hidden = !S.cartCount; b.textContent = S.cartCount;
  $('#navAccount span').textContent = S.user ? S.user.name.split(' ')[0] : 'Sign in';
}
function setActiveNav(path) {
  $$('.mnav a').forEach(a => a.classList.toggle('on', a.getAttribute('href') === '#' + (path === '/' ? '/' : path)));
  $$('.catbar a').forEach(a => a.classList.toggle('on', a.dataset.cat && decodeURIComponent(location.hash).includes('category=' + a.dataset.cat)));
}
function formFields(fields, values = {}) {
  return fields.map(f => {
    const v = values[f.name] ?? f.value ?? '';
    const req = f.required ? 'required' : '';
    const ph = f.placeholder ? `placeholder="${esc(f.placeholder)}"` : '';
    if (f.type === 'select') return `<label class="${f.full ? 'full' : ''}">${esc(f.label)}<select name="${f.name}" ${req}>${f.options.map(o => { const val = typeof o === 'object' ? o.value : o; const lab = typeof o === 'object' ? o.label : o; return `<option value="${esc(val)}" ${String(val) === String(v) ? 'selected' : ''}>${esc(lab)}</option>`; }).join('')}</select></label>`;
    if (f.type === 'checkbox') return `<label class="check full"><input type="checkbox" name="${f.name}" ${v ? 'checked' : ''}> ${esc(f.label)}</label>`;
    if (f.type === 'textarea') return `<label class="full">${esc(f.label)}<textarea name="${f.name}" ${req} ${ph}>${esc(v)}</textarea></label>`;
    return `<label class="${f.full ? 'full' : ''}">${esc(f.label)}<input name="${f.name}" type="${f.type || 'text'}" value="${esc(v)}" ${f.step ? `step="${f.step}"` : ''} ${f.min !== undefined ? `min="${f.min}"` : ''} ${req} ${ph} ${f.autocomplete ? `autocomplete="${f.autocomplete}"` : ''}></label>`;
  }).join('');
}
function readForm(form) {
  const o = {};
  new FormData(form).forEach((v, k) => { o[k] = v; });
  $$('input[type=checkbox]', form).forEach(cb => { o[cb.name] = cb.checked; });
  return o;
}
function bindForm(form, handler, msgEl, okText) {
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const btn = form.querySelector('button[type=submit],button:not([type])');
    if (btn) btn.disabled = true;
    msg(msgEl, '');
    try {
      const res = await handler(readForm(form), form);
      if (okText) msg(msgEl, typeof okText === 'function' ? okText(res) : okText, 'ok');
    } catch (err) { msg(msgEl, err.message, 'err'); }
    finally { if (btn) btn.disabled = false; }
  });
}
function statusPill(s) {
  const cls = s === 'delivered' ? 'ok' : s === 'cancelled' ? 'bad' : ['assigned', 'picked_up', 'on_the_way'].includes(s) ? 'blue' : 'warn';
  return `<span class="pill ${cls}">${esc(STATUS[s] || s)}</span>`;
}
function geoMsg(e) {
  if (e && e.code === 1) return 'Location permission was denied. You can still pick your spot on the map or type an address.';
  if (e && e.code === 2) return 'Your location is unavailable right now. Try again outdoors or pick the spot on the map.';
  if (e && e.code === 3) return 'Location request timed out. Please try again.';
  return (e && e.message) || 'Location is not available on this device';
}
function getGPS() {
  return new Promise((res, rej) => {
    if (!navigator.geolocation) return rej(new Error('This device or browser does not support GPS'));
    navigator.geolocation.getCurrentPosition(p => res(p), e => rej(new Error(geoMsg(e))), { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  });
}
// ---------- maps: Google Maps. The key comes from the server environment (GOOGLE_MAPS_API_KEY) via /api/meta.
let gmapsPromise = null;
function loadGoogleMaps() {
  if (window.google && window.google.maps) return Promise.resolve(true);
  const key = S.meta && S.meta.maps_key;
  if (!key) return Promise.resolve(false);
  if (!gmapsPromise) {
    gmapsPromise = new Promise(resolve => {
      window.__egecMapsReady = () => resolve(true);
      const s = document.createElement('script');
      s.async = true;
      s.src = 'https://maps.googleapis.com/maps/api/js?key=' + encodeURIComponent(key) + '&callback=__egecMapsReady';
      s.onerror = () => { gmapsPromise = null; resolve(false); };
      document.head.appendChild(s);
    });
  }
  return gmapsPromise;
}
const NO_MAP_HTML = '<div class="map-off"><b>Map not available yet</b>The map needs a Google Maps key from the site administrator. You can still type your address, use GPS or enter coordinates.</div>';
class MapView {
  constructor(el, center, zoom) {
    this.m = new google.maps.Map(el, { center: { lat: center[0], lng: center[1] }, zoom, mapTypeControl: false, streetViewControl: false, fullscreenControl: false });
    this.objs = [];
  }
  setView(c, z) { this.m.setCenter({ lat: c[0], lng: c[1] }); if (z) this.m.setZoom(z); }
  fitBounds(pts, opt = {}) {
    const b = new google.maps.LatLngBounds();
    pts.forEach(p => b.extend({ lat: p[0], lng: p[1] }));
    this.m.fitBounds(b, opt.padding || 40);
    if (opt.maxZoom) google.maps.event.addListenerOnce(this.m, 'idle', () => { if (this.m.getZoom() > opt.maxZoom) this.m.setZoom(opt.maxZoom); });
  }
  onClick(fn) { this.m.addListener('click', e => fn(e.latLng.lat(), e.latLng.lng())); }
  clear() { this.objs.forEach(o => o.setMap(null)); this.objs = []; }
  marker(lat, lng, emoji, title = '') {
    const mk = new google.maps.Marker({ position: { lat, lng }, map: this.m, title, label: { text: emoji, fontSize: '20px' } });
    this.objs.push(mk); return mk;
  }
  circle(lat, lng, radius, color) {
    const c = new google.maps.Circle({ center: { lat, lng }, radius, strokeColor: color, strokeWeight: 1, fillColor: color, fillOpacity: 0.12, map: this.m });
    this.objs.push(c); return c;
  }
  line(points, color) {
    const l = new google.maps.Polyline({ path: points.map(p => ({ lat: p[0], lng: p[1] })), strokeColor: color, strokeOpacity: 0.85, strokeWeight: 4, map: this.m });
    this.objs.push(l); return l;
  }
}
async function makeMap(el, center, zoom = 14) {
  if (!el) return null;
  const ok = await loadGoogleMaps();
  if (!ok || !window.google || !google.maps) { el.innerHTML = NO_MAP_HTML; return null; }
  return new MapView(el, center, zoom);
}
const DEFAULT_CENTER = [5.6037, -0.1870];   // central Accra


// ---------- sharing controls (explicit user action; stops when leaving the page)
function startWatch(onPos, onErr) {
  if (!navigator.geolocation) { onErr(new Error('GPS is not supported on this device')); return null; }
  return navigator.geolocation.watchPosition(onPos, e => onErr(new Error(geoMsg(e))), { enableHighAccuracy: true, maximumAge: 3000, timeout: 20000 });
}
function stopSharing(silent) {
  const s = S.sharing; if (!s) return;
  if (s.watchId !== null && navigator.geolocation) navigator.geolocation.clearWatch(s.watchId);
  S.sharing = null;
  if (!silent) {
    if (s.kind === 'customer') api('POST', `/api/orders/${s.orderId}/location-sharing`, { active: false }).catch(() => {});
    else api('POST', '/api/rider/location', { stop: true, order_id: s.orderId, lat: 0, lng: 0 }).catch(() => {});
  }
}
onLeaveGlobal();
function onLeaveGlobal() { window.addEventListener('pagehide', () => {
    const s = S.sharing; if (!s || !navigator.sendBeacon) return;
    const url = s.kind === 'customer' ? `/api/orders/${s.orderId}/location-sharing` : '/api/rider/location';
    const body = s.kind === 'customer' ? { active: false } : { stop: true, order_id: s.orderId, lat: 0, lng: 0 };
    navigator.sendBeacon(url, new Blob([JSON.stringify(body)], { type: 'application/json' }));
  }); }

// ---------- routes
const OPEN_ROUTES = /^\/(login|register|forgot|reset|legal|seller|rider|admin)$/;
const routes = [
  [/^\/$/, home], [/^\/shop$/, shop], [/^\/product\/([^/]+)$/, product], [/^\/cart$/, cart], [/^\/checkout$/, checkout],
  [/^\/orders$/, ordersList], [/^\/orders\/([^/]+)$/, orderDetail], [/^\/wishlist$/, wishlist], [/^\/account$/, account],
  [/^\/login$/, login], [/^\/register$/, register], [/^\/forgot$/, forgot], [/^\/reset$/, reset],
  [/^\/seller$/, seller], [/^\/rider$/, rider], [/^\/admin$/, admin], [/^\/compare$/, compare],
  [/^\/stores$/, stores], [/^\/store\/([^/]+)$/, storePage], [/^\/mall$/, mall], [/^\/legal$/, legal], [/^\/rides$/, rides],
];
async function route() {
  S.routed = true;
  clearLeave();
  const id = ++S.routeId;
  const raw = location.hash.replace(/^#/, '') || '/';
  const [path, qs] = raw.split('?');
  const query = new URLSearchParams(qs || '');
  // login first: customers see the sign-in page before anything else. Staff entry points keep their own sign-in.
  document.body.classList.toggle('guest', !S.user);
  if (!S.user && !OPEN_ROUTES.test(path)) { location.hash = '#/login?next=' + encodeURIComponent(raw); return; }
  setActiveNav(path);
  for (const [rx, fn] of routes) {
    const m = path.match(rx);
    if (m) {
      try { await fn(m.slice(1).map(decodeURIComponent), query, id); }
      catch (e) { if (id === S.routeId) app.innerHTML = errBox(e.message); }
      return;
    }
  }
  view(id, errBox('This page does not exist.'));
}
window.addEventListener('hashchange', route);

// ---------- pages
async function home(_, __, rid) {
  const [best, deals, meta] = await Promise.all([api('GET', '/api/products?sort=popular'), api('GET', '/api/products?on_sale=1&sort=discount'), S.meta]);
  const banners = (meta.banners || []).map((b, i) => i === 0
    ? `<div class="banner"><div><h1>${esc(b.title)}</h1><p>${esc(b.subtitle || '')}</p><a class="btn" href="${esc(b.link)}">Shop now →</a></div></div>`
    : '').join('');
  const side = (meta.banners || []).slice(1, 3).map(b => `<a class="promo-tile" href="${esc(b.link)}"><span class="e">🏬</span><div><b>${esc(b.title)}</b><span class="small muted">${esc(b.subtitle || '')}</span></div></a>`).join('');
  const recent = S.recent.length ? `<div class="sec"><h2>Recently viewed</h2></div><div class="grid">${S.recent.slice(0, 6).map(r => `<a class="card" href="#/product/${esc(r.id)}"><div class="thumb">${r.image ? `<img src="${esc(r.image)}" alt="">` : `<div class="ph">${emojiFor(r.category)}</div>`}</div><div class="cbody"><span class="ctitle">${esc(r.name)}</span><span class="price">${money(r.price)}</span></div></a>`).join('')}</div>` : '';
  const retailers = (meta.retailers || []).map(r => `<div class="promo-tile"><span class="e">🛍️</span><div><b>${esc(r.name)}</b><span class="small muted">${esc(r.notes || '')}</span></div></div>`).join('');
  const html = `
    <div class="hero">${banners || '<div class="banner"><div><h1>Welcome to Easy Go Easy Come</h1></div></div>'}<div class="promo-side">${side}</div></div>
    <div class="sec"><h2>Shop by category</h2><a href="#/shop">See all →</a></div>
    <div class="cats">${meta.categories.map(c => `<a class="cat" href="#/shop?category=${encodeURIComponent(c.name)}"><span class="e">${emojiFor(c.name)}</span><b>${esc(c.name)}</b></a>`).join('')}</div>
    <div class="sec"><h2>⚡ Deals of the day</h2><a href="#/shop?on_sale=1&sort=discount">More deals →</a></div>${grid(deals.products.slice(0, 8), 'No deals right now')}
    <div class="sec"><h2>🔥 Best sellers</h2><a href="#/shop">Shop all →</a></div>${grid(best.products.slice(0, 8))}
    ${recent}
    <div class="sec"><h2>🏪 Shop on partner stores</h2></div>
    <p class="small muted">Some products are sold by partner retailers. We show them with an "Affiliate" label. You pay the retailer directly, and we may earn a commission at no extra cost to you.</p>
    <div class="three">${retailers || '<div class="empty">Partner stores will appear here once approved.</div>'}</div>`;
  view(rid, html);
}

async function shop(_, query, rid) {
  const params = new URLSearchParams();
  ['q', 'category', 'sort', 'min_price', 'max_price', 'min_rating', 'in_stock', 'on_sale', 'store', 'page'].forEach(k => { if (query.get(k)) params.set(k, query.get(k)); });
  const meta = await S.meta;
  const cat = meta.categories.find(c => c.name === params.get('category'));
  const sub = cat ? cat.subcategories : [];
  const r = await api('GET', '/api/products?' + params.toString());
  const selOpt = (name, opts, cur) => `<select name="${name}">${opts.map(o => `<option value="${esc(o[0])}" ${String(o[0]) === String(cur) ? 'selected' : ''}>${esc(o[1])}</option>`).join('')}</select>`;
  const html = `
    <div class="sec"><div><h1 style="margin:0">${esc(params.get('q') ? 'Results for “' + params.get('q') + '”' : params.get('category') || 'All products')}</h1><span class="small muted">${r.total} product${r.total === 1 ? '' : 's'}</span></div>
      <div>${selOpt('sort', [['', 'Most popular'], ['price_asc', 'Price: low to high'], ['price_desc', 'Price: high to low'], ['rating', 'Top rated'], ['newest', 'Newest'], ['discount', 'Biggest discount']], params.get('sort') || '')}</div></div>
    <div class="layout">
      <aside class="panel" style="margin:0">
        <form id="filters" class="stack">
          <h3>Category</h3>
          <label>Department<select name="category"><option value="">All departments</option>${meta.categories.map(c => `<option ${c.name === params.get('category') ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select></label>
          ${sub.length ? `<div class="small muted" style="margin:-4px 0 10px">${sub.map(s => `<a href="#/shop?category=${encodeURIComponent(cat.name)}&q=${encodeURIComponent(s)}">${esc(s)}</a>`).join(' · ')}</div>` : ''}
          <h3>Price (GH₵)</h3>
          <div class="row2"><label>Min<input name="min_price" type="number" min="0" step="1" value="${esc(params.get('min_price') || '')}"></label><label>Max<input name="max_price" type="number" min="0" step="1" value="${esc(params.get('max_price') || '')}"></label></div>
          <h3>Rating</h3>
          <label>Minimum rating<select name="min_rating">${['', '3', '4', '4.5'].map(v => `<option value="${v}" ${v === (params.get('min_rating') || '') ? 'selected' : ''}>${v ? v + ' stars & up' : 'Any rating'}</option>`).join('')}</select></label>
          <label class="check"><input type="checkbox" name="in_stock" ${params.get('in_stock') === '1' ? 'checked' : ''}> In stock only</label>
          <label class="check"><input type="checkbox" name="on_sale" ${params.get('on_sale') === '1' ? 'checked' : ''}> On sale only</label>
          <input type="hidden" name="sort" value="${esc(params.get('sort') || '')}">
          <input type="hidden" name="q" value="${esc(params.get('q') || '')}">
          <button class="btn block" type="submit">Apply filters</button>
          <a class="btn ghost block" href="#/shop">Clear filters</a>
        </form>
      </aside>
      <section>${r.products.length ? grid(r.products) : (params.get('q') || params.get('category') ? '<div id="noHits"></div>' : grid([], 'No products match your filters'))}
        ${r.pages > 1 ? `<div class="sec" style="justify-content:center">${Array.from({ length: r.pages }, (_, i) => i + 1).slice(0, 12).map(p => `<a class="btn ${p === r.page ? '' : 'ghost'} sm" href="#/shop?${new URLSearchParams({ ...Object.fromEntries(params), page: p })}">${p}</a>`).join(' ')}</div>` : ''}
      </section>
    </div>`;
  if (!view(rid, html)) return;
  bindProductActions(app);
  if (!r.products.length && (params.get('q') || params.get('category'))) noHits(params.get('q') || params.get('category'), rid);
  const f = $('#filters');
  f.addEventListener('submit', e => {
    e.preventDefault();
    const d = readForm(f); const p = new URLSearchParams();
    Object.entries(d).forEach(([k, v]) => { if (v !== '' && v !== false) p.set(k, v === true ? '1' : v); });
    location.hash = '#/shop?' + p.toString();
  });
  $('select[name=sort]', app).addEventListener('change', e => {
    const p = new URLSearchParams(location.hash.split('?')[1] || ''); p.set('sort', e.target.value); location.hash = '#/shop?' + p.toString();
  });
  $('#searchInput').value = params.get('q') || '';
}

async function product(args, _, rid) {
  const { product: p } = await api('GET', '/api/products/' + encodeURIComponent(args[0]));
  if (rid !== S.routeId) return;
  const imgs = p.images && p.images.length ? p.images : [];
  const off = p.old_price > p.price ? Math.round((1 - p.price / p.old_price) * 100) : 0;
  S.recent = [{ id: p.id, name: p.name, price: p.price, image: imgs[0] || null, category: p.category }, ...S.recent.filter(x => x.id !== p.id)].slice(0, 12);
  localStorage.setItem('egec_recent', JSON.stringify(S.recent));
  const inCompare = S.compare.includes(p.id);
  const mainImg = imgs[0] ? `<img id="mainImg" src="${esc(imgs[0])}" alt="${esc(p.name)}">` : `<div class="ph">${emojiFor(p.category)}</div>`;
  const reviews = p.reviews.length ? p.reviews.map(r => `<div class="rv">${stars(r.rating)} <span class="small muted">${esc(r.reviewer)} · ${when(r.created_at).split(',')[0]}</span><div>${esc(r.body || '')}</div></div>`).join('') : '<p class="muted">No reviews yet.</p>';
  const actions = p.is_affiliate
    ? `<div class="affbox"><b>Sold by ${esc(p.retailer_name)}</b><br>You will complete your purchase on ${esc(p.retailer_name)}'s website. Easy Go Easy Come may earn a commission at no extra cost to you.<div style="margin-top:10px"><a class="btn" href="${esc(p.external_url)}" target="_blank" rel="sponsored noopener">Buy on ${esc(p.retailer_name)} ↗</a></div></div>`
    : `<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:14px 0">
         <div class="qty" id="qty"><button data-d="-1" aria-label="Less">−</button><span id="qv">1</span><button data-d="1" aria-label="More">+</button></div>
         <button class="btn" id="addBtn" ${p.in_stock ? '' : 'disabled'}>🛒 ${p.in_stock ? 'Add to cart' : 'Out of stock'}</button>
         ${S.user && S.user.role === 'customer' ? `<button class="btn ghost" id="wishBtn">♡ Wishlist</button>` : ''}
       </div>`;
  const html = `
    <div class="sec" style="margin-top:10px"><div class="small muted"><a href="#/shop">Shop</a> / <a href="#/shop?category=${encodeURIComponent(p.category)}">${esc(p.category)}</a>${p.subcategory ? ' / ' + esc(p.subcategory) : ''}</div></div>
    <div class="pd">
      <div class="gallery"><div class="main">${mainImg}${(p.image_credits && p.image_credits[0] && p.image_credits[0].source_name) ? `<div class="small muted" style="margin-top:6px">Photo: ${esc(p.image_credits[0].source_name)}${p.image_credits[0].credit ? ' · ' + esc(p.image_credits[0].credit) : ''} · ${esc(p.image_credits[0].licence || '')}</div>` : ''}</div>
        ${imgs.length > 1 ? `<div class="thumbs">${imgs.map((u, i) => `<img src="${esc(u)}" alt="" data-i="${i}" class="${i === 0 ? 'on' : ''}">`).join('')}</div>` : ''}
      </div>
      <div>
        <span class="small muted">${p.is_affiliate ? 'Sold by ' + esc(p.retailer_name) : esc(p.store_name || 'Easy Go Easy Come')}${p.store_published_location ? ' · <a href="#/store/' + esc(p.store_id || '') + '">visit store</a>' : ''}</span>
        <h1>${esc(p.name)}</h1>
        <div>${stars(p.rating)} <span class="small muted">${p.rating ? p.rating : 'No ratings yet'} · ${p.review_count} review${p.review_count === 1 ? '' : 's'} · ${p.sold} sold</span></div>
        <div style="margin:12px 0"><span class="price" style="font-size:28px">${money(p.price)}</span> ${p.old_price > p.price ? `<s class="muted">${money(p.old_price)}</s> <span class="pill bad">-${off}%</span>` : ''}</div>
        <p class="small ${p.in_stock ? 'ok' : 'bad'}">${p.is_affiliate ? 'Availability shown on partner site' : p.in_stock ? (p.stock <= 5 ? 'Only ' + p.stock + ' left — order soon' : 'In stock') : 'Out of stock'}</p>
        ${actions}
        <div class="kv"><span>Category</span><b>${esc(p.category)}</b></div>
        <div class="kv"><span>Brand</span><b>${esc(p.brand || '—')}</b></div>
        <div class="kv"><span>Sold per</span><b>${esc(p.unit)}</b></div>
        ${p.is_demo ? '<p class="small muted" style="margin-top:10px">Demo listing — placeholder data for testing, not a real product.</p>' : ''}
        <p style="margin-top:14px">${esc(p.description || '')}</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn ghost sm" id="cmpBtn">${inCompare ? '✓ In compare' : '⚖️ Compare'}</button>
          ${!p.is_affiliate ? `<button class="btn ghost sm" id="enqBtn">✉️ Ask the seller</button>` : ''}
        </div>
        <div id="enqBox" hidden class="panel" style="margin-top:12px"><form class="stack" id="enqForm"><label>Your question<textarea name="message" required maxlength="800" placeholder="e.g. Is this available in 2 litres?"></textarea></label><button class="btn sm" type="submit">Send</button><div class="msg" id="enqMsg"></div></form></div>
      </div>
    </div>
    <div class="two" style="margin-top:16px">
      <div class="panel reviews"><h2>Customer reviews</h2>${reviews}
        <div id="reviewBox"></div>
      </div>
      <div class="panel"><h2>Product details</h2><p>${esc(p.description || 'No description provided.')}</p>
        ${p.is_affiliate ? `<p class="small muted">Price and availability are on ${esc(p.retailer_name)}'s site. Prices shown here may be out of date.</p>` : ''}
      </div>
    </div>
    <div class="sec"><h2>You may also like</h2></div>${grid(p.related)}`;
  if (!view(rid, html)) return;
  bindProductActions(app);
  $$('.thumbs img', app).forEach(t => t.addEventListener('click', () => { $('#mainImg').src = imgs[+t.dataset.i]; $$('.thumbs img', app).forEach(x => x.classList.toggle('on', x === t)); }));
  const qv = $('#qv', app); let q = 1;
  $$('#qty button', app).forEach(b => b.addEventListener('click', () => { q = Math.max(1, Math.min(p.stock || 1, q + Number(b.dataset.d))); qv.textContent = q; }));
  const add = $('#addBtn', app); if (add) add.addEventListener('click', () => addToCart(p.id, q));
  const wb = $('#wishBtn', app); if (wb) wb.addEventListener('click', async () => { try { await api('PUT', '/api/wishlist/' + p.id, { on: true }); toast('Saved to wishlist'); } catch (e) { toast(e.message, 'err'); } });
  $('#cmpBtn', app).addEventListener('click', () => {
    if (S.compare.includes(p.id)) S.compare = S.compare.filter(x => x !== p.id);
    else if (S.compare.length >= 4) { toast('You can compare up to 4 products', 'err'); return; }
    else S.compare.push(p.id);
    localStorage.setItem('egec_compare', JSON.stringify(S.compare)); toast(S.compare.includes(p.id) ? 'Added to compare' : 'Removed from compare');
    location.hash = '#/compare';
  });
  const enq = $('#enqBtn', app);
  if (enq) enq.addEventListener('click', () => { if (!S.user) { location.hash = '#/login'; return; } $('#enqBox', app).hidden = false; });
  const eform = $('#enqForm', app);
  if (eform) bindForm(eform, d => api('POST', `/api/products/${p.id}/enquiries`, d), $('#enqMsg', app), r => r.message);
  if (S.user && S.user.role === 'customer' && !p.is_affiliate) {
    $('#reviewBox', app).innerHTML = `<details style="margin-top:12px"><summary><b>Write a review</b> <span class="small muted">(verified buyers only)</span></summary>
      <form class="stack" id="revForm" style="margin-top:10px"><label>Rating<select name="rating">${[5, 4, 3, 2, 1].map(n => `<option value="${n}">${n} star${n > 1 ? 's' : ''}</option>`).join('')}</select></label>
      <label>Your review<textarea name="body" maxlength="1000"></textarea></label><button class="btn sm" type="submit">Post review</button><div class="msg" id="revMsg"></div></form></details>`;
    bindForm($('#revForm', app), d => api('POST', `/api/products/${p.id}/reviews`, { rating: +d.rating, body: d.body }), $('#revMsg', app), 'Thanks for your review!');
  }
}

async function cart(_, __, rid) {
  if (!requireUser(rid, ['customer'])) return;
  const c = await api('GET', '/api/cart');
  S.cartCount = c.count; updateBadges();
  if (!c.items.length) return void view(rid, `<div class="panel empty"><b>Your cart is empty</b>Find something you love.<p><a class="btn" href="#/shop">Start shopping</a></p></div>`);
  const affNote = c.items.some(i => i.is_affiliate) ? '<div class="msg warn" style="display:block">Some items are sold by partner retailers and can’t be checked out here. Remove them, or buy on the partner’s site.</div>' : '';
  const lines = c.items.map(i => `<div class="cartline">
      <div class="th">${i.image ? `<img src="${esc(i.image)}" alt="">` : emojiFor(i.category)}</div>
      <div><a href="#/product/${esc(i.id)}"><b>${esc(i.name)}</b></a><div class="small muted">${esc(i.store_name || '')}${i.is_affiliate ? ' · Affiliate' : ''}</div>
        <div class="small">${money(i.price)} each ${i.available ? '' : '<span class="bad">· unavailable</span>'}</div>
        <button class="btn ghost sm" data-rm="${esc(i.id)}" style="margin-top:6px">Remove</button></div>
      <div style="text-align:right">${i.is_affiliate ? '' : `<div class="qty"><button data-q="${esc(i.id)}" data-d="-1">−</button><span>${i.qty}</span><button data-q="${esc(i.id)}" data-d="1" ${i.qty >= i.stock ? 'disabled' : ''}>+</button></div>`}
        <div class="price" style="margin-top:6px">${money(i.line_total)}</div></div></div>`).join('');
  view(rid, `<h1>Your cart <span class="muted small">(${c.count} item${c.count === 1 ? '' : 's'})</span></h1>
    ${affNote}
    <div class="cart-grid"><div class="panel" style="margin:0">${lines}</div>
    <aside class="panel sticky" style="margin:0"><div class="kv"><span>Subtotal</span><b>${money(c.subtotal)}</b></div>
      <div class="kv"><span>Delivery</span><span class="muted">calculated at checkout</span></div>
      <div class="hr"></div><div class="kv total"><span>Estimated total</span><span>${money(c.subtotal)}</span></div>
      <a class="btn block" href="#/checkout" style="margin-top:12px">Checkout →</a>
      <a class="btn ghost block" href="#/shop" style="margin-top:8px">Continue shopping</a>
      <p class="small muted" style="margin-top:10px">🔒 Secure checkout · MoMo, card or cash on delivery · Free delivery over GH₵500</p></aside></div>`);
  $$('[data-q]', app).forEach(b => b.addEventListener('click', async () => {
    const item = c.items.find(i => i.id === b.dataset.q); const q = item.qty + Number(b.dataset.d);
    try { await api('PUT', '/api/cart/' + item.id, { qty: q }); cart(_, __, S.routeId); } catch (e) { toast(e.message, 'err'); }
  }));
  $$('[data-rm]', app).forEach(b => b.addEventListener('click', async () => {
    try { await api('PUT', '/api/cart/' + b.dataset.rm, { qty: 0 }); cart(_, __, S.routeId); } catch (e) { toast(e.message, 'err'); }
  }));
}

async function checkout(_, __, rid) {
  if (!requireUser(rid, ['customer'])) return;
  const [c, meta] = await Promise.all([api('GET', '/api/cart'), S.meta]);
  if (!c.items.length) return void view(rid, `<div class="panel empty"><b>Your cart is empty</b><a class="btn" href="#/shop">Shop now</a></div>`);
  const blocked = c.items.find(i => i.is_affiliate || !i.available);
  if (blocked) return void view(rid, errBox(`“${blocked.name}” can’t be checked out here. Remove it from your cart first.`));
  const st = { method: 'rider', pay: 'momo', lat: null, lng: null, promo: '' };
  const html = `
    <h1>Checkout</h1>
    <div class="checkout-grid">
      <div>
        <form id="coForm" class="panel stack" style="margin:0">
          <h2>1. Delivery details</h2>
          <div class="row2">
            <label>Full name<input name="customer_name" required value="${esc(S.user.name)}" autocomplete="name"></label>
            <label>Phone (for the rider)<input name="phone" required value="${esc(S.user.phone || '')}" placeholder="024 123 4567" autocomplete="tel"></label>
          </div>
          <div class="row2">
            <label>Delivery area<select name="area">${meta.areas.map(a => `<option>${esc(a)}</option>`).join('')}</select></label>
            <label>Address / landmark<input name="address" placeholder="e.g. near Pram Mall, blue gate" maxlength="200"></label>
          </div>
          <h2 style="margin-top:14px">2. How do you want it?</h2>
          <label class="opt on" id="optRider"><input type="radio" name="dm" value="rider" checked><span><b>🛵 Rider delivery</b><small>Fee depends on distance. Free over GH₵500. Share live GPS so your rider finds you.</small></span></label>
          <label class="opt" id="optPickup"><input type="radio" name="dm" value="pickup"><span><b>🏪 Store pickup</b><small>Collect from the store. No delivery fee.</small></span></label>
          <div id="mapBox">
            <p class="small muted" style="margin:6px 0">Tap the map to set your delivery spot, or use your GPS. Your location is only shared with your rider during delivery.</p>
            <div class="row2" style="margin-bottom:8px"><button type="button" class="btn ghost sm" id="gpsBtn">📍 Use my GPS</button><span class="small muted" id="coordTxt">No spot chosen yet</span></div>
            <div class="map" id="coMap"></div>
          </div>
          <h2 style="margin-top:14px">3. Payment</h2>
          <label class="opt on" data-pay="momo"><input type="radio" name="pay" value="momo" checked><span><b>📱 Mobile Money</b><small>MTN MoMo, Telecel Cash, AirtelTigo Money</small></span></label>
          <label class="opt" data-pay="card"><input type="radio" name="pay" value="card"><span><b>💳 Card</b><small>Visa or Mastercard</small></span></label>
          <label class="opt" data-pay="cod"><input type="radio" name="pay" value="cod"><span><b>💵 Cash on delivery / pay at store</b><small>Pay when you receive your order</small></span></label>
          <div class="msg" id="coMsg"></div>
          <button class="btn block" type="submit" id="placeBtn" style="font-size:16px">Place order</button>
        </form>
      </div>
      <aside class="panel sticky" style="margin:0">
        <h2>Order summary</h2>
        ${c.items.map(i => `<div class="kv"><span>${esc(i.name)} × ${i.qty}</span><b>${money(i.line_total)}</b></div>`).join('')}
        <div class="hr"></div>
        <div class="row2" style="margin-bottom:10px"><input id="promo" class="inp" placeholder="Promo code"><button class="btn ghost" type="button" id="promoBtn">Apply</button></div>
        <div id="quote"></div>
        <p class="small muted" style="margin-top:10px">By placing this order you agree to our <a href="#/legal">Terms</a>. 7-day returns apply to eligible items.</p>
      </aside>
    </div>`;
  if (!view(rid, html)) return;
  const quoteEl = $('#quote', app);
  const showQuote = async () => {
    try {
      const q = await api('POST', '/api/checkout/quote', { delivery_method: st.method, lat: st.lat, lng: st.lng, promo: st.promo });
      st.quote = q;
      quoteEl.innerHTML = `<div class="kv"><span>Subtotal</span><b>${money(q.subtotal)}</b></div>
        ${q.discount ? `<div class="kv"><span>Promo ${esc(q.promo)}</span><b class="ok">−${money(q.discount)}</b></div>` : ''}
        <div class="kv"><span>Delivery${q.distance_km != null ? ` (${q.distance_km} km)` : ''}</span><b>${q.delivery_fee ? money(q.delivery_fee) : (st.method === 'pickup' ? 'Pickup' : 'FREE')}</b></div>
        <div class="hr"></div><div class="kv total"><span>Total</span><span>${money(q.total)}</span></div>`;
      msg($('#coMsg', app), '');
    } catch (e) { quoteEl.innerHTML = `<div class="msg err" style="display:block">${esc(e.message)}</div>`; st.quote = null; }
  };
  // map (Google Maps; without a key the address and GPS still work)
  const mapEl = $('#coMap', app);
  const map = await makeMap(mapEl, DEFAULT_CENTER, 13);
  let marker = null;
  const setSpot = (lat, lng, pan = true) => {
    st.lat = lat; st.lng = lng;
    if (map) {
      if (marker) marker.setPosition({ lat, lng }); else marker = map.marker(lat, lng, '🏠', 'Your delivery spot');
      if (pan) map.setView([lat, lng], 16);
    }
    $('#coordTxt', app).textContent = `Spot set: ${lat.toFixed(5)}, ${lng.toFixed(5)}`;
    showQuote();
  };
  if (map) map.onClick((lat, lng) => setSpot(lat, lng, false));
  $('#gpsBtn', app).addEventListener('click', async () => {
    try { const p = await getGPS(); setSpot(p.coords.latitude, p.coords.longitude); toast(`Location found (±${Math.round(p.coords.accuracy)} m)`); }
    catch (e) { toast(e.message, 'err'); }
  });
  $$('input[name=dm]', app).forEach(r => r.addEventListener('change', () => {
    st.method = r.value; $('#optRider', app).classList.toggle('on', r.value === 'rider'); $('#optPickup', app).classList.toggle('on', r.value === 'pickup');
    $('#mapBox', app).style.display = r.value === 'rider' ? 'block' : 'none'; showQuote();
  }));
  $$('input[name=pay]', app).forEach(r => r.addEventListener('change', () => { st.pay = r.value; $$('[data-pay]', app).forEach(l => l.classList.toggle('on', l.dataset.pay === r.value)); }));
  $('#promoBtn', app).addEventListener('click', () => { st.promo = $('#promo', app).value.trim(); showQuote(); });
  showQuote();
  $('#coForm', app).addEventListener('submit', async e => {
    e.preventDefault();
    const btn = $('#placeBtn', app); btn.disabled = true; msg($('#coMsg', app), '');
    const d = readForm(e.target);
    try {
      if (st.method === 'rider' && st.lat == null && !d.address.trim()) throw new Error('Tap the map, use GPS, or type an address so the rider can find you.');
      const res = await api('POST', '/api/orders', {
        customer_name: d.customer_name, phone: d.phone, area: d.area, address: d.address,
        lat: st.lat, lng: st.lng, delivery_method: st.method, payment_method: st.pay, promo: st.promo || null,
      });
      S.cartCount = 0; updateBadges();
      if (res.checkout && res.checkout.provider === 'paystack') { location.href = res.checkout.authorization_url; return; }
      if (res.checkout && res.checkout.provider === 'mock') return showTestPayment(res);
      toast('Order placed! 🎉'); location.hash = '#/orders/' + res.order.id;
    } catch (err) { msg($('#coMsg', app), err.message, 'err'); btn.disabled = false; }
  });
}

function showTestPayment(res) {
  const ref = res.checkout.reference;
  app.innerHTML = `<div class="auth"><div class="panel">
    <h2>Confirm your test payment</h2>
    <div class="msg warn" style="display:block"><b>TEST MODE.</b> No real money will move. In live mode this step is replaced by the MoMo prompt or card page.</div>
    <p>Order <b>${esc(res.order.number)}</b> · Total <b>${money(res.order.total)}</b></p>
    <p class="small muted">Your delivery code (give this to the rider):</p>
    <div class="codebox">${esc(res.delivery_code)}</div>
    <div style="margin-top:16px;display:flex;gap:8px;flex-wrap:wrap"><button class="btn green" id="payBtn">✅ Simulate successful payment</button><a class="btn ghost" href="#/orders/${esc(res.order.id)}">Pay later</a></div>
    <div class="msg" id="payMsg"></div></div></div>`;
  $('#payBtn').addEventListener('click', async () => {
    try { await api('POST', `/api/payments/mock/${encodeURIComponent(ref)}/confirm`, {}); toast('Test payment confirmed ✓'); location.hash = '#/orders/' + res.order.id; }
    catch (e) { msg($('#payMsg'), e.message); }
  });
}

async function ordersList(_, __, rid) {
  if (!requireUser(rid, ['customer'])) return;
  const r = await api('GET', '/api/orders');
  view(rid, `<h1>My orders</h1>` + (r.orders.length ? r.orders.map(o => `
    <a class="panel" href="#/orders/${esc(o.id)}" style="display:block;color:var(--ink);text-decoration:none">
      <div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap"><b>${esc(o.number)}</b>${statusPill(o.status)}</div>
      <div class="small muted">${when(o.created_at)} · ${o.delivery_method === 'rider' ? 'Rider delivery' : 'Store pickup'} · ${esc(o.payment_method || '')}</div>
      <div class="price" style="margin-top:6px">${money(o.total)}</div></a>`).join('') : `<div class="panel empty"><b>No orders yet</b><a class="btn" href="#/shop">Start shopping</a></div>`));
}

async function orderDetail(args, _, rid) {
  if (!requireUser(rid, ['customer', 'admin'])) return;
  const { order: o } = await api('GET', '/api/orders/' + encodeURIComponent(args[0]));
  if (rid !== S.routeId) return;
  const isRider = o.delivery_method === 'rider';
  const idx = TRACK_STEPS.indexOf(o.status);
  const steps = (isRider ? TRACK_STEPS : ['confirmed', 'preparing', 'ready', 'delivered']).map(s => {
    const i = TRACK_STEPS.indexOf(s); const done = idx >= i, now = o.status === s;
    return `<div class="step ${done ? 'done' : ''} ${now ? 'now' : ''}">${esc(STATUS[s] || s)}</div>`;
  }).join('');
  const canCancel = ['awaiting_payment', 'confirmed', 'preparing'].includes(o.status) && S.user.role === 'customer';
  const payNow = o.status === 'awaiting_payment';
  const html = `
    <div class="sec" style="margin-top:8px"><div><h1 style="margin:0">Order ${esc(o.number)}</h1><span class="small muted">${when(o.created_at)}</span></div>${statusPill(o.status)}</div>
    <div class="panel"><div class="steps">${o.status === 'cancelled' ? '<div class="msg err" style="display:block;width:100%">This order was cancelled. ' + esc(o.cancel_reason || '') + '</div>' : steps}</div>
      ${o.delivery_code && o.status !== 'delivered' && o.status !== 'cancelled' ? `<p>Your delivery code — share with the rider only at handover:</p><div class="codebox">${esc(o.delivery_code)}</div>` : ''}
      ${payNow ? `<div class="msg warn" style="display:block">Payment is pending. <button class="btn sm" id="payNow">Complete payment</button></div>` : ''}
      ${o.payment_status === 'refund_required' ? '<div class="msg info" style="display:block">A refund is being processed for this cancelled order.</div>' : ''}
      ${o.rider ? `<p>🛵 Your rider: <b>${esc(o.rider.name)}</b> (${esc(o.rider.vehicle || 'motorbike')})</p>` : ''}
    </div>
    ${isRider && ['assigned', 'picked_up', 'on_the_way'].includes(o.status) ? `
      <div class="panel"><h2>Live tracking</h2>
        <div id="trkInfo" class="small muted">Loading rider location…</div>
        <div class="map tall" id="trkMap" style="margin-top:10px"></div>
        <div style="margin-top:12px;display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <button class="btn sm" id="shareOn">📍 Start sharing my location</button>
          <button class="btn ghost sm" id="shareOff" disabled>Stop sharing</button>
          <span class="small muted" id="shareTxt">Your location is not shared. You control this.</span>
        </div>
        <p class="mapnote">Your location is shared only while you tap Start, only with the assigned rider, and stops automatically when the order is delivered or you tap Stop. Leaving this page also stops sharing.</p>
      </div>` : ''}
    <div class="two">
      <div class="panel"><h2>Items</h2>
        ${o.items.map(i => `<div class="kv"><span>${esc(i.name)} × ${i.qty} <span class="small muted">· ${esc(i.store_name || '')}</span></span><b>${money(i.line_total)}</b></div>`).join('')}
        <div class="hr"></div>
        <div class="kv"><span>Subtotal</span><b>${money(o.subtotal)}</b></div>
        ${o.discount ? `<div class="kv"><span>Discount ${esc(o.promo || '')}</span><b>−${money(o.discount)}</b></div>` : ''}
        <div class="kv"><span>Delivery</span><b>${o.delivery_fee ? money(o.delivery_fee) : (isRider ? 'Free' : 'Pickup')}</b></div>
        <div class="kv total"><span>Total</span><span>${money(o.total)}</span></div>
        <div class="kv"><span>Payment</span><b>${esc(o.payment_method || '')} · ${esc(o.payment_status)}</b></div>
      </div>
      <div class="panel"><h2>${isRider ? 'Delivery' : 'Pickup'}</h2>
        ${isRider ? `<div class="kv"><span>Name</span><b>${esc(o.customer_name)}</b></div><div class="kv"><span>Phone</span><b>${esc(o.customer_phone || '')}</b></div><div class="kv"><span>Area</span><b>${esc(o.area || '')}</b></div><div class="kv"><span>Address</span><b>${esc(o.address || '—')}</b></div>` : '<p>Collect from the store once you receive “Ready”.</p>'}
        ${canCancel ? `<div class="hr"></div><button class="btn danger block" id="cancelBtn">Cancel order</button>` : ''}
        <p class="small muted" style="margin-top:12px">Need help? Ask in the order chat or reply to the notification. Returns: 7 days for eligible items.</p>
      </div>
    </div>`;
  if (!view(rid, html)) return;
  if ($('#payNow')) $('#payNow').addEventListener('click', () => toast('Open the payment prompt from checkout or your email receipt. Contact support if this persists.', 'err'));
  if ($('#cancelBtn')) $('#cancelBtn').addEventListener('click', async () => {
    if (!confirm('Cancel this order? Items go back to stock and any payment will be refunded.')) return;
    try { await api('POST', `/api/orders/${o.id}/cancel`, {}); toast('Order cancelled'); orderDetail(args, _, S.routeId); } catch (e) { toast(e.message, 'err'); }
  });
  if (isRider && ['assigned', 'picked_up', 'on_the_way'].includes(o.status)) setupTracking(o, rid);
}

async function setupTracking(o, rid) {
  const map = await makeMap($('#trkMap'), DEFAULT_CENTER, 14);
  if (rid !== S.routeId) return;
  let fitted = false; let timer = null;
  const info = $('#trkInfo');
  async function refresh() {
    try {
      const { tracking: t } = await api('GET', `/api/orders/${o.id}/tracking`);
      if (rid !== S.routeId) return;
      if (map) map.clear();
      const pts = [];
      if (t.destination) { if (map) map.marker(t.destination.lat, t.destination.lng, '🏠', 'Your delivery spot'); pts.push([t.destination.lat, t.destination.lng]); }
      if (t.pickup && t.pickup.lat != null) { if (map) map.marker(t.pickup.lat, t.pickup.lng, '🏪', t.pickup.label); pts.push([t.pickup.lat, t.pickup.lng]); }
      if (t.rider) {
        if (map) {
          map.circle(t.rider.lat, t.rider.lng, Math.max(10, t.rider.accuracy || 15), '#f68b1e');
          map.marker(t.rider.lat, t.rider.lng, '🛵', t.rider.name);
          if (t.destination) map.line([[t.rider.lat, t.rider.lng], [t.destination.lat, t.destination.lng]], '#1e3a5f');
        }
        pts.push([t.rider.lat, t.rider.lng]);
      }
      if (t.customer_live) { if (map) map.marker(t.customer_live.lat, t.customer_live.lng, '📍', 'Customer (live)'); pts.push([t.customer_live.lat, t.customer_live.lng]); }
      if (map && pts.length && !fitted) { map.fitBounds(pts, { padding: 40, maxZoom: 16 }); fitted = true; }
      if (t.rider) {
        const ago = Math.round((Date.now() - new Date(t.rider.updated_at)) / 1000);
        info.innerHTML = `<span class="live-dot ${t.rider.stale ? 'off' : ''}"></span>${t.rider.stale ? 'Rider location is old' : 'Live'} · GPS ±${Math.round(t.rider.accuracy || 0)} m · updated ${ago < 60 ? ago + 's' : Math.round(ago / 60) + 'm'} ago` +
          (t.eta_minutes ? ` · ETA about <b>${t.eta_minutes} min</b> (${t.distance_km} km straight-line)` : '');
      } else info.textContent = 'Waiting for the rider to start sharing their location…';
    } catch (e) { info.textContent = e.message; }
  }
  refresh(); timer = setInterval(refresh, 5000);
  onLeave(() => clearInterval(timer));
  const on = $('#shareOn'), off = $('#shareOff'), txt = $('#shareTxt');
  const stopIt = async (silent) => {
    if (!S.sharing || S.sharing.orderId !== o.id) return;
    stopSharing(silent);
    on.disabled = false; off.disabled = true; txt.textContent = 'Sharing stopped. Your location is not shared.';
  };
  on.addEventListener('click', () => {
    if (S.sharing) return;
    let last = 0;
    const watchId = startWatch(async pos => {
      if (Date.now() - last < 5000) return; last = Date.now();
      try {
        await api('POST', `/api/orders/${o.id}/location-sharing`, { active: true, lat: pos.coords.latitude, lng: pos.coords.longitude, accuracy: pos.coords.accuracy });
        txt.textContent = `Sharing with your rider · ±${Math.round(pos.coords.accuracy)} m`;
      } catch (e) { txt.textContent = e.message; if (e.status === 409 || e.status === 404) stopIt(false); }
    }, e => { txt.textContent = e.message; stopIt(false); });
    S.sharing = { kind: 'customer', orderId: o.id, watchId };
    on.disabled = true; off.disabled = false; txt.textContent = 'Getting your GPS position…';
  });
  off.addEventListener('click', () => stopIt(false));
  onLeave(() => { if (S.sharing && S.sharing.orderId === o.id) stopSharing(false); });
}

async function wishlist(_, __, rid) {
  if (!requireUser(rid)) return;
  const r = await api('GET', '/api/wishlist');
  view(rid, `<h1>Wishlist</h1>${grid(r.products, 'Your wishlist is empty')}`);
  bindProductActions(app);
}

async function account(_, __, rid) {
  if (!requireUser(rid)) return;
  const u = S.user;
  const n = await api('GET', '/api/notifications');
  const navs = u.role === 'customer' ? `<a class="btn ghost sm" href="#/orders">My orders</a> <a class="btn ghost sm" href="#/wishlist">Wishlist</a>`
    : u.role === 'seller' ? `<a class="btn sm" href="#/seller">Seller dashboard</a>`
    : u.role === 'rider' ? `<a class="btn sm" href="#/rider">Rider app</a>`
    : `<a class="btn sm navy" href="#/admin">Admin dashboard</a>`;
  view(rid, `<h1>My account</h1>
    <div class="two">
      <div class="panel"><h2>Profile</h2>
        <form id="profForm" class="stack"><div class="row2"><label>Full name<input name="name" required value="${esc(u.name)}"></label><label>Phone<input name="phone" value="${esc(u.phone || '')}" placeholder="024 123 4567"></label></div>
          <label>Email<input value="${esc(u.email)}" disabled></label><button class="btn sm" type="submit">Save profile</button><div class="msg" id="profMsg"></div></form>
        <div class="hr"></div><p>Role: <span class="pill">${esc(u.role)}</span></p>
        <div style="display:flex;gap:8px;flex-wrap:wrap">${navs}</div>
      </div>
      <div class="panel"><h2>Change password</h2>
        <form id="pwForm" class="stack"><label>Current password<input type="password" name="current" required autocomplete="current-password"></label><label>New password<input type="password" name="new" required minlength="8" autocomplete="new-password" placeholder="8+ characters, letters & numbers"></label><button class="btn sm" type="submit">Update password</button><div class="msg" id="pwMsg"></div></form>
        <div class="hr"></div>
        <button class="btn ghost sm" id="logoutBtn">Sign out</button>
      </div>
    </div>
    <div class="panel" style="margin-top:16px"><h2>Notifications <span class="small muted">(${n.unread} unread)</span></h2>
      ${n.notifications.length ? n.notifications.slice(0, 15).map(x => `<div class="kv" style="${x.read ? '' : 'font-weight:600'}"><span>${esc(x.title)} — <span class="muted" style="font-weight:400">${esc(x.body)}</span></span><span class="small muted">${when(x.created_at)}</span></div>`).join('') : '<p class="muted">No notifications yet.</p>'}
      <button class="btn ghost sm" id="readAll" style="margin-top:8px">Mark all as read</button>
    </div>
    <div class="panel" style="margin-top:16px;border-color:#fecaca"><h2>Privacy &amp; account deletion</h2>
      <p class="small muted">Deleting your account removes your profile, wishlist, cart and saved sessions. Order records are kept for tax and legal reasons, with your personal details removed.</p>
      <form id="delForm" class="stack" style="max-width:360px"><label>Confirm your password<input type="password" name="password" required></label><button class="btn danger" type="submit">Delete my account</button><div class="msg" id="delMsg"></div></form>
    </div>`);
  bindForm($('#profForm', app), d => api('PATCH', '/api/me', d).then(r => { S.user = r.user; updateBadges(); return r; }), $('#profMsg', app), 'Profile saved');
  bindForm($('#pwForm', app), d => api('POST', '/api/me/password', d), $('#pwMsg', app), 'Password updated');
  $('#logoutBtn', app).addEventListener('click', async () => { await api('POST', '/api/auth/logout', {}).catch(() => {}); S.user = null; S.cartCount = 0; updateBadges(); location.hash = '#/'; toast('Signed out'); });
  $('#readAll', app).addEventListener('click', async () => { await api('POST', '/api/notifications/read-all', {}); account(_, __, S.routeId); });
  bindForm($('#delForm', app), async d => {
    if (!confirm('Permanently delete your account? This cannot be undone.')) throw new Error('Deletion cancelled');
    await api('DELETE', '/api/me', { password: d.password }); S.user = null; updateBadges(); location.hash = '#/';
    toast('Your account has been deleted'); return null;
  }, $('#delMsg', app));
}

function authShell(title, inner) { return `<div class="auth"><div class="panel"><h1 style="font-size:22px;margin-top:0">${esc(title)}</h1>${inner}</div></div>`; }
function login(_, query, rid) {
  if (S.user) return void (location.hash = '#/');
  const next = query.get('next') || '/';
  view(rid, authShell('Sign in', `<p class="muted" style="margin:0 0 14px">Shop, track orders and book rides in one place.</p>
    <form id="loginForm" class="stack"><label>Email<input type="email" name="email" required autocomplete="email"></label>
      <label>Password<input type="password" name="password" required autocomplete="current-password"></label>
      <button class="btn block" type="submit">Sign in</button><div class="msg" id="loginMsg"></div></form>
    <p class="small" style="margin-top:12px"><a href="#/forgot">Forgot password?</a> · <a href="#/register">Create an account</a></p>
    <div class="hr"></div><p class="small muted">Sellers and riders use the same sign-in. Social login is not enabled yet.</p>`));
  bindForm($('#loginForm', app), async d => { const r = await api('POST', '/api/auth/login', d); S.user = r.user; await loadSession(); location.hash = '#' + next; toast('Welcome back, ' + S.user.name.split(' ')[0] + '!'); return null; }, $('#loginMsg', app));
}
function register(_, __, rid) {
  if (S.user) return void (location.hash = '#/');
  view(rid, authShell('Create your account', `
    <form id="regForm" class="stack">
      <label>Full name<input name="name" required maxlength="100" autocomplete="name"></label>
      <label>Email<input type="email" name="email" required autocomplete="email"></label>
      <label>Phone (Ghana)<input name="phone" required placeholder="024 123 4567" autocomplete="tel"></label>
      <label>Password<input type="password" name="password" required minlength="8" autocomplete="new-password" placeholder="8+ characters, letters & numbers"></label>
      <label>I want to<select name="role"><option value="customer">Shop as a customer</option><option value="seller">Sell my products (store needs approval)</option></select></label>
      <label class="check"><input type="checkbox" name="terms" required> I agree to the <a href="#/legal">Terms of Service</a> and <a href="#/legal?privacy">Privacy Policy</a></label>
      <button class="btn block" type="submit">Create account</button><div class="msg" id="regMsg"></div></form>
    <p class="small" style="margin-top:12px">Already have an account? <a href="#/login">Sign in</a></p>`));
  bindForm($('#regForm', app), async d => { const r = await api('POST', '/api/auth/register', d); S.user = r.user; await loadSession(); location.hash = S.user.role === 'seller' ? '#/seller' : '#/'; toast('Account created. Welcome! 🎉'); return null; }, $('#regMsg', app));
}
function forgot(_, __, rid) {
  view(rid, authShell('Forgot password', `
    <form id="fgForm" class="stack"><label>Email<input type="email" name="email" required></label><button class="btn block" type="submit">Send reset link</button><div class="msg" id="fgMsg"></div></form>
    <p class="small" style="margin-top:12px">Got the reset code? <a href="#/reset">Enter it here</a>.</p>`));
  bindForm($('#fgForm', app), d => api('POST', '/api/auth/forgot', d), $('#fgMsg', app), r => r.message);
}
function reset(_, query, rid) {
  view(rid, authShell('Reset password', `
    <form id="rsForm" class="stack"><label>Reset code from your email<input name="token" required value="${esc(query.get('token') || '')}" autocomplete="one-time-code"></label>
      <label>New password<input type="password" name="password" required minlength="8" autocomplete="new-password"></label>
      <button class="btn block" type="submit">Set new password</button><div class="msg" id="rsMsg"></div></form>
    <p class="small" style="margin-top:12px">The code expires in 30 minutes. <a href="#/login">Back to sign in</a></p>`));
  bindForm($('#rsForm', app), d => api('POST', '/api/auth/reset', d), $('#rsMsg', app), r => r.message);
}

// ---------- seller
async function seller(_, __, rid) {
  if (!S.user) { location.hash = '#/login?next=%2Fseller'; return; }
  if (S.user.role !== 'seller') return void view(rid, `<div class="panel empty"><b>Sell with Easy Go Easy Come</b>Create a seller account to open your store.<p><a class="btn" href="#/register">Register as a seller</a></p></div>`);
  const { store } = await api('GET', '/api/seller/store');
  const meta = await S.meta;
  if (!store) return void sellerStoreForm(meta, null, rid);
  const approved = store.status === 'approved';
  const banner = store.status === 'pending' ? '<div class="msg warn" style="display:block">⏳ Your store is awaiting admin approval. You can set it up now; adding products opens after approval.</div>'
    : store.status === 'suspended' ? '<div class="msg err" style="display:block">Your store is suspended. Contact support.</div>' : '';
  view(rid, `<div class="dash-head"><div><h1>${esc(store.name)}</h1><p>Seller dashboard · ${esc(store.area || '')} · <span class="pill ${approved ? 'ok' : 'warn'}">${esc(store.status)}</span></p></div></div>
    ${banner}
    <div class="tabs" id="sTabs"><button data-t="products" class="on">Products</button><button data-t="orders">Orders</button><button data-t="earnings">Earnings</button><button data-t="enquiries">Enquiries</button><button data-t="store">Store profile</button></div>
    <div id="sBody"></div>`);
  const tab = async t => {
    $$('#sTabs button', app).forEach(b => b.classList.toggle('on', b.dataset.t === t));
    const body = $('#sBody', app);
    if (t === 'products') return sellerProducts(body, approved, meta, rid);
    if (t === 'orders') return sellerOrders(body, rid);
    if (t === 'earnings') return sellerEarnings(body, rid);
    if (t === 'enquiries') return sellerEnquiries(body, rid);
    body.innerHTML = sellerStoreForm(meta, store, rid, true);
    bindStoreForm(body, store);
  };
  $$('#sTabs button', app).forEach(b => b.addEventListener('click', () => tab(b.dataset.t)));
  tab('products');
}
function sellerStoreForm(meta, store, rid, inline) {
  const html = `<div class="panel">${inline ? '' : '<h1>Open your store</h1><p class="muted">Tell us about your business. An admin will review it before you can sell.</p>'}
    <form id="storeForm" class="stack"><div class="row2"><label>Store name<input name="name" required maxlength="80" value="${esc(store?.name || '')}"></label>
    <label>Category<select name="category">${meta.categories.map(c => `<option ${c.name === store?.category ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select></label></div>
    <label>Description<textarea name="description" maxlength="1000">${esc(store?.description || '')}</textarea></label>
    <div class="row2"><label>Business phone<input name="phone" required value="${esc(store?.phone || '')}" placeholder="024 123 4567"></label>
    <label>Area<select name="area">${meta.areas.map(a => `<option ${a === store?.area ? 'selected' : ''}>${esc(a)}</option>`).join('')}</select></label></div>
    <label>Business address<input name="address" maxlength="200" value="${esc(store?.address || '')}"></label>
    <div class="row2"><label>Latitude (optional)<input name="lat" value="${esc(store?.lat ?? '')}" placeholder="5.7167"></label><label>Longitude (optional)<input name="lng" value="${esc(store?.lng ?? '')}" placeholder="-0.0833"></label></div>
    <label class="check"><input type="checkbox" name="publish_location" ${store?.publish_location ? 'checked' : ''}> Show my store location on the map to customers</label>
    <button class="btn" type="submit">${store ? 'Save store profile' : 'Submit store for approval'}</button><div class="msg" id="storeMsg"></div></form></div>`;
  if (!inline) setTimeout(() => { if (rid === S.routeId && $('#storeForm')) bindStoreForm(app, store); }, 0);
  return inline ? html : view(rid, html);
}
function bindStoreForm(root, store) {
  const form = $('#storeForm', root); if (!form) return;
  bindForm(form, async d => {
    const body = { ...d, publish_location: !!d.publish_location, lat: d.lat || null, lng: d.lng || null };
    const r = await api('PUT', '/api/seller/store', body);
    if (!store) location.hash = '#/seller'; else { S.routeId; }
    return r;
  }, $('#storeMsg', root), store ? 'Store profile saved' : 'Store submitted. We will email you once it is reviewed.');
}
async function sellerProducts(body, approved, meta, rid) {
  const { products } = await api('GET', '/api/seller/products');
  if (rid !== S.routeId) return;
  const sub = c => (meta.categories.find(x => x.name === c) || { subcategories: [] }).subcategories;
  body.innerHTML = `
    <div class="two">
      <div class="panel"><h2>Add a product</h2>
        ${approved ? `<form id="prodForm" class="stack">
          <label>Name<input name="name" required maxlength="120"></label>
          <div class="row2"><label>Department<select name="category" id="pCat">${meta.categories.map(c => `<option>${esc(c.name)}</option>`).join('')}</select></label>
          <label>Subcategory<select name="subcategory" id="pSub"></select></label></div>
          <div class="row3"><label>Price (GH₵)<input name="price" type="number" step="0.01" min="0" required></label><label>Old price (GH₵)<input name="old_price" type="number" step="0.01" min="0"></label><label>Stock<input name="stock" type="number" min="0" required value="1"></label></div>
          <label>Brand<input name="brand" maxlength="60"></label>
          <label>Description<textarea name="description" maxlength="2000"></textarea></label>
          <button class="btn" type="submit">Publish product</button><div class="msg" id="prodMsg"></div></form>`
          : '<div class="msg warn" style="display:block">Products can be added after your store is approved.</div>'}
      </div>
      <div class="panel"><h2>Your products (${products.length})</h2>
        ${products.length ? products.map(p => `<div class="kv"><span><b>${esc(p.name)}</b><br><span class="small muted">${esc(p.category)} · stock ${p.stock} · ${money(p.price)}</span></span>
          <span><span class="small muted" style="margin-right:6px">${p.image ? '📷 Photo on file' : 'Photo: EGEC team adds it'}</span><button class="btn ghost sm" data-stock="${esc(p.id)}" data-cur="${p.stock}" data-price="${p.price / 100}">Edit</button></span></div>`).join('') : '<p class="muted">No products yet.</p>'}
      </div>
    </div>`;
  const cat = $('#pCat', body), subSel = $('#pSub', body);
  const fillSub = () => { subSel.innerHTML = sub(cat.value).map(s => `<option>${esc(s)}</option>`).join(''); };
  if (cat) { cat.addEventListener('change', fillSub); fillSub(); }
  if (approved) bindForm($('#prodForm', body), async d => { await api('POST', '/api/seller/products', d); sellerProducts(body, approved, meta, rid); return null; }, $('#prodMsg', body), null);
  $$('[data-stock]', body).forEach(b => b.addEventListener('click', async () => {
    const stock = prompt('New stock quantity', b.dataset.cur); if (stock === null) return;
    const price = prompt('New price in GH₵', b.dataset.price); if (price === null) return;
    try { await api('PATCH', `/api/seller/products/${b.dataset.stock}`, { stock, price }); toast('Product updated'); sellerProducts(body, approved, meta, rid); }
    catch (e) { toast(e.message, 'err'); }
  }));
}
async function sellerOrders(body, rid) {
  const { orders } = await api('GET', '/api/seller/orders');
  if (rid !== S.routeId) return;
  body.innerHTML = orders.length ? orders.map(o => `<div class="panel"><div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px"><b>${esc(o.number)}</b>${statusPill(o.status)}</div>
    <div class="small muted">${when(o.created_at)} · ${o.delivery_method === 'rider' ? 'Rider delivery' : 'Store pickup'}</div>
    ${o.items.map(i => `<div class="kv"><span>${esc(i.name)} × ${i.qty}</span><span><span class="pill">${esc(i.prep_status)}</span> ${money(i.line_total)}</span></div>`).join('')}
    <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap">
      <button class="btn sm" data-prep="${esc(o.id)}" data-step="preparing">👨‍🍳 Start preparing</button>
      <button class="btn green sm" data-prep="${esc(o.id)}" data-step="ready">✅ Mark ready</button></div></div>`).join('') : '<div class="panel empty"><b>No orders yet</b>New orders for your products will appear here.</div>';
  $$('[data-prep]', body).forEach(b => b.addEventListener('click', async () => {
    try { await api('POST', `/api/seller/orders/${b.dataset.prep}/prepare`, { step: b.dataset.step }); toast('Updated'); sellerOrders(body, rid); }
    catch (e) { toast(e.message, 'err'); }
  }));
}
async function sellerEarnings(body, rid) {
  const e = await api('GET', '/api/seller/earnings');
  if (rid !== S.routeId) return;
  body.innerHTML = `<div class="stats">
      <div class="stat"><b>${money(e.gross)}</b><span>Gross sales</span></div>
      <div class="stat"><b>${money(e.commission)}</b><span>Platform commission (${(e.commission_rate * 100).toFixed(1).replace(/\.0$/, '')}%)</span></div>
      <div class="stat"><b>${money(e.net)}</b><span>Your earnings</span></div>
      <div class="stat"><b>${e.orders}</b><span>Paid orders</span></div></div>
    <p class="small muted">Earnings are paid out after delivery is confirmed. Payouts depend on your payout details, which are added in Store profile.</p>
    <div class="tablewrap"><table><tr><th>Day</th><th>Gross</th><th>Your share</th></tr>${e.by_day.map(d => `<tr><td>${esc(d.day)}</td><td>${money(d.gross)}</td><td>${money(d.net)}</td></tr>`).join('') || '<tr><td colspan="3" class="muted">No sales yet</td></tr>'}</table></div>`;
}
async function sellerEnquiries(body, rid) {
  const { enquiries } = await api('GET', '/api/seller/enquiries');
  if (rid !== S.routeId) return;
  body.innerHTML = enquiries.length ? enquiries.map(q => `<div class="panel"><b>${esc(q.product)}</b> <span class="small muted">· ${esc(q.customer)} · ${when(q.created_at)}</span><p>${esc(q.message)}</p>
    ${q.reply ? `<p class="small ok">✓ Replied: ${esc(q.reply)}</p>` : `<form class="stack rep" data-id="${q.id}"><label>Reply<textarea name="reply" required maxlength="800"></textarea></label><button class="btn sm" type="submit">Send reply</button></form>`}</div>`).join('')
    : '<div class="panel empty"><b>No enquiries yet</b>Customer questions will appear here.</div>';
  $$('form.rep', body).forEach(f => bindForm(f, d => api('POST', `/api/seller/enquiries/${f.dataset.id}/reply`, d).then(() => sellerEnquiries(body, rid)), null));
}

// ---------- rider
async function rider(_, __, rid) {
  if (!S.user) { location.hash = '#/login?next=%2Frider'; return; }
  if (S.user.role !== 'rider') return void view(rid, errBox('The rider app is for rider accounts. Ask the admin to create your rider login.'));
  const { jobs, active } = await api('GET', '/api/rider/jobs');
  if (rid !== S.routeId) return;
  onLeave(() => { if (S.sharing && S.sharing.kind === 'rider') stopSharing(false); });
  view(rid, `<div class="dash-head"><div><h1>Rider app</h1><p>${active ? 'Active' : 'Inactive — contact admin'} · ${jobs.length} open job${jobs.length === 1 ? '' : 's'}</p></div></div>
    <p class="small muted">Share your GPS only during a delivery. Sharing stops automatically when you mark the delivery complete, or when you tap Stop.</p>
    <div id="driverBox"></div><div id="jobs">${jobs.length ? '' : '<div class="panel empty"><b>No deliveries right now</b>New jobs appear here when admin assigns them.</div>'}</div>`);
  driverPanel(rid);
  const box = $('#jobs', app);
  jobs.forEach(j => {
    const next = { assigned: ['picked_up', 'Mark picked up'], picked_up: ['on_the_way', 'Start delivery (on the way)'], on_the_way: ['delivered', 'Mark delivered'] }[j.status];
    const sharing = S.sharing && S.sharing.orderId === j.id;
    const el = document.createElement('div'); el.className = 'panel';
    el.innerHTML = `<div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px"><b>${esc(j.number)}</b>${statusPill(j.status)}</div>
      <div class="two" style="margin-top:10px">
        <div><h3>🏪 Pickup</h3><div class="small">${esc(j.items.map(i => i.store_name).filter((v, i, a) => a.indexOf(v) === i).join(', '))}</div></div>
        <div><h3>🏠 Deliver to</h3><div><b>${esc(j.customer_name || '')}</b> · <a href="tel:${esc(j.customer_phone || '')}">${esc(j.customer_phone || '')}</a></div><div class="small">${esc(j.area || '')} · ${esc(j.address || '—')}</div></div>
      </div>
      <div class="map" id="rmap-${j.id}" style="margin:12px 0;height:260px"></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        ${sharing ? `<button class="btn ghost sm" data-stop="${j.id}">⏹ Stop sharing</button><span class="live-dot"></span><span class="small" id="rtxt-${j.id}">Sharing live</span>`
          : `<button class="btn sm" data-share="${j.id}">📡 Start sharing my GPS</button>`}
        ${next ? `<button class="btn green sm" data-next="${j.id}" data-to="${next[0]}">✔ ${next[1]}</button>` : ''}
      </div>
      <p class="mapnote">Customer's exact location is only shown while they choose to share it.</p>`;
    box.appendChild(el);
    if (j.lat != null) makeMap($('#rmap-' + j.id), [j.lat, j.lng], 15).then(m => { if (m) m.marker(j.lat, j.lng, '🏠', 'Customer'); });
  });
  $$('[data-share]', box).forEach(b => b.addEventListener('click', () => {
    if (S.sharing) return toast('Already sharing from another delivery. Stop it first.', 'err');
    const orderId = b.dataset.share; let last = 0;
    const watchId = startWatch(async pos => {
      if (Date.now() - last < 4000) return; last = Date.now();
      try { await api('POST', '/api/rider/location', { order_id: orderId, lat: pos.coords.latitude, lng: pos.coords.longitude, accuracy: pos.coords.accuracy });
        const t = $('#rtxt-' + orderId); if (t) t.textContent = `Sharing live · ±${Math.round(pos.coords.accuracy)} m`; }
      catch (e) { toast(e.message, 'err'); if (e.status === 409) { stopSharing(false); rider(_, __, S.routeId); } }
    }, e => { toast(e.message, 'err'); stopSharing(false); rider(_, __, S.routeId); });
    S.sharing = { kind: 'rider', orderId, watchId };
    toast('GPS sharing started'); rider(_, __, S.routeId);
  }));
  $$('[data-stop]', box).forEach(b => b.addEventListener('click', () => { stopSharing(false); toast('GPS sharing stopped'); rider(_, __, S.routeId); }));
  $$('[data-next]', box).forEach(b => b.addEventListener('click', async () => {
    let code;
    if (b.dataset.to === 'delivered') {
      code = prompt('Enter the customer’s 4-digit delivery code'); if (!code) return;
    }
    try {
      await api('POST', `/api/rider/orders/${b.dataset.next}/status`, { status: b.dataset.to, delivery_code: code });
      if (b.dataset.to === 'delivered' && S.sharing && S.sharing.orderId === b.dataset.next) stopSharing(false);
      toast(b.dataset.to === 'delivered' ? 'Delivery complete ✓' : 'Status updated'); rider(_, __, S.routeId);
    } catch (e) { toast(e.message, 'err'); }
  }));
}

// ---------- admin
const adminTabs = {
  overview: adminOverview, stores: adminStores, products: adminProducts, affiliate: adminAffiliate,
  orders: adminOrders, riders: adminRiders, promos: adminPromos, banners: adminBanners, payments: adminPayments, settings: adminSettings, users: adminUsers,
  drivers: adminDrivers, rides: adminRides, requests: adminRequests,
};
async function admin(_, __, rid) {
  if (!S.user) { location.hash = '#/login?next=%2Fadmin'; return; }
  if (S.user.role !== 'admin') return void view(rid, errBox('Admin access only.'));
  const s = await api('GET', '/api/admin/settings');
  view(rid, `<div class="dash-head"><div><h1>Admin dashboard</h1><p>Payments mode: <b>${esc(s.payment_mode.toUpperCase())}</b>${s.payment_mode === 'mock' ? ' (test — no real money)' : ''}</p></div></div>
    <div class="tabs" id="aTabs">${Object.keys(adminTabs).map((t, i) => `<button data-t="${t}" class="${i ? '' : 'on'}">${t[0].toUpperCase() + t.slice(1)}</button>`).join('')}</div>
    <div id="aBody"></div>`);
  const go = t => {
    $$('#aTabs button', app).forEach(b => b.classList.toggle('on', b.dataset.t === t));
    adminTabs[t]($('#aBody', app), rid);
  };
  $$('#aTabs button', app).forEach(b => b.addEventListener('click', () => go(b.dataset.t)));
  go('overview');
}
async function adminOverview(body, rid) {
  const o = await api('GET', '/api/admin/overview'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="stats">
    ${[['customers', 'Customers'], ['sellers', 'Sellers'], ['pending_stores', 'Stores awaiting approval'], ['products', 'Products'], ['orders', 'Orders'], ['open_orders', 'Open orders'], ['riders_online', 'Riders sharing GPS'], ['refunds_due', 'Refunds to process']].map(([k, l]) => `<div class="stat"><b>${o[k]}</b><span>${l}</span></div>`).join('')}
    <div class="stat"><b>${money(o.gmv)}</b><span>Gross order value</span></div><div class="stat"><b>${money(o.commission)}</b><span>Commission earned</span></div></div>
    <div class="panel"><h3>Checklist before going live</h3><ul class="small">
      <li>Set live Paystack keys and webhook URL (see README).</li><li>Change all demo passwords and remove demo data.</li><li>Confirm Jumia / Amazon / Kikuu affiliate approval before enabling those listings.</li><li>Replace the placeholder hub location in Settings with your real pickup point.</li></ul></div>`;
}
async function adminStores(body, rid) {
  const { stores } = await api('GET', '/api/admin/stores'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="tablewrap"><table><tr><th>Store</th><th>Owner</th><th>Area</th><th>Status</th><th>Products</th><th>Commission %</th><th></th></tr>
    ${stores.map(s => `<tr><td><b>${esc(s.name)}</b><div class="small muted">${esc(s.category || '')}</div></td><td class="small">${esc(s.owner_email)}</td><td>${esc(s.area || '')}</td>
    <td><span class="pill ${s.status === 'approved' ? 'ok' : s.status === 'pending' ? 'warn' : 'bad'}">${esc(s.status)}</span></td><td>${s.products}</td>
    <td><input class="inp" style="width:80px;margin:0" data-rate="${s.id}" value="${s.commission_rate != null ? s.commission_rate * 100 : ''}" placeholder="default"></td>
    <td style="white-space:nowrap">${s.status !== 'approved' ? `<button class="btn green sm" data-st="${s.id}" data-v="approved">Approve</button>` : ''}${s.status !== 'suspended' ? ` <button class="btn danger sm" data-st="${s.id}" data-v="suspended">Suspend</button>` : ''}</td></tr>`).join('')}</table></div>
    <p class="small muted">Commission: leave blank to use the default in Settings. Enter e.g. 8 for 8%.</p>`;
  $$('[data-st]', body).forEach(b => b.addEventListener('click', async () => { await api('POST', `/api/admin/stores/${b.dataset.st}/status`, { status: b.dataset.v }); toast('Store ' + b.dataset.v); adminStores(body, rid); }));
  $$('[data-rate]', body).forEach(i => i.addEventListener('change', async () => {
    const v = i.value.trim(); const rate = v === '' ? null : Number(v) / 100;
    try { await api('PATCH', `/api/admin/stores/${i.dataset.rate}`, { commission_rate: rate }); toast('Commission saved'); } catch (e) { toast(e.message, 'err'); }
  }));
}
const LICENCE_OPTIONS = [
  ['own', 'Own photo (the shop owns the rights)'],
  ['stock', 'Licensed stock photo (licence kept on file)'],
  ['press', 'Manufacturer or distributor press image (permission on file)'],
  ['cc0', 'CC0 public domain'],
  ['cc_by', 'CC BY 4.0 (credit the author)'],
  ['cc_by_sa', 'CC BY-SA 4.0 (credit the author; share alike)'],
];
function photoFieldsHtml() {
  return `<div class="row2"><label>Photo source (who or where it came from)<input name="source_name" maxlength="120" placeholder="e.g. Shop owner, Unsplash, Samsung press kit"></label>
    <label>Source link (https)<input name="source_url" type="url" placeholder="https://…"></label></div>
    <div class="row2"><label>Licence<select name="licence_code">${LICENCE_OPTIONS.map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join('')}</select></label>
    <label>Credit line (if the licence needs one)<input name="credit" maxlength="160"></label></div>
    <label class="small" style="display:flex;gap:8px;align-items:flex-start"><input type="checkbox" name="attest" style="width:auto;margin-top:3px"> <span>I confirm I own this photo or hold the licence above. It was not copied from another shop or website.</span></label>`;
}
function photoMetaFrom(form) {
  return { source_name: form.source_name.value.trim(), source_url: form.source_url.value.trim(), licence_code: form.licence_code.value,
           credit: form.credit.value.trim(), attest: form.attest.checked };
}
function checkPhotoMeta(files, meta) {
  if (files.length > 8) return 'Choose up to 8 photos';
  for (const f of files) {
    if (f.size > 3 * 1024 * 1024) return `${f.name} is over 3 MB`;
    if (!/^image\/(png|jpeg|webp)$/.test(f.type)) return `${f.name} must be a PNG, JPEG or WEBP photo`;
  }
  if (!files.length) return '';
  if (!meta.source_name) return 'Enter where the photo came from';
  if (meta.licence_code !== 'own' && !meta.source_url) return 'Enter the link where the photo was licensed or published';
  if ((meta.licence_code === 'cc_by' || meta.licence_code === 'cc_by_sa') && !meta.credit) return 'CC BY and CC BY-SA photos need a credit line';
  if (!meta.attest) return 'Tick the confirmation about the photo rights';
  return '';
}
const fileToDataUrl = f => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f); });
async function uploadPhotos(pid, files, meta) {
  const failed = [];
  for (const f of files) {
    try { await api('POST', `/api/seller/products/${pid}/images`, { ...meta, data: await fileToDataUrl(f) }); }
    catch (err) { failed.push(`${f.name}: ${err.message}`); }
  }
  return failed;
}
function photoBadge(p) {
  const n = (p.photos || []).length;
  if (!n) return '<span class="pill warn">No photo</span>';
  const unrecorded = p.photos.filter(x => !x.licence).length;
  return unrecorded ? `<span class="pill warn">${unrecorded} without licence</span>` : `<span class="pill ok">${n} photo${n > 1 ? 's' : ''}</span>`;
}
async function adminProducts(body, rid, openId) {
  const [{ products }, meta] = await Promise.all([api('GET', '/api/admin/products'), S.meta]); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="two"><div class="panel"><h2>Add a product</h2>
    <form id="ownForm" class="stack"><label>Name<input name="name" required></label>
    <div class="row2"><label>Department<select name="category">${meta.categories.map(c => `<option>${esc(c.name)}</option>`).join('')}</select></label><label>Subcategory<input name="subcategory"></label></div>
    <div class="row3"><label>Price GH₵<input name="price" type="number" step="0.01" min="0" required></label><label>Old price GH₵<input name="old_price" type="number" step="0.01" min="0"></label><label>Stock<input name="stock" type="number" min="0" required value="10"></label></div>
    <label>Brand<input name="brand" maxlength="60"></label>
    <label>Description<textarea name="description"></textarea></label>
    <fieldset class="photo-box"><legend>Real photos (optional, each one needs its source and licence)</legend>
      <label>Photos (PNG, JPEG or WEBP, up to 3 MB each, up to 8)<input type="file" name="photos" multiple accept="image/png,image/jpeg,image/webp"></label>
      ${photoFieldsHtml()}
    </fieldset>
    <button class="btn" type="submit">Add product</button><div class="msg" id="ownMsg"></div></form></div>
    <div class="panel"><h2>Catalogue (${products.length})</h2>
      <input id="pSearch" placeholder="Search by name" style="margin-bottom:10px">
      <div id="pList" style="max-height:520px;overflow:auto"></div></div></div>
    <div id="photoPanel"></div>`;
  const list = () => {
    const q = ($('#pSearch', body).value || '').trim().toLowerCase();
    const shown = products.filter(p => !q || p.name.toLowerCase().includes(q)).slice(0, 120);
    $('#pList', body).innerHTML = shown.map(p => `<div class="kv"><span style="display:flex;gap:10px;align-items:center">${p.photos && p.photos[0] ? `<img src="${esc(p.photos[0].url)}" alt="" style="width:44px;height:44px;object-fit:cover;border-radius:10px">` : '<span style="width:44px;height:44px;border-radius:10px;background:var(--glass-2,#eef2f7);display:inline-block"></span>'}
      <span><b>${esc(p.name)}</b><br><span class="small muted">${esc(p.source)} · ${money(p.price)} · stock ${p.stock}</span></span></span>
      <span style="display:flex;gap:6px;align-items:center">${photoBadge(p)}<button class="btn ghost sm" data-photos="${esc(p.id)}" type="button">Photos</button></span></div>`).join('') || '<p class="muted small">No products match.</p>';
    $$('[data-photos]', body).forEach(b => b.addEventListener('click', () => openPhotos(b.dataset.photos)));
  };
  const openPhotos = pid => {
    const p = products.find(x => x.id === pid); if (!p) return;
    const box = $('#photoPanel', body);
    box.innerHTML = `<div class="panel" style="margin-top:16px"><h2>Photos: ${esc(p.name)}</h2>
      ${(p.photos || []).length ? `<div class="photo-grid">${p.photos.map(x => `<div class="photo-item"><img src="${esc(x.url)}" alt="${esc(p.name)}">
        <div class="small"><b>${esc(x.source_name || 'No source recorded')}</b>${x.source_url ? ` · <a href="${esc(x.source_url)}" target="_blank" rel="noopener">link</a>` : ''}</div>
        <div class="small muted">${esc(x.licence || 'No licence recorded')}${x.credit ? ' · Credit: ' + esc(x.credit) : ''}</div>
        <button class="btn danger sm" data-del="${x.id}" type="button">Remove</button></div>`).join('')}</div>` : '<p class="muted small">No photos yet.</p>'}
      <form id="photoForm" class="stack" style="margin-top:14px"><label>Add photos (up to 8)<input type="file" name="photos" multiple accept="image/png,image/jpeg,image/webp"></label>
        ${photoFieldsHtml()}<button class="btn" type="submit">Upload photos</button><div class="msg" id="photoMsg"></div></form></div>`;
    $$('[data-del]', box).forEach(b => b.addEventListener('click', async () => {
      if (!confirm('Remove this photo?')) return;
      try { await api('DELETE', `/api/admin/product-images/${b.dataset.del}`); toast('Photo removed'); adminProducts(body, rid, pid); }
      catch (e) { toast(e.message, 'err'); }
    }));
    $('#photoForm', box).addEventListener('submit', async e => {
      e.preventDefault(); const f = e.target; const files = [...f.photos.files]; const m = photoMetaFrom(f);
      const err = files.length ? checkPhotoMeta(files, m) : 'Choose at least one photo'; if (err) return msg($('#photoMsg', box), err, 'err');
      const btn = f.querySelector('button[type=submit]'); btn.disabled = true; msg($('#photoMsg', box), 'Uploading…');
      const failed = await uploadPhotos(pid, files, m);
      if (failed.length) { btn.disabled = false; return msg($('#photoMsg', box), 'Some photos were not saved: ' + failed.join('; '), 'err'); }
      toast('Photos uploaded ✓'); adminProducts(body, rid, pid);
    });
  };
  $('#pSearch', body).addEventListener('input', list);
  list();
  $('#ownForm', body).addEventListener('submit', async e => {
    e.preventDefault(); const f = e.target; const msgEl = $('#ownMsg', body); const btn = f.querySelector('button[type=submit]');
    const files = [...f.photos.files]; const m = photoMetaFrom(f);
    const err = checkPhotoMeta(files, m); if (err) return msg(msgEl, err, 'err');
    const d = {}; for (const el of f.elements) if (el.name && el.type !== 'file' && el.type !== 'checkbox' && el.name !== 'attest' && !['source_name','source_url','licence_code','credit'].includes(el.name)) d[el.name] = el.value;
    btn.disabled = true; msg(msgEl, 'Saving…');
    try {
      const { id } = await api('POST', '/api/admin/products', d);
      const failed = await uploadPhotos(id, files, m);
      if (failed.length) { toast('Product added. Some photos were not saved.', 'err'); adminProducts(body, rid, id); return; }
      toast('Product added ✓'); adminProducts(body, rid, id);
    } catch (e2) { msg(msgEl, e2.message, 'err'); btn.disabled = false; }
  });
  if (openId) openPhotos(openId);
}
async function adminAffiliate(body, rid) {
  const [{ retailers }, meta] = await Promise.all([api('GET', '/api/admin/affiliate-retailers'), S.meta]); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="panel"><h2>Affiliate retailers</h2><p class="small muted">Approve a retailer only after you have an approved affiliate or partner account with them. Products stay hidden until approval.</p>
    <div class="tablewrap"><table><tr><th>Retailer</th><th>Integration</th><th>Status</th><th>Notes</th><th></th></tr>
    ${retailers.map(r => `<tr><td><b>${esc(r.name)}</b><div class="small muted">${esc(r.website)}</div></td><td>${esc(r.integration)}</td><td><span class="pill ${r.status === 'approved' ? 'ok' : 'warn'}">${esc(r.status)}</span></td><td class="small">${esc(r.notes || '')}</td>
    <td>${['approved', 'pending', 'paused'].filter(s => s !== r.status).map(s => `<button class="btn ghost sm" data-ret="${r.id}" data-v="${s}">${s}</button>`).join(' ')}</td></tr>`).join('')}</table></div></div>
    <div class="panel"><h2>Import an affiliate product (manual)</h2><p class="small muted">Paste the product's own page link from the retailer's approved feed or listing. Only links on the retailer's domain are accepted. Do not paste scraped data.</p>
    <form id="affForm" class="stack"><div class="row2"><label>Retailer<select name="retailer_id">${retailers.map(r => `<option value="${r.id}">${esc(r.name)}</option>`).join('')}</select></label><label>Department<select name="category">${meta.categories.map(c => `<option>${esc(c.name)}</option>`).join('')}</select></label></div>
    <label>Product name<input name="name" required></label><label>Product page link (https)<input name="external_url" type="url" required placeholder="https://www.jumia.com.gh/…"></label>
    <label>Image link (https, only if the retailer allows it)<input name="image_url" type="url"></label>
    <div class="row3"><label>Price GH₵<input name="price" type="number" step="0.01" min="0" required></label><label>Old price GH₵<input name="old_price" type="number" step="0.01" min="0"></label><label>Brand<input name="brand"></label></div>
    <button class="btn" type="submit">Import</button><div class="msg" id="affMsg"></div></form></div>`;
  $$('[data-ret]', body).forEach(b => b.addEventListener('click', async () => { await api('POST', `/api/admin/affiliate-retailers/${b.dataset.ret}/status`, { status: b.dataset.v }); toast('Retailer ' + b.dataset.v); adminAffiliate(body, rid); }));
  bindForm($('#affForm', body), d => api('POST', '/api/admin/affiliate-products', d), $('#affMsg', body), r => 'Imported. ' + (retailers.find(x => x.status === 'approved') ? '' : 'It stays hidden until the retailer is approved.'));
}
async function adminOrders(body, rid) {
  const [{ orders }, { riders }] = await Promise.all([api('GET', '/api/admin/orders'), api('GET', '/api/admin/riders')]); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="tablewrap"><table><tr><th>Order</th><th>Customer</th><th>Total</th><th>Status</th><th>Payment</th><th>Rider</th><th></th></tr>
    ${orders.map(o => `<tr><td><b>${esc(o.number)}</b><div class="small muted">${when(o.created_at)}</div></td><td>${esc(o.customer_name || '')}<div class="small">${esc(o.area || '')}</div></td><td>${money(o.total)}</td><td>${statusPill(o.status)}</td><td class="small">${esc(o.payment_method || '')} · ${esc(o.payment_status)}</td>
    <td>${o.delivery_method === 'rider' ? (o.rider ? esc(o.rider.name) : `<select data-assign="${o.id}"><option value="">Assign…</option>${riders.filter(r => r.active).map(r => `<option value="${r.id}">${esc(r.name)}</option>`).join('')}</select>`) : 'Pickup'}</td>
    <td>${o.status !== 'cancelled' && o.status !== 'delivered' ? `<button class="btn danger sm" data-cancel="${o.id}">Cancel</button>` : ''}</td></tr>`).join('')}</table></div>`;
  $$('[data-assign]', body).forEach(s => s.addEventListener('change', async () => { if (!s.value) return; try { await api('POST', `/api/admin/orders/${s.dataset.assign}/assign`, { rider_id: s.value }); toast('Rider assigned'); adminOrders(body, rid); } catch (e) { toast(e.message, 'err'); } }));
  $$('[data-cancel]', body).forEach(b => b.addEventListener('click', async () => { if (!confirm('Cancel this order?')) return; try { await api('POST', `/api/admin/orders/${b.dataset.cancel}/status`, { status: 'cancelled' }); toast('Cancelled'); adminOrders(body, rid); } catch (e) { toast(e.message, 'err'); } }));
}
async function adminRiders(body, rid) {
  const { riders } = await api('GET', '/api/admin/riders'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="two"><div class="panel"><h2>Riders</h2><div class="tablewrap"><table><tr><th>Rider</th><th>Vehicle</th><th>GPS</th></tr>
    ${riders.map(r => `<tr><td><b>${esc(r.name)}</b><div class="small muted">${esc(r.phone || '')}</div></td><td>${esc(r.vehicle || '')}</td><td class="small">${r.live_order ? `<span class="live-dot"></span>live · ±${Math.round(r.accuracy || 0)} m` : 'Not sharing'}</td></tr>`).join('') || '<tr><td colspan="3" class="muted">No riders yet</td></tr>'}</table></div></div>
    <div class="panel"><h2>Add a rider</h2><form id="riderForm" class="stack"><label>Name<input name="name" required></label><label>Email (login)<input name="email" type="email" required></label><label>Phone<input name="phone" required></label><label>Temporary password<input name="password" required minlength="8" placeholder="8+ characters, letters & numbers"></label><label>Vehicle<input name="vehicle" value="Motorbike"></label><button class="btn" type="submit">Create rider</button><div class="msg" id="riderMsg"></div></form></div></div>`;
  bindForm($('#riderForm', body), async d => { await api('POST', '/api/admin/riders', d); adminRiders(body, rid); return null; }, $('#riderMsg', body), null);
}
async function adminPromos(body, rid) {
  const { promos } = await api('GET', '/api/admin/promos'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="two"><div class="panel"><h2>Discount codes</h2><div class="tablewrap"><table><tr><th>Code</th><th>Off</th><th>Min basket</th><th>Active</th></tr>
    ${promos.map(p => `<tr><td><b>${esc(p.code)}</b></td><td>${p.percent}%</td><td>${money(p.min_subtotal)}</td><td>${p.active ? '✅' : '—'}</td></tr>`).join('')}</table></div></div>
    <div class="panel"><h2>Create or update a code</h2><form id="promoForm" class="stack"><label>Code<input name="code" required maxlength="20" style="text-transform:uppercase"></label><div class="row2"><label>Percent off<input name="percent" type="number" min="1" max="100" required></label><label>Minimum basket GH₵<input name="min_subtotal" type="number" min="0" value="0"></label></div><label class="check"><input type="checkbox" name="active" checked> Active</label><button class="btn" type="submit">Save code</button><div class="msg" id="promoMsg"></div></form></div></div>`;
  bindForm($('#promoForm', body), async d => { await api('POST', '/api/admin/promos', d); adminPromos(body, rid); return null; }, $('#promoMsg', body), null);
}
async function adminBanners(body, rid) {
  const { banners } = await api('GET', '/api/admin/banners'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="two"><div class="panel"><h2>Homepage banners</h2>${banners.map(b => `<div class="kv"><span><b>${esc(b.title)}</b><br><span class="small muted">${esc(b.subtitle || '')} · ${esc(b.link)}</span></span><span>${b.active ? '✅' : 'hidden'}</span></div>`).join('') || '<p class="muted">No banners</p>'}</div>
    <div class="panel"><h2>Add a banner</h2><form id="banForm" class="stack"><label>Title<input name="title" required></label><label>Subtitle<input name="subtitle"></label><label>Link (#/shop or https://…)<input name="link" value="#/shop"></label><label>Position (1 = first)<input name="position" type="number" value="9"></label><label class="check"><input type="checkbox" name="active" checked> Active</label><button class="btn" type="submit">Publish banner</button><div class="msg" id="banMsg"></div></form></div></div>`;
  bindForm($('#banForm', body), async d => { await api('POST', '/api/admin/banners', d); toast('Banner published — refresh to see it'); adminBanners(body, rid); return null; }, $('#banMsg', body), null);
}
async function adminPayments(body, rid) {
  const { payments } = await api('GET', '/api/admin/payments'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="tablewrap"><table><tr><th>Order</th><th>Provider</th><th>Reference</th><th>Amount</th><th>Status</th><th>Channel</th><th>When</th></tr>
    ${payments.map(p => `<tr><td>${esc(p.number)}</td><td>${esc(p.provider)}</td><td class="small">${esc(p.reference)}</td><td>${money(p.amount)}</td><td><span class="pill ${p.status === 'success' ? 'ok' : p.status === 'pending' ? 'warn' : 'bad'}">${esc(p.status)}</span></td><td>${esc(p.channel || '')}</td><td class="small">${when(p.created_at)}</td></tr>`).join('') || '<tr><td colspan="7" class="muted">No payments yet</td></tr>'}</table></div>`;
}
async function adminSettings(body, rid) {
  const { settings: s } = await api('GET', '/api/admin/settings'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="two"><div class="panel"><h2>Fees &amp; commission</h2><form id="setForm" class="stack">
    <div class="row2"><label>Default commission %<input name="commission_pct" type="number" step="0.1" min="0" max="50" value="${esc(s.commission_pct)}"></label><label>Base delivery fee (pesewas)<input name="delivery_base" type="number" min="0" value="${esc(s.delivery_base)}"></label></div>
    <div class="row2"><label>Per-km fee (pesewas)<input name="delivery_per_km" type="number" min="0" value="${esc(s.delivery_per_km)}"></label><label>Free delivery over (pesewas)<input name="free_delivery_over" type="number" min="0" value="${esc(s.free_delivery_over)}"></label></div>
    <div class="row2"><label>Rider average speed km/h<input name="rider_speed_kmh" type="number" min="5" max="80" value="${esc(s.rider_speed_kmh)}"></label><label>Fallback distance km<input name="fee_fallback_km" type="number" min="0" max="40" value="${esc(s.fee_fallback_km)}"></label></div>
    <p class="small muted">Amounts are in pesewas (100 pesewas = GH₵1). Default: 1500 = GH₵15.</p>
    <button class="btn" type="submit">Save fees</button><div class="msg" id="setMsg"></div></form></div>
    <div class="panel"><h2>Pickup hub &amp; branding</h2><form id="hubForm" class="stack"><div class="row2"><label>Hub latitude<input name="hub_lat" value="${esc(s.hub_lat)}"></label><label>Hub longitude<input name="hub_lng" value="${esc(s.hub_lng)}"></label></div>
    <label>Platform name<input name="platform_name" value="${esc(s.platform_name)}"></label><label>Support phone<input name="support_phone" value="${esc(s.support_phone || '')}"></label>
    <button class="btn" type="submit">Save hub &amp; branding</button><div class="msg" id="hubMsg"></div></form></div></div>`;
  bindForm($('#setForm', body), async d => { const n = {}; Object.entries(d).forEach(([k, v]) => n[k] = Number(v)); await api('PUT', '/api/admin/settings', n); return null; }, $('#setMsg', body), 'Fees saved');
  bindForm($('#hubForm', body), d => api('PUT', '/api/admin/settings', d), $('#hubMsg', body), 'Saved');
}
async function adminUsers(body, rid) {
  const { users } = await api('GET', '/api/admin/users'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="tablewrap"><table><tr><th>Name</th><th>Email</th><th>Role</th><th>Joined</th></tr>${users.map(u => `<tr><td>${esc(u.name)}</td><td class="small">${esc(u.email)}</td><td><span class="pill">${esc(u.role)}</span></td><td class="small">${when(u.created_at)}</td></tr>`).join('')}</table></div>`;
}

// ---------- stores & mall & compare & legal
async function stores(_, __, rid) {
  const r = await api('GET', '/api/stores');
  view(rid, `<h1>Stores</h1><p class="muted">Verified sellers on Easy Go Easy Come.</p><div class="grid">${r.stores.map(s => `<a class="store-card" href="#/store/${esc(s.id)}"><div class="logo">${s.category ? emojiFor(s.category) : '🏪'}</div><b>${esc(s.name)}</b><div class="small muted">${esc(s.area || '')} · ${esc(s.category || '')}</div><div class="small" style="margin-top:6px"><span class="pill ok">Verified</span> <span class="pill">${s.products} products</span></div></a>`).join('') || '<div class="empty">No stores yet</div>'}</div>`);
}
async function storePage(args, _, rid) {
  const [r, list] = await Promise.all([api('GET', '/api/stores'), api('GET', '/api/products?store=' + encodeURIComponent(args[0]))]);
  const s = r.stores.find(x => x.id === args[0]);
  view(rid, `<div class="dash-head"><div style="font-size:34px">${s && s.category ? emojiFor(s.category) : '🏪'}</div><div><h1>${esc(s ? s.name : 'Store')}</h1><p>${esc(s ? (s.area || '') : '')} · ${esc(s ? (s.description || '') : '')}</p></div></div>
    ${s && s.lat != null ? `<div class="map" id="stMap" style="height:240px;margin-bottom:12px"></div>` : ''}
    <div class="sec"><h2>Products (${list.total})</h2></div>${grid(list.products, 'No products in this store yet')}`);
  if (s && s.lat != null) makeMap($('#stMap'), [s.lat, s.lng], 15).then(m => { if (m) m.marker(s.lat, s.lng, '🏪', s.name); });
  bindProductActions(app);
}
async function mall(_, __, rid) {
  const meta = await S.meta;
  view(rid, `<div class="dash-head"><div><h1>🏬 Easy Go Easy Come Mall</h1><p>Browse by department, like walking through a mall. Every department links to its products.</p></div></div>
    <div class="cats">${meta.categories.map(c => `<a class="cat" href="#/shop?category=${encodeURIComponent(c.name)}"><span class="e">${emojiFor(c.name)}</span><b>${esc(c.name)}</b><div class="small muted">${c.subcategories.slice(0, 2).join(', ')}</div></a>`).join('')}</div>
    <div class="sec"><h2>Stores in the mall</h2><a href="#/stores">All stores →</a></div><div class="grid" id="mallStores"></div>`);
  const r = await api('GET', '/api/stores');
  const el = $('#mallStores', app); if (el) el.innerHTML = r.stores.slice(0, 8).map(s => `<a class="store-card" href="#/store/${esc(s.id)}"><b>${esc(s.name)}</b><div class="small muted">${esc(s.area || '')}</div></a>`).join('') || '<div class="empty">No stores yet</div>';
}
async function compare(_, __, rid) {
  const items = await Promise.all(S.compare.map(id => api('GET', '/api/products/' + id).then(r => r.product).catch(() => null)));
  const ok = items.filter(Boolean);
  if (!ok.length) return void view(rid, `<div class="panel empty"><b>Nothing to compare</b>Use “Compare” on up to 4 products.<p><a class="btn" href="#/shop">Browse products</a></p></div>`);
  const rows = [['Price', p => money(p.price)], ['Old price', p => p.old_price ? money(p.old_price) : '—'], ['Rating', p => (p.rating || 0) + ' (' + p.review_count + ')'], ['Brand', p => esc(p.brand || '—')], ['Sold by', p => esc(p.is_affiliate ? p.retailer_name : (p.store_name || 'EGEC'))], ['In stock', p => p.is_affiliate ? 'On partner site' : (p.in_stock ? 'Yes (' + p.stock + ')' : 'No')], ['Sold per', p => esc(p.unit)]];
  view(rid, `<h1>Compare products</h1><div class="tablewrap"><table><tr><th></th>${ok.map(p => `<th><a href="#/product/${esc(p.id)}">${esc(p.name)}</a><br><button class="btn ghost sm" data-rm="${esc(p.id)}" style="margin-top:6px">Remove</button></th>`).join('')}</tr>
    ${rows.map(([l, f]) => `<tr><td><b>${l}</b></td>${ok.map(p => `<td>${f(p)}</td>`).join('')}</tr>`).join('')}</table></div>`);
  $$('[data-rm]', app).forEach(b => b.addEventListener('click', () => { S.compare = S.compare.filter(x => x !== b.dataset.rm); localStorage.setItem('egec_compare', JSON.stringify(S.compare)); compare(_, __, S.routeId); }));
}
function legal(_, query, rid) {
  const privacy = query.has('privacy');
  view(rid, `<div class="panel legal" style="margin-top:14px">${privacy ? `
    <h1>Privacy Policy</h1>
    <p>We collect your name, phone, email and delivery details to process orders. Payments are handled by our payment provider, and we never store your full card or MoMo PIN.</p>
    <h2>Location</h2><p>We only use your GPS when you tap “Start sharing”. It is shared with the rider on your order while the delivery is active, and it stops when the order is delivered, when you tap Stop, or when you leave the page. We do not track you in the background.</p>
    <h2>Cookies</h2><p>We use essential cookies to keep you signed in and to protect your account. We do not use advertising cookies.</p>
    <h2>Your rights</h2><p>You can update your details, export your data on request, and delete your account from Account. Some order records are kept for tax and legal reasons.</p>
    <h2>Contact</h2><p>Use the support contact shown in your account, or your notifications.</p>`
    : `<h1>Terms of Service</h1>
    <p>Easy Go Easy Come is an online marketplace. Some sellers are independent businesses, and some products are sold by partner retailers. Each seller is responsible for their products. Partner-retailer items are completed on the retailer's own website.</p>
    <h2>Orders &amp; payments</h2><p>Prices are in Ghana cedis (GH₵). An order is confirmed once payment succeeds, or when you choose cash on delivery.</p>
    <h2>Returns</h2><p>You may return eligible items within 7 days of delivery. Perishable food and personal-care items that have been opened may not be eligible.</p>
    <h2>Sellers</h2><p>Sellers must be approved before selling. We may suspend listings that break these terms.</p>
    <h2>Affiliate disclosure</h2><p>Some links go to partner retailers. We may earn a commission, at no extra cost to you.</p>`}
    <p class="small muted">Draft text for review by your legal adviser before launch.</p></div>`);
}

// ---------- no results: stores that sell or can source the item
async function noHits(q, rid) {
  const el = $('#noHits', app); if (!el) return;
  el.innerHTML = '<div class="panel"><b>Looking for stores that can get this for you…</b></div>';
  let r;
  try { r = await api('GET', '/api/stores/suggest?q=' + encodeURIComponent(q)); }
  catch (e) { el.innerHTML = errBox(e.message); return; }
  if (rid !== S.routeId) return;
  const list = r.stores.map(s => `<a class="store-card" href="#/store/${esc(s.id)}"><div class="logo">${s.category ? emojiFor(s.category) : '🏪'}</div><b>${esc(s.name)}</b><div class="small muted">${esc(s.area || '')} · ${esc(s.category || '')}</div>${s.carries && s.carries.length ? `<div class="small" style="margin-top:6px"><b>In stock:</b> ${s.carries.map(esc).join(', ')}</div>` : `<div class="small" style="margin-top:6px">${esc((s.description || '').slice(0, 90))}</div>`}</a>`).join('');
  const head = r.carriers
    ? `<h2>Stores that carry “${esc(q)}”</h2><p class="muted">These stores have it in stock now. Open the store to buy from it.</p>`
    : `<h2>We don't have “${esc(q)}” in the shop yet</h2><p class="muted">No store in the shop lists this item. These stores sell similar products. Ask them directly, they may be able to source it for you:</p>`;
  el.innerHTML = `<div class="panel nohit">
    ${head}
    <div class="grid">${list || '<div class="empty">No stores are open yet.</div>'}</div>
    <div class="hr"></div>
    ${S.user && S.user.role === 'customer' ? `<form id="reqForm" class="stack">
      <p class="small muted" style="margin:0"><b>Can't find it in these stores?</b> Tell us what you need and we'll let you know when it is available.</p>
      <div class="row2"><label>Your area<input name="area" maxlength="80" placeholder="e.g. East Legon"></label><label>Anything else? (size, colour, model)<input name="message" maxlength="500"></label></div>
      <button class="btn" type="submit">Request “${esc(q)}”</button><div class="msg" id="reqMsg"></div></form>`
      : `<p class="small"><a href="#/login?next=${encodeURIComponent('/shop?q=' + q)}">Sign in</a> to request items we don't stock yet.</p>`}
  </div>`;
  const form = $('#reqForm', app);
  if (form) bindForm(form, async d => api('POST', '/api/requests', { query: q, area: d.area, message: d.message }), $('#reqMsg', app), res => res.message);
}

// ---------- rides: passenger booking
const RIDE_STATUS = { requested: 'Finding a driver', accepted: 'Driver on the way', arrived: 'Driver has arrived', in_progress: 'On the trip', completed: 'Completed', cancelled: 'Cancelled' };
const RIDE_OPEN = ['requested', 'accepted', 'arrived', 'in_progress'];
const VEHICLES = { motorbike: '🛵 Motorbike', car: '🚗 Car' };
let rideTimer = null, rideMapRef = null, drvTimer = null;
const RIDE_CANCEL_WHY = { no_driver: 'No driver accepted this ride in time.', driver: 'Your driver cancelled this ride.', passenger: 'You cancelled this ride.' };
function ridePill(s) {
  const cls = s === 'completed' ? 'ok' : s === 'cancelled' ? 'bad' : s === 'requested' ? 'warn' : 'blue';
  return `<span class="pill ${cls}">${esc(RIDE_STATUS[s] || s)}</span>`;
}
async function rides(_, __, rid) {
  if (!requireUser(rid, ['customer'])) return;
  const mine = await api('GET', '/api/rides/mine');
  if (rid !== S.routeId) return;
  const active = mine.rides.find(r => RIDE_OPEN.includes(r.status)) || null;
  view(rid, `<div class="dash-head"><div><h1>🚗 Rides</h1><p>Travel by motorbike or car. Pay the driver in cash at the end. Your driver needs your 4-digit PIN to start the trip.</p></div></div>
    <div class="two ride-grid">
      <div id="rideMain"></div>
      <section class="panel"><h2>Your rides</h2><div id="rideHist"></div></section>
    </div>`);
  renderRideHist(mine.rides);
  if (active) await renderActiveRide(active, rid); else await renderBooking(rid);
  let shownStatus = active ? active.status : null, activeId = active ? active.id : null;
  clearInterval(rideTimer);
  rideTimer = setInterval(async () => {
    if (rid !== S.routeId) { clearInterval(rideTimer); return; }
    try {
      const m = await api('GET', '/api/rides/mine');
      if (rid !== S.routeId) return;
      renderRideHist(m.rides);
      const a = m.rides.find(x => RIDE_OPEN.includes(x.status)) || null;
      if ((a ? a.id : null) !== activeId) return rides(null, null, rid);
      if (a) {
        const full = await api('GET', '/api/rides/' + a.id);
        if (rid !== S.routeId) return;
        if (full.ride.status !== shownStatus) return rides(null, null, rid);
        drawRideMap(full.ride);
      }
    } catch (e) { /* keep the last view */ }
  }, 5000);
  onLeave(() => clearInterval(rideTimer));
  onLeave(() => { rideMapRef = null; });
}
function renderRideHist(list) {
  const el = $('#rideHist', app); if (!el) return;
  el.innerHTML = list.length ? list.map(r => `<div class="ride-job"><div class="sec" style="margin:0"><b>${esc(r.number)}</b>${ridePill(r.status)}</div>
      <div class="small">${esc(r.pickup_label)} → ${esc(r.dropoff_label)}</div>
      <div class="small muted">${VEHICLES[r.vehicle_type] || ''} · ${r.distance_km} km · ${money(r.fare)} · ${when(r.created_at)}</div>${r.status === 'cancelled' && RIDE_CANCEL_WHY[r.cancel_reason] ? `<div class="small muted">${esc(RIDE_CANCEL_WHY[r.cancel_reason])}</div>` : ''}</div>`).join('')
    : '<div class="empty" style="padding:18px"><b>No rides yet</b>Your trips will appear here.</div>';
}
async function renderBooking(rid) {
  const st = { pick: null, drop: null };
  const marks = {};
  const box = $('#rideMain', app);
  box.innerHTML = `<section class="panel">
    <h2>Where to?</h2>
    <form id="rideForm" class="stack">
      <div class="row2"><label>Pickup place<input name="pickup_label" maxlength="120" required placeholder="e.g. Kwame Nkrumah Circle"></label>
        <label>Drop-off place<input name="dropoff_label" maxlength="120" required placeholder="e.g. Osu Oxford Street"></label></div>
      <div class="seg" role="radiogroup" aria-label="Vehicle">
        <label class="opt on"><input type="radio" name="vehicle" value="motorbike" checked><span><b>🛵 Motorbike</b><small>Quick and affordable</small></span></label>
        <label class="opt"><input type="radio" name="vehicle" value="car"><span><b>🚗 Car</b><small>Room for you and your bags</small></span></label>
      </div>
      <div class="seg">
        <label class="opt on" data-mode="pick"><input type="radio" name="mode" value="pick" checked><span><b>🟢 Set pickup</b><small>Tap the map</small></span></label>
        <label class="opt" data-mode="drop"><input type="radio" name="mode" value="drop"><span><b>🏁 Set drop-off</b><small>Tap the map</small></span></label>
      </div>
      <div class="map" id="rideMap" style="height:260px"></div>
      <div class="row2 small"><span id="pickTxt" class="muted">Pickup: not set</span><span id="dropTxt" class="muted">Drop-off: not set</span></div>
      <div class="row2"><button class="btn ghost" type="button" id="useGps">📍 Use my GPS as pickup</button><button class="btn ghost" type="button" id="clearPts">Clear points</button></div>
      <details><summary class="small">Enter coordinates instead</summary>
        <div class="row2" style="margin-top:8px"><label>Pickup lat<input name="pick_lat" inputmode="decimal" placeholder="5.6037"></label><label>Pickup lng<input name="pick_lng" inputmode="decimal" placeholder="-0.1870"></label>
        <label>Drop-off lat<input name="drop_lat" inputmode="decimal" placeholder="5.5560"></label><label>Drop-off lng<input name="drop_lng" inputmode="decimal" placeholder="-0.1969"></label></div>
      </details>
      <div id="fareBox"></div>
      <div class="msg" id="rideMsg"></div>
      <button class="btn block" type="submit" id="rideBtn" style="font-size:16px">Request ride</button>
    </form></section>`;
  if (rid !== S.routeId) return;
  const map = await makeMap($('#rideMap', app), DEFAULT_CENTER, 13);
  const vehicle = () => ($('input[name=vehicle]:checked', app) || { value: 'motorbike' }).value;
  // The button is never disabled here: a 'change' fired on blur right before a click would otherwise swallow the click.
  // The submit handler checks both points and the server prices the ride again.
  const refreshFare = async () => {
    if (!st.pick || !st.drop) { $('#fareBox', app).innerHTML = '<p class="small muted">Set both pickup and drop-off to see your fare.</p>'; return; }
    try {
      const q = await api('POST', '/api/rides/quote', { vehicle_type: vehicle(), pickup_lat: st.pick.lat, pickup_lng: st.pick.lng, dropoff_lat: st.drop.lat, dropoff_lng: st.drop.lng });
      $('#fareBox', app).innerHTML = `<div class="fare"><div><span class="small muted">Estimated fare</span><b>${money(q.fare)}</b></div><div class="small muted">${q.distance_km} km · about ${q.minutes} min · cash</div></div>`;
    } catch (e) { $('#fareBox', app).innerHTML = `<div class="msg err" style="display:block">${esc(e.message)}</div>`; }
  };
  const setPoint = (kind, lat, lng, pan) => {
    st[kind === 'pick' ? 'pick' : 'drop'] = { lat, lng };
    if (map) {
      if (marks[kind]) marks[kind].setPosition({ lat, lng });
      else marks[kind] = map.marker(lat, lng, kind === 'pick' ? '🟢' : '🏁', kind === 'pick' ? 'Pickup' : 'Drop-off');
      if (pan) map.setView([lat, lng], 15);
    }
    $('#' + (kind === 'pick' ? 'pickTxt' : 'dropTxt'), app).textContent = (kind === 'pick' ? 'Pickup: ' : 'Drop-off: ') + lat.toFixed(5) + ', ' + lng.toFixed(5);
    if (kind === 'pick') { $('input[name=pick_lat]', app).value = lat.toFixed(6); $('input[name=pick_lng]', app).value = lng.toFixed(6); }
    else { $('input[name=drop_lat]', app).value = lat.toFixed(6); $('input[name=drop_lng]', app).value = lng.toFixed(6); }
    refreshFare();
  };
  const mode = () => ($('input[name=mode]:checked', app) || { value: 'pick' }).value;
  if (map) map.onClick((lat, lng) => setPoint(mode(), lat, lng, false));
  $$('input[name=mode]', app).forEach(r => r.addEventListener('change', () => $$('[data-mode]', app).forEach(l => l.classList.toggle('on', l.dataset.mode === r.value))));
  $$('input[name=vehicle]', app).forEach(r => r.addEventListener('change', () => { $$('input[name=vehicle]', app).forEach(x => x.closest('.opt').classList.toggle('on', x.checked)); refreshFare(); }));
  // manual coordinates (works without a map key)
  const manual = () => {
    const f = (n) => parseFloat($('input[name=' + n + ']', app).value);
    const pl = [f('pick_lat'), f('pick_lng')], dl = [f('drop_lat'), f('drop_lng')];
    st.pick = (!isNaN(pl[0]) && !isNaN(pl[1])) ? { lat: pl[0], lng: pl[1] } : null;
    st.drop = (!isNaN(dl[0]) && !isNaN(dl[1])) ? { lat: dl[0], lng: dl[1] } : null;
    refreshFare();
  };
  ['pick_lat', 'pick_lng', 'drop_lat', 'drop_lng'].forEach(n => $('input[name=' + n + ']', app).addEventListener('change', manual));
  $('#useGps', app).addEventListener('click', async () => {
    try { const p = await getGPS(); setPoint('pick', p.coords.latitude, p.coords.longitude, true); toast(`Pickup set (±${Math.round(p.coords.accuracy)} m)`); }
    catch (e) { toast(e.message, 'err'); }
  });
  $('#clearPts', app).addEventListener('click', () => {
    st.pick = null; st.drop = null; Object.values(marks).forEach(m => m.setMap(null)); Object.keys(marks).forEach(k => delete marks[k]);
    $('#pickTxt', app).textContent = 'Pickup: not set'; $('#dropTxt', app).textContent = 'Drop-off: not set';
    ['pick_lat', 'pick_lng', 'drop_lat', 'drop_lng'].forEach(n => { $('input[name=' + n + ']', app).value = ''; });
    refreshFare();
  });
  refreshFare();
  $('#rideForm', app).addEventListener('submit', async e => {
    e.preventDefault();
    const d = readForm(e.target);
    const btn = $('#rideBtn', app); msg($('#rideMsg', app), '');
    try {
      if (!st.pick || !st.drop) throw new Error('Set both pickup and drop-off on the map, or enter their coordinates.');
      btn.disabled = true;
      await api('POST', '/api/rides', { vehicle_type: d.vehicle, pickup_label: d.pickup_label, dropoff_label: d.dropoff_label, pickup_lat: st.pick.lat, pickup_lng: st.pick.lng, dropoff_lat: st.drop.lat, dropoff_lng: st.drop.lng });
      toast('Ride requested. Looking for a driver…');
      rides(null, null, rid);
    } catch (err) { msg($('#rideMsg', app), err.message, 'err'); btn.disabled = false; }
  });
}
async function renderActiveRide(r, rid) {
  const box = $('#rideMain', app); if (!box) return;
  const cancellable = ['requested', 'accepted', 'arrived'].includes(r.status);
  box.innerHTML = `<section class="panel ride-active">
     <div class="sec" style="margin-top:0"><h2>${esc(RIDE_STATUS[r.status] || r.status)}</h2>${ridePill(r.status)}</div>
     <p class="small muted">${esc(r.number)} · ${VEHICLES[r.vehicle_type] || ''} · ${money(r.fare)} cash · ${r.distance_km} km</p>
     ${r.status === 'requested' ? '<p class="small muted">If no driver accepts within 15 minutes, the request is cancelled and you can book again.</p>' : ''}
     ${r.driver ? `<div class="driver-card"><div class="avatar">${r.vehicle_type === 'car' ? '🚗' : '🛵'}</div><div><b>${esc(r.driver.name)}</b><div class="small muted">${esc(r.driver.plate || '')} · ${esc(r.driver.vehicle_type)}</div>${r.driver.phone ? `<a href="tel:${esc(r.driver.phone)}">📞 Call driver</a>` : ''}</div></div>` : '<p class="muted small">Matching you with a nearby driver…</p>'}
     ${r.pin ? `<div class="pin-box"><span>Show this PIN to your driver to start the trip</span><b class="pin-big">${esc(r.pin)}</b></div>` : ''}
     <div class="route-line"><div>🟢 ${esc(r.pickup_label)}</div><div>🏁 ${esc(r.dropoff_label)}</div></div>
     <div class="map" id="rideLive" style="height:240px;margin:12px 0"></div>
     <div id="rideLiveTxt" class="small muted"></div>
     ${cancellable ? '<button class="btn danger sm" id="cancelRide" type="button">Cancel ride</button>' : ''}
     <div class="msg" id="cancelMsg"></div>
  </section>`;
  if (rid !== S.routeId) return;
  const cb = $('#cancelRide', app);
  if (cb) cb.addEventListener('click', async () => {
    if (!confirm('Cancel this ride?')) return;
    try { await api('POST', '/api/rides/' + r.id + '/cancel'); toast('Ride cancelled'); rides(null, null, rid); }
    catch (e) { msg($('#cancelMsg', app), e.message, 'err'); }
  });
  await drawRideMap(r);
}
async function drawRideMap(r) {
  const el = $('#rideLive', app); if (!el) return;
  if (!rideMapRef || rideMapRef.el !== el) {
    rideMapRef = { el, map: null };
    rideMapRef.map = await makeMap(el, [r.pickup_lat, r.pickup_lng], 14);
  }
  const map = rideMapRef.map;
  const txt = $('#rideLiveTxt', app);
  if (txt) txt.textContent = r.driver_live ? `Driver location updated ${when(r.driver_live.updated_at)}` : (r.status === 'in_progress' ? 'Driver location is not shared right now.' : 'The driver’s live location appears here after they accept.');
  if (!map) return;
  map.clear();
  const pts = [[r.pickup_lat, r.pickup_lng], [r.dropoff_lat, r.dropoff_lng]];
  map.marker(r.pickup_lat, r.pickup_lng, '🟢', 'Pickup');
  map.marker(r.dropoff_lat, r.dropoff_lng, '🏁', 'Drop-off');
  if (r.driver_live) { map.marker(r.driver_live.lat, r.driver_live.lng, r.vehicle_type === 'car' ? '🚗' : '🛵', 'Driver'); pts.push([r.driver_live.lat, r.driver_live.lng]); }
  map.fitBounds(pts, { padding: 40, maxZoom: 16 });
}

// ---------- rides: driver panel (inside the rider app)
function startDriverWatch() {
  if (S.driverWatch || !navigator.geolocation) return;
  let last = 0;
  S.driverWatch = navigator.geolocation.watchPosition(async pos => {
    if (Date.now() - last < 5000) return; last = Date.now();
    try { await api('POST', '/api/driver/location', { lat: pos.coords.latitude, lng: pos.coords.longitude, accuracy: pos.coords.accuracy }); }
    catch (e) { if (e.status === 409) stopDriverWatch(); }
  }, e => { toast(geoMsg(e), 'err'); stopDriverWatch(); }, { enableHighAccuracy: true, maximumAge: 3000, timeout: 20000 });
}
function stopDriverWatch() {
  if (S.driverWatch && navigator.geolocation) navigator.geolocation.clearWatch(S.driverWatch);
  S.driverWatch = null;
}
function activeDriverHtml(a) {
  const p = a.passenger || {};
  const next = a.status === 'accepted' ? '<button class="btn green" id="drvArrived" type="button">✔ I have arrived</button>'
    : a.status === 'arrived' ? '<label style="flex:1">Passenger PIN<input id="drvPin" inputmode="numeric" maxlength="4" placeholder="0000"></label><button class="btn green" id="drvStart" type="button">Start trip</button>'
    : a.status === 'in_progress' ? '<button class="btn green" id="drvEnd" type="button">✔ End trip (cash collected)</button>' : '';
  return `<div class="ride-job"><div class="sec" style="margin:0"><b>${esc(a.number)}</b>${ridePill(a.status)}</div>
    <div class="two"><div><h3>🟢 Pick up</h3><div class="small">${esc(a.pickup_label)}</div><div class="small muted">${esc(p.name || '')} · <a href="tel:${esc(p.phone || '')}">${esc(p.phone || '')}</a></div></div>
    <div><h3>🏁 Drop-off</h3><div class="small">${esc(a.dropoff_label)}</div><a class="small" target="_blank" rel="noopener" href="https://www.google.com/maps/dir/?api=1&destination=${a.dropoff_lat},${a.dropoff_lng}">Open directions ↗</a></div></div>
    <p class="small"><b>${money(a.fare)}</b> cash · ${a.distance_km} km</p>
    <div class="row2">${next}</div></div>`;
}
function availableHtml(list) {
  if (!list.length) return '<div class="empty" style="padding:18px"><b>No ride requests right now</b>New requests appear here automatically while you are online.</div>';
  return list.map(r => `<div class="ride-job"><div class="sec" style="margin:0"><b>${esc(r.number)}</b><span class="small muted">${r.away_km != null ? r.away_km + ' km away' : ''}</span></div>
    <div class="small">🟢 ${esc(r.pickup_label)} → 🏁 ${esc(r.dropoff_label)}</div>
    <div class="small muted">${r.distance_km} km trip · ${money(r.fare)} cash</div>
    <button class="btn sm" data-accept="${esc(r.id)}" type="button">Accept ride</button></div>`).join('');
}
async function driverPanel(rid) {
  const box = $('#driverBox', app); if (!box) return;
  const d = await api('GET', '/api/driver/rides');
  if (rid !== S.routeId) return;
  const drv = d.driver;
  const vehicleForm = `<form id="drvForm" class="stack">
      <div class="row2"><label>Vehicle<select name="vehicle_type">${['motorbike', 'car'].map(v => `<option value="${v}" ${drv && drv.vehicle_type === v ? 'selected' : ''}>${VEHICLES[v]}</option>`).join('')}</select></label>
      <label>Plate or registration<input name="plate" required maxlength="15" value="${esc(drv ? drv.plate || '' : '')}" placeholder="GR 1234-22"></label></div>
      <button class="btn sm" type="submit">${drv ? 'Update vehicle' : 'Register as a driver'}</button><div class="msg" id="drvMsg"></div></form>`;
  const bindVehicle = () => {
    const f = $('#drvForm', box); if (!f) return;
    bindForm(f, async dd => { const r = await api('POST', '/api/driver/profile', dd); toast(r.message); driverPanel(rid); return null; }, $('#drvMsg', box), null);
  };
  if (!drv) { box.innerHTML = `<section class="panel"><h2>🚗 Ride driver</h2><p class="muted small">Take passenger rides by motorbike or car. An administrator approves your vehicle before you can accept rides.</p>${vehicleForm}</section>`; bindVehicle(); return; }
  if (!drv.approved) { box.innerHTML = `<section class="panel"><h2>🚗 Ride driver</h2><div class="msg warn" style="display:block">Your ${VEHICLES[drv.vehicle_type] || ''} (${esc(drv.plate || '')}) is waiting for approval.</div>${vehicleForm}</section>`; bindVehicle(); return; }
  const act = d.active;
  if (drv.online) startDriverWatch(); else stopDriverWatch();
  box.innerHTML = `<section class="panel">
    <div class="sec" style="margin-top:0"><h2>🚗 Ride driver</h2><span class="pill ${drv.online ? 'ok' : ''}">${drv.online ? 'Online' : 'Offline'}</span></div>
    <p class="small muted">${VEHICLES[drv.vehicle_type] || ''} · ${esc(drv.plate || '')}. ${drv.online ? 'Your location is used to match nearby ride requests. Passengers see it only during their trip.' : 'Go online to receive ride requests.'}</p>
    <div style="margin-bottom:10px"><button class="btn ${drv.online ? 'ghost' : 'green'}" id="drvToggle" type="button" ${act ? 'disabled' : ''}>${drv.online ? 'Go offline' : 'Go online'}</button></div>
    ${act ? activeDriverHtml(act) : (drv.online ? availableHtml(d.available) : '')}
    ${act && (act.status === 'accepted' || act.status === 'arrived') ? '<div class="hr"></div><button class="btn danger sm" id="drvCancel" type="button">Cancel this ride</button>' : ''}
  </section>`;
  const go = async (fn, ok) => { try { await fn(); if (ok) toast(ok); driverPanel(rid); } catch (e) { toast(e.message, 'err'); } };
  $('#drvToggle', box).addEventListener('click', () => go(() => api('POST', '/api/driver/online', { online: !drv.online }), drv.online ? 'You are offline' : 'You are online'));
  $$('[data-accept]', box).forEach(b => b.addEventListener('click', () => go(() => api('POST', '/api/driver/rides/' + b.dataset.accept + '/accept'), 'Ride accepted')));
  if (act) {
    const arrived = $('#drvArrived', box); if (arrived) arrived.addEventListener('click', () => go(() => api('POST', '/api/driver/rides/' + act.id + '/status', { status: 'arrived' }), 'Passenger notified'));
    const start = $('#drvStart', box); if (start) start.addEventListener('click', () => go(() => api('POST', '/api/driver/rides/' + act.id + '/status', { status: 'in_progress', pin: ($('#drvPin', box).value || '').trim() }), 'Trip started'));
    const cancel = $('#drvCancel', box); if (cancel) cancel.addEventListener('click', () => { if (confirm('Cancel this ride? The passenger will be asked to book again.')) go(() => api('POST', '/api/driver/rides/' + act.id + '/cancel'), 'Ride cancelled'); });
    const end = $('#drvEnd', box); if (end) end.addEventListener('click', () => { if (confirm('Confirm you collected GH₵' + (act.fare / 100).toFixed(2) + ' cash?')) go(() => api('POST', '/api/driver/rides/' + act.id + '/status', { status: 'completed' }), 'Trip complete ✓'); });
  }
  // refresh the request list while online and idle; never while the driver is typing in this panel
  clearInterval(drvTimer);
  drvTimer = setInterval(() => {
    if (rid !== S.routeId) { clearInterval(drvTimer); return; }
    if (box.contains(document.activeElement)) return;
    driverPanel(rid).catch(() => {});
  }, 6000);
  onLeave(() => { clearInterval(drvTimer); stopDriverWatch(); });
}

// ---------- admin: drivers, rides and product requests
async function adminDrivers(body, rid) {
  const { drivers } = await api('GET', '/api/admin/drivers'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="tablewrap"><table><tr><th>Driver</th><th>Vehicle</th><th>Plate</th><th>Status</th><th></th></tr>
    ${drivers.map(d => `<tr><td><b>${esc(d.name)}</b><div class="small muted">${esc(d.phone || '')} · ${esc(d.email)}</div></td><td>${esc(d.vehicle_type)}</td><td>${esc(d.plate || '—')}</td>
      <td>${d.approved ? '<span class="pill ok">Approved</span>' : '<span class="pill warn">Pending</span>'}${d.online ? ' <span class="pill blue">Online</span>' : ''}</td>
      <td><button class="btn sm ${d.approved ? 'danger' : 'green'}" data-appr="${esc(d.id)}" data-to="${d.approved ? 0 : 1}">${d.approved ? 'Revoke' : 'Approve'}</button></td></tr>`).join('') || '<tr><td colspan="5">No drivers yet. Riders register from the Rider app.</td></tr>'}</table></div>`;
  $$('[data-appr]', body).forEach(b => b.addEventListener('click', async () => {
    try { await api('POST', `/api/admin/drivers/${b.dataset.appr}/approve`, { approved: b.dataset.to === '1' }); toast('Driver updated'); adminDrivers(body, rid); }
    catch (e) { toast(e.message, 'err'); }
  }));
}
async function adminRides(body, rid) {
  const { rides: list } = await api('GET', '/api/admin/rides'); if (rid !== S.routeId) return;
  body.innerHTML = `<div class="tablewrap"><table><tr><th>Ride</th><th>Passenger</th><th>Driver</th><th>Route</th><th>Fare</th><th>Status</th></tr>
    ${list.map(r => `<tr><td>${esc(r.number)}<div class="small muted">${when(r.created_at)}</div></td><td>${esc(r.passenger)}</td><td>${esc(r.driver || '—')}</td>
      <td class="small">${esc(r.pickup_label)} → ${esc(r.dropoff_label)}<div class="muted">${VEHICLES[r.vehicle_type] || ''} · ${r.distance_km} km</div></td><td>${money(r.fare)}<div class="small muted">${esc(r.payment_status)}</div></td><td>${ridePill(r.status)}</td></tr>`).join('') || '<tr><td colspan="6">No rides yet</td></tr>'}</table></div>`;
}
async function adminRequests(body, rid) {
  const { requests } = await api('GET', '/api/admin/requests'); if (rid !== S.routeId) return;
  body.innerHTML = `<p class="muted small">Items customers asked for that the shop does not stock yet. Source them, then tell the customer.</p>
    <div class="tablewrap"><table><tr><th>Item</th><th>Customer</th><th>Area</th><th>Details</th><th>Asked</th></tr>
    ${requests.map(r => `<tr><td><b>${esc(r.query)}</b></td><td>${esc(r.customer || '—')}</td><td>${esc(r.area || '—')}</td><td class="small">${esc(r.message || '')}</td><td class="small">${when(r.created_at)}</td></tr>`).join('') || '<tr><td colspan="5">No requests yet</td></tr>'}</table></div>`;
}

// ---------- session & boot
async function loadSession() {
  const me = await api('GET', '/api/me');
  S.user = me.user;
  S.cartCount = 0;
  if (S.user && S.user.role === 'customer') {
    try { const c = await api('GET', '/api/cart'); S.cartCount = c.count; } catch (e) { /* ignore */ }
  }
  updateBadges();
  const cb = $('#catbar');
  const meta = S.meta;
  if (cb && meta && meta.categories) cb.innerHTML = meta.categories.map(c => `<a data-cat="${esc(c.name)}" href="#/shop?category=${encodeURIComponent(c.name)}">${emojiFor(c.name)} ${esc(c.name)}</a>`).join('') + `<a href="#/rides">🚗 Rides</a><a href="#/mall">🏬 Mall</a>` + (S.user && S.user.role === 'seller' ? '<a href="#/seller">🏪 Seller</a>' : '') + (S.user && S.user.role === 'rider' ? '<a href="#/rider">🛵 Rider</a>' : '') + (S.user && S.user.role === 'admin' ? '<a href="#/admin">⚙️ Admin</a>' : '');
}
async function boot() {
  $('#yr').textContent = new Date().getFullYear();
  $('#searchForm').addEventListener('submit', e => { e.preventDefault(); const q = $('#searchInput').value.trim(); location.hash = '#/shop?' + new URLSearchParams(q ? { q } : {}).toString(); });
  let sugTimer;
  $('#searchInput').addEventListener('input', e => {
    clearTimeout(sugTimer);
    const q = e.target.value.trim(); if (q.length < 2) return;
    sugTimer = setTimeout(async () => {
      try { const r = await api('GET', '/api/search/suggest?q=' + encodeURIComponent(q)); $('#suggest').innerHTML = r.suggestions.map(s => `<option value="${esc(s)}">`).join(''); } catch (err) { /* ignore */ }
    }, 250);
  });
  if (!localStorage.getItem('egec_cookie_ok')) { $('#cookies').hidden = false; }
  $('#cookieOk').addEventListener('click', () => { localStorage.setItem('egec_cookie_ok', '1'); $('#cookies').hidden = true; });
  try { S.meta = await api('GET', '/api/meta'); }
  catch (e) { S.meta = { categories: [], areas: [], banners: [], retailers: [], delivery: {} }; toast('Could not load the catalogue. Check your connection.', 'err'); }
  try { await loadSession(); } catch (e) { S.user = null; updateBadges(); }
  // Setting the hash fires 'hashchange', which already calls route(). Calling route() again rendered the page twice,
  // and the second render wiped anything the visitor had typed (e.g. on the sign-in form).
  if (!location.hash) location.hash = '#/';
  else if (!S.routed) route();
}
boot();
})();
