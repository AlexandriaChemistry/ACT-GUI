/*
 * This source file is part of the Alexandria Chemistry Toolkit.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; either version 2
 * of the License, or (at your option) any later version.
 */
/**
 * @file The electrostatic potential of a compound of a molprop file on a
 * surface around it: that of the quantum chemistry in the file, that of a
 * force field, and the difference between them.
 *
 * The server makes the surface and the potentials at its corners, see the
 * task mp_esp. Here the surface is drawn around the atoms, half
 * transparent such that the atoms stay visible, and coloured: red where
 * the potential is negative, blue where it is positive, white where it is
 * zero.
 */
import { $, $$, el, num, seg } from "./common.js";
import { css } from "./plot.js";

/** The colours of the lowest potential, of zero and of the highest, as in the key under the viewer: red, green and blue of each. */
const NEGATIVE = [0xd8, 0x20, 0x1a], ZERO = [0xf4, 0xf4, 0xf4], POSITIVE = [0x1c, 0x48, 0xd8];

/** The colour of the point of the quantum chemistry that is told about, which is none of those of the potential. */
const MARK = 0xf0a000;

/** The names of the potentials that can be shown. */
const NAMES = { qm: "Quantum chemistry", act: "Force field", diff: "Force field − quantum chemistry" };

/** What is shown. */
const shown = {
  data: null,      // what the task mp_esp gave: the name and the calculations
  index: 0,        // the calculation that is shown
  what: "qm",      // the potential that is shown: qm, act or diff
  ranges: {},      // the range of the colours that the user gave, for the potentials (pot) and for the difference (diff)
  opacity: 0.7,    // how much the surface hides
  shape: null,     // the surface in the viewer
  label: "",       // the force field, for the user
};

/** The viewer, made when it is first needed; null without WebGL. */
let viewer = null, viewerTried = false;

/**
 * The potential at the corners of the surface.
 * @param {object} calculation The calculation.
 * @param {string} what        qm, act or diff.
 * @returns {number[]} The values.
 */
function values(calculation, what) {
  const s = calculation.surface;
  return what === "diff" ? s.act.map((v, i) => v - s.qm[i]) : s[what];
}

/**
 * The lowest and the highest of numbers.
 * @param {number[]} list The numbers.
 * @returns {number[]} The lowest and the highest, zero for both without numbers.
 */
function extremes(list) {
  let low = Infinity, high = -Infinity;
  for (const v of list) { if (v < low) low = v; if (v > high) high = v; }
  return list.length ? [low, high] : [0, 0];
}

/** The round numbers between one and ten, see roundUp. */
const ROUND = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];

/** The part of the surface that has paler colours than the full ones with the range that fits, see fittingRange. */
const WITHIN = 0.9;

/**
 * A round number that is not below a value: one of ROUND times a power of ten.
 * @param {number} value The value, above zero.
 * @returns {number} The round number, 1 for a value that is not above zero.
 */
export function roundUp(value) {
  if (!(value > 0) || !Number.isFinite(value)) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  const step = ROUND.find(r => r * power >= value * (1 - 1e-9)) || 10;
  // Without the digits that the multiplication adds, as in 0.15000000000000002
  return Number((step * power).toPrecision(3));
}

/**
 * The range of the colours that fits the potential on the surface: the
 * same for the quantum chemistry and the force field, such that the two
 * pictures can be compared, and one for the difference. Most of the
 * surface, the part WITHIN, has a potential within the range; the small
 * part with the strongest potential has the full colour, since a range up
 * to the very strongest would leave the rest of the surface pale.
 * @param {object} calculation The calculation.
 * @param {string} what        qm, act or diff.
 * @returns {number} The potential that gets the full colour.
 */
function fittingRange(calculation, what) {
  const kinds = what === "diff" ? ["diff"] : ["qm", "act"];
  const sizes = kinds.flatMap(kind => values(calculation, kind).map(Math.abs)).sort((a, b) => a - b);
  if (!sizes.length) return 1;
  return roundUp(sizes[Math.min(sizes.length - 1, Math.floor(WITHIN * sizes.length))]);
}

/**
 * Whether the difference or one of the potentials is shown: they have a range of their own.
 * @returns {string} diff or pot.
 */
const rangeKey = () => (shown.what === "diff" ? "diff" : "pot");

/**
 * The range of the colours that is used: that of the user, or else the one that fits.
 * @returns {number} The potential that gets the full colour.
 */
function range() {
  const mine = shown.ranges[rangeKey()];
  return mine > 0 ? mine : fittingRange(shown.data.calculations[shown.index], shown.what);
}

/**
 * The colour of a potential.
 * @param {number} value The potential.
 * @param {number} full  The potential that gets the full colour.
 * @returns {number} The colour as 0xRRGGBB.
 */
export function colourOf(value, full) {
  const part = Math.max(-1, Math.min(1, value / full)), end = part < 0 ? NEGATIVE : POSITIVE, t = Math.abs(part);
  const mix = n => Math.round(ZERO[n] + t * (end[n] - ZERO[n]));
  return (mix(0) << 16) | (mix(1) << 8) | mix(2);
}

