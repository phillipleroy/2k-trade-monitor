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
// What the chart shows, per badge level:
//   sold        green dots, one per real sale
//   fair value  solid blue step line: running median of sales (what the app trades on)
//   2KDB avg    dashed light-blue line: 2KDB's average over all badge levels
//   lowest Buy Now / top bid  orange and purple step lines: what is offered right now
const COLORS = { sold: '#3fb950', fair: '#58a6ff', avg: '#79c0ff', buyNow: '#d29922', bid: '#bc8cff' };
const chart = LightweightCharts.createChart($('#chart'), {
  layout: { background: { color: '#161b22' }, textColor: '#8b949e' },
  grid: { vertLines: { color: '#21262d' }, horzLines: { color: '#21262d' } },
  timeScale: { timeVisible: true, borderColor: '#30363d', rightOffset: 4 },
  rightPriceScale: { borderColor: '#30363d', scaleMargins: { top: 0.12, bottom: 0.08 } },
  crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
  // MyTEAM Points are whole numbers: 312,513 rather than 312513.00.
  localization: { priceFormatter: (p) => Math.round(p).toLocaleString() },
});
const MT_FORMAT = { type: 'price', precision: 0, minMove: 1 };
const STEP = LightweightCharts.LineType.WithSteps;
const line = (opts) => chart.addLineSeries({ priceFormat: MT_FORMAT, priceLineVisible: false, ...opts });
const series = {
  // Whitespace points every few minutes keep the time axis even (the library
  // otherwise squeezes quiet hours and stretches busy minutes).
  axis: line({ visible: false }),
  sold: line({ color: COLORS.sold, lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 4, lastValueVisible: false }),
  fair: line({ color: COLORS.fair, lineWidth: 2, lineType: STEP }),
  // Point markers keep a single reading visible (a line needs two).
  avg: line({ color: COLORS.avg, lineWidth: 1, lineStyle: 2, lineType: STEP, pointMarkersVisible: true, pointMarkersRadius: 2 }),
  buyNow: line({ color: COLORS.buyNow, lineWidth: 2, lineType: STEP, pointMarkersVisible: true, pointMarkersRadius: 2 }),
  bid: line({ color: COLORS.bid, lineWidth: 2, lineType: STEP, pointMarkersVisible: true, pointMarkersRadius: 2 }),
};
new ResizeObserver(() => chart.applyOptions({ width: $('#chart').clientWidth })).observe($('#chart'));

// The chart library draws timestamps as UTC; shift each point by the local
// offset so the axis shows your own clock time.
const local = (ts) => Math.floor(ts) - new Date(ts * 1000).getTimezoneOffset() * 60;
let history = null;
let chartBucket = null;
let chartHours = Number(localStorage.getItem('chartHours') || 24);

// Every series is snapped to one even time grid (gridStep seconds), so an hour
// takes the same width whether it was quiet or busy.
let gridStep = 60;
function points(rows, pick = 'last') {
  const byTime = new Map();
  for (const o of rows) {
    let t = local(Math.floor(o.ts / gridStep) * gridStep);
    // Sales sharing a slot (2KDB rounds sale times to the hour) each keep their
    // own dot: later ones move to the next free slot.
    if (pick === 'spread') { while (byTime.has(t)) t += gridStep; byTime.set(t, o.price); continue; }
    const prev = byTime.get(t);
    byTime.set(t, prev === undefined ? o.price : pick === 'min' ? Math.min(prev, o.price) : pick === 'max' ? Math.max(prev, o.price) : o.price);
  }
  return [...byTime.entries()].sort((a, b) => a[0] - b[0]).map(([time, value]) => ({ time, value }));
}
function median(xs) {
  const s = [...xs].sort((a, b) => a - b); const m = s.length >> 1;
  return s.length % 2 ? s[m] : Math.round((s[m - 1] + s[m]) / 2);
}
// Running fair value: median of the sales in the window before each sale.
function fairLine(sales, windowHours) {
  return sales.map((o, i) => {
    const inWindow = sales.slice(0, i + 1).filter((x) => x.ts >= o.ts - windowHours * 3600).map((x) => x.price);
    return { ts: o.ts, price: median(inWindow) };
  });
}
// Listings come in once per poll; keep the cheapest Buy Now / highest bid per poll.
function offerLine(rows, kinds, pick) {
  return points(rows.filter((o) => kinds.includes(o.kind)).map((o) => ({ ...o, ts: o.seen_at || o.ts })), pick);
}
function bucketMatches(o, b) { return b === 'any' || o.bucket === b; }
function bucketName(b) {
  if (b === 'any') return 'All badge levels';
  if (b === 'plain') return 'No badge split';
  return bucketText(b) || b;
}

