// Applies the saved theme before first paint (avoids a light flash in dark mode).
(function () {
  try {
    var t = localStorage.getItem("hw-theme") || "system";
    var dark = t === "dark" || (t === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
    var metas = document.querySelectorAll('meta[name="theme-color"]');
    for (var i = 0; i < metas.length; i++) metas[i].content = dark ? "#0a1222" : "#f5f3ee";
  } catch (e) { /* storage unavailable */ }
})();
