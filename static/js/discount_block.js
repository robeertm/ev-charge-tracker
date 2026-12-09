/* v3.0.232 — the "apply a discount" section of the charge form.
 *
 * Fills the choice from the provider and date of the form it sits in, keeps a
 * choice the person made, preselects only an unambiguous fit (the server says
 * which), and shows what the choice is worth. Nothing is booked from here. */
(function () {
  'use strict';
  function $(root, sel) { return root.querySelector(sel); }
  function num(v) { var x = parseFloat(String(v == null ? '' : v).replace(',', '.')); return isNaN(x) ? null : x; }

  function init(block) {
    if (block.dataset.discReady) return;
    block.dataset.discReady = '1';
    var form = block.closest('form');
    if (!form) return;
    var T = {};
    try { T = JSON.parse(block.getAttribute('data-t') || '{}'); } catch (e) { T = {}; }
    var sel = $(block, '.disc-select');
    var ptsBox = $(block, '.disc-points');
    var pts = $(block, '[name=discount_points]');
    var prev = $(block, '.disc-preview');
    var credit = $(block, '.disc-credit');
    var creditSel = $(block, '.disc-credit-select');
    var options = [];
    var timer = null;

    function f(name) { return form.querySelector('[name=' + name + ']'); }
    function chargeId() {
      var m = /\/edit\/(\d+)/.exec(form.getAttribute('action') || form.action || '');
      return m ? m[1] : '';
    }
    function leftText(o) {
      if (o.kind === 'voucher') return U.money(o.left, 2);
      if (o.kind === 'kwh') return U.fmt(o.left, 1) + ' kWh';
      if (o.kind === 'points') return U.fmt(o.left, 0) + ' P';
      var s = U.fmt(o.percent, 0) + ' %';
      return o.left > 1 ? s + ' · ' + U.fmt(o.left, 0) + '×' : s;
    }
    function nameOf(o) { return o.label || T['kind_' + o.kind] || o.kind; }
    function render(selected) {
      var keep = selected != null ? String(selected) : sel.value;
      sel.innerHTML = '';
      var none = document.createElement('option');
      none.value = ''; none.textContent = options.length ? T.none : T.no_match;
      sel.appendChild(none);
      options.forEach(function (o) {
        var op = document.createElement('option');
        op.value = o.id;
        op.dataset.kind = o.kind;
        op.textContent = nameOf(o) + ' · ' + (T.left || '{left}').replace('{left}', leftText(o)) +
          (o.current ? ' · ' + T.current : '');
        op.dataset.until = o.valid_until || '';
        sel.appendChild(op);
      });
      if (keep && sel.querySelector('option[value="' + keep + '"]')) sel.value = keep; else sel.value = '';
      sync();
    }
    function sync() {
      var o = sel.selectedOptions[0];
      var isPts = !!(o && o.dataset.kind === 'points');
      ptsBox.hidden = !isPts;
      if (!isPts) pts.value = '';
      preview();
    }
    function preview() {
      if (!sel.value) { prev.textContent = ''; return; }
      var q = new URLSearchParams({
        discount_id: sel.value, charge_id: chargeId(),
        kwh: (f('kwh_loaded') || {}).value || '', eur_per_kwh: (f('eur_per_kwh') || {}).value || '',
        start_fee: (f('start_fee_eur') || {}).value || '', blocking_fee: (f('blocking_fee_eur') || {}).value || '',
        points: pts.value || ''
      });
      fetch('/api/discounts/preview?' + q.toString()).then(function (r) { return r.json(); }).then(function (d) {
        var until = sel.selectedOptions[0] && sel.selectedOptions[0].dataset.until;
        prev.textContent = (T.preview || '').replace('{eur}', U.money(d.eur, 2)).replace('{net}', U.money(d.net, 2)) +
          (until ? ' · ' + T.valid_until + ' ' + until : '');
      }).catch(function () { prev.textContent = ''; });
    }
    function refresh() {
      var op = (f('operator') || {}).value || '';
      var q = new URLSearchParams({ operator: op, date: (f('date') || {}).value || '', charge_id: chargeId() });
      fetch('/api/discounts/options?' + q.toString()).then(function (r) { return r.json(); }).then(function (d) {
        options = d.options || [];
        var current = options.filter(function (o) { return o.current; })[0];
        var chosen = sel.value && options.some(function (o) { return String(o.id) === sel.value; })
          ? sel.value : (current ? current.id : (d.selected != null ? d.selected : ''));
        render(chosen);
        creditSel.innerHTML = '';
        (d.accounts || []).forEach(function (a) {
          var op2 = document.createElement('option');
          op2.value = a.id; op2.textContent = a.label || T.kind_points;
          creditSel.appendChild(op2);
        });
        credit.hidden = !(d.accounts || []).length;
      }).catch(function () { /* the form works without a discount */ });
    }
    function later() { clearTimeout(timer); timer = setTimeout(refresh, 150); }
    function laterPreview() { clearTimeout(timer); timer = setTimeout(preview, 200); }

    sel.addEventListener('change', sync);
    pts.addEventListener('input', laterPreview);
    ['kwh_loaded', 'eur_per_kwh', 'start_fee_eur', 'blocking_fee_eur'].forEach(function (n) {
      var el = f(n); if (el) el.addEventListener('input', laterPreview);
    });
    ['operator', 'date'].forEach(function (n) {
      var el = f(n); if (el) { el.addEventListener('change', later); el.addEventListener('input', later); }
    });
    // The provider field is a hidden input the page's own script sets.
    var opEl = f('operator');
    if (opEl) {
      var last = opEl.value;
      setInterval(function () { if (opEl.value !== last) { last = opEl.value; later(); } }, 400);
    }
    block._discRefresh = refresh;
    refresh();
  }

  window.discBlocksRefresh = function (root) {
    (root || document).querySelectorAll('[data-disc-block]').forEach(function (b) {
      if (b._discRefresh) b._discRefresh();
    });
  };
  function boot() { document.querySelectorAll('[data-disc-block]').forEach(init); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
