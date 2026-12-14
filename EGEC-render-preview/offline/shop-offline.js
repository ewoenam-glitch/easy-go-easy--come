/* Offline demo shim for the shop UI.
 * Answers the app's /api calls inside the page, so the single downloaded file
 * works without the server. Data is kept in this browser (localStorage).
 * Payments are test payments. Passwords are stored in plain text here, which
 * is acceptable only because this is a demo copy with demo accounts.
 * Built into downloads/egec-shop-offline.html by offline/build_offline.py.
 */
(function () {
  'use strict';
  const DATA = window.EGEC_OFFLINE_DATA;
  // Some viewers sandbox the page so localStorage throws. Use a memory store instead, so the app still starts.
  (function () {
    try { window.localStorage.getItem('probe'); return; } catch (e) { /* blocked */ }
    const mem = {};
    const store = {
      getItem: k => (Object.prototype.hasOwnProperty.call(mem, k) ? mem[k] : null),
      setItem: (k, v) => { mem[k] = String(v); },
      removeItem: k => { delete mem[k]; },
      clear: () => { Object.keys(mem).forEach(k => delete mem[k]); },
      key: i => Object.keys(mem)[i] || null,
      get length() { return Object.keys(mem).length; }
    };
    try { Object.defineProperty(window, 'localStorage', { value: store, configurable: true }); } catch (e) { /* cannot replace */ }
  })();
  const KEY = 'egec_offline_shop_v1';
  const PAGE = 24;

  function freshState() {
    return {
      users: [{ id: 'u-demo-customer', name: DATA.demo.name, email: DATA.demo.email, phone: DATA.demo.phone,
                password: DATA.demo.password, role: 'customer', created_at: DATA.built_at }],
      session: null, carts: {}, wishlist: {}, notes: {}, orders: [], stock: {}, requests: []
    };
  }
  let state;
  try { state = JSON.parse(localStorage.getItem(KEY)) || freshState(); } catch (e) { state = freshState(); }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) { /* storage blocked */ } }

  const now = () => new Date().toISOString();
  const rid = () => Math.random().toString(16).slice(2, 12) + Date.now().toString(16).slice(-6);
  class Fail extends Error { constructor(status, message) { super(message); this.status = status; } }
  const fail = (status, message) => { throw new Fail(status, message); };
  const created = body => ({ __status: 201, body });

  // ---- catalogue
  const byId = new Map(DATA.products.map(p => [p.id, p]));
  const stockOf = id => (id in state.stock ? state.stock[id] : byId.get(id).stock);
  // photos are embedded in the file; a server path such as /uploads/... cannot be opened offline, so it is never used
  const photoOf = p => { const f = ((DATA.photos || {})[p.id] || [])[0]; return f ? f.url : (p.image && !String(p.image).startsWith('/') ? p.image : null); };
  const view = p => Object.assign({}, p, { image: photoOf(p), stock: stockOf(p.id), in_stock: stockOf(p.id) > 0 });
  const getProduct = id => (byId.has(id) ? view(byId.get(id)) : null);
  const discount = p => (p.old_price ? 1 - p.price / p.old_price : 0);

  function filterProducts(q) {
    const get = k => (q.get(k) || '').trim();
    const term = get('q').toLowerCase();
    let list = DATA.products.map(view);
    if (term) list = list.filter(p => [p.name, p.description, p.brand, p.category, p.subcategory]
      .some(x => String(x || '').toLowerCase().includes(term)));
    if (get('category')) list = list.filter(p => p.category === get('category') || p.subcategory === get('category'));
    if (get('store')) list = list.filter(p => p.store_id === get('store'));
    if (get('min_price')) list = list.filter(p => p.price >= Number(get('min_price')) * 100);
    if (get('max_price')) list = list.filter(p => p.price <= Number(get('max_price')) * 100);
    if (get('min_rating')) list = list.filter(p => p.rating >= Number(get('min_rating')));
    if (get('in_stock') === '1') list = list.filter(p => p.stock > 0);
    if (get('on_sale') === '1') list = list.filter(p => p.old_price > p.price);
    const sorts = {
      price_asc: (a, b) => a.price - b.price,
      price_desc: (a, b) => b.price - a.price,
      rating: (a, b) => b.rating - a.rating || b.review_count - a.review_count,
      newest: (a, b) => String(b.created_at).localeCompare(String(a.created_at)),
      discount: (a, b) => discount(b) - discount(a)
    };
    list.sort(sorts[get('sort')] || ((a, b) => b.sold - a.sold));
    const page = Math.max(1, parseInt(get('page') || '1', 10) || 1);
    return { products: list.slice((page - 1) * PAGE, page * PAGE), total: list.length, page,
             pages: Math.max(1, Math.ceil(list.length / PAGE)) };
  }

  function searchTerms(ql) {
    // same rules as server.py search_terms()
    const alias = DATA.aliases || {}, stop = new Set(DATA.stop || []);
    const out = [];
    (ql.match(/[a-z0-9]+/g) || []).forEach(w => {
      if (stop.has(w)) return;
      out.push(alias[w] || w);
    });
    return out;
  }

  function suggestStores(qs) {
    // same rules as server.py stores_suggest(): stores that carry the item first, then similar stores
    const ql = String(qs || '').trim().toLowerCase().slice(0, 120);
    const terms = searchTerms(ql);
    const storeById = {};
    DATA.stores.forEach(s => { storeById[s.id] = s; });
    const carriers = {};
    if (terms.length) {
      DATA.products.forEach(p => {
        if (!(p.stock > 0) || !storeById[p.store_id]) return;
        // whole words only, as in server.py whole_words()
        const toks = new Set(([p.name, p.brand, p.subcategory].map(x => String(x || '')).join(' ').toLowerCase().match(/[a-z0-9]+/g) || []));
        if (!terms.every(t => t.split(' ').every(w => toks.has(w)))) return;
        const c = carriers[p.store_id] || (carriers[p.store_id] = { s: storeById[p.store_id], products: [] });
        if (c.products.length < 3) c.products.push(p.name);
      });
    }
    const keys = Object.keys(carriers);
    if (keys.length) {
      const list = keys.map(k => carriers[k]).sort((a, b) => String(a.s.name).localeCompare(String(b.s.name)));
      const stores = list.slice(0, 6).map(c => Object.assign({}, c.s, { carries: c.products }));
      return { stores, carriers: true, exact: true, matched_categories: [] };
    }
    const cats = Object.keys(DATA.hints).filter(c => DATA.hints[c].some(h => ql.includes(h)));
    const words = ql.split(/\s+/).filter(w => w.length >= 3);
    const scored = DATA.stores.map(s => {
      let score = 0;
      if (cats.includes(s.category)) score += 3;
      const text = ((s.name || '') + ' ' + (s.description || '')).toLowerCase();
      if (words.some(w => text.includes(w))) score += 2;
      return { s, score };
    });
    scored.sort((a, b) => b.score - a.score);
    let chosen = scored.filter(x => x.score > 0).slice(0, 6).map(x => x.s);
    const exact = chosen.length > 0;
    if (!exact) chosen = scored.slice(0, 4).map(x => x.s);
    return { stores: chosen, carriers: false, exact, matched_categories: cats.sort() };
  }

  function searchSuggest(qs) {
    const q = String(qs || '').trim().toLowerCase();
    if (q.length < 2) return { suggestions: [] };
    const names = DATA.products.filter(p => p.name.toLowerCase().includes(q)).slice(0, 8).map(p => p.name);
    const cats = DATA.meta.categories.map(c => c.name).filter(n => n.toLowerCase().includes(q)).slice(0, 3);
    return { suggestions: names.concat(cats) };
  }

  // ---- accounts
  const userById = id => state.users.find(u => u.id === id);
  const pub = u => ({ id: u.id, name: u.name, email: u.email, phone: u.phone, role: u.role, created_at: u.created_at });
  const me = () => (state.session ? userById(state.session) : null);
  function needUser() { const u = me(); if (!u) fail(401, 'Please sign in to continue.'); return u; }
  function cleanEmail(v) {
    const e = String(v || '').trim().toLowerCase();
    if (e.length > 120 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e)) fail(400, 'Enter a valid email address');
    return e;
  }
  function cleanPhone(v, required) {
    if (v == null || String(v).trim() === '') { if (required) fail(400, 'Phone number is required'); return null; }
    let p = String(v).replace(/[\s\-()]/g, '');
    if (p.startsWith('+233')) p = '0' + p.slice(4);
    if (!/^0\d{9}$/.test(p)) fail(400, 'Enter a Ghana phone number, e.g. 024 123 4567');
    return p;
  }
  function cleanPassword(v) {
    if (typeof v !== 'string' || v.length < 8 || v.length > 128) fail(400, 'Password must be 8–128 characters');
    if (!/[A-Za-z]/.test(v) || !/\d/.test(v)) fail(400, 'Password must include at least one letter and one number');
    return v;
  }
  function cleanName(v) {
    const n = String(v || '').trim();
    if (!n) fail(400, 'Full name is required');
    return n.slice(0, 100);
  }

  // ---- cart, checkout, orders
  const cartOf = uid => state.carts[uid] || (state.carts[uid] = {});
  function cartLines(uid) {
    return Object.entries(cartOf(uid)).map(([pid, qty]) => {
      const p = getProduct(pid);
      return p ? Object.assign(p, { qty, available: true, line_total: p.price * qty }) : null;
    }).filter(Boolean);
  }
  function cartOut(uid) {
    const items = cartLines(uid);
    return { items, count: items.reduce((s, l) => s + l.qty, 0), subtotal: items.reduce((s, l) => s + l.line_total, 0) };
  }
  function setCart(uid, pid, qty) {
    const p = getProduct(pid); if (!p) fail(404, 'This product is not available');
    if (!Number.isInteger(qty) || qty < 0 || qty > 99) fail(400, 'Quantity must be between 0 and 99');
    if (qty > p.stock) fail(409, `Only ${p.stock} left in stock`);
    const c = cartOf(uid);
    if (qty === 0) delete c[pid]; else c[pid] = qty;
  }
  function quoteFor(uid, body) {
    const lines = cartLines(uid);
    if (!lines.length) fail(400, 'Your cart is empty');
    const subtotal = lines.reduce((s, l) => s + l.line_total, 0);
    let disc = 0, promo = null;
    const code = String(body.promo || '').trim().toUpperCase();
    if (code) {
      const pc = DATA.promos.find(x => x.code === code);
      if (!pc) fail(400, 'That promo code is not valid');
      if (subtotal < pc.min_subtotal) fail(400, `This code needs a basket of at least GH₵${(pc.min_subtotal / 100).toLocaleString('en-GH', { maximumFractionDigits: 0 })}`);
      disc = Math.floor(subtotal * pc.percent / 100); promo = code;
    }
    const method = body.delivery_method || 'rider';
    if (method !== 'rider' && method !== 'pickup') fail(400, 'Invalid delivery method');
    // Offline copy: flat delivery fee, no distance calculation.
    const fee = method === 'rider' && subtotal - disc < DATA.meta.delivery.free_over ? DATA.meta.delivery.base : 0;
    return { lines, subtotal, discount: disc, promo, delivery_fee: fee, distance_km: null, total: subtotal - disc + fee };
  }
  function orderOut(o) {
    const out = Object.assign({}, o); delete out.payment_ref;
    return Object.assign(out, { share_active: false, rider_id: null, rider: null });
  }
  function notify(uid, title, body) {
    if (!state.notes[uid]) state.notes[uid] = [];
    state.notes[uid].unshift({ id: rid(), title, body, created_at: now(), read: 0 });
  }
  function placeOrder(u, b) {
    const method = b.delivery_method || 'rider';
    if (method !== 'rider' && method !== 'pickup') fail(400, 'Invalid delivery method');
    const pay = b.payment_method || 'momo';
    if (!['momo', 'card', 'cod'].includes(pay)) fail(400, 'Invalid payment method');
    const name = cleanName(b.customer_name || u.name);
    const phone = cleanPhone(b.phone || u.phone, true);
    const area = String(b.area || '').trim();
    if (method === 'rider' && !area) fail(400, 'Choose a delivery area');
    const address = String(b.address || '').trim().slice(0, 200);
    const hasSpot = b.lat != null && b.lng != null && b.lat !== '' && b.lng !== '';
    if (method === 'rider' && !hasSpot && !address) fail(400, 'Pick your delivery spot on the map, use GPS, or type an address');
    const q = quoteFor(u.id, b);
    for (const l of q.lines) if (stockOf(l.id) < l.qty) fail(409, `Only ${stockOf(l.id)} of “${l.name}” left in stock`);
    q.lines.forEach(l => { state.stock[l.id] = stockOf(l.id) - l.qty; });
    const id = rid(), ts = now();
    const d = new Date();
    const yymmdd = String(d.getFullYear()).slice(2) + String(d.getMonth() + 1).padStart(2, '0') + String(d.getDate()).padStart(2, '0');
    const number = 'EGEC-' + yymmdd + '-' + rid().slice(0, 6).toUpperCase();
    const code = String(Math.floor(Math.random() * 10000)).padStart(4, '0');
    const paid = pay !== 'cod';
    const ref = paid ? 'offline_' + id.slice(0, 10) + '_' + rid().slice(0, 6) : null;
    const order = {
      id, number, customer_id: u.id, status: paid ? 'awaiting_payment' : 'confirmed',
      payment_method: pay, payment_status: paid ? 'unpaid' : 'cod_pending', delivery_method: method,
      subtotal: q.subtotal, discount: q.discount, delivery_fee: q.delivery_fee, total: q.total, promo: q.promo,
      customer_name: name, customer_phone: phone, area: area || null, address,
      lat: hasSpot ? Number(b.lat) : null, lng: hasSpot ? Number(b.lng) : null, distance_km: null,
      delivery_code: code, created_at: ts, updated_at: ts, delivered_at: null, cancel_reason: null, payment_ref: ref,
      items: q.lines.map(l => ({ product_id: l.id, name: l.name, qty: l.qty, unit_price: l.price,
        line_total: l.line_total, store_name: l.store_name, image: null, prep_status: 'open' }))
    };
    state.orders.push(order);
    delete state.carts[u.id];
    notify(u.id, 'Order placed', paid ? `Order ${number} is waiting for payment.` : `Order ${number} confirmed. Pay on delivery.`);
    return created({ order: orderOut(order), checkout: paid ? { provider: 'mock', reference: ref } : null, delivery_code: code });
  }
  function findOrder(u, key) {
    return state.orders.find(o => (o.id === key || o.number === key) && o.customer_id === u.id) || null;
  }
  function cancelOrder(u, key) {
    const o = findOrder(u, key); if (!o) fail(404, 'Order not found');
    if (!['awaiting_payment', 'confirmed', 'preparing'].includes(o.status)) fail(409, 'This order can no longer be cancelled');
    o.items.forEach(i => { state.stock[i.product_id] = stockOf(i.product_id) + i.qty; });
    o.status = 'cancelled'; o.updated_at = now(); o.cancel_reason = 'Cancelled by customer';
    if (o.payment_status === 'paid') o.payment_status = 'refund_required';
    notify(u.id, 'Order cancelled', `Order ${o.number} was cancelled.`);
    return { order: orderOut(o) };
  }

  // ---- routes
  const NOT_OFFLINE = 'This feature needs the live shop server, so it is not available in this demo copy.';

  async function route(method, u, body) {
    const p = u.pathname, q = u.searchParams;
    let m;
    if (method === 'GET' && p === '/api/health') return { ok: true, offline: true };
    if (method === 'GET' && p === '/api/meta') return DATA.meta;
    if (method === 'GET' && p === '/api/me') { const x = me(); return { user: x ? pub(x) : null }; }

    if (method === 'POST' && p === '/api/auth/login') {
      const email = String(body.email || '').trim().toLowerCase();
      const user = state.users.find(x => x.email === email);
      if (!user || user.password !== String(body.password || '')) fail(401, 'Email or password is incorrect');
      state.session = user.id; return { user: pub(user) };
    }
    if (method === 'POST' && p === '/api/auth/register') {
      if (body.terms !== true && body.terms !== 'on') fail(400, 'Please accept the Terms of Service and Privacy Policy');
      if (body.role && body.role !== 'customer') fail(400, 'Seller accounts are created on the live site');
      const name = cleanName(body.name), email = cleanEmail(body.email);
      const phone = cleanPhone(body.phone, true), password = cleanPassword(body.password);
      if (state.users.some(x => x.email === email)) fail(409, 'An account with this email already exists');
      const user = { id: 'u-' + rid(), name, email, phone, password, role: 'customer', created_at: now() };
      state.users.push(user); state.session = user.id;
      return created({ user: pub(user) });
    }
    if (method === 'POST' && p === '/api/auth/logout') { state.session = null; return { ok: true }; }
    if (method === 'POST' && p === '/api/auth/forgot') {
      return { message: 'Password reset emails are not sent from this demo copy. Use the demo account or create a new one.' };
    }
    if (method === 'POST' && p === '/api/auth/reset') fail(400, 'Password reset is not available in this demo copy.');
    if (method === 'PATCH' && p === '/api/me') {
      const x = needUser();
      if (body.name !== undefined) x.name = cleanName(body.name);
      if (body.phone !== undefined) x.phone = cleanPhone(body.phone, false);
      return { user: pub(x) };
    }
    if (method === 'POST' && p === '/api/me/password') {
      const x = needUser();
      if (String(body.current || '') !== x.password) fail(400, 'Current password is incorrect');
      x.password = cleanPassword(body.new); return { ok: true };
    }

    if (method === 'GET' && p === '/api/products') return filterProducts(q);
    if (method === 'GET' && p === '/api/stores') return { stores: DATA.stores };
    if (method === 'GET' && p === '/api/stores/suggest') return suggestStores(q.get('q'));
    if (method === 'GET' && p === '/api/search/suggest') return searchSuggest(q.get('q'));
    if (method === 'GET' && (m = p.match(/^\/api\/products\/([^/]+)$/))) {
      const pr = getProduct(m[1]); if (!pr) fail(404, 'This product is not available');
      const related = DATA.products.filter(x => x.category === pr.category && x.id !== pr.id).slice(0, 8).map(view);
      const photos = (DATA.photos || {})[pr.id] || [];
      return { product: Object.assign(pr, { images: photos.map(x => x.url), image_credits: photos.map(({ url, ...rest }) => rest), reviews: [], related }) };
    }
    if (method === 'POST' && /^\/api\/products\/[^/]+\/(reviews|enquiries)$/.test(p)) {
      fail(403, 'Reviews and questions to sellers are handled on the live site.');
    }
    if (method === 'POST' && p === '/api/requests') {
      state.requests.push({ query: body.query || '', area: body.area || '', message: body.message || '', created_at: now() });
      return { message: 'Thanks. Your request was saved in this browser only.' };
    }

    if (method === 'GET' && p === '/api/cart') return cartOut(needUser().id);
    if (method === 'PUT' && (m = p.match(/^\/api\/cart\/([^/]+)$/))) {
      const x = needUser(); setCart(x.id, m[1], Number(body.qty)); return cartOut(x.id);
    }
    if (method === 'GET' && p === '/api/wishlist') {
      const x = needUser();
      return { products: (state.wishlist[x.id] || []).map(getProduct).filter(Boolean) };
    }
    if (method === 'PUT' && (m = p.match(/^\/api\/wishlist\/([^/]+)$/))) {
      const x = needUser(); const list = state.wishlist[x.id] || (state.wishlist[x.id] = []);
      const i = list.indexOf(m[1]);
      if (body.on === false) { if (i >= 0) list.splice(i, 1); } else if (i < 0) list.push(m[1]);
      return { ok: true };
    }
    if (method === 'POST' && p === '/api/checkout/quote') {
      const x = needUser(); const qt = quoteFor(x.id, body);
      return { subtotal: qt.subtotal, discount: qt.discount, promo: qt.promo, delivery_fee: qt.delivery_fee,
               distance_km: qt.distance_km, total: qt.total };
    }
    if (method === 'POST' && p === '/api/orders') return placeOrder(needUser(), body);
    if (method === 'GET' && p === '/api/orders') {
      const x = needUser();
      const list = state.orders.filter(o => o.customer_id === x.id).slice().reverse().map(orderOut);
      return { orders: list };
    }
    if (method === 'GET' && (m = p.match(/^\/api\/orders\/([^/]+)$/))) {
      const o = findOrder(needUser(), m[1]); if (!o) fail(404, 'Order not found');
      return { order: orderOut(o) };
    }
    if (method === 'POST' && (m = p.match(/^\/api\/orders\/([^/]+)\/cancel$/))) return cancelOrder(needUser(), m[1]);
    if (method === 'GET' && (m = p.match(/^\/api\/orders\/([^/]+)\/tracking$/))) {
      const o = findOrder(needUser(), m[1]); if (!o) fail(404, 'Order not found');
      return { tracking: { number: o.number, status: o.status, delivery_method: o.delivery_method, updated_at: o.updated_at,
        destination: null, pickup: null, rider: null, customer_live: null, eta_minutes: null, distance_km: null } };
    }
    if (method === 'POST' && (m = p.match(/^\/api\/payments\/mock\/([^/]+)\/confirm$/))) {
      const o = state.orders.find(x => x.payment_ref === m[1]); if (!o) fail(404, 'Payment not found');
      if (o.payment_status !== 'paid' && o.status === 'awaiting_payment') {
        o.payment_status = 'paid'; o.status = 'confirmed'; o.updated_at = now();
        notify(o.customer_id, 'Payment received', `Test payment for ${o.number} confirmed.`);
      }
      return { ok: true };
    }
    if (method === 'GET' && p === '/api/notifications') {
      const x = needUser(); const list = (state.notes[x.id] || []).slice(0, 50);
      return { notifications: list, unread: list.filter(n => !n.read).length };
    }
    if (method === 'POST' && p === '/api/notifications/read-all') {
      const x = needUser(); (state.notes[x.id] || []).forEach(n => { n.read = 1; }); return { ok: true };
    }
    fail(404, NOT_OFFLINE);
  }

  // Viewers may sandbox the page without allow-forms, so the browser never fires "submit".
  // Submit forms from their button click instead; this works in sandboxed and normal browsers.
  document.addEventListener('click', function (e) {
    const t = e.target;
    const btn = t && t.closest ? t.closest('button[type=submit], input[type=submit], button:not([type])') : null;
    if (!btn || btn.disabled || !btn.form) return;
    e.preventDefault();
    if (!btn.form.checkValidity()) { btn.form.reportValidity(); return; }
    btn.form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
  }, true);

  const realFetch = window.fetch.bind(window);
  // Some viewers open the page with no real address (about:srcdoc or blank); use a stand-in base.
  const BASE = /^(https?|file):/.test(location.href) ? location.href : 'http://offline.local/';
  window.fetch = async function (input, opt) {
    opt = opt || {};
    const raw = typeof input === 'string' ? input : (input && input.url) || '';
    let u;
    try { u = new URL(raw, BASE); } catch (e) { return realFetch(input, opt); }
    if (!u.pathname.startsWith('/api/')) return realFetch(input, opt);
    const method = (opt.method || 'GET').toUpperCase();
    let body = {};
    if (opt.body) { try { body = JSON.parse(opt.body); } catch (e) { body = {}; } }
    await new Promise(r => setTimeout(r, 120));
    let status = 200, data;
    try {
      const out = await route(method, u, body);
      if (out && out.__status) { status = out.__status; data = out.body; } else { data = out; }
    } catch (e) {
      status = e.status || 500;
      data = { error: e.status ? e.message : 'Something went wrong in the demo copy.' };
    }
    save();
    return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
  };

  // ---- sign-in first: the shop is closed to guests except the account pages
  const OPEN = /^#\/(login|register|forgot|reset|legal)(\?|\/|$)/;
  function guard() { if (!state.session && !OPEN.test(location.hash)) location.hash = '#/login'; }
  window.addEventListener('hashchange', guard);
  guard();

  function banner() {
    const b = document.createElement('div');
    b.setAttribute('role', 'status');
    b.style.cssText = 'background:#0f2040;color:#fff;font:13px/1.4 system-ui,sans-serif;padding:8px 16px;' +
      'display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap';
    const text = document.createElement('span');
    text.innerHTML = '<b>Demo copy</b> · works in this browser only · test payments, no real money';
    const btn = document.createElement('button');
    btn.type = 'button'; btn.textContent = 'Reset demo data';
    btn.style.cssText = 'background:#f68b1e;color:#0f2040;border:0;border-radius:10px;padding:6px 12px;font-weight:600;cursor:pointer';
    btn.onclick = () => {
      if (confirm('Reset the demo in this browser? Sign-ups, carts and orders will be removed.')) {
        try { localStorage.removeItem(KEY); } catch (e) { /* ignore */ }
        location.hash = '#/login'; location.reload();
      }
    };
    b.appendChild(text); b.appendChild(btn);
    document.body.insertBefore(b, document.body.firstChild);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', banner); else banner();
})();
