// Dashboard. All text from the API is set with textContent (card names come from a third-party site).
const $ = (s) => document.querySelector(s);
const fmt = (n) => (n === null || n === undefined) ? '–' : Math.round(n).toLocaleString();
const when = (ts) => new Date(ts * 1000).toLocaleString();
let selected = null;
let lastSignalId = Number(localStorage.getItem('lastSignalId') || 0);

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}
function el(tag, text, cls) { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; }
function row(cells) { const tr = document.createElement('tr'); for (const c of cells) { const td = document.createElement('td'); if (c instanceof Node) td.appendChild(c); else td.textContent = c ?? '–'; tr.appendChild(td); } return tr; }
function formData(form) {
  const o = {};
  for (const [k, v] of new FormData(form)) { if (v === '') continue; o[k] = (form.elements[k].type === 'number') ? Number(v) : v; }
  return o;
}
function cardLabel(c) { return [c.name, c.ovr ? `${c.ovr}` : null, c.theme ? `(${c.theme})` : null].filter(Boolean).join(' '); }
// Card art when the card list has an image link; otherwise a colored tier badge.
function cardThumb(c) {
  if (c.image_url && c.image_url.startsWith('https://')) {
    const img = document.createElement('img');
    img.src = c.image_url; img.alt = ''; img.loading = 'lazy'; img.className = 'thumb';
    return img;
  }
  const tier = (c.theme || '').toUpperCase();
  const b = el('span', tier ? tier.slice(0, 3) : '–', 'tier');
  b.dataset.tier = tier.replace(/[^A-Z]/g, '');
  b.title = tier || 'Unknown tier';
  return b;
}
function trendSpan(t) {
  if (t === null || t === undefined) return el('span', '–', 'muted');
  return el('span', `${t > 0 ? '+' : ''}${(t * 100).toFixed(1)}%`, t >= 0 ? 'up' : 'down');
}

// Status ---------------------------------------------------------------
async function loadStatus() {
  const s = await api('/api/status');
  $('#collector').textContent = s.twokdb_enabled ? `2KDB every ${s.poll_minutes}m` : 'manual only';
}
async function loadPortfolio() {
  const p = await api('/api/portfolio');
  for (const [id, v] of [['#realized', p.realized], ['#unrealized', p.unrealized]]) {
    $(id).textContent = fmt(v); $(id).className = v >= 0 ? 'up' : 'down';
  }
  const tb = $('#positions tbody'); tb.replaceChildren();
  for (const x of p.positions) tb.appendChild(row([x.name, x.bucket, fmt(x.cost), fmt(x.fair), fmt(x.net_if_sold), trendSpan(x.unrealized === null ? null : x.unrealized / x.cost)]));
  const trades = await api('/api/trades');
  const tt = $('#trades tbody'); tt.replaceChildren();
  for (const t of trades) {
    const del = el('button', '✕'); del.title = 'Delete';
    del.onclick = async () => { await api(`/api/trades/${t.id}`, { method: 'DELETE' }); refresh(); };
    tt.appendChild(row([when(t.ts), cardLabel(t), t.side, fmt(t.price), t.note || '', del]));
  }
}

// Watchlist + search ---------------------------------------------------
function cardCell(c) {
  const name = el('div');
  name.className = 'cardcell';
  name.appendChild(cardThumb(c));
  const txt = el('div', cardLabel(c));
  name.appendChild(txt);
  const sub = [c.collection, c.auctionable === 0 ? 'not tradeable' : null].filter(Boolean).join(' · ');
  if (sub) txt.appendChild(el('small', sub, 'muted sub'));
  return name;
}
async function setWatched(cardId, watched) {
  await api(`/api/cards/${encodeURIComponent(cardId)}/watch`, { method: 'POST', body: JSON.stringify({ watched }) });
}
async function loadCards() {
  const cards = await api('/api/cards?watched=true&limit=500');
  const tb = $('#cards tbody'); tb.replaceChildren();
  $('#empty-watchlist').hidden = cards.length > 0;
  $('#cards').hidden = cards.length === 0;
  for (const c of cards) {
    const remove = el('span', '★', 'star'); remove.title = 'Remove from watchlist';
    remove.onclick = async (e) => { e.stopPropagation(); await setWatched(c.card_id, false); loadCards(); };
    const tr = row([remove, cardCell(c), fmt(c.fair), trendSpan(c.trend)]);
    if (selected === c.card_id) tr.className = 'sel';
    tr.onclick = () => selectCard(c.card_id);
    tb.appendChild(tr);
  }
}

