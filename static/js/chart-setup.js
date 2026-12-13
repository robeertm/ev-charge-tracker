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
 *  - No animation for people who asked for reduced motion.
 *  - A line in a bar chart (average, consumption, trips) is drawn on top of
 *    the bars, not half hidden behind them, and its legend entry is a line
 *    instead of a grey box.
 */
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
    if (mq('(prefers-reduced-motion: reduce)')) Chart.defaults.animation = false;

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

    Chart.register({
        id: 'evChartSetup',
        beforeInit: function (chart) { referenceLines(chart.config); capOptions(chart.config.options); },
        afterInit: function (chart) { if (io && chart.canvas) io.observe(chart.canvas); },
        afterDestroy: function (chart) { if (io && chart.canvas) io.unobserve(chart.canvas); }
    });
})();
