// Loaded first on every page. Marks each request that changes something as
// sent by the app itself (services/origin_guard.py): a header for background
// requests, a hidden field for forms. And says out loud when the server
// refused one, because a button would otherwise just seem to do nothing.
(function () {
  'use strict';
  var HEADER = 'X-EV-Request';
  var script = document.currentScript;
  var closeLabel = (script && script.dataset.close) || '×';
  var meta = document.querySelector('meta[name="own-page"]');

  function needsMark(method, url) {
    if (/^(GET|HEAD|OPTIONS|TRACE)$/i.test(method || 'GET')) return false;
    try { return new URL(url, document.baseURI).origin === location.origin; } catch (e) { return false; }
  }

  // ── forms, also those a script builds and sends ──
  function markForm(form, button) {
    var method = (button && button.getAttribute('formmethod')) || form.getAttribute('method');
    var action = (button && button.getAttribute('formaction')) || form.getAttribute('action') || '';
    if (!meta || !needsMark(method, action)) return;
    var field = form.querySelector('input[name="' + meta.dataset.field + '"]');
    if (!field) {
      field = document.createElement('input');
      field.type = 'hidden';
      field.name = meta.dataset.field;
      form.appendChild(field);
    }
    field.value = meta.content;
  }
  document.addEventListener('submit', function (e) { markForm(e.target, e.submitter); }, true);
  var submit = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () { markForm(this); return submit.call(this); };

  // ── a link that does something (sign out) ──
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[data-post]');
    if (!a) return;
    e.preventDefault();
    var form = document.createElement('form');
    form.method = 'POST';
    form.action = a.getAttribute('href');
    document.body.appendChild(form);
    form.submit();
  });

  // ── background requests ──
  function show(text) {
    var box = document.getElementById('origin-notice');
    if (!box) {
      box = document.createElement('div');
      box.id = 'origin-notice';
      box.className = 'alert alert-danger alert-dismissible shadow';
      box.setAttribute('role', 'alert');
      box.style.cssText = 'position:fixed;z-index:2000;left:12px;right:12px;margin:0 auto;max-width:640px;' +
        'top:calc(12px + env(safe-area-inset-top, 0px));overflow-wrap:anywhere';
      var body = document.createElement('div');
      var close = document.createElement('button');
      close.type = 'button';
      close.className = 'btn-close';
      close.setAttribute('aria-label', closeLabel);
      close.addEventListener('click', function () { box.remove(); });
      box.append(body, close);
      document.body.appendChild(box);
    }
    box.firstChild.textContent = text;
  }

  var send = window.fetch;
  if (send) window.fetch = function (input, init) {
    var isRequest = typeof Request !== 'undefined' && input instanceof Request;
    if (needsMark((init && init.method) || (isRequest && input.method), isRequest ? input.url : input)) {
      var headers = new Headers((init && init.headers) || (isRequest ? input.headers : undefined));
      headers.set(HEADER, '1');
      init = Object.assign({}, init, { headers: headers });
    }
    return send.call(this, input, init).then(function (res) {
      if (res.status === 403 && res.headers.get('X-EV-Refused')) {
        res.clone().json().then(function (j) { if (j && j.error) show(j.error); }).catch(function () {});
      }
      return res;
    });
  };

  var open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url) {
    var out = open.apply(this, arguments);
    if (needsMark(method, url)) this.setRequestHeader(HEADER, '1');
    return out;
  };
})();