function setupBuckets(h) {
  const sales = {}; const offers = {};
  for (const o of h.observations) {
    if (o.bucket === 'all') continue;
    if (o.kind === 'sale') sales[o.bucket] = (sales[o.bucket] || 0) + 1;
    else if (o.kind === 'bid' || o.kind === 'buy_now') offers[o.bucket] = (offers[o.bucket] || 0) + 1;
    else continue;
    sales[o.bucket] ||= 0; offers[o.bucket] ||= 0;
  }
  const buckets = Object.keys(sales).sort((a, b) => (sales[b] - sales[a]) || (offers[b] - offers[a]));
  const sel = $('#bucket'); sel.replaceChildren();
  const opts = ['any', ...buckets];
  const allSales = Object.values(sales).reduce((x, y) => x + y, 0);
  for (const b of opts) {
    const label = b === 'any' ? `All badge levels · ${allSales} sales`
      : `${bucketName(b)} · ${sales[b]} sales${sales[b] ? '' : `, ${offers[b]} listings`}`;
    const o = el('option', label); o.value = b; sel.appendChild(o);
  }
  // Keep the level you picked (or the signal's level); otherwise the most traded
  // level, or all levels when no single level has sales yet.
  if (!opts.includes(chartBucket)) chartBucket = sales[buckets[0]] ? buckets[0] : 'any';
  sel.value = chartBucket;
  sel.hidden = buckets.length < 1;
}

function tile(label, value, sub, cls) {
  const d = el('div', undefined, 'tile');
  d.appendChild(el('span', label));
  d.appendChild(el('b', value, cls));
  if (sub) d.appendChild(el('small', sub, 'muted'));
  return d;
}

// Current prices at the chosen badge level: listings seen in the latest polls
// (still running), and the most recent sale.
function liveAt(h, bucket) {
  const now = Date.now() / 1000;
  const freshSince = now - (h.live?.fresh_minutes || 15) * 60;
  const mine = h.observations.filter((o) => bucketMatches(o, bucket));
  const listed = mine.filter((o) => (o.seen_at || o.ts) >= freshSince && (!o.ends_at || o.ends_at > now));
  const best = (kind, cmp) => listed.filter((o) => o.kind === kind).reduce((x, o) => (!x || cmp(o.price, x.price) ? o : x), null);
  const sales = mine.filter((o) => o.kind === 'sale').sort((a, b) => b.ts - a.ts);
  return { buy_now: best('buy_now', (a, b) => a < b), bid: best('bid', (a, b) => a > b), last_sale: sales[0] || null };
}
function fairFor(h, bucket) {
  if (bucket !== 'any' && h.fair[bucket]) return h.fair[bucket];
  const all = Object.values(h.fair).filter(Boolean);
  return all.find((f) => f.basis !== 'average') || all[0] || null;
}
function renderLive(h) {
  const live = liveAt(h, chartBucket);
  const avg = h.live?.avg_sale;
  const fv = fairFor(h, chartBucket);
  const strip = $('#live'); strip.replaceChildren();
  const ls = live.last_sale;
  strip.appendChild(tile('Last sale', ls ? fmt(ls.price) : '–', ls ? `${ago(ls.ts)}${bucketText(ls.bucket) ? ' · ' + bucketText(ls.bucket) : ''}` : 'none at this badge level yet'));
  const bn = live.buy_now;
  const ask = bn ? bn.price : null;
  strip.appendChild(tile('Lowest Buy Now', ask ? fmt(ask) : '–', bn ? (bucketText(bn.bucket) || 'listed now') : `none in last ${h.live?.fresh_minutes || 15} min`, 'ask'));
  const bid = live.bid;
  strip.appendChild(tile('Top bid', bid ? fmt(bid.price) : '–', bid ? `${bucketText(bid.bucket) ? bucketText(bid.bucket) + ' · ' : ''}${bid.ends_at ? `ends in ~${Math.max(1, Math.ceil((bid.ends_at - Date.now() / 1000) / 60))} min` : 'live'}` : 'no live auction seen', 'bidc'));
  strip.appendChild(tile('Fair value', fv ? fmt(fv.price) : '–', fv ? (fv.basis === 'average' ? `2KDB average${fv.discounted ? `, cut ${Math.round(fv.discount * 100)}%` : ''}` : `${fv.samples} sales`) : 'not enough sales yet', 'fairc'));
  if (ask && fv) {
    const pct = Math.round(((ask - fv.price) / fv.price) * 100);
    strip.appendChild(tile('Buy Now vs fair', `${pct > 0 ? '+' : ''}${pct}%`, pct < 0 ? 'cheaper than fair' : 'above fair', pct < 0 ? 'up' : 'down'));
  } else if (avg) {
    strip.appendChild(tile('2KDB avg', fmt(avg.price), avg.volume ? `${avg.volume} sales · all badges` : 'all badges', 'avgc'));
  }
}