/** Draw the surface in the colours of the potential that is shown. */
function drawSurface() {
  const v = viewer;
  if (!v || !shown.data) return;
  if (shown.shape) { v.removeShape(shown.shape); shown.shape = null; }
  const s = shown.data.calculations[shown.index].surface, full = range();
  const corners = [], normals = [];
  for (let n = 0; n < s.vertices.length; n += 3) {
    corners.push({ x: s.vertices[n], y: s.vertices[n + 1], z: s.vertices[n + 2] });
    normals.push({ x: s.normals[n], y: s.normals[n + 1], z: s.normals[n + 2] });
  }
  const colours = values(shown.data.calculations[shown.index], shown.what).map(value => colourOf(value, full));
  shown.shape = v.addShape({ opacity: shown.opacity });
  shown.shape.addCustom({ vertexArr: corners, normalArr: normals, faceArr: s.faces, color: colours });
  // A shape with a colour of its own is drawn in that colour, whatever its
  // corners have; the viewer does the same for a surface that it colours
  // by a potential
  delete shown.shape.color;
  v.render();
  // What is drawn, for whoever looks at the page from outside
  const stage = $("#esp-stage");
  stage.dataset.shown = shown.what;
  stage.dataset.corners = String(corners.length);
  stage.dataset.range = String(full);
}

/** Tell the range of the colours, in the key and in its field. */
function key() {
  const calculation = shown.data.calculations[shown.index], full = range();
  $("#esp-low").textContent = `−${num(full, 4)}`;
  $("#esp-high").textContent = `+${num(full, 4)} ${calculation.unit}`;
  $("#esp-range").value = String(full);
  $("#esp-rangelab").textContent = `Colours up to (${calculation.unit})`;
}

/** Fill the table with the lowest and the highest potential on the surface, and tell the comparison at the points. */
function numbers() {
  const calculation = shown.data.calculations[shown.index], table = $("#esp-tab");
  table.textContent = "";
  table.append(el("thead", {}, el("tr", {}, el("th", {}, `On the surface (${calculation.unit})`), el("th", { class: "n" }, "Lowest"), el("th", { class: "n" }, "Highest"))));
  const body = el("tbody");
  for (const what of Object.keys(NAMES)) {
    const [low, high] = extremes(values(calculation, what));
    body.append(el("tr", { class: what === shown.what ? "plotted" : "" }, el("td", {}, NAMES[what]),
      el("td", { class: "n" }, num(low, 4)), el("td", { class: "n" }, num(high, 4))));
  }
  table.append(body);
  const told = value => (value === null || value === undefined ? "–" : num(value, 4));
  $("#esp-points").textContent = `At the ${calculation.points} points of the quantum chemistry the root mean square difference is ${told(calculation.rmsd)} ${calculation.unit}` +
    ` and the mean of the force field minus the quantum chemistry ${told(calculation.mse)} ${calculation.unit}.`;
}

/**
 * Draw the atoms of the calculation that is shown, and its surface.
 * @param {boolean} [keep] Whether the view stays as it is, for a calculation that is shown already.
 */
function drawCalculation(keep = false) {
  const calculation = shown.data.calculations[shown.index];
  $("#esp-what").textContent = [calculation.method, calculation.basisset].filter(Boolean).join("/") +
    (calculation.datafile ? `, calculation ${calculation.datafile}` : "") + (shown.label ? `; force field ${shown.label}` : "");
  $("#esp-note").textContent = `${calculation.atoms.length} atoms. The surface is at ${num(calculation.level, 3)} times the Van der Waals radii of the atoms.`;
  const point = calculation.marked, told = $("#esp-marked");
  told.hidden = !point;
  told.textContent = point ? `The orange sphere is point ${point.index + 1} of the ${calculation.points}: quantum chemistry ${num(point.qm, 4)}, ` +
    `force field ${num(point.act, 4)}, difference ${num(point.act - point.qm, 4)} ${calculation.unit}.` : "";
  key();
  numbers();
  if (!viewerTried) {
    viewerTried = true;
    try {
      if (typeof $3Dmol === "undefined") throw new Error("no viewer");
      viewer = $3Dmol.createViewer($("#gl-esp"), { backgroundColor: css("--stage"), antialias: true });
    } catch (e) {
      viewer = null;
      $("#esp-legend").hidden = true;
      $("#esp-stage").append(el("div", { class: "nogl" }, "The 3D view needs WebGL, which this browser does not offer here."));
    }
  }
  const v = viewer;
  if (!v) return;
  const view = keep ? v.getView() : null;
  v.resize();
  v.removeAllModels();
  v.removeAllShapes();
  shown.shape = null;
  v.setBackgroundColor(css("--stage"));
  // As coordinates, from which the viewer finds the bonds
  const xyz = `${calculation.atoms.length}\n${shown.data.name}\n` + calculation.atoms.map(a => `${a.element} ${a.x} ${a.y} ${a.z}`).join("\n") + "\n";
  v.addModel(xyz, "xyz").setStyle({}, { stick: { radius: 0.13 }, sphere: { scale: 0.26 } });
  // The point that was asked for, for instance by a click in the plot of the comparison
  const marked = calculation.marked;
  if (marked) v.addSphere({ center: { x: marked.x, y: marked.y, z: marked.z }, radius: 0.32, color: MARK });
  $("#esp-stage").dataset.marked = marked ? String(marked.index) : "";
  drawSurface();
  if (view) v.setView(view); else v.zoomTo();
  v.render();
}

