# Taking dark-theme screenshots

The dark theme is switched by `localStorage` key `ev_theme` (`light` or `dark`),
applied as `data-bs-theme` on `<html>` — not by `prefers-color-scheme`.
Test photos must set it before the page loads, e.g. in Playwright:
`context.add_init_script("localStorage.setItem('ev_theme','dark')")`.
A colour-scheme emulation alone keeps the page light.
