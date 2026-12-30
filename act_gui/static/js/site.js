/*
 * This source file is part of the Alexandria Chemistry Toolkit.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; either version 2
 * of the License, or (at your option) any later version.
 */
/**
 * @file
 * What the script adds to the pages of the website, which are complete
 * without it: the screen mode, the completion of the search box, the tabs
 * and the structure viewer of a compound, and the forms of the correlation tool.
 */

const root = document.documentElement;

/** Show the picture of the correlation that fits the screen mode. */
function themedPictures() {
  const picture = document.getElementById("corr");
  if (!picture) return;
  if (!picture.dataset.light) picture.dataset.light = picture.getAttribute("src");
  const wanted = root.dataset.theme === "dark" ? picture.dataset.dark : picture.dataset.light;
  if (picture.getAttribute("src") !== wanted) picture.setAttribute("src", wanted);
}

/** The button that changes the screen mode. */
function themeButton() {
  const button = document.getElementById("theme");
  if (!button) return;
  const label = () => { button.textContent = root.dataset.theme === "dark" ? "Light" : "Dark"; };
  button.hidden = false;
  label();
  button.addEventListener("click", () => {
    root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
    try { window.localStorage.setItem("theme", root.dataset.theme); } catch (e) { /* no storage */ }
    label();
    themedPictures();
    document.dispatchEvent(new CustomEvent("themechange"));
  });
}

/** Names of compounds under the search box while the visitor types. */
function completion() {
  const box = document.getElementById("quick"), list = document.getElementById("suggest");
  if (!box || !list) return;
  let timer = 0, asked = 0;
  const close = () => { list.hidden = true; list.textContent = ""; };
  box.addEventListener("input", () => {
    window.clearTimeout(timer);
    const text = box.value.trim();
    if (text.length < 2) { close(); return; }
    // Not a request for every key
    timer = window.setTimeout(async () => {
      const mine = ++asked;
      try {
        const answer = await fetch("/api/suggest?q=" + encodeURIComponent(text));
        if (!answer.ok || mine !== asked) return;
        const found = await answer.json();
        list.textContent = "";
        for (const compound of found) {
          const item = document.createElement("li"), link = document.createElement("a");
          const formula = document.createElement("span");
          link.href = compound.address;
          link.textContent = compound.name;
          formula.textContent = compound.formula;
          link.append(formula);
          item.append(link);
          list.append(item);
        }
        list.hidden = !found.length;
      } catch (e) { close(); }
    }, 220);
  });
  box.addEventListener("keydown", event => {
    if (event.key === "Escape") close();
    if (event.key === "ArrowDown" && !list.hidden) { event.preventDefault(); list.querySelector("a")?.focus(); }
  });
  list.addEventListener("keydown", event => {
    const links = [...list.querySelectorAll("a")], at = links.indexOf(document.activeElement);
    if (event.key === "ArrowDown") { event.preventDefault(); links[Math.min(at + 1, links.length - 1)]?.focus(); }
    if (event.key === "ArrowUp") { event.preventDefault(); (at > 0 ? links[at - 1] : box).focus(); }
    if (event.key === "Escape") { close(); box.focus(); }
  });
  document.addEventListener("click", event => { if (!event.target.closest(".site-search")) close(); });
}

/** The parts of a compound as tabs. The address keeps the tab, so that a tab can be linked to. */
function compoundTabs() {
  const nav = document.getElementById("ctabs");
  if (!nav) return;
  const tabs = [...nav.querySelectorAll("a[data-tab]")];
  if (!tabs.length) return;
  nav.setAttribute("role", "tablist");
  const show = (name, move) => {
    for (const tab of tabs) {
      const on = tab.dataset.tab === name;
      tab.setAttribute("aria-selected", String(on));
      document.getElementById(tab.dataset.tab).hidden = !on;
    }
    if (move) window.history.replaceState(null, "", "#" + name);
  };
  const named = () => {
    const hash = window.location.hash.slice(1);
    // A reference that a value points to is in the tab of the references
    if (hash.startsWith("ref-") && tabs.some(t => t.dataset.tab === "references")) {
      show("references", false);
      document.getElementById(hash)?.scrollIntoView({ block: "center" });
      return true;
    }
    if (tabs.some(t => t.dataset.tab === hash)) { show(hash, false); return true; }
    return false;
  };
  for (const tab of tabs) tab.addEventListener("click", event => { event.preventDefault(); show(tab.dataset.tab, true); });
  window.addEventListener("hashchange", named);
  if (!named()) show(tabs[0].dataset.tab, false);
}

/** Load a script of the website. */
function loadScript(address) {
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = address;
    script.onload = resolve;
    script.onerror = () => reject(new Error("The viewer could not be loaded"));
    document.head.append(script);
  });
}

/** The structure of a compound in three dimensions. */
async function structureViewer() {
  const stage = document.getElementById("viewer"), gl = document.getElementById("gl");
  if (!stage || !gl) return;
  const hint = stage.querySelector(".hint");
  try {
    const [answer] = await Promise.all([fetch(stage.dataset.structure), loadScript("/static/vendor/3Dmol-min.js")]);
    if (!answer.ok) throw new Error("The structure could not be read");
    const ground = () => getComputedStyle(root).getPropertyValue("--stage").trim() || "#e9eef2";
    const viewer = window.$3Dmol.createViewer(gl, { backgroundColor: ground() });
    viewer.addModel(await answer.text(), "sdf");
    viewer.setStyle({}, { stick: { radius: 0.14 }, sphere: { scale: 0.26 } });
    viewer.zoomTo();
    viewer.zoom(0.9);
    viewer.render();
    document.addEventListener("themechange", () => { viewer.setBackgroundColor(ground()); viewer.render(); });
  } catch (e) {
    if (hint) hint.textContent = "The structure cannot be shown here; it can be downloaded below.";
  }
}

/** A choice of phase or property in the correlation tool changes what else can be chosen: ask for the page again. */
function dependentChoices() {
  for (const select of document.querySelectorAll("select[data-submit]")) {
    select.addEventListener("change", () => {
      // The sources belong to the property that was chosen before
      const form = select.form, letter = select.name.replace(/^p/, "");
      const source = form.elements["s" + letter];
      if (source) source.disabled = true;
      if (select.name.startsWith("p") && form.elements[letter]) form.elements[letter].disabled = true;
      form.submit();
    });
  }
}

themeButton();
themedPictures();
completion();
compoundTabs();
structureViewer();
dependentChoices();