let searchSeq = 0;
let searchTimer = null;
let activeIndex = -1;
function hideResults() {
  $('#results').hidden = true; $('#search').setAttribute('aria-expanded', 'false'); activeIndex = -1;
}
async function pickCard(c) {
  await setWatched(c.card_id, true);
  $('#search').value = ''; hideResults();
  await loadCards();
  selectCard(c.card_id);
}
async function runSearch() {
  const q = $('#search').value.trim();
  const ul = $('#results');
  if (q.length < 2) { hideResults(); ul.replaceChildren(); return; }
  const seq = ++searchSeq;
  const cards = await api(`/api/cards?q=${encodeURIComponent(q)}&tradeable=${$('#only-tradeable').checked}&limit=15`);
  if (seq !== searchSeq) return; // a newer search is on its way
  ul.replaceChildren();
  activeIndex = -1;
  if (!cards.length) ul.appendChild(el('li', 'No cards found', 'muted none'));
  for (const c of cards) {
    const li = el('li'); li.setAttribute('role', 'option');
    li.appendChild(cardCell(c));
    if (c.watched) li.appendChild(el('span', '★', 'star'));
    li.onmousedown = (e) => { e.preventDefault(); pickCard(c); };
    li._card = c;
    ul.appendChild(li);
  }
  ul.hidden = false; $('#search').setAttribute('aria-expanded', 'true');
}
function moveActive(step) {
  const items = [...$('#results').children].filter((li) => li._card);
  if (!items.length) return;
  activeIndex = (activeIndex + step + items.length) % items.length;
  items.forEach((li, i) => li.classList.toggle('active', i === activeIndex));
  items[activeIndex].scrollIntoView({ block: 'nearest' });
}
$('#search').oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(runSearch, 150); };
$('#search').onkeydown = (e) => {
  if (e.key === 'ArrowDown') { e.preventDefault(); moveActive(1); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); moveActive(-1); }
  else if (e.key === 'Enter') {
    const items = [...$('#results').children].filter((li) => li._card);
    const li = items[activeIndex >= 0 ? activeIndex : 0];
    if (li) { e.preventDefault(); pickCard(li._card); }
  } else if (e.key === 'Escape') hideResults();
};
$('#search').onblur = () => setTimeout(hideResults, 100);
$('#search').onfocus = () => { if ($('#search').value.trim().length >= 2) runSearch(); };
$('#only-tradeable').onchange = () => runSearch();

// Chart ----------------------------------------------------------------
const chart = LightweightCharts.createChart($('#chart'), {
  layout: { background: { color: '#161b22' }, textColor: '#8b949e' },
  grid: { vertLines: { color: '#21262d' }, horzLines: { color: '#21262d' } },
  timeScale: { timeVisible: true }, rightPriceScale: { borderColor: '#30363d' },
});
const series = {
  sale: chart.addLineSeries({ color: '#3fb950', lineWidth: 2, title: 'sold' }),
  avg_sale: chart.addLineSeries({ color: '#58a6ff', lineWidth: 1, title: 'avg' }),
  ask: chart.addLineSeries({ color: '#d29922', lineWidth: 1, lineStyle: 2, title: 'buy now / bid' }),
};
new ResizeObserver(() => chart.applyOptions({ width: $('#chart').clientWidth })).observe($('#chart'));

