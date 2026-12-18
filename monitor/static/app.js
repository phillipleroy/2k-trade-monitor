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
let lastCycleSeen = null;
async function loadStatus() {
  const s = await api('/api/status');
  const blocked = s.twokdb_enabled && s.twokdb_blocked;
  $('#collector').textContent = blocked ? '2KDB blocked' : (s.twokdb_enabled ? `2KDB every ${s.poll_minutes}m` : 'manual only');
  $('#collector').className = blocked ? 'down' : '';
  $('#resume').hidden = !blocked;
  if (blocked) $('#resume').title = `Paused since ${new Date(s.twokdb_blocked.at * 1000).toLocaleString()}: ${s.twokdb_blocked.reason}`;
  $('#collector').title = s.last_cycle ? `Last check ${new Date(s.last_cycle * 1000).toLocaleTimeString()}` : '';
  return s;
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
  // MyTEAM Points are whole numbers: 312,513 rather than 312513.00.
  localization: { priceFormatter: (p) => Math.round(p).toLocaleString() },
});
const MT_FORMAT = { type: 'price', precision: 0, minMove: 1 };
const series = {
  sale: chart.addLineSeries({ color: '#3fb950', lineWidth: 2, title: 'sold', priceFormat: MT_FORMAT }),
  avg_sale: chart.addLineSeries({ color: '#58a6ff', lineWidth: 1, title: '2KDB avg', priceFormat: MT_FORMAT }),
  ask: chart.addLineSeries({ color: '#d29922', lineWidth: 1, lineStyle: 2, title: 'buy now / bid', priceFormat: MT_FORMAT }),
};
new ResizeObserver(() => chart.applyOptions({ width: $('#chart').clientWidth })).observe($('#chart'));

function toSeries(obs, kinds) {
  const byTime = new Map();
  // The chart library draws timestamps as UTC; shift each point by the local
  // offset so the axis shows your own clock time.
  const local = (ts) => Math.floor(ts) - new Date(ts * 1000).getTimezoneOffset() * 60;
  for (const o of obs) if (kinds.includes(o.kind)) byTime.set(local(o.ts), o.price); // one point per second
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
    if (!fv) continue;
    const basis = fv.basis === 'average'
      ? `2KDB average of all badge levels${fv.samples ? `, ${fv.samples} sales` : ''}${fv.discounted ? `, cut ${Math.round(fv.discount * 100)}%` : ''}`
      : `${fv.samples} sales`;
    info.appendChild(el('div', `Fair value (${bucketText(bucket) || (bucket === 'plain' ? 'no badges' : 'all badge loadouts')}): ${fmt(fv.price)} MTP · ${basis} · ${(CONFIDENCE[fv.confidence] || [fv.confidence])[0]}`, 'muted'));
  }
  $('#obs-form').hidden = false; $('#trade-form').hidden = false;
  loadCards();
}

// Signals + browser notifications --------------------------------------
const SIGNAL_STYLE = {
  BUY: { label: 'BUY', cls: 'buy' },
  SELL_TAKE_PROFIT: { label: 'SELL', cls: 'sell' },
  SELL_STOP_LOSS: { label: 'CUT LOSS', cls: 'loss' },
  DROP_WARNING: { label: 'PACK DROP', cls: 'warn' },
  WATCH_TRENDING_UP: { label: 'TRENDING ↑', cls: 'watch' },
};
const CONFIDENCE = {
  high: ['High confidence', 'conf-high'],
  low: ['Low confidence · badge mix', 'conf-low'],
  average: ['2KDB average · all badge levels', 'conf-avg'],
};
let signalFilter = 'all';