function renderChart() {
  const h = history; if (!h) return;
  const now = Date.now() / 1000;
  const since = now - chartHours * 3600;
  gridStep = Math.max(60, Math.round((chartHours * 3600) / 200));
  const rows = h.observations.filter((o) => o.ts >= since || (o.seen_at || 0) >= since);
  const mine = rows.filter((o) => bucketMatches(o, chartBucket));
  const sales = mine.filter((o) => o.kind === 'sale' && o.ts >= since).sort((a, b) => a.ts - b.ts);
  // Fair line uses sales from before the window too, so it starts at a real level.
  const allSales = h.observations.filter((o) => o.kind === 'sale' && bucketMatches(o, chartBucket)).sort((a, b) => a.ts - b.ts);
  const fair = fairLine(allSales, 48).filter((p) => p.ts >= since);
  series.sold.setData(points(sales, 'spread'));
  // No sales at this level yet: draw the current fair value (from 2KDB's
  // average) as a flat dashed line so the chart still has a reference.
  const fv = fairFor(h, chartBucket);
  if (fair.length) {
    series.fair.applyOptions({ lineStyle: 0 });
    series.fair.setData(points(fair));
  } else {
    series.fair.applyOptions({ lineStyle: 2 });
    series.fair.setData(fv ? points([{ ts: since, price: fv.price }, { ts: now, price: fv.price }]) : []);
  }
  series.avg.setData(points(rows.filter((o) => o.kind === 'avg_sale')));
  series.buyNow.setData(offerLine(mine.concat(rows.filter((o) => o.kind === 'min_buyout' && chartBucket === 'any')), ['buy_now', 'min_buyout'], 'min'));
  series.bid.setData(offerLine(mine.filter((o) => !o.ends_at || o.ends_at > (o.seen_at || o.ts)), ['bid'], 'max'));
  // Blank points fill the grid where nothing happened, up to now.
  const axis = [];
  for (let t = Math.floor(since / gridStep) * gridStep; t <= now; t += gridStep) axis.push({ time: local(t) });
  series.axis.setData(axis);
  chart.timeScale().fitContent();

  const note = $('#chart-note');
  const offers = mine.some((o) => o.kind === 'buy_now' || o.kind === 'bid');
  note.textContent = sales.length < 2 && !offers
    ? `Only ${sales.length} sale${sales.length === 1 ? '' : 's'} at this badge level in the last ${chartHours < 48 ? chartHours + ' hours' : chartHours / 24 + ' days'}. History fills in as the monitor collects (every few minutes); 2KDB only lists recent high-value sales and live auctions, so quiet cards stay sparse.`
    : '';
  note.hidden = !note.textContent;
  renderLive(h);
}

async function loadChart() {
  if (!selected) return;
  history = await api(`/api/cards/${encodeURIComponent(selected)}/history?hours=168`);
  setupBuckets(history);
  renderChart();
}
async function selectCard(id, bucket) {
  if (id !== selected || bucket) chartBucket = bucket || null;
  selected = id;
  await loadChart();
  const h = history;
  $('#chart-title').replaceChildren(cardThumb(h.card), document.createTextNode(' ' + cardLabel(h.card)));
  $('#chart-tools').hidden = false; $('#legend').hidden = false;
  $('#obs-form').hidden = false; $('#trade-form').hidden = false;
  loadCards();
}
$('#bucket').onchange = (e) => { chartBucket = e.target.value; renderChart(); };
for (const b of document.querySelectorAll('#range button')) {
  b.classList.toggle('on', Number(b.dataset.h) === chartHours);
  b.onclick = () => {
    chartHours = Number(b.dataset.h); localStorage.setItem('chartHours', chartHours);
    for (const x of document.querySelectorAll('#range button')) x.classList.toggle('on', x === b);
    renderChart();
  };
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
  li.onclick = () => selectCard(s.card_id, s.bucket);
  return li;
}
let lastSignals = [];
// Draw the signal list from the last fetch. Auctions that have ended drop out on
// their own (re-checked every 30s locally, no server call).
function renderSignals() {
  const now = Date.now() / 1000;
  const ul = $('#signals'); ul.replaceChildren();
  const shown = lastSignals.filter((s) => (!s.ends_at || s.ends_at > now) && (signalFilter === 'all'
    || (signalFilter === 'buy' && s.kind === 'BUY')
    || (signalFilter === 'sell' && (s.kind.startsWith('SELL') || s.kind === 'DROP_WARNING'))));
  if (!shown.length) ul.appendChild(el('li', 'No signals yet.', 'muted empty'));
  for (const s of shown) ul.appendChild(signalCard(s));
}
setInterval(renderSignals, 30000);
async function loadSignals() {
  const sigs = await api('/api/signals?limit=100');
  lastSignals = sigs;
  renderSignals();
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
    renderSignals();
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
    const [st] = await Promise.all([loadStatus(), loadCards(), loadSignals(), loadPortfolio(), loadChart()]);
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
