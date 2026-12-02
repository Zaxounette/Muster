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
  } catch (_) {
    document.documentElement.dataset.theme = 'light';
  }
})();
