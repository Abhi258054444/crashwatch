'use strict';
const token = document.querySelector('meta[name=crashwatch-token]').content;
const $ = id => document.getElementById(id);
const main = $('main'), bar = $('bar');
let data = null, view = 'report', filter = 'all', drawn = '', timer = 0, busy = '';
let query = '', sort = 'priority', showAll = false, listTop = 0;
const PAGE = 25;
// What is open on the page of one crash.
const FRESH = { event: 0, tab: 'trace', kind: 'all', find: '', all: false, open: [], unfolded: [] };
let at = { ...FRESH }, records = { key: '', list: null };
const show = change => { at = { ...at, ...change }; draw(); };
// The address says what is open: nothing for the dashboard, #app/ID for one app, #app/ID/crash/ID for one crash, #solve/ID to solve crashes of one app, #tracking for the solved ones.
// This makes the browser's Back button work.
const route = (hash = location.hash) => { const m = hash.match(/^#app\/([^/]+)(?:\/crash\/(.+))?$/) || []; return { app: m[1] || '', crash: m[2] || '', solve: (hash.match(/^#solve\/([^/]+)$/) || [])[1] || '', tracking: hash === '#tracking' }; };
const selected = () => route().crash;
const open = id => { location.hash = 'app/' + route().app + (id ? '/crash/' + id : ''); };
const closeCrash = () => history.replaceState(null, '', '#app/' + route().app);
const goTo = hash => { if (location.hash.slice(1) !== hash) location.hash = hash; else { view = 'report'; drawn = ''; load(); } };


// All text goes in as text nodes, so crash data can never become page markup.
function el(tag, props, ...kids) {
  const node = tag === 'svg' || tag === 'polyline' ? document.createElementNS('http://www.w3.org/2000/svg', tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else if (k === 'value') node.value = v;
    else if (k === 'css') Object.assign(node.style, v);
    else node.setAttribute(k === 'cls' ? 'class' : k, v === true ? '' : v);
  }
  node.append(...kids.flat(Infinity).filter(x => x !== null && x !== undefined && x !== false));
  return node;
}
async function api(path, body) {
  let reply;
  try {
    reply = await fetch(path, body === undefined ? { headers: { 'X-CrashWatch-Token': token } } :
      { method: 'POST', headers: { 'X-CrashWatch-Token': token, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch { throw new Error('CrashWatch is not running on this Mac.'); }
  if (reply.status === 403) { location.reload(); throw new Error('Reloading...'); }
  const result = await reply.json();
  if (!reply.ok) throw new Error(result.error);
  return result;
}
function say(text) { $('status').textContent = text; clearTimeout(say.t); say.t = setTimeout(() => { $('status').textContent = ''; }, 6000); }
const plural = (n, word) => n.toLocaleString() + ' ' + word + (n === 1 ? '' : /(s|sh)$/.test(word) ? 'es' : 's');
const when = t => t ? new Date(t).toLocaleString([], { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : '';

let asked = 0;
async function load() {
  clearTimeout(timer);
  const turn = ++asked;
  if (route().solve) return loadList(route().solve, turn);
  if (route().tracking) return loadTracking(turn);
  let wait = 60000;
  try {
    const id = route().app, fresh = await api(id ? '/api/state?app=' + encodeURIComponent(id) : '/api/overview');
    if (turn !== asked) return; // a newer request is on its way
    data = fresh;
    if (id && data.state && data.state.id !== id) { history.replaceState(null, '', location.pathname); return load(); } // the app was removed
    if (view === 'report') draw();
    const s = data.state;
    if (data.cards) wait = data.cards.some(c => c.busy) || data.message && data.message.lines.some(l => l.busy) ? 800 : data.cards.some(c => !c.report && !c.error) ? 2500 : data.message && data.message.lines.some(l => live(l.solve)) ? 10000 : 60000;
    if (s && (s.busy || s.report && s.report.rows.length && !s.code || !s.report && !s.error || s.report && s.report.rows.some(r => r.reasonState === 'analyzing'))) wait = s.busy ? 600 : 2500;
    else if (s && route().crash && (live(s.solve) || s.off && s.off !== NO_CODE || (s.fixes || []).some(f => f.busy))) wait = 10000;
  } catch (e) { if (turn !== asked) return; say(e.message); }
  timer = setTimeout(load, wait);
}
async function act(label, path, body) {
  busy = label; draw(true);
  try { await api(path, body); } catch (e) { say(e.message); }
  busy = ''; drawn = ''; await load();
}

// Fetching runs in the background: the page shows what is loading and stays usable.
async function fetchNow(path, body, change) {
  asked++; clearTimeout(timer);
  Object.assign(data.state, { busy: true }, change); draw();
  try { await api(path, body); } catch (e) { say(e.message); }
  await load();
}
const chooseVersion = v => { closeCrash(); showAll = false; fetchNow('/api/version', { app: data.state.id, choice: v, period: data.state.period }, { choice: v, report: null, error: null }); };
const choosePeriod = period => { closeCrash(); showAll = false; fetchNow('/api/period', { app: data.state.id, period }, { period, report: null, error: null }); };
// The dashboard shows only the name of a run's state, so a new step does not rebuild it under the user's hands.
const seen = () => data && data.message ? { ...data, message: { ...data.message, lines: data.message.lines.map(l => ({ ...l, solve: l.solve && [live(l.solve), runName(l.solve)] })) } } : data;
function draw(force) {
  const key = JSON.stringify([seen(), filter, selected(), busy, query, sort, showAll, at, records, waiting, asking, problem, change, [...opened], shown]);
  if (!force && key === drawn) return;
  drawn = key;
  const focus = document.activeElement && document.activeElement.id;
  drawBar();
  if (!data.apps.length) return showSetup();
  const box = (['search', 'find', 'message'].includes(focus) || /^fix-text-/.test(focus)) && $(focus), range = box && [box.selectionStart, box.selectionEnd, box.selectionDirection];
  const top = scrollY, side = ['code', 'trace', 'message'].map(id => $(id) && [id, $(id).scrollLeft, $(id).scrollTop]);
  document.body.className = '';
  main.replaceChildren(...(data.solving ? solvePage() : data.tracking ? trackingPage() : data.state ? report() : dashboard()));
  paintTicks();
  if (focus && $(focus)) $(focus).focus({ preventScroll: true });
  if (range && $(focus)) $(focus).setSelectionRange(...range);
  // Last, because selecting text can scroll.
  scrollTo(0, top);
  for (const [id, x, y] of side.filter(Boolean)) if ($(id)) $(id).scrollTo(x, y);
}
function drawBar() {
  const s = data && data.state, kids = [el('h1', {}, 'CrashWatch')], cards = view === 'report' && data && data.cards;
  if (data && data.apps.length) {
    const still = s ? s.still : data.still;
    const tab = (id, on, go, ...text) => el('button', { id, 'aria-current': on && 'page', onclick: go }, text);
    kids.push(el('nav', { cls: 'nav', 'aria-label': 'Pages' }, tab('home', cards, () => goTo(''), 'Dashboard'),
      tab('tracking-link', view === 'report' && data.tracking, () => goTo('tracking'), 'Tracking', still > 0 && el('span', { cls: 'count', title: plural(still, 'solved crash') + ' still happening' }, String(still))),
      tab('nav', view === 'setup', showSetup, 'Setup')));
  }
  if (s && view === 'report') {
    kids.push(data.apps.length < 2 ? el('strong', {}, data.apps[0].name) : pick('app', 'App', data.apps.map(a => [a.id, a.name + (a.platform === 'ios' ? ' (iOS)' : '')]), s.id, v => { showAll = false; location.hash = 'app/' + v; }));
    kids.push(versionMenu('version', 'Version', s, chooseVersion), pick('period', 'Time period', PERIODS, s.period || '7d', choosePeriod));
    const working = busy || s.busy;
    kids.push(el('span', { cls: 'updated', role: 'status' }, working ? 'Getting ' + choiceName(s) + ' from Firebase...' : s.report ? 'Updated ' + when(s.report.fetchedAt) : ''));
    kids.push(el('button', { id: 'refresh', disabled: !!working, onclick: () => fetchNow('/api/refresh', { app: s.id, wait: false, period: s.period }) }, working ? 'Refreshing...' : 'Refresh'));
  }
  if (cards && cards.length) {
    const working = cards.some(c => c.busy), last = cards.map(c => c.report ? c.report.fetchedAt : '').sort()[0];
    kids.push(el('span', { cls: 'updated', role: 'status' }, working ? 'Getting the latest numbers from Firebase...' : last ? 'Updated ' + when(last) : ''),
      el('button', { id: 'refresh', disabled: working, onclick: refreshAll }, working ? 'Refreshing...' : 'Refresh all'));
  }
  bar.replaceChildren(...kids);
  $('loading').hidden = !(view === 'report' && (s && (s.busy || busy) || cards && cards.some(c => c.busy) || data && data.list && data.list.busy));
}
function versionMenu(id, label, s, change) {
  const list = s.versions || [], used = s.report && s.report.version || s.version;
  const options = [s.main === 'busiest' && ['busiest', 'Most used' + (s.choice === 'busiest' && used ? ': ' + used : ' version')], ['latest', 'Latest release' + (list[0] ? ': ' + list[0] : '')], ['all', 'All versions'], ...list.slice(1).map(v => [v, v])].filter(Boolean);
  if (!options.some(o => o[0] === s.choice)) options.push([s.choice, s.choice]);
  return pick(id, label, options, s.choice, change);
}
const choiceName = s => s.choice === 'all' ? 'all versions' : s.choice === 'latest' ? 'the latest release' : s.choice === 'busiest' ? 'the most used version' : 'version ' + s.choice;
function pick(id, label, options, value, change) {
  const s = el('select', { id, 'aria-label': label, disabled: !!busy, onchange: e => change(e.target.value) }, options.map(([v, t]) => el('option', { value: v }, t)));
  s.value = value;
  return s;
}

// ---------- report ----------
const FILTERS = [['all', 'All', () => true], ['own', 'App code', r => r.kind === 'own'], ['library', 'Library', r => r.kind === 'library'],
  ['system', 'System', r => r.kind === 'system'], ['new', 'New today', r => r.isNew]];
function report() {
  const s = data.state, r = s.report, app = data.apps.find(a => a.id === s.id), top = [];
  if (s.error && !s.busy) top.push(el('div', { cls: 'notice bad' }, el('p', {}, el('strong', {}, s.error.text)),
    el('p', {}, r ? 'This is the last good report, from ' + when(r.fetchedAt) + '. It may be out of date.' : 'There is no report yet.'),
    ['signin', 'access', 'api_off'].includes(s.error.kind) && el('p', {}, el('button', { id: 'fix-setup', onclick: showSetup }, 'Open Setup'))));
  if (!r) return [el('div', { cls: 'page top' }, top.length > 0 && el('h2', {}, app.name), top, (s.busy || !s.error) && skeleton(s))];
  for (const n of r.notices) top.push(el('div', { cls: 'notice' }, n.text));
  if (s.latestError) top.push(el('div', { cls: 'notice bad' }, 'The latest release could not be checked. ' + s.latestError.text));
  if (s.latestNew) top.push(el('div', { cls: 'notice' }, 'The latest release has ' + plural(s.latestNew, 'new crash') + ' today. Choose Latest release to see it.'));
  if (s.code && (s.code.error || s.code.stale)) top.push(el('div', { cls: 'notice' }, codeLine(s.code)));
  const here = total(r).crashes, others = r.version && r.allVersions ? r.allVersions.crashes - here : 0;
  if (others > 0 && !selected()) top.push(el('div', { cls: 'notice others' }, el('p', {}, el('strong', {}, 'This page shows only version ' + r.version + '. '), 'Other versions had ' + plural(others, 'crash') + ' in the ' + span(r) + '.'), el('button', { id: 'show-all', onclick: () => chooseVersion('all') }, 'Show all versions')));
  const clean = !r.rows.length && !r.notices.some(n => n.kind === 'wrong_app') && !s.error;
  const x = r.rows.find(i => i.id === selected());
  if (selected() && !x) top.push(el('div', { cls: 'notice' }, 'This crash is not in the version and time period chosen here. Choose another one above.'));
  if (x) return [el('div', { cls: 'page top' }, top, crashPage(x, s))];
  return [el('div', { cls: 'page top' }, top, el('div', { cls: 'cards' }, stability(r), crashes(r), overview(r, s)), r.rows.length ? issues(r) : clean && el('p', { cls: 'card clean' }, r.version ? 'Version ' + r.version + ' had no crashes in the ' + span(r) + '.' : 'No crashes in the ' + span(r) + '.'))];
}

const block = cls => el('div', { cls: 'block ' + cls });
const skeleton = s => el('div', { cls: 'skeleton', 'aria-label': 'Loading ' + choiceName(s) }, el('div', { cls: 'cards' }, [0, 1, 2].map(() => el('div', { cls: 'card' }, block('short'), block('big'), block('tall')))),
  el('div', { cls: 'card' }, block('short'), [0, 1, 2, 3].map(() => block('line-row'))));

// ---------- charts ----------
const span = r => PERIODS.find(p => p[0] === (r.period || '7d'))[1].toLowerCase();
const total = r => r.totals.find(t => t.key === (r.period || '7d'));
const dayName = d => new Date(d + 'T00:00:00Z').toLocaleDateString([], { month: 'short', day: 'numeric', timeZone: 'UTC' });
const percent = v => v === null || v === undefined ? 'No data' : v.toFixed(2) + '%';
// One series over the last days, as bars or as a line. Hovering a day shows its exact number.
function chart(kind, dates, values, low, high, tick, tell) {
  const y = v => (v - low) / (high - low) * 100, x = i => (i + .5) / values.length * 100, has = values.map((v, i) => [i, v]).filter(p => typeof p[1] === 'number');
  return el('div', { cls: 'chart', role: 'img', 'aria-label': values.map((v, i) => dates[i].full + ': ' + tell(v)).join(', ') },
    el('div', { cls: 'plot' }, [low, (low + high) / 2, high].map(v => el('div', { cls: 'grid', css: { bottom: y(v) + '%' } }, el('span', {}, tick(v)))),
      kind === 'line' && el('svg', { viewBox: '0 0 100 100', preserveAspectRatio: 'none' }, el('polyline', { points: has.map(([i, v]) => x(i) + ',' + (100 - y(v))).join(' ') })),
      el('div', { cls: 'days' }, values.map((v, i) => el('div', { cls: 'day' }, typeof v === 'number' && (kind === 'line' ? el('i', { cls: 'dot', css: { bottom: y(v) + '%' } }) : v > 0 && el('i', { cls: 'column', css: { height: y(v) + '%' } })),
        el('span', { cls: 'tip' }, el('b', {}, tell(v)), dates[i].full))))),
    el('div', { cls: 'dates' + (dates.length > 10 ? ' many' : '') }, dates.map(d => el('span', {}, d.name))));
}
function bars(dates, values) {
  let high = 2;
  while (high < Math.max(...values)) high = String(high)[0] === '2' ? high * 2 : String(high)[0] === '4' ? high * 2.5 : high * 2;
  return chart('bar', dates, values, 0, high, v => v.toLocaleString(), v => plural(v, 'crash'));
}
const spark = values => { const high = Math.max(1, ...values); return el('div', { cls: 'spark', role: 'img', 'aria-label': 'Crashes over time: ' + values.join(', ') }, values.map(v => el('i', { cls: v ? '' : 'zero', css: { height: v ? Math.max(12, v / high * 100) + '%' : '2px' } }))); };

// ---------- dashboard ----------
const signed = (n, text) => (n > 0 ? '+' : '-') + text(Math.abs(n));
// `worse` is 1 when a higher number is bad and -1 when it is good.
function stat(label, value, now, before, text, worse) {
  const d = typeof now === 'number' && typeof before === 'number' ? now - before : 0, shown = d && signed(d, text), real = !!d && /[1-9]/.test(shown);
  return el('div', { cls: 'stat' }, el('span', { cls: 'soft' }, label), el('div', {}, el('b', {}, value), real && el('span', { cls: d * worse > 0 ? 'bad' : 'good', title: 'Compared with the period before' }, shown)));
}
const card = (title, cls, ...kids) => el('section', { cls: 'card ' + cls }, title && el('h2', {}, title), kids);
// A bar covers three hours, one day or a few days, so each one has a short name and a full one.
const dates = r => (r.daily || []).map(d => {
  if (r.period === '24h') { const t = v => new Date(v).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); return { name: t(d.from), full: t(d.from) + ' to ' + t(d.to) }; }
  const last = d.to && dayName(new Date(Date.parse(d.to) - 1).toISOString().slice(0, 10)), name = dayName(d.date);
  return { name, full: last && last !== name ? name + ' to ' + last : name };
});
function stability(r) {
  const w = total(r), p = w.previous || {}, daily = r.daily || [], values = daily.map(d => d.crashFreeUsers), lowest = Math.min(100, ...values.filter(v => typeof v === 'number'));
  const low = [99, 98, 95, 90, 80, 50, 0].find(v => v <= lowest), pt = v => v.toFixed(2) + '%';
  return card('Stability, ' + span(r), '', el('div', { cls: 'stats' }, stat('Crash-free users', percent(w.crashFreeUsers), w.crashFreeUsers, p.crashFreeUsers, pt, -1), typeof w.crashFreeSessions === 'number' && stat('Crash-free sessions', percent(w.crashFreeSessions), w.crashFreeSessions, p.crashFreeSessions, pt, -1)),
    daily.length > 0 && chart('line', dates(r), values, low, 100, v => v + '%', v => percent(v) + (typeof v === 'number' ? ' crash-free' : '')));
}
function crashes(r) {
  const w = total(r), p = w.previous || {}, n = v => v.toLocaleString();
  return card('Crashes, ' + span(r), '', el('div', { cls: 'stats' }, stat('Crashes', n(w.crashes), w.crashes, p.crashes, n, 1), stat('Affected users', n(w.users), w.users, p.users, n, 1)),
    r.daily ? bars(dates(r), r.daily.map(d => d.crashes)) : el('p', { cls: 'soft' }, 'Press Refresh to load the daily charts.'));
}
const periods = totals => el('table', { cls: 'periods' }, el('thead', {}, el('tr', {}, ['Period', 'Crashes', 'Users', 'Crash-free'].map(t => el('th', { scope: 'col', title: t === 'Users' && 'Counted once for each phone model, like the Firebase console' }, t)))),
  el('tbody', {}, totals.map(t => el('tr', {}, el('th', { scope: 'row' }, t.label), el('td', {}, t.crashes.toLocaleString()), el('td', {}, t.users.toLocaleString()), el('td', {}, percent(t.crashFreeUsers))))));
const lookAt = count => [el('h3', {}, 'Crashes to look at'), el('div', { cls: 'levels' }, LEVELS.map(([level]) => el('div', {}, el('b', {}, String(count(level))), pill(level))))];
function overview(r, s) {
  return card('Overview', '', periods(r.totals), r.rows.length > 0 && lookAt(level => r.rows.filter(x => x.priority === level).length),
    s.code && !s.code.error && el('p', { cls: 'soft from' }, codeLine(s.code)));
}
// Every app on one page, the ones with the most urgent crashes first.
let order = null; // kept while the dashboard is open, so cards do not jump when a version changes
function dashboard() {
  const weight = c => { const l = c.report ? c.report.levels : {}; return [l.HIGH || 0, l.MEDIUM || 0, l.LOW || 0]; };
  if (!order || order.length !== data.cards.length || data.cards.some(c => !order.includes(c.id)))
    order = [...data.cards].sort((a, b) => { const x = weight(a), y = weight(b); return y[0] - x[0] || y[1] - x[1] || y[2] - x[2]; }).map(c => c.id);
  const cards = order.map(id => data.cards.find(c => c.id === id));
  return [el('div', { cls: 'page top' }, el('h2', {}, 'Dashboard'), el('div', { cls: 'apps' }, cards.map(appCard)), data.message && data.message.lines.length > 0 && messageBox(data.message))];
}
function appCard(c) {
  const app = data.apps.find(a => a.id === c.id), r = c.report, others = r && r.version && r.allVersions ? r.allVersions.crashes - r.totals.find(t => t.key === '7d').crashes : 0;
  return el('section', { cls: 'card app', 'aria-label': app.name }, el('header', {}, el('h2', {}, el('a', { id: 'app-' + c.id, href: '#app/' + c.id }, app.name)), r && r.new > 0 && el('span', { cls: 'new' }, r.new + ' new today')),
    el('div', { cls: 'which-version' }, el('span', { cls: 'soft' }, app.platform === 'ios' ? 'iOS' : 'Android'), versionMenu('v-' + c.id, 'Version of ' + app.name, c, v => chooseOnCard(c, v)), c.busy && el('span', { cls: 'soft' }, 'Loading...')),
    c.error && !c.busy && el('p', { cls: 'bad' }, c.error.text + (r ? ' These numbers are from ' + when(r.fetchedAt) + '.' : '')),
    r ? [periods(r.totals), lookAt(level => r.levels[level]), others > 0 && el('p', { cls: 'soft from' }, 'Other versions had ' + plural(others, 'more crash') + ' in the last 7 days.')] : (c.busy || !c.error) && [block('short'), block('tall')],
    c.code && el('p', { cls: 'soft from' }, codeLine(c.code)));
}
// The daily message for the manager. `typed` is the text on the screen after the user changed it,
// so a reload of the numbers never replaces what they are writing.
let typed = null, typedDay = '', saving = 0;
const IMPACT = { HIGH: ['pill HIGH', 'High'], MEDIUM: ['pill MEDIUM', 'Medium'], LOW: ['pill LOW', 'Low'], OK: ['good', 'No problem'], NONE: ['good', 'No crashes'], UNKNOWN: ['maybe', 'Check it'] };
function messageBox(m) {
  if (typedDay !== m.date) { typed = null; typedDay = m.date; }
  const text = typed === null ? m.text : typed, working = m.lines.some(l => l.busy), edited = m.edited || typed !== null, old = m.lines.filter(l => l.stale && !l.busy);
  const reset = el('button', { id: 'message-reset', hidden: !edited, onclick: async () => { clearTimeout(saving); typed = null; await keepText(null); drawn = ''; await load(); } }, 'Undo my changes');
  return el('section', { cls: 'card message', 'aria-label': 'App Crash Status' }, el('header', {}, el('h2', {}, 'App Crash Status'), reset,
    pick('message-period', 'Period of the message', PERIODS, m.period, messagePeriod),
    el('button', { id: 'message-copy', cls: 'primary', disabled: working, onclick: copyMessage }, working ? 'Getting numbers...' : 'Copy message')),
    old.length > 0 && el('p', { cls: 'bad' }, 'No numbers from today for ' + old.map(l => l.title).join(', ') + '. Press Refresh all before you send this.'),
    m.changed && el('p', { cls: 'maybe' }, 'The numbers changed after you edited the text. Press Undo my changes to get the new ones.'),
    el('div', { cls: 'two' }, el('textarea', { id: 'message', 'aria-label': 'Message for your manager', spellcheck: 'false', rows: Math.max(14, m.auto.split('\n').length + 2), value: text, oninput: e => {
      typed = e.target.value; reset.hidden = false; clearTimeout(saving); saving = setTimeout(() => keepText(typed), 500); } }),
      el('div', {}, el('table', {}, el('thead', {}, el('tr', {}, ['App', 'Version', 'Impact', 'Why', 'Action'].map(t => el('th', { scope: 'col', cls: t === 'Action' && 'c-action' }, t)))),
        el('tbody', {}, m.lines.map(l => el('tr', {}, el('th', { scope: 'row' }, l.title), el('td', {}, versionMenu('m-' + l.id, 'Version of ' + l.title + ' in the message', { ...l, main: l.platform === 'ios' ? 'busiest' : 'latest' }, v => messageVersion(l, v))),
          el('td', {}, !l.busy && l.impact && el('span', { cls: IMPACT[l.impact][0] }, IMPACT[l.impact][1])), el('td', { cls: 'soft' }, l.busy ? 'Loading...' : l.stale && l.error ? l.error.text : l.why), el('td', { cls: 'c-action' }, action(l)))))),
        el('p', { cls: 'soft from' }, 'You can edit the text before copying. Crashes in a copied message count as old from the next day.'))));
}
async function keepText(text) { try { await api('/api/message/text', { text, base: data.message ? data.message.auto : '' }); } catch (e) { say(e.message); } }
const PERIODS = [['24h', 'Last 24 hours'], ['7d', 'Last 7 days'], ['30d', 'Last 30 days'], ['90d', 'Last 90 days']];
async function messagePeriod(period) {
  asked++; clearTimeout(timer);
  data.message.period = period; for (const l of data.message.lines) l.busy = true;
  draw();
  try { await api('/api/message/period', { period }); } catch (e) { say(e.message); }
  await load();
}
async function messageVersion(l, choice) {
  asked++; clearTimeout(timer);
  Object.assign(l, { choice, busy: true }); draw();
  try { await api('/api/message/version', { app: l.id, choice }); } catch (e) { say(e.message); }
  await load();
}
async function copyMessage() {
  const box = $('message'), shown = Object.fromEntries(data.message.lines.map(l => [l.id, l.ids]));
  let done = false;
  try { await navigator.clipboard.writeText(box.value); done = true; } catch { box.focus(); box.select(); done = document.execCommand('copy'); }
  if (!done) return say('The browser did not allow copying. The text is selected, so press Command-C.');
  try { await api('/api/message/copied', { shown }); say('Copied. Paste it to your manager.'); } catch (e) { say('Copied, but CrashWatch could not save that. ' + e.message); }
}
async function chooseOnCard(c, v) {
  asked++; clearTimeout(timer);
  Object.assign(c, { choice: v, busy: true, report: null, error: null }); draw();
  try { await api('/api/version', { app: c.id, choice: v }); } catch (e) { say(e.message); }
  await load();
}
async function refreshAll() {
  order = null;
  asked++; clearTimeout(timer);
  for (const c of data.cards) c.busy = true;
  draw();
  for (const x of await Promise.allSettled(data.cards.map(c => api('/api/refresh', { app: c.id, wait: false })))) if (x.reason) say(x.reason.message);
  try { await api('/api/message/refresh', {}); } catch (e) { say(e.message); }
  await load();
}
const LEVELS = [['HIGH', 'High'], ['MEDIUM', 'Medium'], ['LOW', 'Low']];
const pill = level => el('span', { cls: 'pill ' + level }, LEVELS.find(l => l[0] === level)[1]);
const SORTS = { crashes: x => x.crashes, users: x => x.users, latest: x => Date.parse(x.time) || 0 };
const ordered = r => {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean), text = x => [x.place, x.title, x.subtitle, x.label, x.device, x.reason ? x.reason.what : ''].join(' ').toLowerCase();
  const rows = r.rows.filter(FILTERS.find(f => f[0] === filter)[2]).filter(x => { const t = text(x); return words.every(w => t.includes(w)); });
  return SORTS[sort] ? [...rows].sort((a, b) => SORTS[sort](b) - SORTS[sort](a)) : rows;
};
function issues(r) {
  const rows = ordered(r), shown = showAll ? rows : rows.slice(0, PAGE);
  const head = (id, label, cls) => el('th', { scope: 'col', cls, 'aria-sort': sort === id && 'descending' }, el('button', { id: 's-' + id, title: id === 'priority' ? 'Sort by priority' : 'Sort by ' + label.toLowerCase(), onclick: () => { sort = id; draw(); } }, label));
  return el('section', { cls: 'card issues', 'aria-label': 'Crash list' }, el('div', { cls: 'tools' }, el('h2', {}, 'Crash list'),
    el('div', { cls: 'chips' }, FILTERS.map(([id, label, test]) => el('button', { id: 'f-' + id, 'aria-pressed': String(filter === id), onclick: () => { filter = id; showAll = false; draw(); } }, label, el('span', {}, String(r.rows.filter(test).length))))),
    el('input', { id: 'search', type: 'search', placeholder: 'Search by screen, error or device', 'aria-label': 'Search crashes', value: query, oninput: e => { query = e.target.value; showAll = false; draw(); } })),
  rows.length ? el('table', {}, el('thead', {}, el('tr', {}, head('priority', 'Priority', 'c-level'), el('th', { scope: 'col' }, 'Crash'), el('th', { scope: 'col', cls: 'c-from' }, 'Where'), el('th', { scope: 'col', cls: 'c-version' }, 'Versions'),
    el('th', { scope: 'col', cls: 'c-trend' }, PERIODS.find(p => p[0] === (r.period || '7d'))[1]), head('latest', 'Latest', 'c-latest'), head('crashes', 'Crashes', 'c-n'), head('users', 'Users', 'c-n c-users'))), el('tbody', { onkeydown: arrows }, shown.map(row))) : el('p', { cls: 'none' }, 'No crashes match.'),
  shown.length < rows.length && el('button', { id: 'more', onclick: () => { showAll = true; draw(); } }, 'Show all ' + rows.length));
}
function arrows(e) {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  const all = [...document.querySelectorAll('.row')], next = all[all.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1)];
  if (next) { e.preventDefault(); next.focus(); }
}
function codeLine(c) {
  if (!c) return '';
  if (c.none) return 'Added without its code, so crashes have no explanation.';
  if (c.error) return c.error;
  return 'Code: ' + c.branch + (c.version.name ? ', version ' + c.version.name : '') + (c.stale ? '. The latest code could not be downloaded, so this copy is from ' + when(c.date) : '') + '.';
}
// `name` in Claude's text becomes a code span; everything is still added as plain text.
const rich = t => t.split(/`([^`]+)`/).map((part, i) => i % 2 ? el('span', { cls: 'name' }, part) : part);
const indent = lines => Math.min(...lines.filter(l => l.trim()).map(l => l.length - l.trimStart().length), 99);
const short = place => place.replace(/\.(java|kt|swift|mm?)(?=:\d+$)/, '');
const lastPart = v => v.replace(/ \(.*/, '');
// Firebase tells where a crash was seen first and last, and the first one can be the newer version.
const versions = x => x.firstVersion && x.lastVersion && lastPart(x.firstVersion) !== lastPart(x.lastVersion) ? [x.firstVersion, x.lastVersion].map(lastPart).sort((a, b) => a.localeCompare(b, 'en', { numeric: true })).join(' to ') : lastPart(x.lastVersion || x.firstVersion || x.version || '');
const errorName = x => (x.subtitle.split(' - ')[0].split('.').pop() || x.title).trim();
function row(x) {
  const state = x.reason ? x.reason.what.replace(/`/g, '') : x.reasonState === 'analyzing' ? 'Analyzing...' : errorName(x);
  return el('tr', { onclick: () => open(x.id) }, el('td', { cls: 'c-level' }, pill(x.priority)),
    el('td', { cls: 'c-crash' }, el('button', { cls: 'row', id: 'r-' + x.id }, short(x.place)), x.isNew && el('span', { cls: 'new' }, 'New'), el('p', { title: state }, state)),
    el('td', { cls: 'c-from' }, x.label), el('td', { cls: 'c-version' }, versions(x)), el('td', { cls: 'c-trend' }, x.days && spark(x.days)), el('td', { cls: 'c-latest' }, when(x.time)),
    el('td', { cls: 'c-n' }, x.crashes.toLocaleString()), el('td', { cls: 'c-n c-users' }, x.users.toLocaleString()));
}

// ---------- solve ----------
const MOST = 5, NO_CODE = 'Add this app\'s code folder in Setup.';
const RUN = { solving: ['', 'Solving'], question: ['maybe', 'Needs an answer'], paused: ['maybe', 'Paused'], ready: ['good', 'Ready to test'], approved: ['good', 'Fixed'],
  unchanged: ['', 'No code changed'], stopped: ['', 'Stopped'], failed: ['bad', 'Failed'] };
const RESULT = { proven: ['good', 'Fixed and proven'], simple: ['good', 'Fixed, QA skipped (simple check)'], not_proven: ['maybe', 'Fixed, not proven'], already_fixed: ['good', 'Already fixed on master'], not_fixed: ['bad', 'Not fixed'] };
const KIND = { own: 'App code', library: 'Library', system: 'System' };
const live = run => !!run && ['solving', 'question', 'paused', 'ready'].includes(run.state);
// Without its results, nobody knows whether a finished run fixed anything.
const runName = run => !run ? '' : run.state === 'approved' && run.text !== 'Fixed' ? 'Finished' : (RUN[run.state] || ['', run.state])[1];
const runColor = run => (RUN[run.state] || [''])[0];
// Ticks of each app, a start or stop that waits for its answer for each app, the run whose Stop asks "are you sure", and the last error.
const ticks = {}, waiting = {}, opened = new Set(); // the crashes whose reason is open in the list
let asking = '', problem = null, left = null;
const picked = () => data.list.rows.filter(x => !x.blocked && (ticks[data.solving] || []).includes(x.id)).map(x => x.id);

function action(l) {
  if (!l.count && !live(l.solve) && !l.fixes) return l.busy ? '' : '\u2013';
  return [el('button', { id: 'solve-' + l.id, 'aria-label': 'View crashes of ' + l.title, onclick: () => { location.hash = 'solve/' + l.id; } }, 'View crashes'),
    l.still > 0 && el('p', { cls: 'bad' }, l.still.toLocaleString() + ' still happening'),
    l.solve && el('p', { cls: runColor(l.solve) || 'soft' }, runName(l.solve))];
}
async function loadList(id, turn) {
  let base = data;
  try {
    if (!base || view !== 'report') base = await api('/api/overview'); // Setup may have changed the apps
    if (turn !== asked) return;
    if (!base.apps.some(a => a.id === id)) { history.replaceState(null, '', location.pathname); return load(); }
    const list = await api('/api/solve/list', { app: id });
    if (turn === asked) showList(id, list, base);
  } catch (e) {
    if (turn !== asked) return;
    if (!base) { say(e.message); timer = setTimeout(load, 10000); return; }
    const same = base.solving === id && base.list;
    if (same) say(e.message);
    else data = { apps: base.apps, ready: base.ready, limits: base.limits, still: base.still, solving: id, list: null, error: e.message };
    if (view === 'report') draw();
    if (same) reloadLater();
  }
}
function showList(id, list, base, quiet) {
  asked++; // an answer that is still on its way is older than this one
  const old = data && data.solving === id && data.list;
  data = { apps: base.apps, ready: base.ready, limits: base.limits, still: list.still, solving: id, list };
  if (!list.busy) ticks[id] = (ticks[id] || []).filter(i => list.rows.some(x => x.id === i && !x.blocked));
  if (view === 'report') draw();
  if (!quiet && old && list.solve && runName(old.solve) !== runName(list.solve)) say(list.title + ': ' + runName(list.solve));
  reloadLater();
}
const explaining = () => data.list.rows.some(x => x.reasonState === 'analyzing');
function reloadLater() {
  clearTimeout(timer);
  if (view === 'report' && !document.hidden && (data.list.busy || data.list.off || live(data.list.solve) || explaining())) timer = setTimeout(load, explaining() ? 3000 : 10000);
}
// Start or stop a run from the page of one crash or from Tracking. `on` is the crash that shows what went wrong.
async function sendFrom(app, on, what, body) {
  if (waiting[app]) return false;
  waiting[app] = what; problem = null;
  asked++; clearTimeout(timer);
  const from = location.hash;
  draw();
  let error = '';
  try { await api('/api/solve/' + what, { app, ...body }); } catch (e) { error = e.message; }
  delete waiting[app]; asking = '';
  if (location.hash !== from || view !== 'report') { if (error) say(error); if (view === 'report') load(); return false; }
  if (error) problem = { what, text: error, on };
  await load();
  return !error && location.hash === from && view === 'report';
}
async function send(what, body) {
  const app = data.solving;
  if (waiting[app]) return;
  waiting[app] = what; problem = null;
  asked++; clearTimeout(timer);
  draw();
  let list = null, error = '';
  try { list = await api('/api/solve/' + what, { app, ...body }); } catch (e) { error = e.message; }
  delete waiting[app];
  if (list) asking = '';
  if (list && what === 'start') ticks[app] = [];
  if (route().solve !== app || !data || data.solving !== app) return error && say(error);
  if (!list) { asking = ''; problem = { what, text: error }; if (view === 'report') draw(); return load(); }
  if (!list.rows) { // the app was removed in Setup, so there is no list to go back to
    asking = '';
    say('Stopped. This app is no longer added.');
    history.replaceState(null, '', location.pathname);
    return load();
  }
  showList(app, list, data, what === 'start');
  if (view !== 'report') return;
  scrollTo(0, 0);
  if ($('run')) $('run').focus({ preventScroll: true });
}
function solvePage() {
  const l = data.list, top = [];
  if (!l) return [el('div', { cls: 'page top' }, el('div', { cls: 'notice bad' }, el('p', {}, data.error), el('p', {}, el('button', { id: 'try-again', onclick: load }, 'Try again'))))];
  const period = (PERIODS.find(p => p[0] === l.period) || PERIODS[1])[1].toLowerCase();
  if (l.error && !l.busy) top.push(el('div', { cls: 'notice bad' }, el('p', {}, el('strong', {}, l.error.text)), l.rows.length > 0 && el('p', {}, 'This is the last good list. It may be out of date.')));
  return [el('div', { cls: 'page top' }, el('header', { cls: 'solve-title' }, el('h2', {}, l.title), el('p', { cls: 'soft' }, (l.version ? 'Version ' + l.version : 'All versions') + ', ' + period)),
    top, l.solve && runCard(l.solve, data.solving, { rows: l.rows, stop: () => send('stop', {}) }), l.rows.length ? solveList(l) : l.busy ? el('div', { cls: 'card', 'aria-label': 'Loading' }, block('short'), [0, 1, 2, 3].map(() => block('line-row')))
      : !l.error && el('p', { cls: 'card clean' }, l.version ? 'No open crashes in the ' + period + '.' : 'There are no numbers yet. Press Refresh all on the Dashboard.'))];
}
// ---------- solved crashes ----------
let change = null; // the solved crash whose version is being changed: { app, issue, text, error, wait }
const day = t => new Date(t).toLocaleDateString([], { day: 'numeric', month: 'short' });
const bare = v => v.split(' (')[0];
function fixState(f) {
  if (f.state === 'still') return ['bad', 'Still happening' + (f.after.seen.length ? ' in ' + f.after.seen.map(s => bare(s[0])).join(', ') : '')];
  if (f.state === 'gone') return ['good', 'Gone'];
  if (f.state === 'so_far') return ['going', f.done ? 'No crash in 90 days' : 'No crash so far'];
  if (f.state === 'waiting') return ['maybe', f.version ? 'Waiting for release of ' + bare(f.version) : f.unreadable ? 'Merged. Which version has this fix?' : 'Waiting for the next release'];
  return ['maybe', 'Merge the fix branch'];
}
function fixNotes(f) {
  const notes = f.state === 'still' && f.after.seen.length ? [f.after.seen.map(s => plural(s[1], 'crash') + ' in ' + bare(s[0])).join(', ') + '.'] : [], merged = f.mergedAt && 'Merged ' + day(f.mergedAt) + '.';
  if (f.by === 'hand') notes.push('Set by you: ' + f.version + '.', f.state === 'waiting' && !f.version.includes('(') ? 'If it is live already, type it as Firebase shows it, such as 171.0 (171).' : '');
  else if (f.noCode) notes.push('This app has no code folder, so CrashWatch cannot look for the fix. Press Change version when it is released.');
  else if (f.state === 'not_found') notes.push('The fix is on the branch ' + f.branch + ' and was not found in ' + f.branchName + ' yet. If it was copied by hand or squashed with other changes, press Change version.');
  else notes.push([merged, f.version && 'Version found automatically.'].filter(Boolean).join(' '));
  if (f.state === 'so_far' && !f.done && f.need) notes.push(f.after.all < f.need ? 'Gone is shown after ' + f.need.toLocaleString() + ' users without this crash.' : 'Enough users. Gone is shown after at least 7 days without this crash.');
  if (f.state === 'so_far' && !f.need) notes.push('There are no numbers from before the fix to compare with.');
  if (f.state === 'still' && f.by !== 'hand' && merged) notes.push('If this build was made before the merge on ' + day(f.mergedAt) + ', change the version.');
  return notes.filter(Boolean);
}
// ---------- tracking ----------
let shown = ''; // the solved crash whose row is open
const GROUPS = [['Still happening', 'bad', ['still']], ['No crash so far', '', ['so_far']], ['Waiting for you to merge or release', '', ['waiting', 'not_found']], ['Gone', 'good', ['gone']]];
const groupOf = f => GROUPS.findIndex(g => g[2].includes(f.state));
async function loadTracking(turn) {
  try {
    const fresh = await api('/api/tracking');
    if (turn === asked) showTracking(fresh);
  } catch (e) {
    if (turn !== asked) return;
    if (!data || data.tracking && !data.error) say(e.message);
    else { data = { apps: data.apps, ready: data.ready, limits: data.limits, still: data.state ? data.state.still : data.still, tracking: [], versions: {}, error: e.message }; if (view === 'report') draw(); }
    timer = setTimeout(load, 10000);
  }
}
function showTracking(fresh) {
  asked++; clearTimeout(timer); // an answer that is still on its way is older than this one
  data = { ...(data && { apps: data.apps, ready: data.ready, limits: data.limits }), ...fresh };
  if (view === 'report') draw();
  if (view === 'report' && !document.hidden) timer = setTimeout(load, data.tracking.some(f => f.busy) ? 3000 : 60000);
}
function trackingPage() {
  const all = data.tracking.map((f, i) => [f, i]).sort((a, b) => groupOf(a[0]) - groupOf(b[0]) || a[1] - b[1]).map(p => p[0]);
  return [el('div', { cls: 'page top' }, el('h2', {}, 'Tracking'), el('p', { cls: 'soft' }, 'Every crash you solved, and whether it is really gone for your users. Checked once a day.'),
    data.error ? el('div', { cls: 'notice bad' }, el('p', {}, data.error), el('p', {}, el('button', { id: 'try-again', onclick: load }, 'Try again')))
    : !all.length ? el('p', { cls: 'card clean' }, 'No solved crashes yet. Open a crash and press Solve this crash.')
    : [el('div', { cls: 'sum' }, GROUPS.map(([name, color], i) => { const n = all.filter(f => groupOf(f) === i).length; return el('div', { cls: 'card' + (n ? ' ' + color : '') }, el('b', {}, String(n)), el('span', {}, name)); })),
      el('section', { cls: 'card track-list', id: 'fixes', 'aria-label': 'Solved crashes' }, el('table', {}, el('thead', {}, el('tr', {}, ['Crash', 'App', 'Status', 'Before the fix', 'After the fix'].map(h => el('th', { scope: 'col' }, h)))), el('tbody', {}, all.map(trackRow))))])];
}
const count = v => (v || 0).toLocaleString();
const errorLine = f => (f.subtitle || '').split(' - ')[0].split('.').pop();
function trackRow(f) {
  const [color, text] = fixState(f), a = f.after, b = f.before, isOpen = shown === f.issue, flip = () => { shown = isOpen ? '' : f.issue; draw(); };
  const cell = (label, users, of) => el('td', { 'data-label': label }, users, el('small', {}, of));
  return [el('tr', { cls: 'track-row' + (isOpen ? ' on' : ''), onclick: flip }, el('td', {}, el('button', { id: 'track-' + f.issue, cls: 'row', 'aria-expanded': String(isOpen) }, short(f.place || f.title || 'Unknown place')), el('small', {}, errorLine(f))),
    el('td', {}, f.appName + (f.platform === 'ios' ? ' (iOS)' : '')),
    el('td', {}, el('span', { cls: 'st ' + color }, text), f.state === 'not_found' && el('small', {}, f.branch), f.state === 'gone' && f.liveAt && el('small', {}, 'since ' + bare(f.version) + ', ' + day(f.liveAt)),
      f.state === 'so_far' && !f.done && f.need > 0 && [el('div', { cls: 'track' }, el('i', { css: { width: Math.min(100, a.all / f.need * 100) + '%' } })), el('small', {}, count(a.all) + ' of about ' + count(f.need) + ' users needed')]),
    b ? cell('Before the fix', plural(b.users || 0, 'user'), 'of ' + count(b.all) + ' on ' + bare(b.version)) : el('td', { cls: 'soft', 'data-label': 'Before the fix' }, 'No numbers'),
    a ? cell('After the fix', plural(a.users || 0, 'user'), 'of ' + count(a.all) + ' on ' + bare(f.version) + ' and later') : el('td', { cls: 'soft', 'data-label': 'After the fix' }, 'Not released yet')),
  isOpen && el('tr', { cls: 'track-open' }, el('td', { colspan: '5' }, trackDetails(f)))];
}
function trackDetails(f) {
  const a = f.after, b = f.before, wait = waiting[f.app] === 'start', again = f.state === 'still', error = problem && problem.on === f.issue && problem.text;
  const part = (title, big, ...kids) => el('div', {}, el('h3', {}, title), big && el('p', { cls: 'much' }, big), kids);
  return [el('div', { cls: 'three' }, b && part('Before, version ' + bare(b.version), plural(b.crashes || 0, 'crash') + ', ' + plural(b.users || 0, 'user')),
    a && part('After, version ' + bare(f.version) + ' and later', plural(a.crashes || 0, 'crash') + ', ' + plural(a.users || 0, 'user')),
    part(again ? 'Where to look' : 'What is known', '', f.subtitle && el('p', { cls: 'error' }, f.subtitle), fixNotes(f).map(t => el('p', {}, t)), f.problem && el('p', { cls: 'bad' }, 'The last check failed. ' + f.problem),
      el('p', { cls: 'soft' }, f.busy ? 'Checking...' : f.checkedAt ? 'Checked ' + when(f.checkedAt) : 'Not checked yet'))),
  change && change.app === f.app && change.issue === f.issue ? fixForm(f) : el('div', { cls: 'actions' },
    again && el('button', { id: 'again-' + f.issue, cls: 'primary', disabled: wait || !!f.off, onclick: async () => { if (await sendFrom(f.app, f.issue, 'start', { issues: [f.issue], source: 'any' })) location.hash = 'solve/' + f.app; } }, wait ? 'Starting...' : 'Solve again'),
    /^https:\/\//.test(f.uri) && el('a', { cls: 'button', id: 'fix-open-' + f.issue, href: f.uri, target: '_blank', rel: 'noopener' }, 'Open in Firebase'),
    el('button', { id: 'fix-change-' + f.issue, onclick: () => { change = { app: f.app, issue: f.issue, text: '', error: '' }; draw(); $('fix-text-' + f.issue).focus(); } }, 'Change version')),
  error ? el('p', { cls: 'bad', role: 'alert' }, error) : again && f.off && el('p', { cls: 'soft' }, f.off)];
}
function fixForm(f) {
  const id = f.issue, mine = change, save = async version => {
    if (mine.wait) return;
    mine.wait = true; draw();
    let fresh = null;
    try { fresh = await api('/api/fix/version', { app: mine.app, issue: id, version }); } catch (e) { mine.error = e.message; }
    mine.wait = false;
    if (fresh && change === mine) change = null;
    if (!route().tracking || !data || !data.tracking) return;
    if (fresh) showTracking(fresh); else if (view === 'report') draw();
    const target = $((fresh ? 'fix-change-' : 'fix-text-') + id);
    if (target) target.focus();
  };
  return el('form', { cls: 'fix-form', onsubmit: e => { e.preventDefault(); if (mine.text.trim()) save(mine.text); } },
    el('label', { for: 'fix-text-' + id }, 'First version that has this fix'),
    el('div', { cls: 'actions' }, el('input', { id: 'fix-text-' + id, list: 'fix-versions', value: mine.text, placeholder: 'For example 171.0', autocomplete: 'off', maxlength: '40', oninput: e => { mine.text = e.target.value; } }),
      el('datalist', { id: 'fix-versions' }, ((data.versions || {})[f.app] || []).map(v => el('option', { value: v }))),
      el('button', { id: 'fix-save-' + id, cls: 'primary', disabled: !!mine.wait }, mine.wait ? 'Saving...' : 'Save'),
      f.by === 'hand' && el('button', { type: 'button', id: 'fix-auto-' + id, disabled: !!mine.wait, onclick: () => save('') }, 'Find it automatically'),
      el('button', { type: 'button', id: 'fix-cancel-' + id, onclick: () => { change = null; draw(); $('fix-change-' + id).focus(); } }, 'Cancel')),
    mine.error && el('p', { cls: 'bad', role: 'alert' }, mine.error));
}
const STAGES = [['Find the cause', ['ticket-fetcher', 'create-workspace', 'find-cause']], ['Fix it', ['fix-crash']], ['Review', ['crash-review', 'review-fix', 'needs-qa']], ['Test, if needed', ['crash-qa', 'qa-fix']], ['Report', ['report']]];
function stages(run) {
  const now = Math.max(0, STAGES.findIndex(s => s[1].includes(run.step)));
  return el('ol', { cls: 'stages' }, STAGES.map(([name], i) => el('li', { cls: i < now ? 'done' : i === now ? 'now' : '', 'aria-current': i === now && 'step' }, name)));
}
function resultText(found) {
  return [el('span', { cls: (RESULT[found.result] || [''])[0] }, (RESULT[found.result] || ['', 'Finished'])[1]), [found.cause, found.note].filter(Boolean).map(t => el('span', {}, t)),
    found.logs && found.logs.length > 0 && [el('span', { cls: 'soft' }, 'Log lines to add:'), el('pre', { tabindex: '0', 'aria-label': 'Log lines to add' }, found.logs.join('\n'))]];
}
// `rows` are the crashes of the list that shows it. The page of one crash gives `more` instead.
function runCard(run, app, { rows, more, stop }) {
  const name = runName(run), going = live(run), stopping = waiting[app] === 'stop' || run.text === 'Stopping', sure = going && asking === run.branch;
  // The heading says the first words already.
  const line = run.text !== name ? run.text.startsWith(name + '. ') ? run.text.slice(name.length + 2) : run.text : run.state === 'question' ? 'Open yok to answer it.' : '';
  const away = rows ? (run.results || []).filter(r => !rows.some(x => x.id === r.issue)).length : 0;
  const ask = (on, focus) => { asking = on; draw(); $(focus).focus(); };
  return el('section', { cls: 'card run', id: 'run', tabindex: '-1', 'aria-label': 'Solve run' }, el('header', {}, el('h2', { cls: runColor(run) }, name),
    /^https?:\/\//.test(run.url) && el('a', { cls: 'button', id: 'run-open', href: run.url, target: '_blank', rel: 'noopener' }, 'Open in yok'),
    going && !stopping && !sure && el('button', { id: 'run-stop', onclick: () => ask(run.branch, 'run-keep') }, 'Stop')),
  line && el('p', {}, line),
  !rows && going && run.state !== 'ready' && [stages(run), el('p', { cls: 'soft' }, 'You can leave this page. The result appears here and in Tracking.')],
  run.state === 'ready' && [el('p', {}, 'Build the app from this folder and test it by hand. Approve it in yok, or send the issues there.'), el('p', {}, el('strong', {}, 'Do not push this branch.')), el('dl', {}, el('dt', {}, 'Folder'), el('dd', { cls: 'mono' }, run.folder), el('dt', {}, 'Branch'), el('dd', { cls: 'mono' }, run.branch))],
  run.state === 'approved' && name === 'Fixed' && [el('p', {}, 'Make your build from this branch and test it. The report and the QA video are in yok.'), el('dl', {}, el('dt', {}, 'Branch'), el('dd', { cls: 'mono' }, run.branch), el('dt', {}, 'Folder'), el('dd', { cls: 'mono' }, run.folder))],
  away > 0 && el('p', { cls: 'soft' }, plural(away, 'crash') + ' from this run ' + (away === 1 ? 'is' : 'are') + ' not in this list.'),
  more,
  sure && !stopping && el('div', { cls: 'actions', role: 'group', 'aria-label': 'Stop this run?' }, el('strong', {}, 'Stop this run?'), el('button', { id: 'run-yes', onclick: stop }, 'Yes, stop'), el('button', { id: 'run-keep', onclick: () => ask('', 'run-stop') }, 'No')),
  problem && problem.what === 'stop' && el('p', { cls: 'bad', role: 'alert' }, problem.text));
}
function solveList(l) {
  const head = (text, cls) => el('th', { scope: 'col', cls }, text);
  return el('section', { cls: 'card issues solve-list', 'aria-label': 'Crashes' }, el('table', {}, el('thead', {}, el('tr', {}, el('th', { scope: 'col', cls: 'c-tick', 'aria-label': 'Tick' }), head('Crash'), head('Where', 'c-from'), head('Impact', 'c-level'), head('Crashes', 'c-n'), head('Users', 'c-n c-users'))),
    el('tbody', {}, l.rows.map(x => solveRow(x, l.solve)))),
  el('div', { cls: 'solve-bar' }, el('div', {}, el('p', { id: 'solve-note', role: 'status' }), el('p', { id: 'solve-local', cls: 'soft' }, 'The fix is pushed to its own crash-fix branch. Master is never changed.')),
    el('button', { id: 'solve', cls: 'primary', 'aria-describedby': 'solve-note', onclick: () => { const issues = picked(); if (issues.length) send('start', { issues }); } })));
}
function solveRow(x, run) {
  const place = short(x.place || 'Unknown place'), error = x.subtitle || x.title || '', n = v => (v || 0).toLocaleString(), found = run && (run.results || []).find(r => r.issue === x.id);
  const unit = (v, word) => [n(v), el('span', { cls: 'unit' }, plural(v || 0, word).replace(/^\S+/, ''))];
  return el('tr', {}, el('td', { cls: 'c-tick' }, el('label', {}, el('input', { type: 'checkbox', id: 'tick-' + x.id, 'data-id': x.id, 'data-blocked': !!x.blocked, 'aria-label': [place, error].filter(Boolean).join(', '), onchange: tick }))),
    el('td', { cls: 'c-crash' }, el('a', { cls: 'row', id: 'o-' + x.id, href: '#app/' + data.solving + '/crash/' + x.id }, place), x.new && el('span', { cls: 'new' }, 'New'), el('p', { title: error }, error),
      x.blocked && el('p', { cls: 'why' }, x.blocked),
      x.origin === 'debug' && el('p', { cls: 'soft' }, 'From a debug build'),
      whyRow(x),
      found && RESULT[found.result] ? el('div', { cls: 'result' }, resultText(found))
        : live(run) && (run.issues || []).includes(x.id) && el('p', { cls: 'why' }, 'In this run')),
    el('td', { cls: 'c-from' }, x.label || KIND[x.kind] || ''), el('td', { cls: 'c-level' }, LEVELS.some(v => v[0] === x.priority) && pill(x.priority)), el('td', { cls: 'c-n' }, unit(x.crashes, 'crash')), el('td', { cls: 'c-n c-users' }, unit(x.users, 'user')));
}
function whyRow(x) {
  const isOpen = opened.has(x.id), app = data.solving;
  const explain = async again => {
    try {
      const list = await api('/api/solve/explain', { app, issue: x.id, again });
      if (route().solve === app && data.solving === app) showList(app, list, data);
    } catch (e) { say(e.message); }
  };
  return [el('button', { cls: 'why-toggle', id: 'why-' + x.id, 'aria-expanded': String(isOpen), onclick: () => { isOpen ? opened.delete(x.id) : opened.add(x.id); draw(); } }, el('span', { 'aria-hidden': 'true' }, isOpen ? '\u25be' : '\u25b8'), ' What happened and why'),
    isOpen && el('div', { cls: 'why-text' }, whyText(x, data.list.noCode && codeLine({ none: true }), explain))];
}
function tick(e) {
  const id = e.target.dataset.id, now = picked().filter(i => i !== id);
  ticks[data.solving] = e.target.checked && now.length < MOST ? [...now, id] : now;
  if (problem && problem.what === 'start') problem = null;
  paintTicks();
}
// Changed in place, so a tick does not rebuild the list and a screen reader hears the new note.
function paintTicks() {
  if (!$('solve')) return;
  const l = data.list, now = picked(), wait = waiting[data.solving] === 'start', error = problem && problem.what === 'start' ? problem.text : '';
  for (const box of main.querySelectorAll('.c-tick input')) {
    box.checked = now.includes(box.dataset.id);
    box.disabled = 'blocked' in box.dataset || wait || now.length >= MOST && !box.checked;
  }
  $('solve').textContent = wait ? 'Starting...' : now.length ? 'Solve ' + plural(now.length, 'crash') : 'Solve';
  $('solve').disabled = wait || !now.length || !!l.off;
  const note = $('solve-note'), text = error || l.off || (now.length >= MOST ? 'Up to ' + MOST + ' crashes at a time' : now.length ? '' : 'Tick the crashes you want to solve.');
  if (note.textContent !== text) note.textContent = text;
  note.className = error ? 'bad' : '';
  $('solve-local').hidden = !!(error || l.off);
}

// ---------- one crash ----------
// The crash records are large, so they are fetched when a crash is opened.
async function fetchRecords(x, s) {
  const key = [s.id, s.choice, x.id, s.report.fetchedAt].join('|');
  if (records.key === key) return;
  records = { key, list: null };
  try {
    const list = (await api('/api/crash', { app: s.id, issue: x.id })).events;
    if (records.key === key) { records = { key, list }; if (view === 'report') draw(); }
  } catch (e) { if (records.key === key) { records = { key, list: [], error: e.message }; if (view === 'report') draw(); } }
}
// Why a crash happened, on its own page and in the list for Solve. `none` tells that the app has no code to explain from.
function whyText(x, none, explain) {
  const r = x.reason, ask = (label, again) => el('button', { id: 'x-' + x.id, onclick: () => explain(again) }, label);
  return r ? [el('h3', {}, 'What happened'), el('p', { cls: 'lead' }, rich(r.what)), el('h3', {}, 'Why it happened'), el('p', {}, rich(r.why)),
    el('div', { cls: 'proof' }, el('span', { cls: r.certainty === 'confirmed' ? 'good' : 'maybe' }, r.certainty === 'confirmed' ? 'Confirmed by code' : 'Likely, not proven'), x.reasonState === 'analyzing' ? el('span', { cls: 'soft' }, 'Analyzing again...') : ask('Explain again', true), el('span', { cls: 'soft' }, 'Explained ' + when(r.savedAt))),
    x.reasonProblem && el('p', { cls: 'soft' }, 'The last try failed, so this is the earlier answer. ' + x.reasonProblem)]
    : none ? [el('h3', {}, 'Why it happened'), el('p', { cls: 'soft' }, none + ' Choose the project folder in Setup to get one.')]
    : [el('h3', {}, 'Why it happened'), x.reasonState === 'analyzing' ? el('p', { cls: 'soft' }, 'Analyzing...') : [x.reasonProblem && el('p', {}, x.reasonProblem), ask(x.reasonState === 'failed' ? 'Try again' : 'Explain this crash', false)]];
}
function crashPage(x, s) {
  setTimeout(() => fetchRecords(x, s));
  const all = ordered(s.report), n = all.findIndex(i => i.id === x.id), go = (id, label, to) => el('button', { id, disabled: !to, onclick: () => to && open(to.id) }, label);
  const link = /^https:\/\/console\.firebase\.google\.com\//.test(x.uri);
  const app = data.apps.find(a => a.id === s.id), none = app.folder === '' || !!(s.code && s.code.none) || s.off === NO_CODE;
  const reason = whyText(x, none && NO_CODE, again => act('', '/api/explain', { app: s.id, issue: x.id, again }));
  const gap = x.code && indent(x.code.lines);
  const code = x.code && el('div', {}, el('h3', {}, 'Where in the code'), el('p', { cls: 'path' }, x.code.path), x.codeDiffers && el('p', {}, 'This code is a different version from the crash, so the marked line may be wrong.'),
    el('pre', { id: 'code', tabindex: '0', 'aria-label': 'Code around the crash' }, el('code', {}, x.code.lines.map((l, i) => { const line = x.code.start + i; return el('span', { cls: line === x.code.crashLine ? 'line hit' : 'line' }, el('i', {}, String(line)), l.slice(gap) || ' '); }))));
  const run = s.solve && (s.solve.issues || []).includes(x.id) ? s.solve : null, fixed = (s.fixes || []).find(f => f.issue === x.id), wait = waiting[s.id] === 'start';
  const failed = problem && problem.what === 'start' && problem.on === x.id && problem.text, why = failed || x.blocked || !none && s.off || '';
  const number = (n, text) => el('div', {}, el('b', {}, n), el('span', {}, text));
  const start = async () => { if (await sendFrom(s.id, x.id, 'start', { issues: [x.id], source: 'page', choice: s.choice, period: s.period || '7d' }) && $('run')) { scrollTo(0, 0); $('run').focus({ preventScroll: true }); } };
  const follow = fixed && !live(run) && el('div', { cls: 'tracked' }, el('p', {}, el('span', { cls: 'st ' + fixState(fixed)[0] }, fixState(fixed)[1]), fixed.state === 'not_found' && !run && el('span', { cls: 'soft' }, fixed.branch)),
    el('button', { id: 'see-tracking', onclick: () => { shown = x.id; location.hash = 'tracking'; } }, 'See in Tracking'));
  const found = run && (run.results || []).find(r => r.issue === x.id), error = x.subtitle || x.title || '';
  const chart = x.days && s.report.daily && card('Crashes, ' + span(s.report), '', bars(dates(s.report), x.days)), side = el('div', { cls: 'stack' }, chart, who(s));
  return el('article', { id: 'crash' },
    el('nav', { 'aria-label': 'Crashes' }, el('button', { id: 'back', onclick: () => open('') }, 'All crashes'), el('span', { cls: 'soft', 'aria-hidden': 'true' }, '\u203a'), el('span', { cls: 'here' }, short(x.place)),
      el('span', { cls: 'soft place' }, n >= 0 ? (n + 1) + ' of ' + all.length : ''), go('prev', 'Previous', all[n - 1]), go('next', 'Next', n >= 0 && all[n + 1])),
    el('header', {}, el('div', {}, el('h2', {}, short(x.place)), el('p', { cls: 'error' }, error + (x.library && !error.includes(x.library) ? ' in ' + x.library : ''))),
      el('div', { cls: 'do' }, el('div', {}, link && el('a', { cls: 'button', href: x.uri, target: '_blank', rel: 'noopener' }, 'Open in Firebase'),
        !live(run) && el('button', { id: 'solve-this', cls: 'primary solve-this', disabled: wait || !!x.blocked || none || !!s.off, 'aria-describedby': why && 'solve-why', onclick: start }, wait ? 'Starting...' : 'Solve this crash')),
      !live(run) && why && el('p', { id: 'solve-why', cls: 'solve-this ' + (failed ? 'bad' : 'soft'), role: failed && 'alert' }, why))),
    el('div', { cls: 'nums' }, pill(x.priority), number(x.crashes.toLocaleString(), x.crashes === 1 ? 'crash' : 'crashes'), number(x.users.toLocaleString(), x.users === 1 ? 'user' : 'users'),
      versions(x) && number(versions(x), versions(x).includes(' to ') ? 'versions' : 'version'), el('span', {}, x.label), x.isNew && el('span', { cls: 'new' }, 'New today')),
    run ? runCard(run, s.id, { more: [found && el('div', { cls: 'result' }, resultText(found)), follow], stop: () => sendFrom(s.id, x.id, 'stop', {}) }) : follow && el('section', { cls: 'card', 'aria-label': 'Solved before' }, follow),
    none && el('section', { cls: 'card add-code' }, el('div', {}, el('strong', {}, 'Add this app\'s code folder to explain and solve its crashes.'), el('p', { cls: 'soft' }, 'CrashWatch only has its numbers from Firebase.')),
      el('button', { id: 'add-code', cls: 'primary', onclick: () => { clearTimeout(timer); view = 'setup'; drawn = ''; drawBar(); addCode(app); } }, 'Add code folder')),
    none && !x.reason ? el('div', { cls: 'lay' }, record(x, s), side) : [el('div', { cls: 'lay' }, el('section', { cls: 'card reason' }, el('div', {}, reason), code), side), record(x, s)]);
}
const tabs = (label, list, now, pickTab) => el('div', { cls: 'tabs', role: 'tablist', 'aria-label': label }, list.map(([id, ...text]) => el('button', { id: 't-' + id, role: 'tab', 'aria-selected': String(id === now), onclick: () => pickTab(id) }, text)));
// Which phones, systems and app states the latest crashes came from. What Firebase does not know at all is left out.
function who(s) {
  const list = records.list, os = s_platform(s);
  if (!list) return card('Who is affected', 'who', el('p', { cls: 'soft' }, 'Loading...'));
  const share = (title, f) => {
    const n = {};
    for (const e of list) { const k = f(e) || 'Unknown'; n[k] = (n[k] || 0) + 1; }
    const all = Object.entries(n).sort((a, b) => b[1] - a[1]), rest = all.slice(3).reduce((sum, a) => sum + a[1], 0);
    if (all.every(a => a[0] === 'Unknown')) return false;
    return el('div', {}, el('h3', {}, title), el('dl', {}, [...all.slice(0, 3), ...rest ? [['Other', rest]] : []].map(([k, c]) => [el('dt', {}, k), el('dd', {}, Math.round(c / list.length * 100) + '%')])));
  };
  const groups = [share('Devices', e => e.device), share('Operating systems', e => e.system && os + ' ' + e.system), share('App state', e => ({ FOREGROUND: 'Open on screen', BACKGROUND: 'In the background' })[e.facts.state])].filter(Boolean);
  return groups.length > 0 && card('Who is affected', 'who', groups, el('p', { cls: 'soft' }, list.length === 1 ? 'Based on the latest crash.' : 'Based on the latest ' + list.length + ' crashes.'));
}
const word = t => t && !/UNKNOWN|UNSPECIFIED/.test(t) && t[0] + t.slice(1).toLowerCase().replace(/_/g, ' ');
const size = b => b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : Math.round(b / 1e6) + ' MB';
const space = m => m && m.used + m.free > 0 && size(m.free) + ' free of ' + size(m.used + m.free);
const exact = t => t ? new Date(t).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' }) : '';
// One recorded crash, with the same tabs as the Firebase console.
function record(x, s) {
  const list = records.list;
  if (!list || !list.length) return card('Crash record', '', el('p', { cls: 'soft' }, records.error || (list ? 'No crash record yet. Press Refresh to load it.' : 'Loading...')));
  const n = Math.min(at.event, list.length - 1), e = list[n], os = s_platform(s), keys = Object.entries(e.keys), move = to => show({ event: to, all: false, open: [], unfolded: [], find: '' }), noted = e.logs.length + e.steps.length;
  const some = [['trace', 'Stack trace'], noted > 0 && ['logs', 'Logs & Breadcrumbs', el('small', {}, String(noted))], keys.length > 0 && ['keys', 'Keys', el('small', {}, String(keys.length))], ['data', 'Data']].filter(Boolean), tab = some.some(t => t[0] === at.tab) ? at.tab : 'trace';
  const body = { trace: () => el('pre', { id: 'trace', cls: 'trace', tabindex: '0', 'aria-label': 'Stack trace' }, e.trace ? traceLines(e) : 'No stack trace was recorded.'), logs: () => logs(e), data: () => facts(e, os),
    keys: () => el('table', { cls: 'log' }, el('thead', {}, el('tr', {}, el('th', { scope: 'col', cls: 'c-key' }, 'Key'), el('th', { scope: 'col' }, 'Value'))), el('tbody', {}, keys.map(([k, v]) => el('tr', {}, el('td', { cls: 'mono' }, k), el('td', {}, v))))) };
  return el('section', { cls: 'card record', 'aria-label': 'Crash record' },
    el('div', { cls: 'summary' }, el('h2', {}, 'Crash record'), [e.version, e.system && os + ' ' + e.system, e.device, when(e.time)].filter(Boolean).map(t => el('span', {}, t)),
      list.length > 1 && el('div', { cls: 'step-through' }, el('span', { cls: 'soft' }, 'Crash ' + (n + 1) + ' of ' + list.length), el('button', { id: 'e-newer', disabled: !n, onclick: () => move(n - 1) }, 'Newer'), el('button', { id: 'e-older', disabled: n === list.length - 1, onclick: () => move(n + 1) }, 'Older'))),
    tabs('Crash record', some, tab, tab => show({ tab })),
    el('div', { cls: 'panel', role: 'tabpanel', 'aria-labelledby': 't-' + tab }, body[tab]()));
}
// Lines of the app's own code stand out, and a long row of other ones is folded. Reports of an older CrashWatch do not tell which is which.
const FOLD = 8, KEEP = 5;
function traceLines(e) {
  const lines = e.trace.split('\n'), own = new Set(e.own || []), out = [], plain = i => i < lines.length && !own.has(i) && /^(\s+(at |\.\.\. )|\d+ )/.test(lines[i]);
  const line = i => el('span', { cls: 'line' + (own.has(i) ? ' own' : plain(i) ? ' other' : '') }, lines[i] || ' ');
  for (let i = 0; i < lines.length;) {
    let end = i;
    while (plain(end)) end++;
    if (end === i) { out.push(line(i++)); continue; }
    const from = i, cut = e.own && end - i > FOLD && !at.unfolded.includes(i) ? i + KEEP : end;
    while (i < cut) out.push(line(i++));
    if (cut < end) out.push(el('button', { id: 'more-' + from, cls: 'more', onclick: () => { show({ unfolded: [...at.unfolded, from] }); $('trace').focus({ preventScroll: true }); } }, '... ' + plural(end - cut, 'more line')));
    i = end;
  }
  return el('code', {}, out);
}
function logs(e) {
  const every = [...e.steps.map(b => ({ kind: 'events', time: b.time, text: b.name, params: Object.entries(b.params || {}) })), ...e.logs.map(g => ({ kind: 'logs', time: g.time, text: g.text, params: [] }))]
    .map((g, i) => ({ ...g, i })).sort((a, b) => (Date.parse(b.time) || 0) - (Date.parse(a.time) || 0) || b.i - a.i);
  const find = at.find.toLowerCase(), found = every.filter(g => (at.kind === 'all' || g.kind === at.kind) && (!find || (g.text + ' ' + g.params.flat().join(' ')).toLowerCase().includes(find))), rows = at.all ? found : found.slice(0, 25);
  const foldable = found.filter(g => g.params.length).map(g => g.i), allOpen = foldable.length > 0 && foldable.every(i => at.open.includes(i)), count = k => every.filter(g => k === 'all' || g.kind === k).length;
  const none = !every.length ? 'No logs or breadcrumbs were recorded with this crash.' : at.kind === 'logs' && !e.logs.length ? 'Firebase has no logs for this crash. They appear here when the app writes a Crashlytics log before the crash.' : 'Nothing matches.';
  return [el('div', { cls: 'tools' }, el('div', { cls: 'chips' }, [['all', 'All'], ['logs', 'Logs'], ['events', 'Breadcrumbs']].map(([id, label]) => el('button', { id: 'k-' + id, 'aria-pressed': String(at.kind === id), onclick: () => show({ kind: id, all: false }) }, label, el('span', {}, String(count(id)))))),
    el('input', { id: 'find', type: 'search', placeholder: 'Filter by name or value', 'aria-label': 'Filter logs and breadcrumbs', value: at.find, oninput: ev => show({ find: ev.target.value }) }),
    el('button', { id: 'expand', disabled: !foldable.length, onclick: () => show({ open: allOpen ? [] : foldable }) }, allOpen ? 'Close all' : 'Expand all')),
  rows.length ? el('table', { cls: 'log' }, el('thead', {}, el('tr', {}, el('th', { scope: 'col', cls: 'c-time' }, 'Time (newest first)'), el('th', { scope: 'col', cls: 'c-type' }, 'Type'), el('th', { scope: 'col', cls: 'c-key' }, 'Name'), el('th', { scope: 'col' }, 'Details'))),
    el('tbody', {}, rows.map(g => {
      const on = at.open.includes(g.i), flip = () => show({ open: on ? at.open.filter(i => i !== g.i) : [...at.open, g.i] });
      if (!g.params.length) return el('tr', {}, el('td', { cls: 'c-time' }, exact(g.time)), el('td', { cls: 'soft' }, g.kind === 'logs' ? 'Log' : 'Event'), el('td', { cls: 'mono', colspan: '2' }, g.text));
      return el('tr', { cls: 'fold', onclick: flip }, el('td', { cls: 'c-time' }, exact(g.time)), el('td', { cls: 'soft' }, 'Event'), el('td', {}, el('button', { id: 'g-' + g.i, cls: 'mono', 'aria-expanded': String(on) }, g.text)),
        el('td', {}, on ? el('dl', {}, g.params.map(([k, v]) => [el('dt', {}, k), el('dd', {}, v || '(empty)')])) : el('p', { cls: 'peek' }, g.params.map(([k, v]) => k + ': ' + v).join(',  '))));
    }))) : el('p', { cls: 'soft' }, none),
  rows.length < found.length && el('button', { id: 'log-more', onclick: () => show({ all: true }) }, 'Show all ' + found.length)];
}
function facts(e, os) {
  const f = e.facts, part = (title, list) => { const has = list.filter(i => i[1]); return has.length > 0 && el('div', {}, el('h3', {}, title), el('dl', {}, has.map(([k, v]) => [el('dt', {}, k), el('dd', {}, v)]))); };
  return el('div', { cls: 'facts' },
    part('Device', [['Model', e.device], ['Processor', f.processor], ['Orientation', word(f.orientation)], ['Memory', space(f.memory)], ['Storage', space(f.storage)]]),
    part('Operating system', [['Version', e.system && os + ' ' + e.system], ['Rooted', { MODIFIED: 'Yes', UNMODIFIED: 'No' }[f.modified]]]),
    part('Crash', [['Time', e.time && when(e.time)], ['App version', e.version], ['App was', { FOREGROUND: 'Open on screen', BACKGROUND: 'In the background' }[f.state]], ['Crashlytics SDK', f.sdk]]));
}
addEventListener('hashchange', e => {
  if (!data) return load();
  const before = route(new URL(e.oldURL).hash), now = route(), was = before.crash;
  asking = ''; problem = null;
  if (before.solve) left = { app: before.solve, top: scrollY, focus: document.activeElement.id };
  if (view !== 'report' || before.app !== now.app || before.solve !== now.solve || before.tracking !== now.tracking) {
    view = 'report'; drawn = ''; at = { ...FRESH };
    order = null;
    if (before.app !== now.app) { filter = 'all'; query = ''; showAll = false; }
    load().then(() => {
      if (route().app !== now.app || route().solve !== now.solve || route().tracking !== now.tracking) return; // the user went on meanwhile
      const again = now.solve && before.crash && left && left.app === now.solve; // back from a crash to the list
      scrollTo(0, again ? left.top : 0);
      const target = now.solve ? $(again && left.focus) || $('home') : now.tracking ? $('track-' + shown) || $('tracking-link') : !now.app && $(before.solve ? 'solve-' + before.solve : 'app-' + before.app);
      if (target) target.focus({ preventScroll: true });
      if (target && before.solve) target.scrollIntoView({ block: 'nearest' });
      if (target && now.tracking && shown) target.scrollIntoView({ block: 'center' });
    });
    return;
  }
  if (!now.app) return;
  if (!was) listTop = scrollY;
  at = { ...FRESH };
  draw();
  scrollTo(0, selected() ? 0 : listTop);
  const target = $(selected() ? 'back' : 'r-' + was);
  if (target && !(document.activeElement && ['prev', 'next'].includes(document.activeElement.id))) target.focus({ preventScroll: true });
});
history.scrollRestoration = 'manual';
const s_platform = s => data.apps.find(a => a.id === s.id).platform === 'ios' ? 'iOS' : 'Android';

// ---------- setup ----------
async function showSetup() {
  view = 'setup'; drawn = ''; drawBar();
  if (route().solve || route().tracking) clearTimeout(timer);
  main.replaceChildren(el('div', { cls: 'setup' }, el('h2', {}, 'Setup'), el('p', {}, 'Checking this Mac...')));
  let st;
  try { st = await api('/api/setup/status', {}); } catch (e) { return say(e.message); }
  if (view !== 'setup') return;
  const box = el('div', { cls: 'setup' }), result = el('div', {});
  const run = (path, body, after) => async e => {
    const b = e.target, text = b.textContent; b.disabled = true; b.textContent = 'Working...';
    try {
      const r = await api(path, body && body());
      if (after) after(r);
      if (r.message) result.replaceChildren(el('div', { cls: 'notice' + (r.state === 'blocked' ? ' bad' : '') }, el('p', {}, r.message), r.manual && el('ol', {}, r.manual.map(m => el('li', {}, m)))));
    } catch (x) { say(x.message); }
    b.disabled = false; b.textContent = text;
  };
  const step = (title, s, ...kids) => el('section', { cls: 'step' }, el('h3', {}, title), el('p', { cls: s.state === 'done' && 'done' }, linked(s.message)), kids);
  // Until Google is connected, one button does it all and the single steps are folded away.
  const connected = ['gcloud', 'signin', 'project'].every(k => st[k].state === 'done');
  const first = st.quick && (!connected || st.quick.running || st.quick.steps.some(s => s.state === 'failed' || s.state === 'choose')), signedIn = !first || st.signin.state === 'done';
  const input = el('input', { id: 'project', list: 'projects', value: st.project.value || '', placeholder: 'Project ID', autocomplete: 'off' }), options = el('datalist', { id: 'projects' });
  const left = el('div', {}), right = el('div', {}); box.append(el('h2', {}, first ? 'Set up CrashWatch' : 'Setup'));
  if (first) { box.className = 'setup first'; box.append(quickBox(st)); left.hidden = !data.apps.length && !data.ready; box.append(left); box.append(el('details', { id: 'manual' }, el('summary', {}, 'Do it step by step'), right)); } else box.append(left, right);
  left.append(el('h3', {}, 'Your apps'));
  if (data.apps.length) left.append(...data.apps.map(a => el('div', { cls: 'appcard' }, el('div', {}, el('strong', {}, a.name), el('span', { cls: 'soft' }, a.folder ? a.identity + ', reads ' + (a.branch || 'master') : (a.platform === 'ios' ? 'iOS' : 'Android') + ', without its code')), !a.folder && el('button', { onclick: () => addCode(a) }, 'Add code folder'), el('button', { onclick: () => appForm(a) }, 'Edit'), ' ',
    el('button', { onclick: e => { if (e.target.dataset.sure) return api('/api/apps/remove', { app: a.id }).then(load).then(showSetup).catch(x => say(x.message)); e.target.dataset.sure = 1; e.target.textContent = 'Remove ' + a.name + '?'; } }, 'Remove'))));
  left.append(el('div', { cls: 'actions' }, el('button', { cls: data.ready && 'primary', id: 'add', disabled: !data.ready, onclick: () => appForm() }, 'Add an app'), !data.ready && el('span', { cls: 'soft' }, 'Finish the connection steps first.')));
  right.append(el('h3', {}, 'Connection'), result,
    step('1. Programs', { state: st.gcloud.state === 'done' && st.claude.state, message: st.gcloud.message + ' ' + st.claude.message }),
    step('2. Google account', st.signin, el('button', { id: 'signin', disabled: first && st.gcloud.state !== 'done', onclick: run('/api/setup/signin', () => ({})) }, st.signin.state === 'done' ? 'Use another account' : 'Sign in'), ' ', el('button', { onclick: showSetup }, 'Check again')),
    step('3. Google project for API access', st.project, el('p', { cls: 'soft' }, 'Google needs a project to count requests against. It can be any project you own, and does not need to be the app\'s Firebase project.'),
      el('label', { for: 'project' }, 'Project ID'), el('div', { cls: 'pair' }, input, options, el('button', { disabled: !signedIn, onclick: run('/api/setup/choose', () => ({ project: input.value }), ok) }, 'Use this project')),
      el('p', {}, el('br'), el('button', { disabled: !signedIn, onclick: run('/api/setup/projects', () => ({}), r => { if (r.projects) { options.replaceChildren(...r.projects.map(p => el('option', { value: p.id }, p.name))); say(plural(r.projects.length, 'project') + ' found. Choose one in the Project ID box.'); } }) }, 'List my projects'), ' ',
        el('button', { disabled: !signedIn, onclick: run('/api/setup/create', () => ({}), ok) }, 'Create a new one for me'))),
    step('4. Firebase Crashlytics API', { message: 'Turn it on in the project above. This is safe to repeat. Adding an app then tests the connection.' }, el('button', { disabled: !signedIn, onclick: run('/api/setup/enable', () => ({})) }, 'Turn on the API')));
  main.replaceChildren(box);
  function ok(r) { if (r.state === 'done') { data.ready = true; left.hidden = false; input.value = r.value; const a = $('add'); a.disabled = false; a.nextSibling && a.nextSibling.remove(); } }
}
const linked = text => (text || '').split(/(https:\/\/[^\s,]+)/).map((t, i) => i % 2 ? el('a', { href: t, target: '_blank', rel: 'noopener' }, t) : t);
const STEP_ICONS = { waiting: '○', working: '⏳', done: '✅', failed: '❌', choose: '👉' };
function quickBox(st) {
  const box = el('section', { id: 'quick', cls: 'step' }), noClaude = st.claude.state !== 'done';
  let drawnAs = '';
  const paint = q => {
    if (JSON.stringify(q) === drawnAs) return; // keeps a choice that the person is making
    drawnAs = JSON.stringify(q);
    const tried = q.steps.some(s => s.state !== 'waiting');
    const choice = q.projects.length ? pick('quick-project', 'Project', q.projects.map(p => [p.id, p.name && p.name !== p.id ? p.name + ' (' + p.id + ')' : p.id]), q.projects[0].id, () => {})
      : el('input', { id: 'quick-project', placeholder: 'Project ID', 'aria-label': 'Project ID', autocomplete: 'off' });
    const more = s => s.key === 'signin' && s.state === 'working' && s.text ? el('p', {}, el('button', { id: 'signin-again', onclick: () => send({ again: true }) }, 'Open the sign-in again'))
      : s.state === 'choose' && el('div', { cls: 'pair' }, choice, el('button', { id: 'quick-use', onclick: () => send({ project: choice.value.trim() }) }, 'Use this project'));
    box.replaceChildren(el('p', {}, 'One button connects CrashWatch to your Crashlytics. You only sign in to Google and choose your app.'),
      el('p', { cls: 'soft' }, 'It installs Google Cloud CLI if this Mac has none (a download of about 80 MB, 470 MB on the disk), makes a Google project named CrashWatch if you have none, and turns on the Firebase Crashlytics API in it. Your own programs and settings are not changed.'),
      el('p', {}, el('button', { id: 'quick-start', cls: 'primary', disabled: q.running, onclick: () => send({}) }, q.running ? 'Working...' : tried ? 'Try again' : 'Set up everything')),
      el('ol', { cls: 'quick-steps', 'aria-live': 'polite' }, [...q.steps, { key: 'app', title: 'Add your first app', state: data.apps.length ? 'done' : 'waiting', text: '' }].map(s =>
        el('li', { cls: s.state }, el('span', { cls: 'icon', role: 'img', 'aria-label': s.state }, STEP_ICONS[s.state]), el('div', {}, el('strong', {}, s.title), s.text && el('p', { cls: 'soft' }, linked(s.text)), s.manual && s.manual.length > 0 && el('ol', {}, s.manual.map(m => el('li', {}, linked(m)))), more(s))))),
      noClaude ? el('p', { cls: 'soft' }, 'Claude Code is not installed, so crashes will have no reasons. ', el('a', { href: 'https://claude.com/claude-code', target: '_blank', rel: 'noopener' }, 'Get Claude Code')) : '');
  };
  const send = async body => {
    try { follow(await api('/api/setup/all', body)); } catch (e) { say(e.message); }
  };
  let next = 0;
  const follow = q => {
    clearTimeout(next);
    if (view !== 'setup' || !box.isConnected) return;
    paint(q);
    if (q.running) next = setTimeout(async () => { try { follow(await api('/api/setup/progress', {})); } catch (e) { follow(q); } }, 1000);
    else if (q.steps.every(s => s.state === 'done')) {
      data.ready = true;
      if (data.apps.length) showSetup(); else { appForm(); say('Google is connected. Now add your first app.'); }
    }
  };
  paint(st.quick);
  if (st.quick.running) setTimeout(() => follow(st.quick));
  return box;
}
const LIMITS = [['highUsers', 'High: users'], ['highCrashes', 'High: crashes'], ['highSignalUsers', 'High: users, for early or returning crashes'], ['mediumUsers', 'Medium: users'], ['mediumCrashes', 'Medium: crashes']];
// For an app that was added without its code.
function addCode(app) { appForm(app); scrollTo(0, 0); $('folder').focus(); }
const PLATFORMS = { ios: 'iOS', android: 'Android' };
function appForm(app) {
  const folder = el('input', { id: 'folder', value: app ? app.folder : '', autocomplete: 'off' }), rest = el('div', {}), title = app ? 'Edit ' + app.name : 'Add an app';
  const find = async () => {
    rest.replaceChildren(el('p', {}, 'Looking in the project...'));
    try {
      const r = await api('/api/detect', { folder: folder.value });
      let all = r.candidates.map(c => ({ ...c, platform: r.platform, branch: r.branch }));
      if (app) { // only the details of the code come from the folder; the App ID tells which app is meant
        const same = all.find(c => c.appId === app.appId);
        if (!same) return rest.replaceChildren(el('div', { cls: 'notice bad', role: 'alert' }, 'This project does not have the app ' + app.name + ' (' + PLATFORMS[app.platform] + '). Choose another folder. Nothing was changed.'));
        all = [{ ...app, branch: same.branch, identity: same.identity, variant: same.variant, ownCode: same.ownCode.length ? same.ownCode : app.ownCode }];
      }
      const choose = i => rest.replaceChildren(all.length > 1 ? el('div', { cls: 'which' }, el('label', { for: 'which' }, 'This project has ' + all.length + ' apps. Choose one'),
        pick('which', 'App', all.map((c, n) => [String(n), c.name + ' (' + c.identity + (c.variant ? ', ' + c.variant : '') + ')']), String(i), v => choose(+v))) : '', fields(all[i]));
      choose(0);
    } catch (e) { rest.replaceChildren(el('div', { cls: 'notice bad', role: 'alert' }, e.message), ...app ? [] : [el('p', {}, 'You can also enter the details yourself.'), fields({ platform: 'android', name: '', identity: '', projectId: '', appId: '', ownCode: [] })]); }
  };
  const fields = (c, bare) => { // bare: without the code, so nothing about it is asked
    const inputs = {}, text = (key, label, value, hint) => { inputs[key] = el('input', { id: key, value: value || '', autocomplete: 'off' }); if (hint) inputs[key].setAttribute('aria-describedby', key + '-hint'); return el('div', {}, el('label', { for: key }, label), inputs[key], hint && el('p', { id: key + '-hint', cls: 'soft' }, hint)); };
    const platform = pick('platform', 'Platform', [['android', 'Android'], ['ios', 'iOS']], c.platform, () => {}), limits = { ...data.limits, ...c.limits }, error = el('div', {}), boxes = {};
    const own = (label, hint) => text('ownCode', label, (c.ownCode || []).join(', '), hint), message = () => [text('messageName', 'Name in the message', c.messageName || c.name), text('note', 'Note in the message (optional)', c.note)];
    const numbers = () => el('div', { cls: 'limits' }, LIMITS.flatMap(([k, l]) => [el('label', { for: k }, l), boxes[k] = el('input', { id: k, type: 'number', min: 1, value: limits[k] })]));
    const shortForm = () => [text('name', 'App name', c.name), text('projectId', 'Firebase project', c.projectId, 'The Project ID, for example my-app-1234.'), text('appId', 'Firebase App ID', c.appId, 'For example 1:1234567890:ios:abc123.'),
      el('p', { cls: 'soft wide' }, 'Find both in Firebase, under Project settings, General. The App ID is in the part Your apps.'),
      el('details', { id: 'app-options' }, el('summary', {}, 'More options'), el('div', { cls: 'app-options' }, message(), own('App code (optional)', 'Android packages, for example com.ui, com.core, or the Xcode target name. Empty: CrashWatch finds it in the crashes.'), el('h3', {}, 'Priority limits (for the chosen period)'), numbers()))];
    const fullForm = () => [text('name', 'App name', c.name), message(), text('branch', 'Branch to read code from', c.branch || 'master'), text('identity', c.platform === 'ios' ? 'Bundle ID' : 'Package', c.identity),
      el('div', {}, el('label', { for: 'platform' }, 'Platform'), platform), text('projectId', 'Firebase project', c.projectId), text('appId', 'Firebase App ID', c.appId),
      own(c.platform === 'ios' ? 'App module (Xcode target name)' : 'App code packages, separated by commas'), el('details', {}, el('summary', {}, 'Priority limits (for the chosen period)'), numbers())];
    const form = el('form', { onsubmit: async e => {
      e.preventDefault();
      if (bare && folder.value.trim()) return find(); // a folder was typed in, so its details come first
      save.disabled = true; save.textContent = 'Testing the connection...'; error.replaceChildren();
      const body = { platform: bare ? c.platform : platform.value, folder: folder.value, variant: c.variant || '', original: app ? app.id : '', limits: {}, ...bare && { identity: c.identity, branch: c.branch } };
      for (const k in inputs) body[k] = inputs[k].value;
      body.ownCode = body.ownCode.split(',');
      for (const k in boxes) body.limits[k] = boxes[k].value;
      try {
        const r = await api('/api/apps', body);
        view = 'report'; drawn = ''; showAll = false; history.replaceState(null, '', '#app/' + r.id);
        say(r.check.release ? 'Saved. Latest release found: ' + r.check.release : 'Saved. Firebase lists no release version yet.'); load();
      } catch (x) { error.replaceChildren(el('div', { cls: 'notice bad' }, x.message)); }
      save.disabled = false; save.textContent = 'Save app';
    } }, ...bare ? shortForm() : fullForm(), error);
    error.className = 'wide';
    const save = el('button', { cls: 'primary', type: 'submit' }, 'Save app');
    form.append(el('div', { cls: 'actions wide' }, save, el('button', { type: 'button', onclick: showSetup }, 'Cancel')));
    return form;
  };
  main.replaceChildren(el('div', { cls: 'addapp' }, el('h2', {}, title), el('p', {}, 'Choose the project folder. CrashWatch only reads it and never changes it.'),
    el('label', { for: 'folder' }, 'Project folder'), el('div', { cls: 'pair' }, folder, el('button', { onclick: async () => { try { const r = await api('/api/choose-folder', {}); if (r.folder) { folder.value = r.folder; find(); } } catch (e) { say(e.message); } } }, 'Choose...'),
      el('button', { onclick: find }, 'Find details')),
    !app && el('p', { cls: 'soft no-code' }, 'No project on this Mac? ', el('button', { id: 'no-code', type: 'button', onclick: () => { folder.value = ''; rest.replaceChildren(fields({ name: '', projectId: '', appId: '', ownCode: [] }, true)); $('name').focus(); } }, 'Add an app without its code')), rest));
  if (app) rest.replaceChildren(fields(app, !app.folder));
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); else if (route().solve || route().tracking) clearTimeout(timer); });
load();
