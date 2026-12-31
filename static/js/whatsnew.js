/* Version history ("What's new") behind the version number.
 *
 * Every element with data-whatsnew="<running version>" opens a window: a dialog on a wide screen, a sheet from the
 * bottom on a phone. Esc, the close button, a tap outside and a swipe down close it.
 *
 * Data (static files, one small fetch per language): whatsnew/versions.json lists the entries newest first
 * ({v, date, also?}: "also" are the smaller versions of the same day the entry's text covers); whatsnew/<lang>.json holds
 * the sentences per entry. A language that lacks an entry falls back to English. Built with DOM calls only.
 * Texts come from window.WN_T (rendered by base.html in the page language), the data folder from WN_T.base.
 *
 * WhatsNew.show(title, node, {onClose}) puts other content (the one-time window about fuel prices) into the same
 * window, with the same ways to close it. */
(function () {
  'use strict';
  var FIRST = 20;              // entries shown at once; the rest sits behind "show older versions"
  var CLOSE_SWIPE = 90;        // px of downward drag that closes the sheet on a phone
  var sheet = null, opener = null, onClosed = null;

  function T(key, vars) {
    var s = (window.WN_T && window.WN_T[key]) || key;
    if (vars) { Object.keys(vars).forEach(function (k) { s = s.split('{' + k + '}').join(vars[k]); }); }
    return s;
  }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) { n.className = cls; }
    if (text != null) { n.textContent = text; }
    return n;
  }
  function lang() { return (document.documentElement.lang || 'en').slice(0, 2).toLowerCase(); }
  function runningVersion() {
    var b = document.querySelector('[data-whatsnew]');
    return (b && b.getAttribute('data-whatsnew')) || '';
  }
  function fetchJson(url) {
    return fetch(url, { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) { throw new Error(String(r.status)); }
      return r.json();
    });
  }
  function load(code, ver) {
    var q = '?v=' + encodeURIComponent(ver || ''), base = (window.WN_T && window.WN_T.base) || '/static/whatsnew/';
    var idx = fetchJson(base + 'versions.json' + q);
    var own = fetchJson(base + code + '.json' + q).catch(function () { return null; });
    return Promise.all([idx, own]).then(function (r) {
      var o = r[1];
      var need = !o || r[0].versions.some(function (e) { return !o[e.v]; });
      var en = need && code !== 'en' ? fetchJson(base + 'en.json' + q).catch(function () { return null; }) : Promise.resolve(null);
      return en.then(function (e) { return { versions: r[0].versions, own: o || {}, en: e || (code === 'en' ? o : null) || {} }; });
    });
  }
  function items(d, v) { return d.own[v] || d.en[v] || []; }

  /* "2026-12-17" is a calendar day, not a moment: format it as UTC so no time zone shifts it. */
  function fmtDate(iso, opts) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
    if (!m) { return ''; }
    try {
      return new Intl.DateTimeFormat(lang(), Object.assign({ timeZone: 'UTC' }, opts)).format(new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])));
    } catch (e) { return iso; }
  }

  function render(body, d, cur, state, all) {
    var list = d.versions;
    var end = Math.min(list.length, all ? list.length : FIRST);
    var frag = document.createDocumentFragment();
    var lastMonth = state.month;
    for (var i = state.shown; i < end; i++) {
      var e = list[i];
      var key = (e.date || '').slice(0, 7);
      if (key !== lastMonth) {
        lastMonth = key;
        frag.appendChild(el('h3', 'wn-month', fmtDate(e.date, { month: 'long', year: 'numeric' })));
      }
      var cov = [e.v].concat(e.also || []);
      var isCur = cov.indexOf(cur) !== -1;
      var sec = el('section', 'wn-ver' + (isCur ? ' wn-cur' : ''));
      var head = el('div', 'wn-vhead');
      head.appendChild(el('span', 'wn-vnum', cov.length > 1 ? 'v' + cov[cov.length - 1] + ' \u2013 v' + e.v : 'v' + e.v));
      if (isCur) { head.appendChild(el('span', 'wn-badge', T('wn.current'))); }
      head.appendChild(el('span', 'wn-date', fmtDate(e.date, { day: 'numeric', month: 'long', year: 'numeric' })));
      sec.appendChild(head);
      if (cov.length > 1) {
        var many = el('div', 'wn-many', T('wn.group', { n: cov.length }));
        many.title = cov.map(function (v) { return 'v' + v; }).join(', ');
        sec.appendChild(many);
      }
      var ul = el('ul', 'wn-items');
      items(d, e.v).forEach(function (s) { ul.appendChild(el('li', null, s)); });
      sec.appendChild(ul);
      frag.appendChild(sec);
    }
    state.shown = end;
    state.month = lastMonth;
    var old = body.querySelector('.wn-more');
    if (old) { old.remove(); }
    body.appendChild(frag);
    if (end < list.length) {
      var b = el('button', 'wn-more btn btn-outline-secondary btn-sm', T('wn.older', { n: list.length - end }));
      b.type = 'button';
      b.addEventListener('click', function () { var y = body.scrollTop; render(body, d, cur, state, true); body.scrollTop = y; });
      body.appendChild(b);
    }
  }

  function build() {
    var wrap = el('div', 'wn-sheet');
    wrap.hidden = true;
    wrap.setAttribute('role', 'dialog');
    wrap.setAttribute('aria-modal', 'true');
    wrap.setAttribute('aria-labelledby', 'wnTitle');
    var card = el('div', 'wn-card');
    var grip = el('div', 'wn-grip');
    var head = el('div', 'wn-head');
    var h = el('h2', 'wn-title', T('wn.title'));
    h.id = 'wnTitle';
    var x = el('button', 'wn-x', '\u00d7');
    x.type = 'button';
    x.setAttribute('aria-label', T('wn.close'));
    head.appendChild(h);
    head.appendChild(x);
    var body = el('div', 'wn-body');
    body.tabIndex = 0;
    card.appendChild(grip);
    card.appendChild(head);
    card.appendChild(body);
    wrap.appendChild(card);
    document.body.appendChild(wrap);
    /* The page behind must not scroll or answer: the wheel and a finger outside the list do nothing, the list keeps
       its scroll to itself. (The root is not locked with overflow: hidden; Safari redraws the whole page for that.) */
    var hold = function (e) { if (!(e.target.closest && e.target.closest('.wn-body'))) { e.preventDefault(); } };
    wrap.addEventListener('wheel', hold, { passive: false });
    wrap.addEventListener('touchmove', hold, { passive: false });
    x.addEventListener('click', close);
    wrap.addEventListener('click', function (e) { if (e.target === wrap) { close(); } });
    var y0 = null, dy = 0;       // swipe down closes (from the head always, from the list only when it is at the top)
    card.addEventListener('touchstart', function (e) {
      y0 = (e.target.closest('.wn-body') && body.scrollTop > 0) ? null : e.touches[0].clientY;
      dy = 0;
    }, { passive: true });
    card.addEventListener('touchmove', function (e) {
      if (y0 == null) { return; }
      dy = e.touches[0].clientY - y0;
      if (dy > 0) { card.style.transform = 'translateY(' + dy + 'px)'; }
    }, { passive: true });
    card.addEventListener('touchend', function () {
      if (y0 == null) { return; }
      card.style.transform = '';
      if (dy > CLOSE_SWIPE) { close(); }
      y0 = null; dy = 0;
    }, { passive: true });
    wrap.addEventListener('keydown', function (e) {      // keep Tab inside the dialog
      if (e.key !== 'Tab') { return; }
      var f = Array.prototype.filter.call(wrap.querySelectorAll('button, a[href], input, select, [tabindex="0"]'),
        function (n) { return n.offsetParent !== null && !n.disabled; });
      if (!f.length) { return; }
      var a = f[0], z = f[f.length - 1];
      if (e.shiftKey && document.activeElement === a) { z.focus(); e.preventDefault(); }
      else if (!e.shiftKey && document.activeElement === z) { a.focus(); e.preventDefault(); }
    });
    return wrap;
  }

  function onKey(e) {
    if (e.key === 'Escape' && sheet && !sheet.hidden) { e.stopPropagation(); e.preventDefault(); close(); }
  }
  function close() {
    if (!sheet || sheet.hidden) { return; }
    sheet.hidden = true;
    document.removeEventListener('keydown', onKey, true);
    if (opener && opener.focus && document.contains(opener)) { opener.focus(); }
    opener = null;
    var done = onClosed;
    onClosed = null;
    if (done) { done(); }
  }

  /* In full screen the browser shows only the full-screen element and what lies inside it: the window goes into it
     while there is one and back to the page when it ends. */
  function fsEl() { return document.fullscreenElement || document.webkitFullscreenElement || null; }
  function place() {
    if (!sheet) { return; }
    var host = fsEl() || document.body;
    if (sheet.parentNode !== host) { host.appendChild(sheet); }
  }
  ['fullscreenchange', 'webkitfullscreenchange'].forEach(function (ev) {
    document.addEventListener(ev, function () {
      if (!sheet) { return; }
      var focus = !sheet.hidden && sheet.contains(document.activeElement);
      place();
      if (focus) { sheet.querySelector('.wn-x').focus({ preventScroll: true }); }
    });
  });

  /* The window itself, with a title and an empty list; returns that list. */
  function raise(from, title) {
    opener = from || document.activeElement;
    onClosed = null;
    if (!sheet) { sheet = build(); }
    place();
    sheet.querySelector('.wn-title').textContent = title;
    sheet.querySelector('.wn-x').setAttribute('aria-label', T('wn.close'));
    var body = sheet.querySelector('.wn-body');
    body.textContent = '';
    sheet.hidden = false;
    document.addEventListener('keydown', onKey, true);
    sheet.querySelector('.wn-x').focus({ preventScroll: true });
    return body;
  }

  function show(title, node, opts) {
    var body = raise(opts && opts.from, title);
    onClosed = (opts && opts.onClose) || null;
    body.appendChild(node);
    body.scrollTop = 0;
  }

  function open(from) {
    var cur = runningVersion();
    var body = raise(from, T('wn.title'));
    body.appendChild(el('p', 'wn-note', T('wn.loading')));
    var code = lang();
    load(code, cur).then(function (d) {
      if (sheet.hidden) { return; }
      body.textContent = '';
      render(body, d, cur, { shown: 0, month: '' }, false);
      body.scrollTop = 0;
    }, function () {
      body.textContent = '';
      body.appendChild(el('p', 'wn-note', T('wn.error')));
    });
  }

  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('[data-whatsnew]');
    if (b) { e.preventDefault(); open(b); }
  });
  window.WhatsNew = { open: open, show: show, close: close, isOpen: function () { return !!sheet && !sheet.hidden; } };
})();
