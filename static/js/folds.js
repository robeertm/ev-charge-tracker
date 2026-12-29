/* Sections that fold (<details class="ev-fold" data-fold="id">, _tiles.html).
   Open or closed is remembered on this device. Loaded in the head: evFold()
   runs while the page is parsed, so nothing jumps after the first paint.
   /?open=all shows every section once (nothing is remembered), a link to
   #id opens that section. */
(function () {
    'use strict';
    var KEY = 'ev_folds', state = {};
    try { state = JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { state = {}; }
    var all = /[?&]open=all(&|$)/.test(location.search);

    window.evFold = function (el) {
        var id = el.dataset.fold;
        if (all || location.hash === '#' + id) el.open = true;
        else if (typeof state[id] === 'boolean') el.open = state[id];
    };

    // charts and maps inside read their size anew once they have one
    document.addEventListener('toggle', function (e) {
        if (e.target.matches && e.target.matches('.ev-fold') && e.target.open) window.dispatchEvent(new Event('resize'));
    }, true);

    // only what the user does is remembered
    document.addEventListener('click', function (e) {
        var head = e.target.closest && e.target.closest('.ev-fold > summary');
        if (!head || all) return;
        var el = head.parentElement;
        setTimeout(function () {
            state[el.dataset.fold] = el.open;
            try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (err) { /* private mode */ }
        }, 0);
    });

    window.addEventListener('hashchange', function () {
        var el = location.hash.length > 1 && document.getElementById(location.hash.slice(1));
        if (el && el.matches('.ev-fold')) { el.open = true; el.scrollIntoView(); }
    });
    window.addEventListener('beforeprint', function () {
        document.querySelectorAll('.ev-fold').forEach(function (el) { el.open = true; });
    });
})();
