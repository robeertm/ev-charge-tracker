// Leaflet ships English tooltips for its zoom buttons. The page language
// comes from the server via data attributes on <html> (see base.html).
(function () {
  if (!window.L || !L.Control || !L.Control.Zoom) return;
  var d = document.documentElement.dataset;
  var o = {};
  if (d.zoomIn) o.zoomInTitle = d.zoomIn;
  if (d.zoomOut) o.zoomOutTitle = d.zoomOut;
  L.Control.Zoom.mergeOptions(o);
})();
