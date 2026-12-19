// Price of an operator on a given day: the tariff valid that day, else the
// flat price from Settings. Asked from the server (/api/operator-price) so
// every charge form shows the same figure and says where it comes from.
(function () {
  function fmtDate(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
    return m ? m[3] + '.' + m[2] + '.' + m[1] : '';
  }
  function hintText(res) {
    var T = window.EV_OPP_I18N || {};
    if (!res || res.eur_kwh == null) return '';
    var price = String(res.eur_kwh).replace('.', ',');
    if (res.source === 'tariff') {
      return price + ' ' + (T.unit || '€/kWh') + ' · ' +
        (T.tariff || 'Tariff valid since {date}').replace('{date}', fmtDate(res.ab));
    }
    return price + ' ' + (T.unit || '€/kWh') + ' · ' + (T.flat || 'Flat price from the settings');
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
      .then(function (j) { return (mine === seq && j && j.eur_kwh != null) ? j : null; })
      .catch(function () { return null; });
  }
  function show(el, res) {
    if (!el) return;
    var txt = hintText(res);
    el.textContent = txt;
    el.classList.toggle('d-none', !txt);
  }
  window.EVOperatorPrice = {lookup: lookup, hintText: hintText, show: show};
})();
