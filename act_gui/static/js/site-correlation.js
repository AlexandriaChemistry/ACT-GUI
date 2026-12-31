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
 * The plot of the correlation tool of the website: drawn here, with the
 * plots of ACT-GUI, such that it can be zoomed and its points clicked.
 * The server sends where the points are and not which compounds they are.
 * A click on a point asks for that one compound.
 */
import { plot, markPoint, redrawPlots, limits } from "./plot.js";

/**
 * The number on a logarithmic axis.
 * @param {number} exponent The place on the axis: the logarithm of the value.
 * @returns {string} The value in two digits.
 */
function power(exponent) {
  const value = Math.pow(10, exponent);
  return value >= 1e5 || value < 1e-3 ? value.toExponential(0).replace("e+", "e") : String(+value.toPrecision(2));
}

/**
 * Show the compound of a point under the plot.
 * @param {HTMLElement} panel Where to show it.
 * @param {HTMLElement} host  The element of the plot, with the names of the axes.
 * @param {object} point      What the server answered: name, formula, address, x, y and temperature.
 */
function showPoint(panel, host, point) {
  const head = document.createElement("p"), link = document.createElement("a");
  const formula = document.createElement("span"), list = document.createElement("dl");
  link.href = point.address;
  link.textContent = point.name;
  formula.className = "mono muted";
  formula.textContent = point.formula;
  head.append(link, " ", formula);
  list.className = "facts";
  for (const [name, value] of [[host.dataset.xname, point.x], [host.dataset.yname, point.y],
    ["Temperature (K)", point.temperature]]) {
    const term = document.createElement("dt"), text = document.createElement("dd");
    term.textContent = name;
    text.textContent = value;
    text.className = "mono";
    list.append(term, text);
  }
  panel.replaceChildren(head, list);
  panel.hidden = false;
}

/**
 * Draw the plot of the correlation tool.
 * @param {HTMLElement} host The element of the plot. Its data attributes
 *                           have the addresses of the points and of one
 *                           point, the texts of the axes, whether the axes
 *                           are logarithmic, the line to compare with
 *                           (equal, zero or none) and the names of the two
 *                           groups of points.
 * @returns {Promise<void>} When the plot is on the page.
 */
export async function correlationPlot(host) {
  const answer = await fetch(host.dataset.points);
  if (!answer.ok) {
    host.classList.add("empty");
    host.textContent = answer.status === 429 ? "Too many plots. Wait a minute and load the page again."
      : "The plot could not be drawn.";
    return;
  }
  const data = await answer.json();
  if (!data.x.length) {
    host.classList.add("empty");
    host.textContent = "No compounds have both values.";
    return;
  }
  const logx = host.dataset.logx === "1", logy = host.dataset.logy === "1";
  const x = logx ? data.x.map(Math.log10) : data.x, y = logy ? data.y.map(Math.log10) : data.y;
  const xlim = limits(x), ylim = limits(y);
  const series = [];
  // What the points are compared with: where the two axes agree, or no difference
  if (host.dataset.line === "equal") {
    const both = limits(x.concat(y), 0);
    series.push({ type: "line", x: both, y: both, color: "--muted", width: 2 });
  } else if (host.dataset.line === "zero") {
    series.push({ type: "line", x: xlim, y: [0, 0], color: "--muted", width: 2 });
  }
  // The compounds of the chosen class are drawn last, on top of the others
  const chosen = new Set(data.chosen);
  const groups = [[host.dataset.all, "--corr-1", i => !chosen.has(i)], [host.dataset.class, "--corr-2", i => chosen.has(i)]];
  for (const [name, color, member] of groups) {
    const ids = x.map((_, i) => i).filter(member);
    if (!ids.length) continue;
    series.push({ type: "points", pickable: true, size: 8, ring: "--surface", color, name: chosen.size ? name : "",
      ids, x: ids.map(i => x[i]), y: ids.map(i => y[i]) });
  }
  const panel = document.getElementById("corr-point"), hint = document.getElementById("corr-hint");
  let asked = 0;
  const cfg = {
    label: host.dataset.label, xlabel: host.dataset.xlabel, ylabel: host.dataset.ylabel,
    xlim, ylim, series, height: 540, aspect: 0.75, zoom: true,
    xfmt: logx ? power : null, yfmt: logy ? power : null,
    onPoint: async (group, id) => {
      const mine = ++asked;
      markPoint(host.id, { series: group, id });
      let point = null, problem = "The compound of this point could not be read.";
      try {
        const reply = await fetch(host.dataset.point + "&i=" + id);
        if (reply.ok) point = await reply.json();
        else if (reply.status === 429) problem = "Too many requests. Wait a minute and click the point again.";
      } catch (e) { /* said below */ }
      // A later click was answered first
      if (mine !== asked || !panel) return;
      if (point) showPoint(panel, host, point);
      else { panel.textContent = problem; panel.hidden = false; }
    },
  };
  plot(host.id, cfg);
  if (hint) hint.hidden = false;
  window.addEventListener("resize", redrawPlots);
  // The colours of the plot are those of the screen mode
  document.addEventListener("themechange", redrawPlots);
}
