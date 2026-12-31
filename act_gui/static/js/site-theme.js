// The screen mode of the website, before the page is drawn: the one that the
// visitor chose here before, or else that of the system. In a file of its
// own, loaded first, so that a dark page does not flash light.
(function () {
  var stored = null;
  try { stored = window.localStorage.getItem("theme"); } catch (e) { /* no storage */ }
  var dark = stored ? stored === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
  var root = document.documentElement;
  root.dataset.theme = dark ? "dark" : "light";
  root.classList.add("js");
})();
