// Apply the cached theme before first paint to avoid a flash of the
// wrong theme while settings load. The server setting stays the
// source of truth; ThemeProvider syncs this cache on every change.
// External same-origin file (instead of an inline script) so the app
// can ship a strict Content-Security-Policy without 'unsafe-inline'.
try {
  var t = localStorage.getItem("abogen.theme");
  if (t === "dark" || (t !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches)) {
    document.documentElement.classList.add("dark");
  }
} catch (e) {}
