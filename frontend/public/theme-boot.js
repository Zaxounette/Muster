(function () {
  try {
    var pref = localStorage.getItem('muster_theme') || 'system';
    var resolved =
      pref === 'light' || pref === 'dark'
        ? pref
        : window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches
          ? 'dark'
          : 'light';
    document.documentElement.dataset.theme = resolved;
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', resolved === 'dark' ? '#0f172a' : '#4f46e5');
  } catch (_) {
    document.documentElement.dataset.theme = 'light';
  }
})();