function toSeries(obs, kinds) {
  const byTime = new Map();
  for (const o of obs) if (kinds.includes(o.kind)) byTime.set(Math.floor(o.ts), o.price); // one point per second
  return [...byTime.entries()].sort((a, b) => a[0] - b[0]).map(([time, value]) => ({ time, value }));
}
async function selectCard(id) {
  selected = id;
  const h = await api(`/api/cards/${encodeURIComponent(id)}/history`);
  $('#chart-title').replaceChildren(cardThumb(h.card), document.createTextNode(' ' + cardLabel(h.card)));
  series.sale.setData(toSeries(h.observations, ['sale']));
  series.avg_sale.setData(toSeries(h.observations, ['avg_sale']));
  series.ask.setData(toSeries(h.observations, ['buy_now', 'min_buyout', 'bid']));
  chart.timeScale().fitContent();
  const info = $('#fair-info'); info.replaceChildren();
  for (const [bucket, fv] of Object.entries(h.fair)) {
    if (fv) info.appendChild(el('div', `Fair value [${bucket}]: ${fmt(fv.price)} MTP from ${fv.samples} prices (${fv.confidence} confidence)`, 'muted'));
  }
  $('#obs-form').hidden = false; $('#trade-form').hidden = false;
  loadCards();
}

// Signals + browser notifications --------------------------------------
async function loadSignals() {
  const sigs = await api('/api/signals?limit=100');
  const ul = $('#signals'); ul.replaceChildren();
  for (const s of sigs) {
    const li = el('li', undefined, s.kind);
    li.appendChild(el('time', when(s.ts)));
    li.appendChild(el('span', s.message));
    li.onclick = () => selectCard(s.card_id);
    ul.appendChild(li);
  }
  const fresh = sigs.filter((s) => s.id > lastSignalId).reverse();
  if (fresh.length && lastSignalId && 'Notification' in window && Notification.permission === 'granted') {
    for (const s of fresh.slice(-5)) new Notification('2K27 Trade Monitor', { body: s.message });
  }
  if (sigs.length) { lastSignalId = Math.max(lastSignalId, sigs[0].id); localStorage.setItem('lastSignalId', lastSignalId); }
}

// Forms ----------------------------------------------------------------
$('#card-form').onsubmit = async (e) => {
  e.preventDefault(); const c = await api('/api/cards', { method: 'POST', body: JSON.stringify(formData(e.target)) });
  await setWatched(c.card_id, true);
  e.target.reset(); await loadCards(); selectCard(c.card_id);
};
$('#obs-form').onsubmit = async (e) => {
  e.preventDefault(); await api('/api/observations', { method: 'POST', body: JSON.stringify({ card_id: selected, ...formData(e.target) }) });
  e.target.reset(); await api('/api/poll', { method: 'POST' }); refresh(); selectCard(selected);
};
$('#trade-form').onsubmit = async (e) => {
  e.preventDefault(); await api('/api/trades', { method: 'POST', body: JSON.stringify({ card_id: selected, ...formData(e.target) }) });
  e.target.reset(); refresh();
};
$('#poll').onclick = async () => { $('#poll').disabled = true; try { await api('/api/poll', { method: 'POST' }); await refresh(); } finally { $('#poll').disabled = false; } };
$('#notify').onclick = async () => { if ('Notification' in window) { const p = await Notification.requestPermission(); $('#notify').textContent = p === 'granted' ? 'Notifications on' : 'Notifications blocked'; } };
if ('Notification' in window && Notification.permission === 'granted') $('#notify').textContent = 'Notifications on';

async function refresh() {
  try { await Promise.all([loadStatus(), loadCards(), loadSignals(), loadPortfolio()]); }
  catch (err) { console.error(err); }
}
refresh();
setInterval(refresh, 30000);
