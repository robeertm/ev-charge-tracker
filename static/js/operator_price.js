// Price of an operator on a given day: the tariff valid that day, else the
// flat price from Settings. Asked from the server (/api/operator-price) so
// every charge form shows the same figure and says where it comes from.
(function () {
  function fmtDate(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
    return m ? m[3] + '.' + m[2] + '.' + m[1] : '';
  }
  // What the page knows besides the price: where the operator came from
  // (position) and the place name typed in the form.
  var state = {detected: false, placeEl: null};
  function priceText(res) {
    var T = window.EV_OPP_I18N || {};
    return String(res.eur_kwh).replace('.', ',') + ' ' + (T.unit || '€/kWh');
  }
  // "EnBW · Fast charging town · 0,37 €/kWh (your tariff, valid since 16.12.2026) · detected at the position"
  function hintText(res) {
    var T = window.EV_OPP_I18N || {};
    if (!res || res.eur_kwh == null) return '';
    var label = res.source === 'tariff'
      ? (T.own_tariff || 'your tariff, valid since {date}').replace('{date}', fmtDate(res.ab))
      : (T.flat_short || 'flat price');
    var parts = [];
    if (res.operator) parts.push(res.operator);
    var place = state.placeEl ? (state.placeEl.value || '').trim() : '';
    if (place) parts.push(place);
    parts.push(priceText(res) + ' (' + label + ')');
    if (state.detected) parts.push(T.detected || 'detected at the position');
    return parts.join(' · ');
  }
  var seq = 0;
  // Resolves to {eur_kwh, source, ab} or null (unknown operator / error).
  // Late answers of an outdated question are dropped (resolve null).
  function lookup(operator, day) {
    var mine = ++seq;
    if (!operator) return Promise.resolve(null);
    var url = '/api/operator-price?operator=' + encodeURIComponent(operator) +
      '&date=' + encodeURIComponent(day || '');
    return fetch(url, {credentials: 'same-origin'})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { if (j) j.operator = operator; return (mine === seq && j && j.eur_kwh != null) ? j : null; })
      .catch(function () { return null; });
  }
  function show(el, res) {
    if (!el) return;
    var txt = hintText(res);
    el.textContent = txt;
    el.classList.toggle('d-none', !txt);
  }
  function fmtPrice(v) { return Number(v).toFixed(4).replace(/\.?0+$/, ''); }
  // The price field is read-only while it comes from the tariff; "Only this
  // charge differs" opens it and marks the charge as set by hand.
  // o: {price, flag, btn, tariff}
  function controls(o) {
    var manual = false;
    var dirty = false;
    function lock(on) {
      if (o.price) { o.price.readOnly = on; o.price.classList.toggle('bg-body-tertiary', on); }
      if (o.btn) o.btn.classList.toggle('d-none', !on);
    }
    if (o.btn) o.btn.addEventListener('click', function () {
      manual = true;
      if (o.flag) o.flag.value = '1';
      lock(false);
      o.price.focus();
    });
    if (o.tariff) o.tariff.addEventListener('change', function () { dirty = true; });
    return {
      isManual: function () { return manual; },
      // Returns true when the tariff price was written into the field.
      fill: function (res) {
        if (o.tariff && res.tariff_id && !dirty) o.tariff.value = String(res.tariff_id);
        if (manual) return false;
        o.price.value = fmtPrice(res.eur_kwh);
        lock(true);
        return true;
      },
      none: function () { if (!manual) lock(false); },
      reset: function () {
        manual = false; dirty = false;
        if (o.flag) o.flag.value = '';
        lock(false);
      }
    };
  }
  window.EVOperatorPrice = {lookup: lookup, hintText: hintText, show: show,
                            controls: controls, state: state};
})();
