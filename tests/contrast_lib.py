# -*- coding: utf-8 -*-
"""Shared WCAG contrast measurement (used by test_contrast_aa.py and by hand).

JS_AUDIT walks every visible text node, composites the text colour and the
stacked ancestor backgrounds (alpha aware) and returns ratio + selector.
Elements over gradients/images/canvas are reported as 'unknown' (exempt).
"""

JS_AUDIT = r"""() => {
  const parse = c => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null;
    const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number);
    return {r:p[0], g:p[1], b:p[2], a: p.length > 3 ? p[3] : 1}; };
  const over = (f, b) => ({r: f.r*f.a + b.r*(1-f.a), g: f.g*f.a + b.g*(1-f.a), b: f.b*f.a + b.b*(1-f.a), a: 1});
  const lum = c => { const f = v => { v/=255; return v<=0.03928 ? v/12.92 : Math.pow((v+0.055)/1.055, 2.4); };
    return 0.2126*f(c.r)+0.7152*f(c.g)+0.0722*f(c.b); };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x,y)+0.05)/(Math.min(x,y)+0.05); };
  const vis = e => { const s = getComputedStyle(e), b = e.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && b.width > 0 && b.height > 0 && parseFloat(s.opacity) > 0.05; };
  const name = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
    (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\s+/).slice(0, 3).join('.') : '');
  const bgOf = e => { const layers = []; let n = e;
    while (n && n.nodeType === 1) { const s = getComputedStyle(n);
      if (s.backgroundImage !== 'none') return null;
      const c = parse(s.backgroundColor); if (c && c.a > 0) { layers.push(c); if (c.a >= 1) break; }
      n = n.parentElement; }
    let base = {r:255,g:255,b:255,a:1}; if (!layers.length || layers[layers.length-1].a < 1) {
      const rb = parse(getComputedStyle(document.body).backgroundColor); if (rb && rb.a > 0) base = rb; }
    let cur = layers.length && layers[layers.length-1].a >= 1 ? layers.pop() : base;
    while (layers.length) cur = over(layers.pop(), cur);
    return cur; };
  const out = [], seen = new Set();
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let t; while ((t = w.nextNode())) {
    if (!t.nodeValue.trim()) continue;
    const e = t.parentElement; if (!e || seen.has(e)) continue; seen.add(e);
    if (e.closest('script,style,noscript,.leaflet-container,canvas,svg')) continue;
    if (!vis(e) || e.closest('[disabled],[aria-disabled=true]')) continue;
    const s = getComputedStyle(e); const bg = bgOf(e); if (!bg) continue;
    let fg = parse(s.color); if (!fg) continue;
    let op = 1, n = e; while (n && n.nodeType === 1) { op *= parseFloat(getComputedStyle(n).opacity); n = n.parentElement; }
    fg = over({...fg, a: fg.a * op}, bg);
    const size = parseFloat(s.fontSize), bold = parseInt(s.fontWeight) >= 700;
    const large = size >= 24 || (size >= 18.66 && bold);
    out.push({sel: name(e), text: t.nodeValue.trim().slice(0, 30), ratio: Math.round(ratio(fg, bg)*100)/100,
              need: large ? 3 : 4.5, fg: s.color, size});
  }
  return out;
}"""
