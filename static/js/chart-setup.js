/* Shared Chart.js settings for every page that draws charts (v3.0.222).
 *
 * Loaded right after chart.umd.js, before the page creates its charts.
 *
 * Why: measured in WebKit at a phone's pixel density (3), a chart whose
 * pixels change at the moment it scrolls into view is shown for a fraction
 * of a second at the wrong scale (giant axis labels, bars cut off) or empty,
 * until the next paint. Every Chart.js resize clears and redraws the canvas,
 * so the rule here is: draw once, settle once, and never redraw a chart
 * whose size did not change.
 *
 *  - responsive + maintainAspectRatio false: the chart fills the fixed-height
 *    box around it (every chart container on these pages has a fixed height).
 *  - resizeDelay: while the page is still settling (live tiles, energy card,
 *    highlights loading in) the container may change several times; the chart
 *    resizes once, after the last change, instead of once per step.
 *  - A chart that was created while its box had no width (hidden tab,
 *    collapsed card) is sized when it becomes visible. A chart whose size is
 *    right is not repainted (resize() is a no-op then).
 *  - Axis and legend text is capped on narrow screens. Axis text follows the
 *    CURRENT width (a phone turned upright after the page loaded wide must not
 *    keep desktop-sized labels), and charts re-evaluate when the width class
 *    changes.
 *  - A chart follows a changed window (phone turned, window narrowed) even
 *    when the browser is not painting frames: Chart.js' own resize waits for
 *    requestAnimationFrame, which a busy WebKit may not deliver for seconds,
 *    leaving a canvas wider than its card (cut off, big labels). A timer on the
 *    window events calls chart.resize() itself; it is a no-op when the size is
 *    already right.
 *  - Axis labels never repeat (v3.0.269): evAxisTick() takes the number of
 *    decimals from the tick step, so a -3 … 2 kg axis reads -3, -2.5, -2 …
 *    instead of "2 kg, 2 kg, 1 kg, 1 kg".
 *  - No animation at all (v3.0.272). Chart.js draws an animated chart only
 *    inside requestAnimationFrame callbacks. Measured in WebKit at a phone's
 *    pixel density (3), cold start, screenshots as ground truth: with the
 *    animation 6 of 6 loads showed broken dashboard charts (giant axis
 *    labels, no line, or an empty card because the frames never came), with
 *    it switched off 0 of 6. Without animation every draw happens right
 *    away in the calling task and is correct. Same rule for every page.
 *  - Chart canvases are plain (CPU) canvases: their 2D context is created with
 *    willReadFrequently before Chart.js asks for it. With the GPU-backed
 *    canvas, WebKit at DPR 3 showed a chart redrawn from a timer or frame
 *    callback (window resized, phone turned, dark theme) three times too big
 *    with no line, in the turn test; with the plain canvas it did not, and
 *    0 in the repeated stand (tests/test_chart_axis_and_resize.py).
 *  - A page restored from the back/forward cache redraws its charts once.
 *  - A line in a bar chart (average, consumption, trips) is drawn on top of
 *    the bars, not half hidden behind them, and its legend entry is a line
 *    instead of a grey box.
 */
(function () {
    'use strict';
    // Three-label axis (top, middle, bottom) for the small SVG tiles: round
    // numbers only, the middle one included, and a percent axis never above
    // `cap` (100 %) or below 0. No Chart.js needed.
    //   evNiceAxis(32, 90, 100)  -> {lo: 0, hi: 100}      (no "103 %")
    //   evNiceAxis(122, 376)     -> {lo: 120, hi: 420}    (120 / 270 / 420)
    var STEPS = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8];
    function decimals(v) {
        for (var d = 0; d < 4; d++) if (Math.abs(v * Math.pow(10, d) - Math.round(v * Math.pow(10, d))) < 1e-6) return d;
        return 4;
    }
    function niceBelow(v) {                              // 1, 2 or 5 x 10^k, not above v
        var m = Math.pow(10, Math.floor(Math.log10(v))), f = v / m;
        return (f >= 5 ? 5 : f >= 2 ? 2 : 1) * m;
    }
    window.evNiceAxis = function (min, max, cap) {
        if (!isFinite(min) || !isFinite(max)) return {lo: 0, hi: 1, dec: 0};
        if (max - min < 1e-9) { var w = Math.max(Math.abs(max) * 0.02, 1); min -= w; max += w; }
        if (cap != null) { min = Math.max(0, min); max = Math.min(cap, max); }
        var half = (max - min) / 2, mag = Math.pow(10, Math.floor(Math.log10(half))), lo = min, hi = max, s = half;
        outer:
        for (var m = mag; m <= mag * 100; m *= 10) {
            for (var i = 0; i < STEPS.length; i++) {
                s = STEPS[i] * m;
                if (s < half - 1e-9) continue;
                var g = niceBelow(s / 5);                // the bottom label sits on a round grid
                lo = Math.floor(min / g + 1e-9) * g;
                if (min >= 0 && lo < 0) lo = 0;
                hi = lo + 2 * s;
                if (cap != null && hi > cap) { hi = cap; lo = Math.max(0, cap - 2 * s); }
                if (hi >= max - 1e-9 && lo <= min + 1e-9) break outer;
            }
        }
        lo = +lo.toFixed(6); hi = +hi.toFixed(6);
        return {lo: lo, hi: hi, dec: Math.max(decimals(lo), decimals(hi), decimals((lo + hi) / 2))};
    };
})();