function ago(ts) {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return new Date(ts * 1000).toLocaleDateString();
}
function stat(label, value, cls) {
  const d = el('div', undefined, 'stat');
  d.appendChild(el('span', label));
  d.appendChild(el('b', value, cls));
  return d;
}
function copyButton(text) {
  const b = el('button', '⧉', 'copy'); b.title = `Copy "${text}"`;
  b.onclick = async (e) => {
    e.stopPropagation();
    try { await navigator.clipboard.writeText(text); b.textContent = '✓'; } catch { b.textContent = '✕'; }
    setTimeout(() => { b.textContent = '⧉'; }, 1200);
  };
  return b;
}
// "2L-20H" -> "2 LGD · 20+ HOF badges"; nothing for cards without a badge split.
function bucketText(b) {
  const m = /^(\d+)L-(\d+)H$/.exec(b || '');
  if (!m) return null;
  const parts = [];
  if (+m[1]) parts.push(`${m[1]} LGD`);
  parts.push(+m[2] ? `${m[2]}+ HOF` : 'under 10 HOF');
  return parts.join(' · ');
}
function signalCard(s) {
  const st = SIGNAL_STYLE[s.kind] || { label: s.kind, cls: 'watch' };
  const li = el('li', undefined, `sig ${st.cls}`);
  li.title = s.message;

  const head = el('div', undefined, 'sig-head');
  head.appendChild(el('span', st.label, `pill ${st.cls}`));
  head.appendChild(cardThumb(s));
  const who = el('div', undefined, 'who');
  const nameRow = el('div', undefined, 'name-row');
  nameRow.appendChild(el('strong', s.name || s.card_id, 'player'));
  nameRow.appendChild(copyButton(s.name || ''));
  who.appendChild(nameRow);
  const meta = [s.ovr ? `${s.ovr} OVR` : null, s.theme, bucketText(s.bucket)]
    .filter(Boolean).join(' · ');
  who.appendChild(el('small', meta, 'muted'));
  head.appendChild(who);
  head.appendChild(el('time', ago(s.ts)));
  li.appendChild(head);

  if (s.price !== null || s.fair !== null || s.profit !== null) {
    const stats = el('div', undefined, 'sig-stats');
    if (s.kind === 'BUY') {
      stats.appendChild(stat(s.ends_at ? 'Max bid' : 'Buy now at', fmt(s.price)));
      stats.appendChild(stat('Fair value', fmt(s.fair)));
    } else if (s.kind.startsWith('SELL')) {
      stats.appendChild(stat('Worth now', fmt(s.fair)));
    } else {
      stats.appendChild(stat('Price', fmt(s.price)));
    }
    if (s.profit !== null && s.profit !== undefined) {
      const roi = s.price ? ` (${s.profit >= 0 ? '+' : ''}${Math.round((s.profit / (s.kind === 'BUY' ? s.price : (s.price - s.profit) || s.price)) * 100)}%)` : '';
      stats.appendChild(stat(s.kind === 'BUY' && s.ends_at ? 'Profit at max bid' : 'Profit after tax', `${s.profit >= 0 ? '+' : ''}${fmt(s.profit)}${s.kind === 'BUY' ? roi : ''}`, s.profit >= 0 ? 'up' : 'down'));
    }
    li.appendChild(stats);
  }
  const detail = el('div', s.detail || s.message, 'sig-detail');
  if (s.ends_at) {
    const left = s.ends_at - Date.now() / 1000;
    detail.appendChild(el('span', left > 0 ? ` · ends in ~${Math.ceil(left / 60)} min` : ' · ended', left > 0 ? 'urgent' : 'muted'));
  }
  li.appendChild(detail);
  if (s.confidence && CONFIDENCE[s.confidence]) {
    const [text, cls] = CONFIDENCE[s.confidence];
    const foot = el('div', undefined, 'sig-foot');
    foot.appendChild(el('span', text, `chip ${cls}`));
    if (s.basis) foot.appendChild(el('span', s.basis, 'muted'));
    li.appendChild(foot);
  }
  li.onclick = () => selectCard(s.card_id);
  return li;
}
async function loadSignals() {
  const sigs = await api('/api/signals?limit=100');
  const ul = $('#signals'); ul.replaceChildren();
  const shown = sigs.filter((s) => signalFilter === 'all'
    || (signalFilter === 'buy' && s.kind === 'BUY')
    || (signalFilter === 'sell' && (s.kind.startsWith('SELL') || s.kind === 'DROP_WARNING')));
  if (!shown.length) ul.appendChild(el('li', 'No signals yet.', 'muted empty'));
  for (const s of shown) ul.appendChild(signalCard(s));
  const fresh = sigs.filter((s) => s.id > lastSignalId).reverse();
  if (fresh.length && lastSignalId && 'Notification' in window && Notification.permission === 'granted') {
    for (const s of fresh.slice(-5)) {
      const st = SIGNAL_STYLE[s.kind] || { label: s.kind };
      new Notification(`${st.label}: ${s.name || ''}`, { body: s.detail ? `${s.detail}${s.profit ? ` · profit ~${fmt(s.profit)}` : ''}` : s.message });
    }
  }
  if (sigs.length) { lastSignalId = Math.max(lastSignalId, sigs[0].id); localStorage.setItem('lastSignalId', lastSignalId); }
}
for (const b of document.querySelectorAll('#signal-filter button')) {
  b.onclick = () => {
    signalFilter = b.dataset.f;
    document.querySelectorAll('#signal-filter button').forEach((x) => x.classList.toggle('on', x === b));
    loadSignals();
  };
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
$('#resume').onclick = async () => { await api('/api/collector/resume', { method: 'POST' }); await loadStatus(); };
$('#clear-signals').onclick = async () => {
  if (!window.confirm('Clear all signals from the list? New signals will still appear as prices change.')) return;
  await api('/api/signals/clear', { method: 'POST' });
  loadSignals();
};
$('#poll').onclick = async () => { $('#poll').disabled = true; try { await api('/api/poll', { method: 'POST' }); await refresh(); } finally { $('#poll').disabled = false; } };
$('#notify').onclick = async () => { if ('Notification' in window) { const p = await Notification.requestPermission(); $('#notify').textContent = p === 'granted' ? 'Notifications on' : 'Notifications blocked'; } };
if ('Notification' in window && Notification.permission === 'granted') $('#notify').textContent = 'Notifications on';

async function refresh() {
  try {
    const [st] = await Promise.all([loadStatus(), loadCards(), loadSignals(), loadPortfolio()]);
    lastCycleSeen = st.last_cycle;
  }
  catch (err) { console.error(err); }
}
refresh();
// The data only changes when the server finishes a poll cycle (or you log
// something here). So instead of reloading everything on a timer, ask the
// server every 20 seconds when it last checked, a tiny request, and reload
// only when a new cycle has landed.
async function watchForNewData() {
  try {
    const s = await loadStatus();
    if (lastCycleSeen === null) lastCycleSeen = s.last_cycle;
    else if (s.last_cycle !== lastCycleSeen) { lastCycleSeen = s.last_cycle; await refresh(); }
  } catch (err) { console.error(err); }
}
setInterval(watchForNewData, 20000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) watchForNewData(); });
// Deep link: open a card directly with #card=<card id>.
if (location.hash.startsWith('#card=')) selectCard(decodeURIComponent(location.hash.slice(6)));
