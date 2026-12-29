/* Comparison fuel car picker — car wizard (step 2) and the vehicle form.
 *
 * IcePick.mount(box, opts) renders into ``box``:
 *   - "which version?" when the spec table knows several powers for the car,
 *   - up to three suggestions with their reasons (tap = take it),
 *   - a search in the downloaded catalogue,
 *   - the source line (EEA, CC BY 4.0; or the fallback source),
 *   - while the database is still loading: a loading line that keeps
 *     asking until the table is there (the own value is always possible).
 * Strings come from the server (``window.ICE_T`` from _ice_pick.html, or
 * ``data-t`` on the box), already translated.
 *
 * opts.params()  → query for /api/ice/suggest (vehicle_id, brand, model,
 *                   power_kw, curb_kg, battery_kwh)
 * opts.onPick(c) → c = {g_km, label} when a car was taken
 * opts.current() → {g_km, label, source} of the form, to mark the taken row
 * Returns {refresh()}.
 */
(function () {
  'use strict';
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
    });
  }
  function fill(s, o) {
    return String(s || '').replace(/\{(\w+)\}/g, function (m, k) { return o[k] != null ? o[k] : m; });
  }
  function gTxt(g) {
    var v = (window.U && U.r) ? U.r(g, 0) : g;
    var per = (window.U && U.mi) ? '/mi' : '/km';
    return ((window.U && U.fmt) ? U.fmt(v, 0) : v) + '\u00a0g' + per;
  }

  function mount(box, opts) {
    var T = window.ICE_T || {};
    if (box.getAttribute('data-t')) {
      try { T = JSON.parse(box.getAttribute('data-t')); } catch (e) { /* keep ICE_T */ }
    }
    var variant = '';
    var seq = 0;
    var timer = null;
    var lastQuery = '';
    var waits = 0;
    var waitTimer = null;

    box.innerHTML =
      '<div class="ice-head"><div class="fw-semibold small"><i class="bi bi-fuel-pump me-1" aria-hidden="true"></i>' + esc(T.title) + '</div>' +
      '<div class="form-text mt-0">' + esc(T.intro) + '</div></div>' +
      '<div class="ice-variant mt-2" hidden><label class="form-label small mb-1">' + esc(T.which_version) + '</label>' +
      '<select class="form-select form-select-sm ice-variant-sel"></select></div>' +
      '<div class="ice-msg small text-muted mt-2" hidden></div>' +
      '<div class="ice-list mt-2" role="list"></div>' +
      '<div class="mt-2"><input type="search" class="form-control form-control-sm ice-search" autocomplete="off" placeholder="' + esc(T.search_ph) + '" aria-label="' + esc(T.search_ph) + '"></div>' +
      '<div class="ice-results mt-1" role="list"></div>' +
      '<div class="ice-src form-text mt-2"></div>';

    var vBox = box.querySelector('.ice-variant');
    var vSel = box.querySelector('.ice-variant-sel');
    var msg = box.querySelector('.ice-msg');
    var list = box.querySelector('.ice-list');
    var search = box.querySelector('.ice-search');
    var results = box.querySelector('.ice-results');
    var src = box.querySelector('.ice-src');

    function reasonText(r) {
      if (r.code === 'power') return fill(T.reason_power, {ice: r.ice_kw, ev: r.ev_kw}).replace(/(\d) kW/g, '$1\u00a0kW');
      if (r.code === 'mass') return T.reason_mass;
      if (r.code === 'size') return T.reason_size;
      if (r.code === 'body') return T.reason_body;
      return '';
    }
    function isCurrent(c) {
      var cur = (opts.current && opts.current()) || {};
      return (cur.source === 'catalog' || cur.source === 'auto') && String(cur.label || '').toLowerCase() === String(c.label || '').toLowerCase() &&
             Math.round(+cur.g_km || 0) === Math.round(+c.co2_g_km || 0);
    }
    function row(c, withReasons) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'ice-row btn btn-outline-secondary w-100 text-start' + (isCurrent(c) ? ' active' : '');
      b.setAttribute('role', 'listitem');
      b.setAttribute('aria-pressed', isCurrent(c) ? 'true' : 'false');
      var facts = [];
      if (c.kw) facts.push(c.kw + ' kW (' + c.ps + ' PS)');
      if (c.kg) facts.push((window.U ? U.fmt(c.kg, 0) : c.kg) + ' kg');
      if (c.fuel && T['fuel_' + c.fuel]) facts.push(T['fuel_' + c.fuel]);
      if (c.year) facts.push(c.year);
      var why = withReasons ? (c.reasons || []).map(reasonText).filter(Boolean).join(' · ') : '';
      b.innerHTML =
        '<span class="d-flex justify-content-between align-items-baseline gap-2">' +
        '<span class="fw-semibold ice-name">' + esc(c.label) + '</span>' +
        '<span class="text-nowrap fw-semibold">' + esc(gTxt(c.co2_g_km)) + '</span></span>' +
        '<span class="d-block small ice-facts">' + esc(facts.join(' · ')) + (why ? '<br>' + esc(why) : '') + '</span>';
      b.addEventListener('click', function () {
        opts.onPick({g_km: c.co2_g_km, label: c.label});
        box.querySelectorAll('.ice-row').forEach(function (x) {
          x.classList.remove('active'); x.setAttribute('aria-pressed', 'false');
        });
        b.classList.add('active'); b.setAttribute('aria-pressed', 'true');
      });
      return b;
    }
    function say(text, loading) {
      msg.classList.toggle('ice-loading', !!loading);
      msg.innerHTML = loading
        ? '<span class="spinner-border spinner-border-sm" role="status" aria-hidden="true"></span><span>' + esc(text) + '</span>'
        : esc(text || '');
      msg.hidden = !text;
    }
    function dateTxt(iso) {
      if (!iso) return '';
      var d = new Date(iso);
      return isNaN(d) ? iso : d.toLocaleDateString(document.documentElement.lang || undefined);
    }
    function render(d) {
      var prof = d.profile || {};
      var cat = d.catalog || {};
      var variants = prof.variants || [];
      if (variants.length) {
        var keep = variant;
        vSel.innerHTML = '<option value="">' + esc(T.pick_version) + '</option>' + variants.map(function (v) {
          return '<option value="' + esc(v.variant) + '">' + esc((v.name || v.variant) + ' · ' + v.power_kw + ' kW') + '</option>';
        }).join('');
        vSel.value = keep;
        vBox.hidden = false;
      } else if (!variant) {
        vBox.hidden = true;
      }
      list.innerHTML = '';
      var sugg = d.suggestions || [];
      clearTimeout(waitTimer);
      if (!cat.available && cat.running && waits < 45) {
        // the first table is being fetched right now: ask again shortly
        say(T.loading || T.no_catalog, true);
        waits++;
        waitTimer = setTimeout(function () { lastQuery = ''; refresh(); }, 4000);
      } else if (!cat.available) say(T.no_catalog);
      else if (!prof.power_kw) say(variants.length ? '' : T.need_power);
      else if (!sugg.length) say(T.none_found);
      else say('');
      sugg.forEach(function (c) { list.appendChild(row(c, true)); });
      search.disabled = !cat.available;
      var bits;
      if (cat.source_id === 'fallback') {
        bits = [T.source_fallback || T.source];
        if (cat.source_date) bits.push(fill(T.stand_fallback, {date: dateTxt(cat.source_date)}));
      } else {
        bits = [T.source];
        if (cat.years && cat.years.length) bits.push(fill(T.stand, {years: cat.years.join(', ')}));
      }
      src.textContent = bits.join(' · ');
    }
    function refresh() {
      clearTimeout(timer);
      timer = setTimeout(function () {
        var p = opts.params() || {};
        if (variant) p.variant = variant;
        var qs = Object.keys(p).filter(function (k) { return p[k] != null && p[k] !== ''; })
          .map(function (k) { return encodeURIComponent(k) + '=' + encodeURIComponent(p[k]); }).join('&');
        if (qs === lastQuery) return;
        lastQuery = qs;
        var mine = ++seq;
        fetch('/api/ice/suggest?' + qs, {method: 'POST'}).then(function (r) { return r.json(); }).then(function (d) {
          if (mine !== seq) return;
          if (d.profile && d.profile.power_kw && opts.onProfile) opts.onProfile(d.profile);
          render(d);
        }).catch(function () { if (mine === seq) say(T.no_catalog); });
      }, 250);
    }
    vSel.addEventListener('change', function () { variant = vSel.value; refresh(); });
    var sTimer = null;
    search.addEventListener('input', function () {
      clearTimeout(sTimer);
      sTimer = setTimeout(function () {
        var term = search.value.trim();
        results.innerHTML = '';
        if (term.length < 2) return;
        fetch('/api/ice/search?q=' + encodeURIComponent(term)).then(function (r) { return r.json(); }).then(function (d) {
          results.innerHTML = '';
          var rows = (d.results || []).slice(0, 8);
          if (!rows.length) {
            var none = document.createElement('div');
            none.className = 'small text-muted'; none.textContent = T.search_none;
            results.appendChild(none);
          }
          rows.forEach(function (c) { results.appendChild(row(c, false)); });
        }).catch(function () {});
      }, 250);
    });
    refresh();
    return {refresh: function () { lastQuery = ''; refresh(); }, soft: refresh};
  }

  window.IcePick = {mount: mount};
})();
