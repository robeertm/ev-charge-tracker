// The price dialog of a charge (templates/_price_dialog.html) and the small
// buttons around the estimated prices. Everything is delegated: a page only
// needs elements with data-price-for / data-price-accept / data-price-call.
(function () {
  'use strict';
  var T = window.PEST_I18N || {}, U = window.U, el = function (id) { return document.getElementById(id); };
  var form = el('priceDialogForm'), info = null;
  if (!form) return;

  function fill(text, vars) {
    return (text || '').replace(/\{(\w+)\}/g, function (m, k) { return k in vars ? vars[k] : m; });
  }
  function show(id, on) { el(id).classList.toggle('d-none', !on); }
  function price() {
    var v = parseFloat(el('pdEur').value.trim().replace(',', '.'));
    return isFinite(v) && v >= 0 ? v : null;
  }
  function kind() {
    var r = form.querySelector('input[name="pdKind"]:checked');
    return r ? r.value : '';
  }
  function plain(v) {
    return v == null ? '' : String(+(+v).toFixed(4)).replace('.', U.lang === 'en' ? '.' : ',');
  }
  function kwh(v) { return U.fmt(v, 1); }
  function fail(text) {
    el('pdError').textContent = text || '';
    show('pdError', !!text);
  }
  function send(url, body) {
    return fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
                       body: JSON.stringify(body || {})})
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); });
  }

  function redraw() {
    if (!info) return;
    var p = price(), k = kind();
    el('pdTotal').textContent = p == null || !info.kwh ? '' :
      fill(info.kwh_derived ? T.total_soc : T.total, {kwh: kwh(info.kwh), sum: U.money(p * info.kwh, 2)});
    show('pdNameBox', !info.place && (k === 'favorite' || k === 'work'));
    el('pdPlaceHint').textContent = k ? fill(info.place ? T.place_known : T.place_hint,
                                             {place: info.place ? info.place.name : ''}) : '';
    var sum = p == null ? '' : U.money(p * info.others_kwh, 2);
    show('pdAllBox', info.others > 0);
    el('pdAllText').textContent = fill(info.others === 1 ? T.all_one : T.all,
                                       {n: info.others, kwh: kwh(info.others_kwh), sum: sum || '–'});
  }

  function open(id) {
    fail('');
    fetch('/api/charges/' + id + '/price').then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    }).then(function (d) {
      info = d;
      var where = [d.date ? U.day ? U.day(d.date) : new Date(d.date + 'T12:00').toLocaleDateString(U.lang) : '',
                   d.type, d.operator, d.name].filter(function (x, i, a) { return x && a.indexOf(x) === i; });
      el('pdCharge').textContent = where.join(' · ');
      el('pdWhy').textContent = d.estimated ? d.why : '';
      show('pdWhy', d.estimated && !!d.why);
      el('pdEur').value = plain(d.eur);
      form.querySelectorAll('input[name="pdKind"]').forEach(function (r) {
        var ok = !r.value || d.kinds.indexOf(r.value) >= 0;
        r.disabled = !ok;
        r.nextElementSibling.classList.toggle('d-none', !ok);
        r.checked = r.value === (d.guess || '');
      });
      show('pdPlaceBox', d.kinds.length > 0);
      el('pdName').value = '';
      el('pdAll').checked = true;
      var list = el('pdOperatorList');
      list.textContent = '';
      (d.candidates || []).forEach(function (c) {
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'btn btn-outline-primary text-start pd-op';
        b.textContent = [c.operator, fill(T.away, {m: Math.round(c.distance_m)}),
                         c.power_kw ? Math.round(c.power_kw) + ' kW' : ''].filter(Boolean).join(' · ');
        b.addEventListener('click', function () {
          send('/api/charges/' + d.id + '/operator', {operator: c.operator})
            .then(function () { location.reload(); }, function () { fail(T.failed); });
        });
        list.appendChild(b);
      });
      show('pdOperators', (d.candidates || []).length > 1);
      redraw();
      bootstrap.Modal.getOrCreateInstance(el('priceDialog')).show();
    }).catch(function () { window.alert(T.failed); });
  }

  form.addEventListener('input', function () { fail(''); redraw(); });
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var p = price();
    if (p == null) { fail(T.bad_price); el('pdEur').focus(); return; }
    el('pdSave').disabled = true;
    send('/api/charges/' + info.id + '/price', {
      eur: p, place: kind(), name: el('pdName').value.trim(), all: info.others > 0 && el('pdAll').checked
    }).then(function () { location.reload(); }, function () {
      el('pdSave').disabled = false;
      fail(T.failed);
    });
  });

  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('[data-price-for],[data-price-accept],[data-price-call]');
    if (!b) return;
    e.preventDefault();
    if (b.dataset.priceFor) { open(b.dataset.priceFor); return; }
    if (b.dataset.priceAsk && !window.confirm(b.dataset.priceAsk)) return;
    b.disabled = true;
    var call = b.dataset.priceAccept ? ['/api/charges/' + b.dataset.priceAccept + '/accept', {}]
      : [b.dataset.priceCall, JSON.parse(b.dataset.priceBody || '{}')];
    send(call[0], call[1]).then(function () { location.reload(); }, function () {
      b.disabled = false;
      window.alert(T.failed);
    });
  });
})();