(function () {
    'use strict';
    if (!window.Chart) return;
    var mq = function (q) { return !!(window.matchMedia && window.matchMedia(q).matches); };
    var narrow = mq('(max-width: 576px)');
    var CAP = narrow ? 10 : 13;

    Chart.defaults.responsive = true;
    // Axis ticks and tooltips format numbers in the page language (1.234 / 1,234)
    if (window.U && U.lang) Chart.defaults.locale = U.lang;
    Chart.defaults.maintainAspectRatio = false;
    Chart.defaults.resizeDelay = 150;
    if (narrow) Chart.defaults.font.size = 10;
    // v3.0.272: never animate (see top). Pages must not switch it back on.
    Chart.defaults.animation = false;
    // v3.0.283: one chart look on every page (design system in custom.css):
    // the system font, muted axis text, hairline grid lines and a calm, dark
    // tooltip with rounded corners. Colours a page sets itself still win.
    var rootEl = (typeof document !== 'undefined' && document.documentElement) || null;
    var darkTheme = !!(rootEl && rootEl.getAttribute && rootEl.getAttribute('data-bs-theme') === 'dark');
    Chart.defaults.font.family = 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif';
    Chart.defaults.color = darkTheme ? '#adb5bd' : '#5c636a';
    Chart.defaults.borderColor = darkTheme ? 'rgba(255, 255, 255, 0.09)' : 'rgba(16, 24, 40, 0.08)';
    var tip = Chart.defaults.plugins && Chart.defaults.plugins.tooltip;
    if (tip) {
        tip.backgroundColor = darkTheme ? 'rgba(240, 243, 246, 0.96)' : 'rgba(16, 24, 40, 0.92)';
        tip.titleColor = darkTheme ? '#101828' : '#ffffff';
        tip.bodyColor = darkTheme ? '#101828' : '#ffffff';
        tip.footerColor = darkTheme ? '#101828' : '#ffffff';
        tip.padding = 10;
        tip.cornerRadius = 8;
        tip.boxPadding = 4;
    }
    // v3.0.272: plain canvas for every chart (see top). The first getContext
    // call fixes the options; Chart.js' own call then gets this context.
    if (Chart.DomPlatform && Chart.DomPlatform.prototype.acquireContext) {
        var acquire = Chart.DomPlatform.prototype.acquireContext;
        Chart.DomPlatform.prototype.acquireContext = function (canvas, opts) {
            try {
                if (canvas && canvas.getContext && !canvas.__evCtx) {
                    canvas.getContext('2d', {willReadFrequently: true});
                    canvas.__evCtx = true;
                }
            } catch (e) { /* older browsers: plain getContext below */ }
            return acquire.call(this, canvas, opts);
        };
    }

    function capFont(f) {
        if (f && typeof f === 'object' && typeof f.size === 'number' && f.size > CAP) f.size = CAP;
    }

    // Axis text: scriptable, so it follows the width the chart has NOW.
    function liveFont(f) {
        if (!f || typeof f !== 'object' || typeof f.size !== 'number') return;
        var base = f.size;
        f.size = function () { return mq('(max-width: 576px)') ? Math.min(base, 10) : base; };
    }

    // Decimals an axis needs so that no two tick labels are equal: 0 while the
    // step is a whole number, otherwise as many as the smallest step shows.
    function tickDecimals(ticks, floor) {
        var vals = (ticks || []).map(function (t) { return t.value; }).filter(isFinite);
        var step = Infinity;
        for (var i = 1; i < vals.length; i++) {
            var d = Math.abs(vals[i] - vals[i - 1]);
            if (d > 1e-12 && d < step) step = d;
        }
        var nd = 0;
        if (isFinite(step)) {
            while (nd < 6 && Math.abs(step * Math.pow(10, nd) - Math.round(step * Math.pow(10, nd))) > 1e-6) nd++;
        }
        return Math.max(nd, floor || 0);
    }
    window.evTickDecimals = tickDecimals;
    // Tick callback: render(value, decimals) → label. floor = least decimals (money: 0).
    window.evAxisTick = function (render, floor) {
        return function (v, i, ticks) { return render(v, tickDecimals(ticks, floor)); };
    };

    function capOptions(o) {
        if (!o || typeof o !== 'object') return;
        var scales = o.scales || {};
        Object.keys(scales).forEach(function (k) {
            var s = scales[k] || {};
            if (s.ticks) liveFont(s.ticks.font);
            if (s.title) liveFont(s.title.font);
        });
        var lg = o.plugins && o.plugins.legend;
        if (lg && lg.labels) capFont(lg.labels.font);
    }

    function referenceLines(cfg) {
        var ds = (cfg.data && cfg.data.datasets) || [], base = cfg.type;
        var hasBar = base === 'bar' || ds.some(function (d) { return d.type === 'bar'; });
        var refs = ds.filter(function (d) {
            return (d.type || base) === 'line';
        });
        if (!hasBar || !refs.length) return;
        ds.forEach(function (d) {
            var ref = refs.indexOf(d) >= 0;
            if (ref && d.order === undefined) d.order = -1;          // lower order = drawn later = on top
            if (!d.pointStyle) d.pointStyle = ref ? 'line' : 'rect';
        });
        var o = cfg.options, lg = (o.plugins && o.plugins.legend) || {};
        // copies: page configs share one legend object between charts
        var labels = Object.assign({}, lg.labels, {usePointStyle: true});
        if (!labels.sort) labels.sort = function (a, b) { return a.datasetIndex - b.datasetIndex; };
        o.plugins = Object.assign({}, o.plugins, {legend: Object.assign({}, lg, {labels: labels})});
    }

    // When a chart comes into view, let Chart.js check its size. resize() is
    // a no-op while the size is unchanged (Chart.js 4 only clears and redraws
    // the canvas when its pixel size differs), so a chart that is fine is
    // never repainted; one created in a box without width gets its size here.
    var io = window.IntersectionObserver ? new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
            if (!e.isIntersecting) return;
            var chart = Chart.getChart(e.target);
            if (chart) chart.resize(); else io.unobserve(e.target);
        });
    }) : null;

    // The width class changed (phone turned, window resized across a breakpoint):
    // charts re-read their scriptable options once, without animation.
    ['(max-width: 576px)', '(max-width: 767.98px)'].forEach(function (q) {
        var m = window.matchMedia && window.matchMedia(q);
        if (!m) return;
        var on = function () {
            setTimeout(function () {
                Object.keys(Chart.instances).forEach(function (k) { Chart.instances[k].update('none'); });
            }, 200);
        };
        if (m.addEventListener) m.addEventListener('change', on); else if (m.addListener) m.addListener(on);
    });

    var resizeTimer = null;
    function followWindow() {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(function () {
            Object.keys(Chart.instances).forEach(function (k) {
                var c = Chart.instances[k];
                // an animation that never got its frames would hold the resize back
                c.stop();
                c.resize();
            });
        }, 250);
    }
    window.addEventListener('resize', followWindow);
    window.addEventListener('orientationchange', followWindow);
    // back/forward cache (iOS: back swipe, app switch): draw once, synchronously
    window.addEventListener('pageshow', function (e) {
        if (!e.persisted) return;
        Object.keys(Chart.instances).forEach(function (k) {
            var c = Chart.instances[k];
            c.stop();
            c.resize();
            c.render();
        });
    });

    // Draw a chart only when its canvas is near the screen (v3.0.285).
    // A page with many charts (report: 16, dashboard: up to 8) used to build
    // all of them at load and again at every range switch, although on a
    // phone only the first one or two are in view. Each Chart.js build is a
    // block in the one main thread; Safari had no way to answer a tap in
    // between. Returns a handle with destroy(), safe to call before the chart
    // exists; without IntersectionObserver the chart is drawn right away.
    window.evLazyChart = function (el, cfg) {
        if (typeof IntersectionObserver === 'undefined') return new Chart(el, cfg);
        var handle = {
            chart: null,
            destroy: function () {
                obs.disconnect();
                if (handle.chart) { try { handle.chart.destroy(); } catch (e) {} handle.chart = null; }
            },
            update: function () { if (handle.chart) handle.chart.update.apply(handle.chart, arguments); },
            resize: function () { if (handle.chart) handle.chart.resize(); }
        };
        var obs = new IntersectionObserver(function (entries) {
            if (!entries.some(function (e) { return e.isIntersecting; })) return;
            obs.disconnect();
            handle.chart = new Chart(el, cfg);
        }, { rootMargin: '500px 0px' });
        obs.observe(el);
        return handle;
    };

    Chart.register({
        id: 'evChartSetup',
        beforeInit: function (chart) {
            referenceLines(chart.config);
            capOptions(chart.config.options);
            // a page config that asks for an animation gets none (see top)
            if (chart.config.options) chart.config.options.animation = false;
        },
        afterInit: function (chart) { if (io && chart.canvas) io.observe(chart.canvas); },
        afterDestroy: function (chart) { if (io && chart.canvas) io.unobserve(chart.canvas); }
    });
})();