/**
 * Show another of the potentials, or the same with other colours.
 * @param {string} what qm, act or diff.
 */
function showing(what) {
  shown.what = what;
  if (!shown.data) return;
  key();
  numbers();
  drawSurface();
}

/**
 * Tell about one of the points of the quantum chemistry of a compound, and
 * about no other: the task mp_esp gives all points, so another point of a
 * compound needs no other calculation.
 * @param {object} data What the task mp_esp gave.
 * @param {object} [mark] The point: datafile, the data file of its calculation, the first calculation without it, and point, its place among the points of that calculation. Without it no point is told about.
 * @returns {object|null} The point, see the task mp_esp, null for none.
 * @throws {Error} If the compound does not have the calculation or the point.
 */
export function markPotential(data, mark) {
  let found = null, point = null;
  if (mark) {
    const any = mark.datafile === null || mark.datafile === undefined;
    found = data.calculations.find(c => any || c.datafile === mark.datafile);
    if (!found) throw new Error(`The compound has no potential of the calculation ${mark.datafile}`);
    const at = found.at_points, n = mark.point;
    if (!at || !Number.isInteger(n) || n < 0 || n >= at.qm.length) {
      throw new Error(`The calculation has ${found.points} points of the potential, there is no point ${n}`);
    }
    point = { index: n, x: at.positions[3 * n], y: at.positions[3 * n + 1], z: at.positions[3 * n + 2], qm: at.qm[n], act: at.act[n] };
  }
  for (const calculation of data.calculations) delete calculation.marked;
  if (found) found.marked = point;
  return point;
}

/**
 * Show the potentials of a compound.
 * @param {object} data  What the task mp_esp gave: the name of the compound and its calculations.
 * @param {string} title The name of the compound for the user.
 * @param {string} label The force field, for the user.
 * @param {object} [mark] A point of the quantum chemistry to tell about, see markPotential.
 * @returns {object|null} The point that is told about, null for none.
 * @throws {Error} If the compound does not have the point: then nothing changes.
 */
export function showPotential(data, title, label, mark) {
  const marked = markPotential(data, mark);
  // The calculation with the point that is told about, if there is one
  const index = Math.max(0, data.calculations.findIndex(c => c.marked));
  // The same calculation as is shown, for another of its points: what is
  // shown of it, the colours and the view stay as the user left them
  const same = shown.data === data && shown.index === index && !$("#esp-card").hidden;
  shown.data = data;
  shown.index = index;
  shown.label = label;
  if (!same) {
    shown.ranges = {};
    shown.what = "qm";
    $$("#esp-show button").forEach(b => b.setAttribute("aria-pressed", b.dataset.v === "qm"));
  }
  $("#esp-card").hidden = false;
  $("#esp-name").textContent = `Electrostatic potential of ${title || data.name}`;
  const select = $("#esp-calc");
  select.textContent = "";
  data.calculations.forEach((c, i) => select.append(el("option", { value: String(i) }, c.datafile || `Calculation ${i + 1}`)));
  select.value = String(shown.index);
  $("#esp-calcfield").hidden = data.calculations.length < 2;
  drawCalculation(same);
  $("#esp-card").scrollIntoView({ behavior: "smooth", block: "nearest" });
  return marked;
}

/** Hide the potentials, for instance when another molprop file is opened. */
export function closePotential() {
  shown.data = null;
  $("#esp-card").hidden = true;
}

/** Make the card of the potentials work. */
export function startPotential() {
  seg($("#esp-show"), showing);
  $("#esp-close").onclick = closePotential;
  $("#esp-calc").onchange = e => { shown.index = +e.target.value; shown.ranges = {}; drawCalculation(); };
  $("#esp-range").onchange = e => {
    const value = Number(e.target.value);
    shown.ranges[rangeKey()] = value > 0 && Number.isFinite(value) ? value : 0;
    if (shown.data) { key(); drawSurface(); }
  };
  $("#esp-auto").onclick = () => { shown.ranges[rangeKey()] = 0; if (shown.data) { key(); drawSurface(); } };
  $("#esp-opacity").onchange = e => {
    const value = Number(e.target.value);
    shown.opacity = Math.max(0.1, Math.min(1, (Number.isFinite(value) && value > 0 ? value : 70) / 100));
    e.target.value = String(Math.round(shown.opacity * 100));
    if (shown.data) drawSurface();
  };
  // The colours of the screen mode
  document.addEventListener("act-theme", () => {
    if (viewer) { viewer.setBackgroundColor(css("--stage")); viewer.render(); }
  });
}
