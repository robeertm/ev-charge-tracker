/* Installable app: "Install as app" link in the footer.
 *  - Android / desktop Chromium: catches beforeinstallprompt, the link calls prompt().
 *  - iPhone / iPad: Apple has no install API, the link opens a short how-to dialog.
 *  - Hidden when the page already runs as an app, or after the user hid it.
 *  - Registers the (cache-free) service worker that browsers require for the prompt. */
(function () {
  'use strict';
  var KEY = 'ev_pwa_hidden';
  var wrap = document.getElementById('pwaInstallWrap');
  var btn = document.getElementById('pwaInstallBtn');
  var hide = document.getElementById('pwaInstallHide');
  var deferred = null;

  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () {});
    });
  }
  if (!wrap || !btn) { return; }

  function isStandalone() {
    return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
      window.navigator.standalone === true;
  }
  var ua = navigator.userAgent || '';
  var isIPad = /iPad/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  var isIOS = /iPhone|iPod/.test(ua) || isIPad;
  var hidden = false;
  try { hidden = localStorage.getItem(KEY) === '1'; } catch (e) { /* private mode */ }

  function show(on) { wrap.classList.toggle('d-none', !on || hidden || isStandalone()); }

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    deferred = e;
    show(true);
  });
  window.addEventListener('appinstalled', function () { deferred = null; show(false); });

  if (isIOS) {
    if (isIPad) {
      var pad = document.querySelector('#pwaIosModal .pwa-ios-pad');
      var phone = document.querySelector('#pwaIosModal .pwa-ios-phone');
      if (pad && phone) { pad.classList.remove('d-none'); phone.classList.add('d-none'); }
    }
    show(true);
  }

  btn.addEventListener('click', function (ev) {
    ev.preventDefault();
    if (deferred) {
      var p = deferred;
      deferred = null;
      p.prompt();
      if (p.userChoice) { p.userChoice.then(function () { show(false); }); }
      return;
    }
    var m = document.getElementById('pwaIosModal');
    if (m && window.bootstrap) { window.bootstrap.Modal.getOrCreateInstance(m).show(); }
  });
  if (hide) {
    hide.addEventListener('click', function () {
      hidden = true;
      try { localStorage.setItem(KEY, '1'); } catch (e) { /* ignore */ }
      show(false);
    });
  }
})();
