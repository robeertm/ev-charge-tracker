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
 *  - Axis and legend text is capped on narrow screens.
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

    function capOptions(o) {
        if (!o || typeof o !== 'object') return;
        var scales = o.scales || {};
        Object.keys(scales).forEach(function (k) {
            var s = scales[k] || {};
            if (s.ticks) capFont(s.ticks.font);
            if (s.title) capFont(s.title.font);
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

    Chart.register({
        id: 'evChartSetup',
        beforeInit: function (chart) { referenceLines(chart.config); capOptions(chart.config.options); },
        afterInit: function (chart) { if (io && chart.canvas) io.observe(chart.canvas); },
        afterDestroy: function (chart) { if (io && chart.canvas) io.unobserve(chart.canvas); }
    });
})();
