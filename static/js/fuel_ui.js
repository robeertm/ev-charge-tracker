/* Fuel prices on the pages (plan S7): the one-time window after the update, the line in the report and the
 * progress of the background run (also in Settings). Texts come from window.FUEL_T (templates/_fuel_strings.html);
 * the window itself is the "What's new" window (static/js/whatsnew.js). */
(function () {
  'use strict';
  var POLL_MS = 1500;
  var watchers = [], timer = null;

  function T(key, vars) {
    var s = (window.FUEL_T && window.FUEL_T[key]) || key;
    if (vars) { Object.keys(vars).forEach(function (k) { s = s.split('{' + k + '}').join(vars[k]); }); }
    return s;
  }
  function byId(id) { return document.getElementById(id); }
  function getStatus() {
    return fetch('/api/fuel/backfill', { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) { throw new Error(String(r.status)); }
      return r.json();
    });
  }
  function post(url, body) {
    return fetch(url, {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    }).then(function (r) {
      return r.json().then(function (d) { return { ok: r.ok, data: d }; });
    });
  }

  /* One sentence and a share for a status of GET /api/fuel/backfill. ``busy``: still working. */
  function describe(st) {
    if (st.env_disabled) { return { text: T('disabled'), pct: 0, busy: false }; }
    if (st.running) {
      if (st.phase === 'compute' && st.total) {
        return { text: T('progress', { done: st.done, total: st.total }), pct: st.percent, busy: true };
      }
      return { text: T('loading'), pct: 100, busy: true, wait: true };
    }
    if (st.stopped_by_user) { return { text: T('stopped'), pct: st.percent, busy: false }; }
    if (st.finished_at) {
      var text = T('done', { total: st.total });
      if (st.last_error) { text += ' ' + T('done_errors'); }
      return { text: text, pct: 100, busy: false, finished: true };
    }
    if (st.last_error) { return { text: T('failed'), pct: st.percent, busy: false }; }
    return { text: T('idle'), pct: 0, busy: false, idle: true };
  }

  function fill(box, st) {
    var d = describe(st);
    box.hidden = !!d.idle;
    var bar = box.querySelector('.progress-bar');
    bar.style.width = Math.max(0, Math.min(100, d.pct)) + '%';
    bar.classList.toggle('progress-bar-striped', !!d.wait);
    bar.classList.toggle('progress-bar-animated', !!d.wait);
    box.querySelector('.progress').setAttribute('aria-valuenow', Math.round(d.wait ? 0 : d.pct));
    box.querySelector('[data-fuel-status]').textContent = d.text;
  }

  /* Poll while somebody watches; a watcher returns false once it is done. */
  function watch(fn) {
    watchers.push(fn);
    if (!timer) { tick(); }
  }
  function tick() {
    timer = true;    // a request is on its way: no second loop
    getStatus().then(function (st) {
      watchers = watchers.filter(function (fn) { return fn(st) !== false; });
    }, function () {}).then(function () {
      timer = watchers.length ? window.setTimeout(tick, POLL_MS) : null;
    });
  }

  /* ── the one-time window ─────────────────────────────────────────── */
  function openWindow(from) {
    var tpl = byId('fuelIntroTpl');
    if (!tpl || !window.WhatsNew) { return false; }
    var node = tpl.content.firstElementChild.cloneNode(true);
    var open = true;
    wire(node, function () { return open; });
    window.WhatsNew.show(T('title'), node, { from: from, onClose: function () { open = false; } });
    return true;
  }

  function wire(node, isOpen) {
    var form = node.querySelector('form'), run = node.querySelector('[data-fuel-run]');
    var error = node.querySelector('[data-fuel-error]'), go = node.querySelector('[data-fuel-go]');
    var country = node.querySelector('#fuelCountry'), keyBox = node.querySelector('#fuelKeyBox');
    if (country && keyBox) {
      country.addEventListener('input', function () { keyBox.hidden = country.value.trim().toUpperCase() !== 'DE'; });
    }
    node.querySelectorAll('[data-fuel-later]').forEach(function (b) {
      b.addEventListener('click', function () { window.WhatsNew.close(); });
    });
    function fail(code) {
      error.textContent = code === 'country' ? T('country_invalid') : code === 'key' ? T('key_invalid') : T('failed');
      error.hidden = false;
      go.disabled = false;
      error.scrollIntoView({ block: 'nearest' });
    }
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      error.hidden = true;
      go.disabled = true;
      var body = { vehicles: {} };
      node.querySelectorAll('[data-fuel-car]').forEach(function (s) { body.vehicles[s.dataset.fuelCar] = s.value; });
      if (country) {
        body.country = country.value.trim();
        body.region = node.querySelector('#fuelRegion').value.trim();
      }
      var key = node.querySelector('#fuelKey');
      if (key && keyBox && !keyBox.hidden && key.value.trim()) { body.key = key.value.trim(); }
      post('/api/fuel/intro/start', body).then(function (r) {
        if (!r.ok || !r.data.ok) { fail(r.data && r.data.error); return; }
        form.hidden = true;
        run.hidden = false;
        var box = run.querySelector('[data-fuel-progress]');
        fill(box, r.data);
        lineRunning();
        watch(function (st) {
          fill(box, st);
          return isOpen() && st.running;
        });
      }, function () { fail(); });
    });
  }

  /* ── the line in the report ──────────────────────────────────────── */
  /* The new figures need the report written again, but never under an open window. */
  function reloadWhenFree() {
    window.setTimeout(function () {
      if (window.WhatsNew && window.WhatsNew.isOpen()) { reloadWhenFree(); }
      else { window.location.reload(); }
    }, 1200);
  }
  function lineRunning() {
    var line = byId('fuelLine');
    if (!line || line.dataset.watching) { return; }
    line.dataset.watching = '1';
    var text = byId('fuelLineText');
    byId('fuelLineStart').hidden = true;
    watch(function (st) {
      var d = describe(st);
      text.textContent = d.busy && !d.wait ? T('running') + ' ' + d.text : d.busy ? T('running') : d.text;
      if (st.running) { return true; }
      if (d.finished) { reloadWhenFree(); }
      else { delete line.dataset.watching; byId('fuelLineStart').hidden = false; }
      return false;
    });
  }

  function initLine() {
    var line = byId('fuelLine');
    if (!line) { return; }
    var btn = byId('fuelLineStart');
    btn.addEventListener('click', function () {
      // nothing confirmed yet: the window first (fuel, country), else simply go on
      if (line.dataset.ask === '1' && openWindow(btn)) { return; }
      btn.disabled = true;
      post('/api/fuel/backfill/start').then(function () {
        btn.disabled = false;
        lineRunning();
      }, function () {
        btn.disabled = false;
        byId('fuelLineText').textContent = T('failed');
      });
    });
    if (line.dataset.running === '1') { lineRunning(); }
  }

  /* The litres of the comparison include the real-use surcharge: say so under the saved amount, every time the
   * report writes that line anew. */
  function initRealNote() {
    var mark = byId('fuelRealNote'), sub = byId('hlCostSavedSub');
    if (!mark || !sub) { return; }
    var note = mark.dataset.note;
    function add() {
      var s = sub.textContent;
      if (s && s.indexOf(' \u00b7 ') !== -1 && s.indexOf(note) === -1) { sub.appendChild(document.createTextNode(' \u00b7 ' + note)); }
    }
    new MutationObserver(add).observe(sub, { childList: true, characterData: true, subtree: true });
    add();
  }

  /* ── Settings ────────────────────────────────────────────────────── */
  function initSettings() {
    var box = byId('fuelSettingsProgress'), start = byId('fuelRunStart'), stop = byId('fuelRunStop');
    if (!box || !start) { return; }
    var watching = false;
    function show(st) {
      fill(box, st);
      stop.hidden = !st.running;
      start.hidden = !!st.running;
      stop.disabled = !!st.stop_requested;
      if (!st.running) { watching = false; }
      return !!st.running;
    }
    function follow() {
      if (!watching) { watching = true; watch(show); }
    }
    start.addEventListener('click', function () {
      post('/api/fuel/backfill/start').then(function (r) { show(r.data); follow(); });
    });
    stop.addEventListener('click', function () {
      post('/api/fuel/backfill/stop').then(function (r) { show(r.data); follow(); });
    });
    getStatus().then(function (st) { if (show(st)) { follow(); } }, function () {});
  }

  /* ── the automatic opening, once per installation ───────────────── */
  function initOnce() {
    var boot = byId('fuelIntroBoot');
    if (!boot || boot.dataset.due !== '1') { return; }
    // never on top of another window: then it waits for the next start
    // (``modal-open`` is there as soon as a dialog starts to open, ``.show`` only after its fade)
    if (document.body.classList.contains('modal-open') || (window.WhatsNew && window.WhatsNew.isOpen())) { return; }
    post('/api/fuel/intro/claim').then(function (r) {
      if (r.ok && r.data.show) { openWindow(null); }
    }, function () {});
  }

  function init() {
    initLine();
    initRealNote();
    initSettings();
    initOnce();
  }
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', init); }
  else { init(); }
})();
