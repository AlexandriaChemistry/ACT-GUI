/*
 * This source file is part of the Alexandria Chemistry Toolkit.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; either version 2
 * of the License, or (at your option) any later version.
 */
/**
 * @file The molprop workspace: what is in a file with compounds and their
 * properties, whether the file is consistent, and how well a force field
 * reproduces its data.
 *
 * All text that comes from the server or from files is put on the page as
 * text, never as markup.
 */
import { $, $$, addLibrary, alertBox, withoutDefault, call, clusterOptions, el, libraryChoice, num, pill, runTask, saveFile, saveMade, seg, session, toast, upload } from "./common.js";
import { css, limits, markPoint, plot, resetZoom, zoomPlot } from "./plot.js";
import { countExtras, drawExtras, hasClouds, shellsKey, wallKey, wallOf } from "./particles.js";
import { closePotential, showPotential, startPotential } from "./esp.js";

/** What the workspace knows. */
const state = {
  data: null,     // the file as edit_mp describes it: summary, molecules and validation
  query: "",      // the text that the name or the formula of a compound must contain
  property: "",   // the property that a compound in the table must have values of, empty for any
  mono: { counts: new Map(), chosen: new Set(), every: false, query: "" },  // the monomers of the file with the number of compounds each is in, and those that are ticked
  picked: -1,     // the compound of which the details are shown
  file: null,     // the molprop file on the server: { file, described, label }
  observables: [],  // the properties that a force field can be compared on
  pendingFF: null,  // a force field file that is uploaded when the comparison starts
  ev: null,       // the comparison: { job, files, sets }, sets by the name of the file
  job: null,      // the request for the job on the cluster that is shown, before it is sent
  training: { optimizers: [], max_test: 0.5 },  // what the server says about training
  maxProcesses: 1,  // the most processes of a calculation on this computer
  limits: {},     // the smallest and largest values of options, by task
  tr: { points: [], job: null, running: null },  // the training: its progress, the job when it is done and while it runs
  sets: new Map(),  // what compounds are used for, by their name in the selection: test or ignore; the others are for training
  weights: new Map(),  // the weights of the compounds that do not count once in chi squared, by their name in the selection
  cont: null,     // the training that the next one continues: { job, label, individuals }, individuals 0 without a population
  kinds: { key: "", list: [] },  // the kinds of parameters that the force field with this reference offers
  kindsAsked: 0,  // counts the times the kinds were asked for, to drop answers that come too late
  sort: { key: "", up: true },  // the column the table of compounds is sorted by, none for the order of the file
  userSel: null,  // a selection file of the user for the comparison: { name, text, read }, read as /selection/read tells
  ticked: [],     // the properties to compare in the order in which they were ticked
};

/** The columns of the table of compounds that it can be sorted by: the header and the value of a compound. */
const SORT_COLUMNS = {
  name: { head: "Name", value: m => m.name || m.iupac || "" },
  use: { head: "Used for", value: m => Object.keys(SET_NAMES).indexOf(state.sets.get(selectionName(m)) || "train") },
  weight: { head: "Weight", value: m => state.weights.get(selectionName(m)) ?? 1, number: true },
  formula: { head: "Formula", value: m => m.formula || "" },
  natom: { head: "Atoms", value: m => m.natom, number: true },
  charge: { head: "Charge", value: m => m.charge, number: true },
  fragments: { head: "Compounds", value: m => m.fragments.length, number: true },
  experiments: { head: "Calculations", value: m => m.experiments, number: true },
  methods: { head: "Methods", value: m => m.methods.join(", ") },
};

/**
 * The header of a column of the table of compounds, with a button that sorts by it.
 * @param {string} key The column, see SORT_COLUMNS.
 * @returns {Element} The header.
 */
function sortHeader(key) {
  const column = SORT_COLUMNS[key], on = state.sort.key === key;
  return el("th", { class: column.number ? "n" : "", "aria-sort": on ? (state.sort.up ? "ascending" : "descending") : "none" },
    el("button", { class: "sort", type: "button", data: { sort: key }, title: "Sort by " + column.head.toLowerCase() },
      column.head, el("span", { class: "arrow", "aria-hidden": "true" }, on ? (state.sort.up ? "▲" : "▼") : "")));
}

/**
 * Sort by a column of the table of compounds: up, then down, then in the order of the file.
 * @param {string} key The column.
 */
function sortBy(key) {
  if (state.sort.key !== key) state.sort = { key, up: true };
  else if (state.sort.up) state.sort = { key, up: false };
  else state.sort = { key: "", up: true };
  compoundTable();
}

/** The most compounds that are put in the table at once. */
const MAX_ROWS = 300;
/** The most messages of the validation that are listed. */
const MAX_MESSAGES = 40;
/** The most points of one data set that are drawn. */
const MAX_POINTS = 20000;
/** What the page calls the files with a comparison. */
const PLOT_NAMES = {
  epotcorr: "Potential energy", forcecorr: "Forces", freqcorr: "Vibrational frequencies", espcorr: "Electrostatic potential",
  dipolecorr: "Dipole", quadrupolecorr: "Quadrupole", alphacorr: "Polarizability", isopol: "Isotropic polarizability",
  anisopol: "Anisotropic polarizability", INTERACTION: "Interaction energy", COULOMB: "Electrostatics",
  ALLELEC: "Electrostatics and induction", INDUCTION: "Induction", EXCHANGE: "Exchange", DISPERSION: "Dispersion",
  EXCHIND: "Exchange and induction", EXCHDISP: "Exchange and dispersion", EPOT: "Potential energy",
};
/** What the page calls the uses of a compound, and the order in which a click goes through them. */
const SET_NAMES = { train: "Training", test: "Testing", ignore: "Not used" };
/** The colours of the data sets in a plot. */
const SET_COLOURS = ["--accent", "--warn", "--series2"];

/**
 * Fill a table with two columns: a name and a number.
 * @param {Element} table  The table.
 * @param {string[]} heads The two headers.
 * @param {object} counts  The numbers by name.
 */
function countTable(table, heads, counts) {
  table.textContent = "";
  table.append(el("thead", {}, el("tr", {}, el("th", {}, heads[0]), el("th", { class: "n" }, heads[1]))));
  const body = el("tbody");
  for (const [name, n] of Object.entries(counts)) body.append(el("tr", {}, el("td", {}, name), el("td", { class: "n" }, String(n))));
  table.append(body);
}

/**
 * The compounds that the table shows.
 * @returns {object[]} For each compound its place in the file and its description.
 */
function compoundsShown() {
  const query = state.query.trim().toLowerCase();
  let all = state.data.molecules.map((molecule, index) => ({ index, molecule }));
  if (state.property) all = all.filter(({ molecule: m }) => (m.properties || {})[state.property] > 0);
  if (query) all = all.filter(({ molecule: m }) => (m.name + " " + m.iupac + " " + m.formula).toLowerCase().includes(query));
  const column = SORT_COLUMNS[state.sort.key];
  if (column) {
    // Numbers as numbers and names with the numbers in them in their order; equal ones stay in the order of the file
    const order = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
    const sign = state.sort.up ? 1 : -1;
    all.sort((a, b) => {
      const x = column.value(a.molecule), y = column.value(b.molecule);
      const by = column.number ? (Number(x) || 0) - (Number(y) || 0) : order.compare(String(x), String(y));
      return sign * by || a.index - b.index;
    });
  }
  return all;
}

/** Fill the table of compounds. */
function compoundTable() {
  const table = $("#mpw-table"), found = compoundsShown(), shown = found.slice(0, MAX_ROWS);
  table.textContent = "";
  $("#mpw-count").textContent = found.length > shown.length
    ? `the first ${shown.length} of ${found.length}, find a name to see others`
    : `${found.length} ${found.length === 1 ? "compound" : "compounds"}`;
  $("#mpw-empty").hidden = shown.length > 0;
  if (!shown.length) return;
  // The box in the header is for all compounds that the table shows
  const used = found.filter(({ molecule }) => state.sets.get(selectionName(molecule)) !== "ignore").length;
  const all = el("input", { type: "checkbox", checked: used === found.length, indeterminate: used > 0 && used < found.length,
                            data: { all: "1" }, title: "Use all compounds that the table shows, or none of them", "aria-label": "Use all compounds that the table shows" });
  table.append(el("thead", {}, el("tr", {}, el("th", { class: "tick" }, all), ...Object.keys(SORT_COLUMNS).map(sortHeader))));
  const body = el("tbody"), invalid = new Set(state.data.validation.invalid || []);
  for (const { index, molecule: m } of shown) {
    const bad = invalid.has(m.name) || invalid.has(m.iupac), set = state.sets.get(selectionName(m)) || "train";
    body.append(el("tr", { class: "pick" + (index === state.picked ? " sel" : "") + (set === "ignore" ? " unused" : ""), data: { i: String(index) } },
      el("td", { class: "tick" }, el("input", { type: "checkbox", checked: set !== "ignore", data: { tick: String(index) }, "aria-label": "Use " + (m.name || m.iupac) })),
      el("td", {}, m.name || m.iupac, bad ? el("span", { class: "pill bad ml8" }, "problem") : ""),
      el("td", {}, el("button", { class: "btn small use " + set, type: "button", data: { use: String(index) }, title: "Click to change: training, testing or not used" }, SET_NAMES[set])),
      el("td", { class: "n" }, el("input", { class: "weight", type: "number", min: "0", step: "any", value: String(state.weights.get(selectionName(m)) ?? 1), disabled: set === "ignore",
        data: { cweight: String(index) }, title: "The compound counts in chi squared as if it were this many times in its data set", "aria-label": "Weight of " + (m.name || m.iupac) })),
      el("td", { class: "num" }, m.formula),
      el("td", { class: "n" }, String(m.natom)), el("td", { class: "n" }, String(m.charge)), el("td", { class: "n" }, String(m.fragments.length)),
      el("td", { class: "n" }, String(m.experiments)), el("td", {}, m.methods.join(", "))));
  }
  table.append(body);
}

/**
 * The name of a compound in the selection that train_ff reads, as the server makes it.
 * @param {object} molecule The compound as edit_mp describes it.
 * @returns {string} The IUPAC name, or else the name.
 */
const selectionName = molecule => molecule.iupac || molecule.name;

/**
 * What the compounds are used for.
 * @returns {object} The names of those for testing and of those that are not used, and the number for training.
 */
function chosenSets() {
  const names = new Set(state.data.molecules.map(selectionName)), sets = { test: [], ignore: [] };
  for (const [name, set] of state.sets) if (names.has(name)) sets[set].push(name);
  return { ...sets, train: names.size - sets.test.length - sets.ignore.length };
}

/**
 * The weights of the compounds that are used and do not count once.
 * @returns {object} The weights by the names of the compounds in the selection.
 */
function chosenWeights() {
  const names = new Set(state.data.molecules.map(selectionName)), weights = {};
  for (const [name, weight] of state.weights) if (names.has(name) && state.sets.get(name) !== "ignore") weights[name] = weight;
  return weights;
}

/**
 * Give a compound another weight: it counts in chi squared as if it were that many times in its
 * data set. A compound with weight zero is not used, as train_ff does.
 * @param {object} molecule The compound.
 * @param {Element} input   The field with the weight.
 */
function setWeight(molecule, input) {
  const name = selectionName(molecule), weight = Number(input.value);
  if (input.value.trim() === "" || !isFinite(weight) || weight < 0) {
    toast("The weight of a compound is a number above zero.");
    input.value = String(state.weights.get(name) ?? 1);
    return;
  }
  if (weight === 0) {
    toast(`${molecule.name || name} has weight zero: it is not used.`);
    state.weights.delete(name);
    tick([molecule], false);
    return;
  }
  if (weight === 1) state.weights.delete(name); else state.weights.set(name, weight);
  // The table stays as it is, such that the next field can be filled in
  setsNote();
}

/** Tell how many compounds are for training, for testing and not used, and what follows from that for the form. */
function setsNote() {
  const sets = chosenSets(), byHand = sets.test.length > 0 || ownSelection(), weighted = Object.keys(chosenWeights()).length;
  $("#mpw-sets").textContent = `${sets.train} for training` + (byHand ? `, ${sets.test.length} for testing` : "") + (sets.ignore.length ? `, ${sets.ignore.length} not used` : "")
    + (weighted ? `, ${weighted} with a weight that is not one` : "");
  // Compounds for testing are chosen by hand or drawn as a part, not both
  $("#tr-test").disabled = byHand;
  $("#tr-testnote").hidden = !byHand;
  $("#tr-testnote").textContent = ownSelection() ? "Chosen in the selection file." : "Chosen in the table of compounds.";
  if (!$("#sel-mono").hidden) monomerList();
  // The force field workspace can take its geometries from the compounds that are chosen here
  session.molprop = { ...state.file, sets: { test: sets.test, ignore: sets.ignore }, used: sets.train + sets.test.length,
                      total: sets.train + sets.test.length + sets.ignore.length };
  document.dispatchEvent(new CustomEvent("act-molprop"));
}

/**
 * Use compounds for something else.
 * @param {object[]} molecules The compounds.
 * @param {string} set         train, test or ignore.
 */
function useFor(molecules, set) {
  for (const m of molecules) {
    if (set === "train") state.sets.delete(selectionName(m)); else state.sets.set(selectionName(m), set);
  }
  compoundTable();
  setsNote();
}

/**
 * Use compounds, or do not use them. Those that are used already stay for what they are used for.
 * @param {object[]} molecules The compounds.
 * @param {boolean} on         Whether they are used.
 */
function tick(molecules, on) {
  for (const m of molecules) {
    const name = selectionName(m);
    if (!on) state.sets.set(name, "ignore"); else if (state.sets.get(name) === "ignore") state.sets.delete(name);
  }
  compoundTable();
  setsNote();
}

/* ---------- the selection file ---------- */

/** List the monomers of the file, each with a box that tells whether it is ticked. */
function monomerList() {
  const host = $("#sel-list"), query = state.mono.query.trim().toLowerCase();
  host.textContent = "";
  const names = [...state.mono.counts.keys()].sort((a, b) => a.localeCompare(b));
  for (const name of names) {
    if (query && !name.toLowerCase().includes(query)) continue;
    host.append(el("label", { class: "check" }, el("input", { type: "checkbox", checked: state.mono.chosen.has(name), data: { mono: name } }),
      name, el("span", { class: "n" }, String(state.mono.counts.get(name)))));
  }
  if (!host.children.length) host.append(el("span", { class: "muted fine" }, "No monomer with this text."));
  const sets = chosenSets(), total = state.mono.counts.size, n = state.mono.chosen.size;
  $("#sel-mononote").textContent = `${n} of ${total} ${total === 1 ? "monomer" : "monomers"} ticked, `
    + `${sets.train + sets.test.length} of ${sets.train + sets.test.length + sets.ignore.length} compounds are used. After a monomer: the number of compounds it is in.`;
}

/**
 * Use the compounds that the ticked monomers choose, and no others: a compound with one
 * ticked monomer, or only those of which all monomers are ticked.
 */
function byMonomer() {
  const { chosen, every } = state.mono;
  for (const m of state.data.molecules) {
    const parts = m.monomers || [], name = selectionName(m);
    const used = parts.length > 0 && (every ? parts.every(part => chosen.has(part)) : parts.some(part => chosen.has(part)));
    if (!used) state.sets.set(name, "ignore"); else if (state.sets.get(name) === "ignore") state.sets.delete(name);
  }
  compoundTable();
  setsNote();
}

/** Use a part of the compounds that are ticked for testing, drawn at random, and the others for training. */
function drawTesting() {
  const percent = Number($("#sel-percent").value), most = 100 * state.training.max_test;
  if (!(percent > 0 && percent <= most)) { toast(`Give the part for testing as a percentage, at most ${most}.`); return; }
  const names = [...new Set(state.data.molecules.map(selectionName))].filter(name => state.sets.get(name) !== "ignore");
  if (names.length < 2) { toast("Tick at least two compounds: one for training and one for testing."); return; }
  const number = Math.min(names.length - 1, Math.max(1, Math.round(percent / 100 * names.length)));
  for (let i = 0; i < number; i++) {
    const j = i + Math.floor(Math.random() * (names.length - i));
    [names[i], names[j]] = [names[j], names[i]];
  }
  names.forEach((name, i) => { if (i < number) state.sets.set(name, "test"); else state.sets.delete(name); });
  compoundTable();
  setsNote();
  toast(`${number} of ${names.length} compounds are for testing`);
}

/** Use all compounds that are ticked for training. */
function noTesting() {
  for (const [name, set] of [...state.sets]) if (set === "test") state.sets.delete(name);
  compoundTable();
  setsNote();
}

/**
 * Save the selection file with the compounds that are ticked.
 * @param {Element} button The button that was pressed.
 */
function saveSelection(button) {
  const sets = chosenSets();
  if (sets.train < 1) { toast("No compound is for training: tick compounds in the table first."); return; }
  alertBox("");
  // The file is named after the molprop file it belongs to
  const name = (state.file.label || "selection").replace(/\.[A-Za-z0-9]+$/, "") + ".dat";
  saveFile(button, "/selection", {}, "Saving…", name, { described: state.file.described, sets: { test: sets.test, ignore: sets.ignore }, weights: chosenWeights() });
}

/**
 * Read a selection file of the user: the table then says what the file says.
 * @param {File} file The file.
 */
async function openSelection(file) {
  if (file.size > 16 * 1048576) { alertBox("The selection file is larger than 16 MB."); return; }
  const button = $("#sel-open");
  button.disabled = true;
  alertBox("");
  try {
    const read = await (await call("/selection/read", { method: "POST", json: { described: state.file.described, text: await file.text() } })).json();
    state.sets = new Map([...read.sets.test.map(name => [name, "test"]), ...read.sets.ignore.map(name => [name, "ignore"])]);
    state.weights = new Map(Object.entries(read.weights || {}));
    // The monomers of the compounds that are used are those that are ticked
    const chosen = new Set();
    for (const m of state.data.molecules) if (state.sets.get(selectionName(m)) !== "ignore") for (const part of m.monomers || []) chosen.add(part);
    state.mono.chosen = chosen;
    state.mono.every = false;
    $$("#sel-mode button").forEach(b => b.setAttribute("aria-pressed", b.dataset.v === "any"));
    compoundTable();
    setsNote();
    // What the file said, and what of it could not be used
    const note = $("#sel-read"), problems = [];
    if (read.unknown_count) {
      problems.push(`${read.unknown_count} ${read.unknown_count === 1 ? "compound of the selection is" : "compounds of the selection are"} not in the molprop file: `
        + read.unknown.join(", ") + (read.unknown_count > read.unknown.length ? " and others" : "") + ".");
    }
    if (read.invalid) problems.push(`${read.invalid} ${read.invalid === 1 ? "line was" : "lines were"} not understood, the first is "${read.first_invalid}".`);
    if (read.zero_count) {
      problems.push(`${read.zero_count} ${read.zero_count === 1 ? "compound has" : "compounds have"} weight zero and ${read.zero_count === 1 ? "is" : "are"} not used: `
        + read.zero.join(", ") + (read.zero_count > read.zero.length ? " and others" : "") + ".");
    }
    if (read.wrong_count) {
      problems.push(`${read.wrong_count} ${read.wrong_count === 1 ? "compound has" : "compounds have"} a weight that is not a number that is zero or larger and ${read.wrong_count === 1 ? "is" : "are"} not used: `
        + read.wrong.join(", ") + (read.wrong_count > read.wrong.length ? " and others" : "") + ".");
    }
    const weighted = state.weights.size;
    note.textContent = `${file.name}: ${read.train} for training, ${read.test} for testing` + (read.ignore ? `, ${read.ignore} of the molprop file not used` : "")
      + (weighted ? `, ${weighted} with a weight that is not one` : "") + ". " + problems.join(" ");
    note.className = "fine " + (problems.length ? "warntext" : "muted");
    note.hidden = false;
    toast("Opened " + file.name);
  } catch (e) {
    alertBox("The selection file could not be read. " + e.message + ".");
  } finally { button.disabled = false; }
}

/**
 * Show the properties in the file, each with its number of values, as
 * buttons that show only the compounds that have it.
 */
function propertyChips() {
  const chips = $("#mpw-props");
  chips.textContent = "";
  for (const [name, n] of Object.entries(state.data.summary.properties || {})) {
    chips.append(el("button", { class: "chip", type: "button", data: { prop: name }, "aria-pressed": String(state.property === name),
                                title: state.property === name ? "Show all compounds" : `Show only the compounds with ${name}` },
                    name + " ", el("b", {}, String(n))));
  }
  if (!chips.childElementCount) chips.append(el("span", { class: "chip" }, "None"));
}

/**
 * Show only the compounds that have a property, in the table, the list
 * above it and the buttons of the properties.
 * @param {string} name The property, empty for all compounds.
 */
function filterByProperty(name) {
  state.property = name;
  $("#mpw-prop").value = name;
  propertyChips();
  compoundTable();
}

/** Show the details of the compound that was picked, or hide them. */
function compoundDetail() {
  const card = $("#mpw-detail"), m = state.picked >= 0 ? state.data.molecules[state.picked] : null;
  card.hidden = !m;
  $("#mpw-pickhint").hidden = Boolean(m) || !state.data.molecules.length;
  if (!m) return;
  $("#mpw-dname").textContent = m.name || m.iupac;
  const chips = $("#mpw-dchips");
  chips.textContent = "";
  const add = (label, value) => chips.append(el("span", { class: "chip" }, label ? label + " " : "", el("b", {}, value)));
  if (m.iupac && m.iupac !== m.name) add("", m.iupac);
  add("", m.formula);
  add("", `${m.natom} atoms`);
  add("charge", `${m.charge} e`);
  for (const [job, n] of Object.entries(m.jobtypes)) add(job, String(n));
  const frag = $("#mpw-dfrag");
  frag.textContent = "";
  frag.append(el("thead", {}, el("tr", {}, el("th", {}, "Compound"), el("th", { class: "n" }, "Atoms"), el("th", { class: "n" }, "Charge"),
    el("th", { class: "n" }, "Multiplicity"), el("th", {}, "InChI"))));
  const body = el("tbody");
  for (const f of m.fragments) {
    body.append(el("tr", {}, el("td", { class: "num" }, f.formula), el("td", { class: "n" }, String(f.natom)), el("td", { class: "n" }, String(f.charge)),
      el("td", { class: "n" }, String(f.multiplicity)), el("td", { class: "num" }, f.inchi)));
  }
  frag.append(body);
  countTable($("#mpw-dprop"), ["Property", "Values"], m.properties);
  $("#mpw-esprow").hidden = !hasPotential(m);
}

/**
 * Whether the electrostatic potential of a compound can be shown: the file
 * has one for it, from quantum chemistry, and it is one compound.
 * @param {object} molecule The compound as edit_mp describes it.
 * @returns {boolean} True if it can.
 */
const hasPotential = molecule => (molecule.properties || {}).potential > 0 && (molecule.fragments || []).length <= 1;

/** Whether a potential is being computed: one at a time. */
let potentialBusy = false;

/**
 * The potentials that were computed, by the molprop file, the force field
 * and the compound, the one that was used last at the end. The potential of
 * a compound has all its points, so it is computed once, whatever the
 * number of points of the compound that are clicked.
 */
const potentials = new Map();

/** The most compounds of which the potential is kept: one takes a megabyte or so. */
const MAX_POTENTIALS = 16;

/** The number of potentials that were computed, for whoever looks at the page from outside. */
let potentialsComputed = 0;

/**
 * The electrostatic potential of a compound of the molprop file that is
 * open: the one that was computed before, or else it is computed now.
 * @param {object} forcefield The force field, as a task takes it.
 * @param {string} compound   The name of the compound, as in a selection file.
 * @param {function} [busy]   Called if the potential has to be computed, before it is.
 * @returns {Promise<object>} What the task mp_esp gives.
 */
async function potentialOf(forcefield, compound, busy) {
  const key = JSON.stringify([state.file.file, forcefield, compound]);
  let made = potentials.get(key);
  if (!made) {
    if (busy) busy();
    made = (await runTask({ task: "mp_esp", forcefield, potential: { molprop: state.file.file, compound } })).result;
    potentialsComputed += 1;
    $("#esp-card").dataset.computed = String(potentialsComputed);
  }
  // The last one that was used is kept the longest
  potentials.delete(key);
  potentials.set(key, made);
  while (potentials.size > MAX_POTENTIALS) potentials.delete(potentials.keys().next().value);
  return made;
}

/**
 * Compute the electrostatic potential of the force field that is chosen
 * for the compound of which the details are shown, and show it with that
 * of the quantum chemistry on a surface around the compound.
 */
async function potential() {
  const m = state.picked >= 0 && state.data ? state.data.molecules[state.picked] : null;
  if (!m || !state.file || potentialBusy) return;
  const button = $("#mpw-esp");
  potentialBusy = true;
  button.disabled = true;
  try {
    const forcefield = await chosenForcefield();
    if (!forcefield) { alertBox("Choose the force field file first, under Compare or train a force field."); return; }
    const label = $("#ev-ff").selectedOptions[0] ? $("#ev-ff").selectedOptions[0].textContent : "";
    const made = await potentialOf(forcefield, selectionName(m), () => pill("mpw-esppill", "Computing the potential…"));
    pill("mpw-esppill", "");
    // Another file may be open by now
    if (state.data && state.data.molecules.includes(m)) showPotential(made, m.name || m.iupac, label);
  } catch (e) {
    pill("mpw-esppill", e.message === "The calculation was stopped" ? "" : "Failed", "bad");
    if (e.message !== "The calculation was stopped") alertBox("The electrostatic potential could not be made. " + e.message);
  } finally {
    potentialBusy = false;
    button.disabled = false;
  }
}

/**
 * Show the electrostatic potential of the compound that a point of the
 * comparison of the potential is of, with the force field that was
 * compared, and mark the point.
 * @param {string} option The plot.
 * @param {number} series The series of the point in the plot.
 * @param {number} id     The place of the point in the series of its data set in the file of the comparison.
 */
async function potentialOfPoint(option, series, id) {
  const ev = state.ev, data = ev && ev.sets[option];
  // The first series of the plot is the line where both are equal
  const set = data && data.potentials ? data.potentials[data.legends[series - 1]] : null;
  if (!set || potentialBusy) return;
  // The last calculation that starts at or before the point
  let at = 0, high = set.first.length - 1;
  while (at < high) {
    const middle = (at + high + 1) >> 1;
    if (set.first[middle] <= id) at = middle; else high = middle - 1;
  }
  if (!(set.first[at] <= id && id < set.first[at] + set.points[at])) return;
  const name = set.name[at];
  ev.marked = { option, series, id };
  markPoint("evplot", { series, id });
  if (!state.file) { alertBox(`This point is of ${name}. Open the molprop file of this comparison to see its potential.`); return; }
  if (!ev.forcefield) {
    alertBox(`This point is of ${name}. The force field of this comparison is not known to the page, so its potential cannot be computed here. ` +
      "The button Electrostatic potential in the details of the compound shows it with the force field that is chosen.");
    return;
  }
  potentialBusy = true;
  try {
    // The potential of the compound has all its points: it is computed for the first of them that is clicked
    const made = await potentialOf(ev.forcefield, name, () => pill("ev-plotpill", `Computing the potential of ${name}…`));
    pill("ev-plotpill", "");
    if (state.ev !== ev) return;
    const marked = showPotential(made, name, ev.task === "train" ? "that was trained" : "of the comparison",
                                 { datafile: set.datafile[at], point: id - set.first[at] });
    // The point of the file that is open should be the one of the plot
    const drawn = data.sets[series - 1], k = drawn && drawn.ids ? drawn.ids.indexOf(id) : -1;
    if (marked && k >= 0 && Math.abs(marked.qm - drawn.x[k]) > 1e-3 * Math.abs(drawn.x[k]) + 1e-2) {
      toast("The point of the molprop file that is open has another potential than the point of the plot: is it the file of this comparison?");
    }
  } catch (e) {
    const stopped = e.message === "The calculation was stopped";
    pill("ev-plotpill", stopped ? "" : "Failed", "bad");
    if (!stopped) alertBox(`The electrostatic potential of ${name} could not be made. ` + e.message);
  } finally {
    potentialBusy = false;
  }
}

/** Show the result of the validation. */
function validation() {
  const result = state.data.validation, list = $("#mpw-vlist");
  list.textContent = "";
  const item = (mark, kind, ...content) => list.append(el("li", {}, el("span", { class: kind }, mark), el("span", {}, ...content)));
  if (!result.checked) {
    item("!", "wr", "The file was not checked.");
    pill("mpw-vpill", "Not checked", "warn");
  } else if (result.ok) {
    item("✓", "ok", "No problems found.");
    pill("mpw-vpill", "Valid", "good");
  } else {
    const names = result.invalid || [];
    if (names.length) item("✕", "er", `${names.length} ${names.length === 1 ? "compound has" : "compounds have"} problems: ` + names.slice(0, 20).join(", ") + (names.length > 20 ? " and others" : ""));
    for (const message of (result.messages || []).slice(0, MAX_MESSAGES)) {
      item(message.level === "Error" || message.level === "Fatal" ? "✕" : "!", message.level === "Warning" ? "wr" : "er",
           el("span", { class: "what" }, message.kind), ": " + message.text);
    }
    if ((result.messages || []).length > MAX_MESSAGES) list.append(el("li", { class: "more" }, `and ${result.messages.length - MAX_MESSAGES} more messages`));
    pill("mpw-vpill", `${result.problems} ${result.problems === 1 ? "problem" : "problems"}`, "bad");
  }
  // Calculations that are there twice: no problem, train_ff uses them once, but the file can do without them
  const twice = result.duplicates || 0, names = result.with_duplicates || [];
  if (twice > 0) {
    item("!", "wr", `${twice} ${twice === 1 ? "calculation is" : "calculations are"} in the file twice, with the same results, in ` +
         `${names.length} ${names.length === 1 ? "compound" : "compounds"}: ` + names.slice(0, 20).join(", ") + (names.length > 20 ? " and others" : "") +
         ". train_ff uses each once. ",
         el("button", { class: "btn small", type: "button", id: "mpw-clean" }, "Remove them and save…"));
    if (result.ok) pill("mpw-vpill", "Valid, with duplicates", "warn");
  }
}

/**
 * Save the molprop file without the calculations that are there twice, as edit_mp writes it after the validation.
 * @param {Element} button The button that was pressed.
 */
async function saveCleaned(button) {
  const file = state.file;
  if (!file) return;
  alertBox("");
  // The name of the file it came from, which may be kept or changed
  const saved = await saveMade(button, file.label || "molprop.xml", "Removing…", async () => {
    const job = await runTask({ task: "mp_clean", molprop: { file: file.file } });
    return (await call(`/jobs/${job.id}/files/o`)).blob();
  });
  if (saved) toast("Saved without the calculations that were there twice. Open the saved file to work with it.");
}

/* ---------- comparing a force field ---------- */

/** Offer the properties that the data of the file can be compared on. */
function observableBoxes() {
  const host = $("#ev-observables"), s = state.data.summary;
  host.textContent = "";
  const dimers = s.dimers + s.larger > 0, monomers = s.monomers > 0;
  let first = true;
  for (const o of state.observables) {
    if (o.dimer ? !dimers : !monomers) continue;
    // The first of them is what most files are for. In a training each has a weight.
    host.append(el("span", { class: "obs" },
      el("label", { class: "check" }, el("input", { type: "checkbox", data: { name: o.name }, checked: first }), " " + o.label),
      el("input", { class: "weight", type: "number", min: "0.001", step: "any", value: "1", hidden: true, data: { weight: o.name },
                    title: "How much this property counts in the training", "aria-label": "Weight of " + o.label })));
    first = false;
  }
  state.ticked = $$("#ev-observables input[type=checkbox]").filter(b => b.checked).map(b => b.dataset.name);
  weightFields();
}

/** Show the weights of the properties that are chosen, for a training. */
function weightFields() {
  const train = training();
  for (const box of $$("#ev-observables input[type=checkbox]")) {
    $(`#ev-observables input[data-weight="${box.dataset.name}"]`).hidden = !train || !box.checked;
  }
}

/**
 * Read a file in which sets of points are separated by lines with "&".
 * @param {string} text The content of an xvg file.
 * @returns {object} xlabel, legends and for each set its x and y values.
 */
function parseSets(text) {
  const out = { xlabel: "", legends: [], sets: [] };
  // ids has the place of each point among the lines of its series
  let current = { x: [], y: [], ids: [] }, place = 0;
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line || line[0] === "#") continue;
    if (line[0] === "@") {
      const label = /^@\s*xaxis\s+label\s+"([^"]*)"/.exec(line), legend = /^@\s*s\d+\s+legend\s+"([^"]*)"/.exec(line);
      if (label) out.xlabel = label[1];
      if (legend) out.legends.push(legend[1]);
    } else if (line[0] === "&") {
      out.sets.push(current);
      current = { x: [], y: [], ids: [] };
      place = 0;
    } else {
      const [x, y] = line.split(/\s+/).map(Number);
      if (isFinite(x) && isFinite(y)) { current.x.push(x); current.y.push(y); current.ids.push(place); }
      place += 1;
    }
  }
  if (current.x.length) out.sets.push(current);
  out.sets = out.sets.filter(set => set.x.length);
  return out;
}

/** The data sets of train_ff, in the order of the legend; the colour of each is the one of its place. */
const DATASETS = ["Train", "Test", "Ignore"];

/**
 * A property that can be compared, as the server describes it.
 * @param {string} name The name of the property.
 * @returns {object|undefined} Its label, whether it is of dimers, its statistics and its plots.
 */
const describedObservable = name => state.observables.find(o => o.name === name);

/** The plot of the potential energy, and that of the electrostatic potential. */
const EPOT_PLOT = "epotcorr", ESP_PLOT = "espcorr";

/**
 * Whether a plot is of energies of which every point has its structure: a
 * term of the interaction energy, or the potential energy.
 * @param {string} option The name of the plot.
 * @returns {boolean} True if it is.
 */
const isEnergyTerm = option => option === EPOT_PLOT || state.observables.some(o => o.dimer && o.plots.includes(option));

/**
 * The points of a term of the interaction energy or of the potential energy, by data set.
 * @param {object} points What /api/jobs/{id}/points/{term} gives.
 * @returns {object} xlabel, legends, for each set its x and y values and the places of its points, and the points.
 */
function pointSets(points) {
  const names = [...new Set(points.dataset)].sort((a, b) => {
    const i = DATASETS.indexOf(a), j = DATASETS.indexOf(b);
    return (i < 0 ? 99 : i) - (j < 0 ? 99 : j);
  });
  const sets = names.map(() => ({ x: [], y: [], ids: [] }));
  points.reference.forEach((x, k) => {
    const set = sets[names.indexOf(points.dataset[k])];
    set.x.push(x); set.y.push(points.forcefield[k]); set.ids.push(k);
  });
  return { xlabel: `${points.term === EPOT_PLOT ? PLOT_NAMES[EPOT_PLOT] : points.term} (kJ/mol)`, legends: names, sets, points };
}

/** Draw the comparison that is chosen: the force field against the reference. */
async function comparisonPlot() {
  const ev = state.ev, option = $("#ev-plotsel").value;
  if (!ev || !option) return;
  if (!ev.sets[option]) {
    try {
      // The points of an energy term with the structure of each, if the
      // result has them, as train_ff writes them; else the file of the plot
      let made = null;
      if (isEnergyTerm(option)) {
        made = pointSets(await (await call(`/jobs/${ev.job}/points/${option}`)).json());
        if (!made.sets.length) made = null;
      }
      made = made || parseSets(await (await call(`/jobs/${ev.job}/files/${option}`)).text());
      if (option === ESP_PLOT) {
        // Which compound the points are of, if the result tells; else the plot as it is
        try {
          const told = await (await call(`/jobs/${ev.job}/potentials`)).json();
          if (Object.keys(told.sets || {}).length) made.potentials = told.sets;
        } catch (e) { /* the points cannot be clicked */ }
      }
      ev.sets[option] = made;
    } catch (e) { alertBox("The data could not be fetched. " + e.message); return; }
  }
  const data = ev.sets[option], term = Boolean(data.points), esp = Boolean(data.potentials);
  if (state.ev !== ev || $("#ev-plotsel").value !== option) return;
  const all = data.sets.flatMap(set => set.x.concat(set.y));
  const lim = limits(all.length ? all : [0, 1], 0.05);
  let thinned = false;
  const series = [{ type: "line", x: lim, y: lim, color: "--muted", width: 1, dash: true }];
  data.sets.forEach((set, i) => {
    // Of very many points every so-maniest is drawn
    const step = Math.ceil(set.x.length / MAX_POINTS);
    thinned = thinned || step > 1;
    const keep = (_, j) => j % step === 0, name = data.legends[i] || "";
    // Training and testing have the same colour everywhere
    const place = DATASETS.indexOf(name);
    series.push({ type: "points", x: set.x.filter(keep), y: set.y.filter(keep), ids: set.ids ? set.ids.filter(keep) : undefined,
                  color: SET_COLOURS[(place < 0 ? i : place) % SET_COLOURS.length], name,
                  pickable: term || (esp && Boolean(data.potentials[name])) });
  });
  const name = PLOT_NAMES[option] || option;
  const marked = ev.marked && ev.marked.option === option ? { series: ev.marked.series, id: ev.marked.id } : null;
  plot("evplot", { label: `${name}: force field against reference`, xlim: lim, ylim: lim, height: 560, aspect: 1,
                   xlabel: "Reference: " + (data.xlabel || name), ylabel: "Force field", series, zoom: true, marked,
                   onPoint: term ? (i, id) => showCalculation(option, i, id) : esp ? (i, id) => potentialOfPoint(option, i, id) : null });
  const counts = data.sets.map((set, i) => `${set.x.length} ${data.legends[i] || "points"}`).join(", ");
  $("#ev-plotnote").textContent = `${counts}. The dashed line is where the force field equals the reference. ` +
    "Zoom with the wheel or with + and −, drag to move; Reset or a double click shows all points again." +
    (term ? " Click a point to see its structure and its energies." : "") +
    (esp ? " Click a point to see the potential of its compound on a surface, with the point marked." : "") +
    (thinned ? ` Of each set at most ${MAX_POINTS} points are drawn; the PDF file and the data have all.` : "");
}

/** The viewer of the structure of a calculation, made when it is first needed; null without WebGL. */
let calcViewer = null, calcViewerTried = false;

/**
 * What the viewer of a calculation shows besides the atoms, as in the
 * molecule workspace: sites, the shells and virtual sites, and clouds, the
 * charge distributions. It holds for the next point that is clicked too.
 */
const calcShow = { sites: false, clouds: false };

/** The charge distributions of the force fields that were asked for, by the force field, see the task ff_charges. */
const calcWidths = new Map();

/** What is being made now: the particles of a calculation or the distributions of a force field, by their key. */
const calcMaking = new Set();

/**
 * Show the structure and the energies of the point of a term of the interaction energy, or of the potential energy, that was clicked.
 * @param {string} option The term that is plotted.
 * @param {number} series The series of the point in the plot.
 * @param {number} id     The place of the point in the points of the term.
 */
async function showCalculation(option, series, id) {
  const ev = state.ev, data = ev && ev.sets[option];
  if (!data || !data.points) return;
  const points = data.points, compound = points.compound[id], key = points.calculation[id];
  ev.marked = { option, series, id };
  ev.shown = null;
  markPoint("evplot", { series, id });
  try {
    // The structure comes from the molprop file that is open
    const params = state.file ? { molprop: state.file.file } : {};
    const told = await (await call(`/jobs/${ev.job}/compounds/${compound}/calculations/${encodeURIComponent(key)}`, { params })).json();
    if (state.ev === ev) calculationCard(told, option);
  } catch (e) {
    alertBox("The structure and the energies of this point could not be fetched. " + e.message);
  }
}

/**
 * Fill the card with the structure and the energies of one calculation.
 * @param {object} told   What /api/jobs/{id}/compounds/{index}/calculations/{key} gives.
 * @param {string} option The term that is plotted.
 */
function calculationCard(told, option) {
  const card = $("#ev-calc");
  card.hidden = false;
  $("#ev-calcname").textContent = told.name;
  $("#ev-calcwhat").textContent = `${told.dataset}, calculation ${told.datafile}`;
  const table = $("#ev-calctab");
  table.textContent = "";
  // The terms of the interaction energy are those of SAPT; the potential
  // energy has another reference, and is shown for its own plot only
  const epot = option === EPOT_PLOT, reference = epot ? "Reference" : "SAPT", plotted = epot ? "EPOT" : option;
  const energies = told.energies.filter(e => (e.term === "EPOT") === epot);
  table.append(el("thead", {}, el("tr", {}, el("th", {}, "Term"), el("th", { class: "n" }, reference), el("th", { class: "n" }, "ACT"), el("th", { class: "n" }, `ACT − ${reference}`))));
  $("#ev-calcabout").textContent = `Energies in kJ/mol: the reference${reference === "SAPT" ? " (SAPT)" : " of the molprop file"} and the force field (ACT) for this structure, and their difference. The term that is plotted is in bold.`;
  const body = el("tbody"), value = v => (v === null || v === undefined ? "–" : num(v, 4));
  for (const e of energies) {
    body.append(el("tr", { class: e.term === plotted ? "plotted" : "" }, el("td", {}, PLOT_NAMES[e.term] || e.term),
      el("td", { class: "n" }, value(e.reference)), el("td", { class: "n" }, value(e.forcefield)), el("td", { class: "n" }, value(e.difference))));
  }
  table.append(body);
  const stage = $("#ev-calcstage"), note = $("#ev-calcnote");
  if (!told.atoms.length) {
    stage.hidden = true;
    note.textContent = told.structure_error || "Open the molprop file of this comparison to see the structure.";
  } else {
    stage.hidden = false;
    note.textContent = atomsNote(told);
    state.ev.shown = told;
    structureView(told);
    fetchParticles(told);
  }
  // The shells and the charges need the force field of the comparison
  $("#ev-calcboxes").hidden = !told.atoms.length || !state.ev.forcefield;
  card.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/**
 * What is told under the structure of a calculation.
 * @param {object} told The calculation.
 * @returns {string} The number of atoms and the colours of the compounds.
 */
function atomsNote(told) {
  const parts = new Set(told.atoms.map(a => a.fragment)).size;
  return `${told.atoms.length} atoms` + (parts > 1 ? ", the second compound with green carbons." : ".");
}

/**
 * The key of a calculation among those of which the particles were made.
 * @param {object} told The calculation.
 * @returns {string} Its compound and data file.
 */
const calcKey = told => `${told.name}\n${told.datafile}`;

/**
 * Make the particles of the force field for a calculation, its shells and
 * virtual sites with the charges, once for each calculation, and the
 * charge distributions of the force field, once for each force field, as
 * far as the viewer shows them; then draw them.
 * @param {object} told The calculation.
 */
async function fetchParticles(told) {
  const ev = state.ev;
  if (!ev || !ev.forcefield || !(calcShow.sites || calcShow.clouds) || !state.file) return;
  const key = calcKey(told), ffkey = JSON.stringify(ev.forcefield);
  const boxes = $$("#ev-calcboxes input");
  const wanted = [], making = [];
  // Each once, also when a second box is ticked while the first is being made
  const make = (what, task, keep) => {
    if (calcMaking.has(what)) return;
    calcMaking.add(what);
    making.push(what);
    wanted.push(runTask(task).then(keep));
  };
  if (!ev.particles.has(key)) {
    make(ev.job + "\n" + key, { task: "mp_particles", forcefield: ev.forcefield,
                               calculation: { molprop: state.file.file, compound: told.name, datafile: told.datafile } },
         job => {
           const made = job.result.molecules[0];
           ev.particles.set(key, made);
           // The shells are relaxed by a single point calculation, which may fail
           if (made.shells && made.shells.present && !made.shells.relaxed) {
             toast("The shells could not be relaxed, they are shown on their atoms. " + (made.shells.reason || ""));
           }
         });
  }
  // The description of the force field has the widths of its charges and the wall of its shells
  if (!calcWidths.has(ffkey)) {
    make(ffkey, { task: "ff_charges", forcefield: ev.forcefield }, job => {
      calcWidths.set(ffkey, job.result);
      if (calcShow.clouds && !hasClouds(job.result)) toast("This force field has point charges, which have no distribution to show.");
    });
  }
  if (!wanted.length) return;
  boxes.forEach(b => { b.disabled = true; });
  pill("ev-calcpill", "Making the particles…");
  try {
    await Promise.all(wanted);
    pill("ev-calcpill", "");
  } catch (e) {
    pill("ev-calcpill", "Failed", "bad");
    alertBox("The shells, virtual sites and charges of this structure could not be made with the force field. " + e.message);
  } finally {
    making.forEach(what => calcMaking.delete(what));
    boxes.forEach(b => { b.disabled = false; });
  }
  if (state.ev === ev && ev.shown === told) structureView(told);
}

/**
 * Draw the shells, the virtual sites and the charge distributions of a
 * calculation, as far as they are asked for and were made.
 * @param {object} told The calculation.
 */
function calcExtras(told) {
  const ev = state.ev, made = ev && ev.particles.get(calcKey(told));
  let drawn = { shells: 0, sites: 0, clouds: 0 };
  $("#ev-calcnote").textContent = atomsNote(told);
  if (made && (calcShow.sites || calcShow.clouds)) {
    const described = calcWidths.get(JSON.stringify(ev.forcefield)) || null;
    const widths = calcShow.clouds ? described : null;
    // The positions of all particles, from nm to Å
    const frames = [made.coordinates.positions.map(c => c.map(v => v * 10))];
    drawn = drawExtras(calcViewer, made.molecule.particles, frames, { sites: calcShow.sites, widths, wall: wallOf(described) });
    if (calcShow.sites && !drawn.nshell && !drawn.sites && !drawn.clouds) {
      const found = countExtras(made.molecule.particles);
      if (!found.shells && !found.sites) $("#ev-calcnote").textContent = atomsNote(told) + " The force field has no shells or virtual sites for them.";
    }
  }
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`, shells = shellsKey(drawn);
  $("#ev-xlegend").hidden = !shells && drawn.sites + drawn.clouds === 0;
  $("#ev-xl-shells").hidden = !shells;
  $("#ev-xl-sites").hidden = !drawn.sites;
  $("#ev-xl-clouds").hidden = !drawn.clouds;
  $("#ev-xl-nshells").textContent = shells;
  $("#ev-xl-wall").hidden = !wallKey(drawn);
  $("#ev-xl-nwall").textContent = wallKey(drawn);
  $("#ev-xl-nsites").textContent = plural(drawn.sites, "virtual site", "virtual sites");
  $("#ev-xl-nclouds").textContent = plural(drawn.clouds, "charge distribution", "charge distributions") + ", radius 1/ζ";
}

/**
 * Show or hide the shells and virtual sites, or the charge distributions,
 * of the structure of a calculation.
 * @param {string} what  sites or clouds.
 * @param {boolean} on   Whether they are shown.
 */
function calcShowing(what, on) {
  calcShow[what] = on;
  const told = state.ev && state.ev.shown;
  if (!told) return;
  structureView(told);
  fetchParticles(told);
}

/**
 * Draw the structure of a calculation.
 * @param {object} told The calculation, with its atoms in Angstrom.
 */
function structureView(told) {
  if (!calcViewerTried) {
    calcViewerTried = true;
    try {
      if (typeof $3Dmol === "undefined") throw new Error("no viewer");
      calcViewer = $3Dmol.createViewer($("#gl3"), { backgroundColor: css("--stage"), antialias: true });
    } catch (e) {
      calcViewer = null;
      $("#ev-calcstage").append(el("div", { class: "nogl" }, "The 3D view needs WebGL, which this browser does not offer here."));
    }
  }
  const v = calcViewer;
  if (!v) return;
  v.resize();
  v.removeAllModels();
  v.removeAllShapes();
  v.setBackgroundColor(css("--stage"));
  // As coordinates, from which the viewer finds the bonds
  const xyz = `${told.atoms.length}\n${told.name}\n` + told.atoms.map(a => `${a.element} ${a.x} ${a.y} ${a.z}`).join("\n") + "\n";
  const model = v.addModel(xyz, "xyz");
  const look = scheme => ({ stick: { radius: 0.13, colorscheme: scheme }, sphere: { scale: 0.26, colorscheme: scheme } });
  model.setStyle({}, look("default"));
  const second = told.atoms.map((a, i) => (a.fragment > 0 ? i : -1)).filter(i => i >= 0);
  if (second.length) model.setStyle({ index: second }, look("greenCarbon"));
  calcExtras(told);
  v.zoomTo();
  v.render();
}

/**
 * Show the result of a comparison.
 * @param {object} job    The calculation.
 * @param {string} source Where it ran, if not on this computer.
 */
function compared(job, source = "", forcefield = null) {
  $("#ev-source").textContent = source;
  // The properties that were chosen, the first one first; of an older job all that it has
  const result = job.result, chosen = (job.observables || []).map(describedObservable).filter(Boolean);
  const files = chosen.length ? [...new Set(chosen.flatMap(o => o.plots))].filter(name => job.files.includes(name))
    : Object.keys(PLOT_NAMES).filter(name => job.files.includes(name));
  const wanted = chosen.length ? [...new Set(chosen.flatMap(o => o.statistics))] : null;
  // The force field that was compared, of which the particles of a structure are made; null if it is not known
  state.ev = { job: job.id, task: job.task || "evaluate", files, sets: {}, marked: null, forcefield, particles: new Map(), shown: null };
  $("#ev-calc").hidden = true;
  const table = $("#ev-stats");
  table.textContent = "";
  table.append(el("thead", {}, el("tr", {}, el("th", {}, "Property"), el("th", {}, "Data set"), el("th", { class: "n" }, "N"),
    el("th", { class: "n" }, "RMSD"), el("th", { class: "n" }, "MSE"), el("th", { class: "n" }, "MAE"), el("th", {}, "Unit"),
    el("th", { class: "n" }, "Slope"), el("th", { class: "n" }, "R"))));
  const body = el("tbody");
  const row = (property, dataset, v) => body.append(el("tr", {}, el("td", {}, PLOT_NAMES[property] || property), el("td", {}, dataset), el("td", { class: "n" }, String(v.N)),
    el("td", { class: "n" }, num(v.RMSD, 4)), el("td", { class: "n" }, num(v.MSE, 4)), el("td", { class: "n" }, num(v.MAE, 4)),
    el("td", {}, v.unit || ""), el("td", { class: "n" }, num(v.slope, 3)), el("td", { class: "n" }, num(v.Rfit, 3))));
  if (wanted) {
    // Only the properties that were chosen, in their order, and of each the data sets
    for (const property of wanted) {
      for (const [dataset, values] of Object.entries(result.statistics)) if (values[property]) row(property, dataset, values[property]);
    }
  } else {
    for (const [dataset, values] of Object.entries(result.statistics)) for (const [property, v] of Object.entries(values)) row(property, dataset, v);
  }
  table.append(body);
  // What train_ff says the compounds count for, if it is not once
  const weighted = result.compounds.filter(c => typeof c.weight === "number" && c.weight !== 1).length;
  $("#ev-ncomp").textContent = `${result.compounds.length} ${result.compounds.length === 1 ? "compound" : "compounds"}`
    + (weighted ? `, ${weighted} with a weight that is not one` : "");
  const select = $("#ev-plotsel");
  select.textContent = "";
  for (const name of files) select.append(el("option", { value: name }, PLOT_NAMES[name]));
  $("#ev-pdf").hidden = !session.pdf || !files.length;
  $("#ev-data").hidden = !files.length;
  $("#ev-result").hidden = false;
  if (files.length) comparisonPlot();
  else { $("#evplot").textContent = ""; $("#ev-plotnote").textContent = "The file has no data for the properties that were chosen."; }
  // The compounds with energies of several structures, one at a time
  const compounds = $("#ev-compsel");
  compounds.textContent = "";
  result.compounds.forEach((c, index) => {
    const weight = typeof c.weight === "number" && c.weight !== 1 ? `weight ${c.weight}, ` : "";
    if (c.points > 0) compounds.append(el("option", { value: String(index) }, `${c.name} (${c.dataset}, ${weight}${c.points} structures)`));
  });
  state.ev.compounds = new Map();
  $("#ev-comp").hidden = !compounds.options.length;
  if (compounds.options.length) compoundEnergies();
}

/**
 * Count values in bins of the same width.
 * @param {number[]} values The values.
 * @param {number} low      The start of the first bin.
 * @param {number} width    The width of a bin.
 * @param {number} bins     The number of bins.
 * @returns {object} The x and y values of the outline of the histogram.
 */
function outline(values, low, width, bins) {
  const counts = new Array(bins).fill(0);
  for (const value of values) counts[Math.min(bins - 1, Math.max(0, Math.floor((value - low) / width)))] += 1;
  const x = [low], y = [0];
  counts.forEach((count, i) => { x.push(low + i * width, low + (i + 1) * width); y.push(count, count); });
  x.push(low + bins * width); y.push(0);
  return { x, y };
}

/** Show the energies of the compound that is chosen: how often the reference and the force field have which value. */
async function compoundEnergies() {
  const ev = state.ev, index = $("#ev-compsel").value;
  if (!ev || index === "") return;
  if (!ev.compounds.has(index)) {
    try {
      ev.compounds.set(index, await (await call(`/jobs/${ev.job}/compounds/${index}`)).json());
    } catch (e) { alertBox("The energies of the compound could not be fetched. " + e.message); return; }
  }
  if (state.ev !== ev || $("#ev-compsel").value !== index) return;
  const data = ev.compounds.get(index), terms = Object.keys(data.energies), select = $("#ev-compterm");
  const wanted = terms.includes(select.value) ? select.value : terms[0];
  select.textContent = "";
  for (const term of terms) select.append(el("option", { value: term, selected: term === wanted }, PLOT_NAMES[term] || term));
  const energies = data.energies[wanted];
  if (!energies || !energies.reference.length) { $("#evhist").textContent = ""; $("#ev-compnote").textContent = "This compound has no energies to show."; return; }
  const { reference, forcefield } = energies, n = reference.length;
  const [low, high] = limits(reference.concat(forcefield), 0.02), bins = Math.max(5, Math.min(40, Math.round(Math.sqrt(n)) * 2));
  const width = (high - low) / bins || 1;
  const ref = outline(reference, low, width, bins), ff = outline(forcefield, low, width, bins);
  plot("evhist", { label: `Energies of ${data.name}`, xlim: [low, low + bins * width], ylim: [0, Math.max(...ref.y, ...ff.y) * 1.08 || 1], height: 260,
                   xlabel: `${PLOT_NAMES[wanted] || wanted} (kJ/mol)`, ylabel: "Structures",
                   series: [{ type: "line", x: ref.x, y: ref.y, color: "--muted", fill: true }, { type: "line", x: ff.x, y: ff.y }] });
  const errors = forcefield.map((v, i) => v - reference[i]);
  const mse = errors.reduce((a, b) => a + b, 0) / n, rmsd = Math.sqrt(errors.reduce((a, b) => a + b * b, 0) / n);
  $("#ev-compnote").textContent = `${n} structures: the reference in grey, the force field in colour. RMSD ${num(rmsd, 4)} kJ/mol, mean signed error ${num(mse, 4)} kJ/mol.` +
    (data.truncated ? " The compound has more structures than are shown." : "");
}

/**
 * Whether the comparison uses a selection file of the user instead of the table.
 * @returns {boolean} True if it does.
 */
const ownSelection = () => Boolean(state.userSel) && $("#ev-sel").value === "file";

/** Tell what the selection file of the user has, or that the table counts. */
function selectionNote() {
  const read = state.userSel && state.userSel.read, note = $("#ev-selnote");
  if (!ownSelection()) {
    note.textContent = "The compounds that are ticked in the table, for training or for testing as it says.";
  } else {
    const weighted = Object.keys(read.weights || {}).length;
    note.textContent = `${read.train} for training, ${read.test} for testing, ${read.ignore} of the molprop file not used.` +
      (weighted ? ` ${weighted} ${weighted === 1 ? "compound has" : "compounds have"} a weight that is not one.` : "") +
      (read.zero_count ? ` ${read.zero_count} ${read.zero_count === 1 ? "compound has" : "compounds have"} weight zero, train_ff does not use ${read.zero_count === 1 ? "it" : "them"}.` : "") +
      (read.wrong_count ? ` ${read.wrong_count} ${read.wrong_count === 1 ? "compound has" : "compounds have"} a weight that is not a number that is zero or larger, such as ${read.wrong[0]}: not used.` : "") +
      (read.unknown_count ? ` ${read.unknown_count} ${read.unknown_count === 1 ? "name is" : "names are"} not in the molprop file, such as ${read.unknown[0]}; train_ff leaves them out.` : "") +
      " The table of compounds is not used.";
  }
  setsNote();
}

/**
 * Use a selection file of the user for the comparison: it goes to train_ff as it is, after the server checked it.
 * @param {File} file The file.
 */
async function openOwnSelection(file) {
  alertBox("");
  try {
    if (file.size > 16 * 1048576) throw new Error("it is larger than 16 MB");
    const text = await file.text();
    const read = await (await call("/selection/read", { method: "POST", json: { described: state.file.described, text } })).json();
    if (read.invalid) throw new Error(`${read.invalid} ${read.invalid === 1 ? "line is" : "lines are"} not the name of a compound, a bar and Train, Test or Ignore, with after another bar the weight of the compound if it has one, such as “${read.first_invalid}”`);
    if (read.train < 1) throw new Error("no compound of the molprop file is for training");
    state.userSel = { name: file.name, text, read };
    const option = $('#ev-sel option[value="file"]');
    option.textContent = file.name;
    option.hidden = option.disabled = false;
    $("#ev-sel").value = "file";
    selectionNote();
  } catch (e) {
    alertBox(`The selection file ${file.name} cannot be used: ${e.message}.`);
  }
}

/**
 * What the comparison needs: the force field, sent to the server if it is
 * a file of the user, the molprop file and the properties.
 * @returns {Promise<object|null>} The request, null if something has to be chosen first.
 */
async function comparison() {
  // In the order in which they were ticked: the first is shown first
  const checked = $$("#ev-observables input[type=checkbox]").filter(b => b.checked).map(b => b.dataset.name);
  const observables = state.ticked.filter(name => checked.includes(name)).concat(checked.filter(name => !state.ticked.includes(name)));
  if (!observables.length) { toast("Choose at least one property to compare."); return null; }
  const sets = chosenSets(), own = ownSelection();
  if (!own && sets.train < 1) { toast("No compound is left for training: the table of compounds says what each is used for."); return null; }
  const forcefield = await chosenForcefield();
  if (!forcefield) { toast("Choose a force field file first."); return null; }
  const molprop = { file: state.file.file, described: state.file.described };
  if (own) molprop.selection = state.userSel.text;
  else {
    if (sets.test.length || sets.ignore.length) molprop.sets = { test: sets.test, ignore: sets.ignore };
    // The compounds that count more or less than once
    const weights = chosenWeights();
    if (Object.keys(weights).length) molprop.weights = weights;
  }
  return { task: "evaluate", forcefield, observables, molprop };
}

/**
 * The force field that is chosen, sent to the server if it is a file of the user.
 * @returns {Promise<object|null>} How the server finds it, null if a file has to be chosen first.
 */
async function chosenForcefield() {
  const choice = $("#ev-ff").value;
  if (choice === "workspace" && session.forcefield) return session.forcefield.ref;
  if (choice === "trained" && state.cont) return { job: state.cont.job };
  const installed = libraryChoice(choice);
  if (installed) return installed.ref;
  if (choice !== "upload") return { default: true };
  if (!state.pendingFF) return null;
  if (!state.pendingFF.id) {
    pill("ev-pill", "Sending the force field…");
    try { state.pendingFF.id = (await upload(state.pendingFF.file, "forcefield")).id; } finally { pill("ev-pill", ""); }
  }
  return { file: state.pendingFF.id };
}

/**
 * The kinds of parameters of a force field that a training can change.
 * @param {object} forcefield The force field as edit_ff describes it.
 * @returns {object[]} For each kind its name and the number of parameters that are not fixed, in the order of the force field.
 */
function trainableKinds(forcefield) {
  const counts = new Map();
  const count = parameters => {
    for (const p of parameters || []) if (p.mutability === "Bounded") counts.set(p.type, (counts.get(p.type) || 0) + 1);
  };
  for (const type of (forcefield.particletypes || {}).types || []) count(type.parameters);
  for (const interaction of forcefield.interactions || []) for (const list of interaction.parameterlists || []) count(list.parameters);
  return [...counts].map(([kind, n]) => ({ kind, n }));
}

/**
 * The kinds of parameters that are typed in.
 * @returns {string[]} The names.
 */
const fitNames = () => $("#tr-fit").value.trim().split(/[\s,]+/).filter(Boolean);

/** Show which of the kinds that the force field offers are chosen. */
function kindsPressed() {
  const chosen = new Set(fitNames());
  for (const chip of $$("#tr-kinds button")) chip.setAttribute("aria-pressed", String(chosen.has(chip.dataset.kind)));
}

/** Offer the kinds of parameters of the force field that is chosen, for a training. */
async function offerKinds() {
  if (!training()) return;
  const host = $("#tr-kinds"), note = $("#tr-kindnote");
  const typed = "Names as in the force field, with spaces between them. Only parameters that are not fixed are changed, within their bounds.";
  const asked = ++state.kindsAsked;
  try {
    const ref = await chosenForcefield();
    if (asked !== state.kindsAsked) return;
    if (!ref) { host.hidden = true; note.textContent = typed; return; }
    const key = JSON.stringify(ref);
    if (state.kinds.key !== key) {
      note.textContent = "Reading the force field…";
      const job = await runTask({ task: "ff_describe", forcefield: ref });
      // Another force field was chosen in the meantime
      if (asked !== state.kindsAsked) return;
      state.kinds = { key, list: trainableKinds(job.result.forcefield) };
    }
    host.textContent = "";
    for (const { kind, n } of state.kinds.list) {
      host.append(el("button", { class: "chip", type: "button", data: { kind }, title: `${n} ${n === 1 ? "parameter" : "parameters"} of this kind can be changed` },
        kind + " ", el("b", {}, String(n))));
    }
    host.hidden = !state.kinds.list.length;
    note.textContent = state.kinds.list.length
      ? "Click the kinds to train, or type their names. The number is how many parameters of a kind are not fixed; they are changed within their bounds."
      : "This force field has no parameters that can be changed: all are fixed. The tab Force field can change that.";
    kindsPressed();
  } catch (e) {
    if (asked !== state.kindsAsked) return;
    host.hidden = true;
    note.textContent = "The force field could not be read (" + e.message + "). " + typed;
  }
}

/* ---------- training a force field ---------- */

/**
 * Whether the force field is trained, not only compared.
 * @returns {boolean} True if the user chose to train.
 */
const training = () => $('#ev-what button[aria-pressed="true"]').dataset.v === "train";

/**
 * The optimizer that is chosen.
 * @returns {object} Its name and whether it needs more than one process.
 */
const optimizer = () => state.training.optimizers.find(o => o.name === $("#tr-optimizer").value) || { name: "", parallel: false };

/**
 * A whole number from a field of the form.
 * @param {string} id   The id of the field.
 * @param {number} low  The smallest value.
 * @param {number} high The largest value.
 * @returns {number|null} The number, null if the field has no whole number within the limits.
 */
function whole(id, low, high) {
  const value = Number($(id).value);
  return $(id).value.trim() !== "" && Number.isInteger(value) && value >= low && value <= high ? value : null;
}

/** The largest population of a training. */
const MAX_POPULATION = 1024;

/**
 * The number of individuals of a training, checked as the server does.
 * @param {object} chosen    The optimizer: its name and whether it has a population.
 * @param {number} processes The number of processes.
 * @returns {{size: number, given: boolean}|{error: string}} The number and whether the user gave it, or why it cannot be.
 */
function population(chosen, processes) {
  const given = $("#tr-pop").value.trim() !== "";
  const size = given ? whole("#tr-pop", 1, MAX_POPULATION) : processes;
  if (size === null) return { error: `Give between 1 and ${MAX_POPULATION} individuals, or none for one per process.` };
  if (chosen.parallel && size % 2) {
    // The genetic algorithm makes the next generation from pairs of individuals
    return { error: `${chosen.name} needs an even number of individuals` + (given ? "." : `; without a number there is one for each of the ${processes} processes.`) };
  }
  if (!chosen.parallel && size > processes) return { error: `Monte Carlo alone has at most one individual for each of the ${processes} processes.` };
  if (size < processes && processes % size) return { error: `With ${size} individuals the number of processes is a multiple of ${size}, such that each gets as many.` };
  return { size, given };
}

/**
 * More settings of a training, each an option of train_ff: its field, its
 * limits when the server gives none, whether it is a whole number, what
 * the page calls it in a message and the optimizers that use it.
 */
const MORE_SETTINGS = [
  { id: "#tr-temp", name: "temp", low: 1e-6, high: 1e6, label: "The temperature", uses: ["MCMC", "HYBRID"] },
  { id: "#tr-abegin", name: "anneal_begin", low: 0, high: 1, label: "The start of the annealing", uses: ["MCMC", "HYBRID"] },
  { id: "#tr-aend", name: "anneal_end", low: 0, high: 1, label: "The end of the annealing", uses: ["MCMC", "HYBRID"] },
  { id: "#tr-gbegin", name: "anneal_global_begin", low: 0, high: 1, label: "The start of the annealing over the generations", uses: ["HYBRID"] },
  { id: "#tr-gend", name: "anneal_global_end", low: 0, high: 1, label: "The end of the annealing over the generations", uses: ["HYBRID"] },
  { id: "#tr-ncross", name: "n_crossovers", low: 1, high: 1000, whole: true, label: "The number of crossover points", uses: ["GA", "HYBRID"] },
  { id: "#tr-prcross", name: "pr_cross", low: 0, high: 1, label: "The probability of a crossover", uses: ["GA", "HYBRID"] },
  { id: "#tr-prmut", name: "pr_mut", low: 0, high: 1, label: "The probability of a mutation", uses: ["GA", "HYBRID"] },
  { id: "#tr-boltz", name: "ener_boltz_temp", low: 0, high: 1e6, label: "The temperature for Boltzmann weighting", uses: ["MCMC", "GA", "HYBRID"] },
];

/**
 * The settings of MORE_SETTINGS that the optimizer uses and that have a value.
 * @param {object} chosen The optimizer.
 * @returns {object[]} The settings.
 */
const settingsGiven = chosen => MORE_SETTINGS.filter(s => s.uses.includes(chosen.name) && $(s.id).value.trim() !== "");

/**
 * The options of train_ff for the settings that were given, checked as the server does.
 * @param {object} chosen The optimizer.
 * @returns {{options: object}|{error: string}} The options by name, or what is wrong.
 */
function moreSettings(chosen) {
  const limit = (state.limits || {}).train || {}, options = {};
  for (const s of settingsGiven(chosen)) {
    const [low, high] = limit[s.name] || [s.low, s.high], value = Number($(s.id).value);
    if (!Number.isFinite(value) || value < low || value > high || (s.whole && !Number.isInteger(value))) {
      return { error: `${s.label} is a ${s.whole ? "whole " : ""}number between ${low} and ${high}.` };
    }
    options[s.name] = value;
  }
  // Annealing has a start; its end, the end of the iterations if none is given, is not before it
  for (const [begin, end, what] of [["anneal_begin", "anneal_end", "the annealing"], ["anneal_global_begin", "anneal_global_end", "the annealing over the generations"]]) {
    if (options[end] !== undefined && options[begin] === undefined) return { error: `Give where ${what} starts as well as where it ends.` };
    if (options[end] !== undefined && options[end] < options[begin]) return { error: `The end of ${what} is before its start.` };
  }
  return { options };
}

/** Show the settings that the optimizer uses, and tell how many are set. */
function moreSettingsShown() {
  const chosen = optimizer();
  for (const s of MORE_SETTINGS) $(s.id).closest(".field").hidden = !s.uses.includes(chosen.name);
  $("#tr-mcgroup").hidden = chosen.name === "GA";
  $("#tr-gagroup").hidden = !chosen.parallel;
  $("#tr-annealnote").textContent = "Annealing lowers the temperature in a straight line to zero. Its start and end are fractions of the Monte Carlo iterations, "
    + "between 0 and 1: from 0.5 to 1 the temperature goes down during the second half. Without a start there is no annealing."
    + (chosen.name === "HYBRID" ? " Over the generations the temperature at which the iterations of a generation start is lowered in the same way, between two fractions of the number of generations." : "");
  $("#tr-mutnote").textContent = chosen.name === "HYBRID" ? " with the Monte Carlo iterations" : "";
  const set = settingsGiven(chosen).length;
  $("#tr-moreset").textContent = set ? ` · ${set} set` : "";
}

/**
 * What the training adds to the request for a comparison.
 * @param {object} body The request for the comparison.
 * @returns {object|null} The request, null if something has to be given first.
 */
function trainingRequest(body) {
  const fit = fitNames();
  if (!fit.length) { toast("Give the kinds of parameters to train, for instance sigma epsilon."); return null; }
  const chosen = optimizer(), limit = (state.limits || {}).train || {};
  const iterations = whole("#tr-iter", 1, (limit.max_iter || [1, 100000])[1]);
  if (iterations === null) { toast("Give the number of Monte Carlo iterations."); return null; }
  const options = { optimizer: chosen.name, max_iter: iterations, random_init: $("#tr-random").checked };
  if (chosen.parallel) {
    options.max_generations = whole("#tr-gen", 1, (limit.max_generations || [1, 10000])[1]);
    if (options.max_generations === null) { toast("Give the number of generations."); return null; }
  }
  if ($("#tr-seed").value.trim() !== "") {
    options.seed = whole("#tr-seed", 1, 2147483647);
    if (options.seed === null) { toast("The random seed is a whole number above zero."); return null; }
  }
  const more = moreSettings(chosen);
  if (more.error) { $("#tr-more").open = true; toast(more.error); return null; }
  Object.assign(options, more.options);
  // On the cluster the job has the processes, which are asked for with the job
  const cluster = onCluster(), most = cluster ? Number($("#ev-tasks").max) : state.maxProcesses;
  const processes = whole(cluster ? "#ev-tasks" : "#tr-procs", chosen.parallel ? 2 : 1, most);
  if (processes === null) {
    // The master hands out the individuals of the genetic algorithm to the others
    toast(chosen.parallel ? `${chosen.name} needs between 2 and ${most} processes.` : `Give between 1 and ${most} processes.`);
    return null;
  }
  const individuals = population(chosen, processes);
  if (individuals.error) { toast(individuals.error); return null; }
  // Compounds for testing that were chosen by hand are in the request already
  const percent = $("#tr-test").disabled ? 0 : Number($("#tr-test").value || 0);
  if (!(percent >= 0 && percent <= 100 * state.training.max_test)) { toast(`At most ${100 * state.training.max_test} % of the compounds can be kept for testing.`); return null; }
  const weights = {};
  for (const name of body.observables) {
    const weight = Number($(`#ev-observables input[data-weight="${name}"]`).value);
    if (!(weight > 0)) { toast("The weight of a property is a number above zero."); return null; }
    if (weight !== 1) weights[name] = weight;
  }
  if (Object.keys(weights).length) body = { ...body, weights };
  const request = { ...body, task: "train", options, training: { fit, test: percent / 100 } };
  if (individuals.given) request.training.population = individuals.size;
  // The individuals of the training that is continued, for an optimizer that has a population
  if (continues() && chosen.parallel && state.cont.individuals) {
    if (individuals.size !== state.cont.individuals) {
      toast(`The training that is continued ended with ${state.cont.individuals} individuals, so this one needs ${state.cont.individuals} individuals.`);
      return null;
    }
    request.training.continue = state.cont.job;
  }
  return cluster ? request : { ...request, processes };
}

/** Plot the chi squared of a training as far as it is, and tell how far that is. */
function trainingPlot() {
  const points = state.tr.points, start = points.find(p => p.event === "start");
  if (!start) return;
  const generations = points.filter(p => p.event === "generation"), steps = points.filter(p => p.event === "step");
  const last = points[points.length - 1], done = generations.length ? generations[generations.length - 1] : null;
  const series = [];
  let xlabel, xmax, fraction;
  if (start.ngenerations > 1) {
    // The lowest chi squared of all individuals after each generation
    const x = [0, ...generations.map(g => g.generation)];
    series.push({ type: "line", x, y: [start.chi2.train, ...generations.map(g => g.best.train)], endpoint: true });
    if (start.chi2.test !== undefined && generations.every(g => g.best.test !== undefined)) {
      series.push({ type: "line", x, y: [start.chi2.test, ...generations.map(g => g.best.test)], color: "--warn" });
    }
    xlabel = "Generation"; xmax = start.ngenerations;
    fraction = (done ? done.generation : 0) / start.ngenerations;
    $("#tr-plotnote").textContent = "The lowest χ² of all individuals on the compounds for training" + (series.length > 1 ? ", and in the other colour the χ² of that individual on the compounds for testing." : ".");
  } else {
    // The chain of this process, and the lowest chi squared it found
    const x = [0, ...steps.map(s => s.iteration)], best = [start.chi2.train, ...steps.map(s => s.best.train)];
    // The chain is known where a step was reported, the best also at the end
    if (steps.length > 1) series.push({ type: "line", x: x.slice(), y: [start.chi2.train, ...steps.map(s => s.chi2.train)], color: "--muted", width: 1 });
    if (done) { x.push(start.niterations); best.push(done.best.train); }
    series.push({ type: "line", x, y: best, endpoint: true });
    xlabel = "Monte Carlo iteration"; xmax = start.niterations;
    fraction = done ? 1 : (steps.length ? steps[steps.length - 1].iteration / start.niterations : 0);
    $("#tr-plotnote").textContent = "The lowest χ² so far on the compounds for training" + (series.length > 1 ? ", and in grey the χ² of the chain of the first process." : ".");
  }
  $("#tr-bar").style.width = Math.min(100, 100 * fraction) + "%";
  const lowest = done ? done.best.train : (steps.length ? steps[steps.length - 1].best.train : start.chi2.train);
  const where = start.ngenerations > 1 ? `generation ${done ? done.generation : 0} of ${start.ngenerations}` : `${start.niterations} iterations`;
  $("#tr-status").textContent = `${start.optimizer} · ${where} · χ² ${num(lowest, 5)}` + (last.elapsed ? ` · ${num(last.elapsed.value, 3)} s` : "");
  // On a logarithmic axis when the values differ much, as they do from a random start
  const all = series.flatMap(s => s.y), low = Math.min(...all), log = low > 0 && Math.max(...all) / low > 50;
  if (log) for (const s of series) s.y = s.y.map(Math.log10);
  const short = v => Math.abs(v) >= 10000 || (v !== 0 && Math.abs(v) < 0.01) ? v.toExponential(1).replace("+", "") : num(v, 3);
  plot("trplot", { label: "χ² during the training", xlim: [0, Math.max(xmax, 1)], ylim: limits(series.flatMap(s => s.y)), xlabel,
                   ylabel: log ? "χ² (logarithmic)" : "χ²", height: 260, yfmt: v => short(log ? Math.pow(10, v) : v), series });
}

/**
 * Show the parameters of a training.
 * @param {object} job The calculation.
 */
function trained(job) {
  const result = job.result, table = $("#tr-params"), spread = result.parameters.some(p => p.stdev);
  state.tr.job = job.id;
  // What to call it when another training continues it
  if (!state.tr.name) state.tr.name = "the training that ended at " + new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  table.textContent = "";
  const heads = ["Kind", "Name", "Best"].concat(spread ? ["Mean", "Standard deviation", "Lowest", "Highest"] : []);
  table.append(el("thead", {}, el("tr", {}, ...heads.map((h, i) => el("th", i > 1 ? { class: "n" } : {}, h)))));
  const body = el("tbody");
  for (const p of result.parameters) {
    const cells = [el("td", {}, p.class || ""), el("td", { class: "mono" }, p.name || ""), el("td", { class: "n" }, num(p.best, 6))];
    if (spread) for (const key of ["mean", "stdev", "min", "max"]) cells.push(el("td", { class: "n" }, p[key] === null || p[key] === undefined ? "" : num(p[key], 6)));
    body.append(el("tr", {}, ...cells));
  }
  table.append(body);
  $("#tr-count").textContent = `${result.parameters.length} ${result.parameters.length === 1 ? "parameter" : "parameters"}`;
  const s = result.sensitivity || {};
  $("#tr-sens").textContent = s.n_parameters === undefined ? ""
    : `Sensitivity analysis (${s.mode}): ${s.n_parameters_converged} of ${s.n_parameters} parameters are at a minimum of χ²` +
      (s.minimum === "yes" ? ", the force field is in a local minimum." : ", the force field is not in a local minimum: more iterations may improve it.");
  // A training that ran out of time ended in order, without that analysis
  const limit = result.time_limit;
  if (limit && limit.reached) {
    $("#tr-sens").textContent = "The training stopped because its time was up, before it had done all its "
      + "iterations or generations. This is the best force field it found; Continue training goes on from here"
      + ($("#ev-where").hidden ? "." : ", for longer as a job on the cluster.");
  }
  $("#tr-sens").classList.toggle("warntext", Boolean(limit && limit.reached));
  $("#tr-diff").hidden = !state.tr.base;
  $("#tr-result").hidden = false;
}

/**
 * Whether the next training continues an earlier one: its trained force field is chosen.
 * @returns {boolean} True if it does.
 */
const continues = () => Boolean(state.cont) && $("#ev-ff").value === "trained";

/** Tell what the next training continues from, or that it starts anew. */
function continueNote() {
  const on = continues(), chosen = optimizer(), option = $('#ev-ff option[value="trained"]');
  option.hidden = option.disabled = !state.cont;
  if (!state.cont && $("#ev-ff").value === "trained") $("#ev-ff").value = "default";
  $("#tr-contnote").hidden = !on;
  if (!on) return;
  const n = state.cont.individuals;
  $("#tr-conttext").textContent = `Continues ${state.cont.label}: from its trained force field` + (
    chosen.parallel
      ? (n ? `, and from the ${n} individuals it ended with. That needs ${n} individuals.` : ". It has no individuals to continue from, as it was done with Monte Carlo alone.")
      : (n ? `. Monte Carlo alone does not use the ${n} individuals it ended with; ${state.training.optimizers.filter(o => o.parallel).map(o => o.name).join(" and ")} do.` : "."));
}

/**
 * Set the form up to train further from a training that is done.
 * @param {string} job   The training.
 * @param {string} label What to call it.
 */
async function continueTraining(job, label) {
  let individuals = 0;
  // A training with a population tells how many individuals it has; Monte Carlo alone has none
  try { individuals = (await (await call(`/jobs/${job}/population`)).json()).individuals; } catch (e) { individuals = 0; }
  state.cont = { job, label, individuals };
  $('#ev-ff option[value="trained"]').textContent = "The trained force field of " + label;
  $('#ev-ff option[value="trained"]').hidden = $('#ev-ff option[value="trained"]').disabled = false;
  $("#ev-ff").value = "trained";
  // Further from where it is, not from random values
  $("#tr-random").checked = false;
  const chosen = optimizer();
  if (chosen.parallel && individuals) $("#tr-pop").value = String(individuals);
  if (!training()) $('#ev-what button[data-v="train"]').click();
  what();
  $("#ev-card").scrollIntoView({ behavior: "smooth", block: "start" });
  toast("The next training continues " + label);
}

/**
 * Train a force field on this computer and show how it goes.
 * @param {object} body The request.
 * @returns {Promise<object>} The calculation when it is done.
 */
async function runTraining(body) {
  // The force field it starts from, to tell afterwards what changed
  const label = $("#ev-ff").selectedOptions[0].textContent.replace(/^From the force field tab: /, "");
  state.tr = { points: [], job: null, running: null, base: { ref: body.forcefield, label } };
  $("#tr-result").hidden = true;
  $("#tr-run").hidden = false;
  $("#tr-bar").style.width = "0";
  $("#tr-status").textContent = "Starting…";
  $("#trplot").textContent = ""; $("#tr-plotnote").textContent = "";
  $("#tr-stop").hidden = false;
  $("#tr-run").scrollIntoView({ behavior: "smooth", block: "nearest" });
  try {
    return await runTask(body, j => {
      state.tr.running = j.id;
      if (j.progress.length) { state.tr.points.push(...j.progress); trainingPlot(); }
    });
  } catch (e) {
    $("#tr-status").textContent = e.message === "The calculation was stopped" ? "Stopped" : "Failed";
    throw e;
  } finally { $("#tr-stop").hidden = true; state.tr.running = null; }
}

/** Show what belongs to comparing and what to training. */
function what() {
  const train = training(), chosen = optimizer();
  $("#ev-about-compare").hidden = train;
  $("#ev-about-train").hidden = !train;
  $("#tr-opts").hidden = !train;
  $("#ev-obslab").textContent = train ? "Properties to train on" : "Properties to compare";
  weightFields();
  $("#tr-genfield").hidden = !chosen.parallel;
  if (chosen.parallel && Number($("#tr-procs").value) < 2) $("#tr-procs").value = Math.min(4, state.maxProcesses);
  $("#tr-note").textContent = chosen.parallel
    ? `${chosen.name} trains a population of sets of parameters, individuals, an even number of them, by default one for each process. With more individuals than processes each process computes several in turn. Each generation every individual does the Monte Carlo iterations${chosen.name === "GA" ? " (not used by GA)" : ""}.`
    : "Each individual has its own Monte Carlo chain, and the best of them is kept. There is one individual for each process unless fewer are given; then each gets as many processes.";
  moreSettingsShown();
  places();
  offerKinds();
  continueNote();
}

/**
 * Whether the comparison goes to the cluster.
 * @returns {boolean} True if the user has a cluster and chose it.
 */
const onCluster = () => !$("#ev-where").hidden && $('#ev-place button[aria-pressed="true"]').dataset.v === "cluster";

/**
 * The size of a file in words.
 * @param {number} bytes The number of bytes.
 * @returns {string} The size in bytes, kB or MB.
 */
const fileSize = bytes => bytes < 1024 ? `${bytes} bytes` : bytes < 1048576 ? `${num(bytes / 1024, 3)} kB` : `${num(bytes / 1048576, 3)} MB`;

/**
 * Show the comparison as a job for the cluster, before anything is sent.
 * @param {object} body The request for the comparison.
 */
async function showJob(body) {
  const name = $("#ev-jobname").value.trim();
  const cluster = { tasks: Number($("#ev-tasks").value), minutes: Math.round(Number($("#ev-hours").value) * 60), gpu: $("#ev-gpu").checked };
  if (name) cluster.name = name;
  if (session.clusters.length > 1 && $("#ev-on").value) cluster.on = $("#ev-on").value;
  pill("ev-pill", "");
  const shown = await (await call("/cluster/jobs", { method: "POST", json: { ...body, cluster, send: false } })).json();
  // The name that was shown is the name that is sent
  state.job = { ...body, cluster: { ...cluster, name: shown.name }, send: true };
  $("#ev-jobwhere").textContent = `${shown.name} · ${shown.cluster && session.clusters.length > 1 ? `${shown.cluster} · ` : ""}${shown.server}:${shown.directory}`;
  const table = $("#ev-jobfiles");
  table.textContent = "";
  table.append(el("thead", {}, el("tr", {}, el("th", {}, "Name on the cluster"), el("th", { class: "n" }, "Size"))));
  const rows = el("tbody");
  for (const file of shown.files) rows.append(el("tr", {}, el("td", { class: "mono" }, file.name), el("td", { class: "n" }, fileSize(file.size))));
  table.append(rows);
  $("#ev-jobscript").textContent = shown.script;
  $("#ev-jobtaken").hidden = !shown.taken;
  $("#ev-send").disabled = shown.taken;
  pill("ev-jobpill", "");
  $("#ev-job").hidden = false;
  $("#ev-job").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/** Send the job that is shown to the cluster: one login. */
async function sendJob() {
  if (!state.job) return;
  const button = $("#ev-send");
  button.disabled = true;
  alertBox("");
  pill("ev-jobpill", "Logging in and sending…");
  try {
    const sent = await (await call("/cluster/jobs", { method: "POST", json: state.job })).json();
    state.job = null;
    $("#ev-job").hidden = true;
    $("#ev-jobname").value = "";
    pill("ev-pill", "Sent to the cluster", "good");
    toast(`Sent ${sent.name} to the cluster, job ${sent.slurm} of Slurm`);
    // The tab Cluster follows the job from here
    document.dispatchEvent(new CustomEvent("act-cluster-jobs", { detail: { listing: sent, show: true } }));
  } catch (e) {
    pill("ev-jobpill", "Not sent", "bad");
    alertBox("The job was not sent. " + e.message);
    button.disabled = false;
  }
}

/** Show whether the comparison can go to the cluster, and what is asked for then. */
function places() {
  $("#ev-where").hidden = !session.clusterReady;
  clusterOptions($("#ev-on"));
  $("#ev-onfield").hidden = session.clusters.length < 2;
  const cluster = onCluster();
  $("#ev-clusteropts").hidden = !cluster;
  // The processes of a training on the cluster are those of the job
  $("#tr-procfield").hidden = cluster;
  if (cluster && training() && optimizer().parallel && Number($("#ev-tasks").value) < 2) $("#ev-tasks").value = "4";
  $("#run-ev").textContent = cluster ? "Show the job…" : training() ? "Train" : "Compare";
  if (!cluster) { $("#ev-job").hidden = true; state.job = null; }
}

/** Compare the force field that is chosen with the data of the file, here or as a job on the cluster. */
async function compare() {
  const button = $("#run-ev");
  button.disabled = true;
  alertBox("");
  $("#ev-job").hidden = true;
  state.job = null;
  const train = training();
  try {
    let body = await comparison();
    if (body && train) body = trainingRequest(body);
    if (!body) { pill("ev-pill", ""); return; }
    if (onCluster()) { await showJob(body); return; }
    // What is on the page belongs to the calculation before this one
    state.ev = null;
    $("#ev-result").hidden = true;
    $("#ev-comp").hidden = true;
    $("#tr-result").hidden = true;
    if (!train) $("#tr-run").hidden = true;
    pill("ev-pill", train ? "Training…" : "Computing…");
    const job = train ? await runTraining(body) : await runTask(body);
    if (!Object.keys(job.result.statistics).length) {
      pill("ev-pill", "Nothing to compare", "warn");
      alertBox("Nothing could be compared: no compound of the file could be used with this force field, or the file has no data for these properties. The log file tells why.");
    } else pill("ev-pill", "Done", "good");
    if (train) trained(job);
    compared(job, train ? "· the trained force field" : "", train ? { job: job.id } : body.forcefield);
  } catch (e) {
    const stopped = e.message === "The calculation was stopped";
    pill("ev-pill", stopped ? "Stopped" : "Failed", stopped ? "warn" : "bad");
    const none = /No molecules to train on/.test(e.message)
      ? " None of the compounds in the file could be used with this force field, for instance because it does not have their atom types." : "";
    const fit = /No parameters to train/.test(e.message)
      ? " The force field has no parameters of these kinds that can be changed: they do not exist, or they are fixed." : "";
    if (!stopped) alertBox((train ? "The force field could not be trained. " : "The force field could not be compared with the data. ") + e.message + "." + none + fit);
  } finally { button.disabled = false; }
}

/**
 * Show a molprop file.
 * @param {string} label The name of the file.
 * @param {object} data  The file as edit_mp describes it.
 */
function show(label, data) {
  state.data = data;
  state.picked = -1;
  state.sets = new Map();
  state.weights = new Map();
  state.property = "";
  state.cont = null;
  continueNote();
  // A selection file of the user was for the file before
  state.userSel = null;
  const own = $('#ev-sel option[value="file"]');
  own.hidden = own.disabled = true;
  $("#ev-sel").value = "table";
  // The monomers, all ticked as all compounds are used. They are offered when the file has complexes.
  const counts = new Map();
  for (const m of data.molecules) for (const part of m.monomers || []) counts.set(part, (counts.get(part) || 0) + 1);
  state.mono = { counts, chosen: new Set(counts.keys()), every: false, query: "" };
  $("#sel-mono").hidden = !data.molecules.some(m => (m.monomers || []).length > 1);
  $("#sel-find").value = "";
  $("#sel-read").hidden = true;
  $("#sel-find").hidden = counts.size <= 12;
  $$("#sel-mode button").forEach(b => b.setAttribute("aria-pressed", b.dataset.v === "any"));
  const properties = $("#mpw-prop");
  properties.textContent = "";
  properties.append(el("option", { value: "" }, "All compounds"));
  for (const name of Object.keys(data.summary.properties || {})) properties.append(el("option", { value: name }, "With " + name));
  state.ev = null;
  closePotential();
  // Those of the file that was open
  potentials.clear();
  pill("mpw-esppill", "");
  $("#ev-result").hidden = true;
  $("#ev-calc").hidden = true;
  $("#ev-comp").hidden = true;
  $("#tr-run").hidden = true;
  $("#tr-result").hidden = true;
  $("#ev-card").hidden = false;
  pill("ev-pill", "");
  observableBoxes();
  const chips = $("#mpw-chips"), s = data.summary;
  chips.textContent = "";
  const add = (label2, value) => chips.append(el("span", { class: "chip" }, label2 ? label2 + " " : "", el("b", {}, value)));
  add("", label);
  add("", `${s.molecules} ${s.molecules === 1 ? "entry" : "entries"}`);
  if (s.monomers) add("monomers", String(s.monomers));
  if (s.dimers) add("dimers", String(s.dimers));
  if (s.larger) add("larger", String(s.larger));
  add("calculations", String(s.experiments));
  propertyChips();
  $("#mpw-facts").hidden = false;
  $("#mpw-content").hidden = false;
  compoundTable();
  compoundDetail();
  validation();
  selectionNote();
}

/**
 * Make the workspace work. Called when the server has told who we are.
 * @param {object} told What the server said: the limits.
 */
export function startMolprops(told) {
  state.observables = told.observables || [];
  $('#ev-ff option[value="default"]').textContent = told.default_forcefield;
  addLibrary($("#ev-ff"), told.forcefields);
  $("#ev-ff").onchange = () => { offerKinds(); continueNote(); };
  withoutDefault($("#ev-ff"), told);
  // A selection file of the user instead of the table
  $("#ev-sel").onchange = selectionNote;
  $("#ev-selopen").onclick = () => $("#ev-selfile").click();
  $("#ev-selfile").onchange = e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (file && state.file) openOwnSelection(file);
  };
  // A file of the user, chosen with a button: a choice in the list cannot
  // open the file chooser in every browser
  $("#ev-ffopen").onclick = () => $("#ev-fffile").click();
  $("#ev-fffile").onchange = e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    state.pendingFF = { file, id: null };
    const option = $('#ev-ff option[value="upload"]');
    option.textContent = file.name;
    option.hidden = option.disabled = false;
    $("#ev-ff").value = "upload";
    offerKinds();
    continueNote();
  };
  // The kinds of parameters to train: by a click or typed
  $("#tr-kinds").addEventListener("click", e => {
    const chip = e.target.closest("button");
    if (!chip) return;
    const names = fitNames(), at = names.indexOf(chip.dataset.kind);
    if (at < 0) names.push(chip.dataset.kind); else names.splice(at, 1);
    $("#tr-fit").value = names.join(" ");
    kindsPressed();
  });
  $("#tr-fit").oninput = kindsPressed;
  // The force field of the force field workspace can be compared as well
  document.addEventListener("act-forcefield", () => {
    const option = $('#ev-ff option[value="workspace"]'), current = session.forcefield;
    option.hidden = option.disabled = !current;
    if (current) option.textContent = "From the force field tab: " + current.label;
    else if ($("#ev-ff").value === "workspace") $("#ev-ff").value = "default";
    offerKinds();
  });
  $("#run-ev").onclick = compare;
  // Training
  state.training = told.training || state.training;
  state.maxProcesses = told.max_processes || 1;
  state.limits = told.limits || {};
  for (const o of state.training.optimizers) {
    $("#tr-optimizer").append(el("option", { value: o.name, selected: o.name === state.training.default_optimizer },
      o.name === "MCMC" ? "Monte Carlo (MCMC)" : o.name === "GA" ? "Genetic algorithm (GA)" : "Genetic algorithm with Monte Carlo (HYBRID)"));
  }
  $("#tr-procs").max = String(state.maxProcesses);
  $("#tr-test").max = String(100 * state.training.max_test);
  seg($("#ev-what"), what);
  $("#tr-optimizer").onchange = what;
  $("#tr-more").oninput = moreSettingsShown;
  what();
  // The values that train_ff uses by itself, and what it says about each setting
  call("/tasks").then(answer => answer.json()).then(listed => {
    const train = (listed.tasks || []).find(task => task.name === "train");
    for (const s of MORE_SETTINGS) {
      const option = train && (train.options || []).find(o => o.name === s.name);
      if (!option || !option.description) continue;
      $(s.id).title = `${option.description} (train_ff -${s.name})`;
      // No annealing and no weighting are said in words
      if (typeof option.default === "number" && !["anneal_begin", "anneal_global_begin", "ener_boltz_temp"].includes(s.name)) $(s.id).placeholder = String(option.default);
    }
  }).catch(() => { /* the fields keep what the page says */ });
  $("#tr-stop").onclick = () => { if (state.tr.running) call("/jobs/" + state.tr.running, { method: "DELETE" }).catch(() => {}); };
  $("#tr-save").onclick = e => {
    // Named after the molprop file it was trained on
    const stem = (state.file && state.file.label || "").replace(/\.[A-Za-z0-9]+$/, "");
    if (state.tr.job) saveFile(e.currentTarget, `/jobs/${state.tr.job}/files/o`, {}, "Saving…", (stem ? stem + "-" : "") + "trained.xml");
  };
  $("#tr-diff").onclick = () => {
    if (!state.tr.job || !state.tr.base) return;
    document.dispatchEvent(new CustomEvent("act-open-forcefield", { detail: { ref: { job: state.tr.job }, label: "Trained force field", other: state.tr.base } }));
  };
  $("#tr-continue").onclick = () => { if (state.tr.job) continueTraining(state.tr.job, state.tr.name); };
  $("#tr-anew").onclick = () => { state.cont = null; $("#ev-ff").value = "default"; $("#tr-random").checked = true; continueNote(); offerKinds(); };
  $("#tr-use").onclick = () => {
    if (state.tr.job) document.dispatchEvent(new CustomEvent("act-open-forcefield", { detail: { ref: { job: state.tr.job }, label: "Trained force field" } }));
  };
  // On the cluster, if the user has one
  seg($("#ev-place"), places);
  // What is shown is what is sent: another cluster has to be shown again
  $("#ev-on").onchange = () => { $("#ev-job").hidden = true; state.job = null; };
  document.addEventListener("act-cluster", places);
  $("#ev-send").onclick = sendJob;
  $("#ev-nosend").onclick = () => { $("#ev-job").hidden = true; state.job = null; };
  // The results of a job that ran on the cluster, from the tab Cluster
  document.addEventListener("act-show-result", e => {
    const job = e.detail.job, train = job.task === "train";
    if (job.task !== "evaluate" && !train) return;
    alertBox("");
    $("#tr-run").hidden = !train || !(job.progress || []).length;
    $("#tr-result").hidden = true;
    if (train) {
      // How the training went, from what it reported on the cluster
      state.tr = { points: job.progress || [], job: null, running: null, name: "job " + e.detail.name };
      $("#tr-stop").hidden = true;
      $("#trplot").textContent = ""; $("#tr-plotnote").textContent = ""; $("#tr-status").textContent = "";
      $("#tr-bar").style.width = "100%";
      trained(job);
    }
    // The force field of a comparison on the cluster is not known here, that of a training is the one it wrote
    compared(job, `· job ${e.detail.name} on the cluster` + (train ? ", the trained force field" : ""), train ? { job: job.id } : null);
    $('#nav button[data-view="molprop"]').click();
    requestAnimationFrame(() => {
      if (train) trainingPlot();
      comparisonPlot();
      compoundEnergies();
      $(!train ? "#ev-result" : $("#tr-run").hidden ? "#tr-result" : "#tr-run").scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });
  $("#ev-plotsel").onchange = comparisonPlot;
  $("#ev-compsel").onchange = compoundEnergies;
  $("#ev-compterm").onchange = compoundEnergies;
  // Named after what was done and what is plotted, as the server names them
  $("#ev-pdf").onclick = e => {
    const plotted = $("#ev-plotsel").value;
    if (state.ev) saveFile(e.currentTarget, `/jobs/${state.ev.job}/plots/${plotted}`, {}, "Making PDF…", `${state.ev.task}-${plotted}.pdf`);
  };
  $("#ev-data").onclick = e => {
    const plotted = $("#ev-plotsel").value;
    if (state.ev) saveFile(e.currentTarget, `/jobs/${state.ev.job}/files/${plotted}`, {}, "Saving…", `${state.ev.task}-${plotted}.xvg`);
  };
  $("#ev-log").onclick = e => { if (state.ev) saveFile(e.currentTarget, `/jobs/${state.ev.job}/files/g`, {}, "Saving…", `${state.ev.task}.log`); };
  $("#mpw-open").onclick = () => $("#mpw-file").click();
  $("#mpw-file").onchange = async e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > told.max_molprop_bytes) { alertBox(`The file is larger than ${Math.round(told.max_molprop_bytes / 1048576)} MB.`); return; }
    const button = $("#mpw-open");
    button.disabled = true;
    pill("mpw-pill", "Sending the file…");
    alertBox("");
    try {
      const up = await upload(file, "molprop");
      pill("mpw-pill", "Reading and checking…");
      const job = await runTask({ task: "mp_describe", molprop: { file: up.id } });
      state.file = { file: up.id, described: job.id, label: up.label };
      show(up.label, job.result);
      pill("mpw-pill", "");
      toast("Opened " + up.label);
    } catch (err) {
      pill("mpw-pill", "Failed", "bad");
      alertBox("The molprop file could not be read. " + err.message);
    } finally { button.disabled = false; }
  };
  $("#mpw-search").oninput = e => { state.query = e.target.value; compoundTable(); };
  $("#mpw-vlist").addEventListener("click", e => { if (e.target.closest("#mpw-clean")) saveCleaned(e.target.closest("#mpw-clean")); });
  $("#mpw-prop").onchange = e => filterByProperty(e.target.value);
  $("#mpw-props").addEventListener("click", e => {
    const b = e.target.closest("button[data-prop]");
    if (b) filterByProperty(state.property === b.dataset.prop ? "" : b.dataset.prop);
  });
  $("#mpw-dclose").onclick = () => { state.picked = -1; compoundTable(); compoundDetail(); };
  $("#mpw-esp").onclick = potential;
  startPotential();
  // The structure of a calculation in the colours of the screen mode
  document.addEventListener("act-theme", () => {
    if (calcViewer) { calcViewer.setBackgroundColor(css("--stage")); calcViewer.render(); }
  });
  // The selection file: compounds by monomer, a part for testing, and the file itself
  $("#sel-list").addEventListener("change", e => {
    const box = e.target.closest("input[data-mono]");
    if (!box) return;
    if (box.checked) state.mono.chosen.add(box.dataset.mono); else state.mono.chosen.delete(box.dataset.mono);
    byMonomer();
  });
  seg($("#sel-mode"), v => { state.mono.every = v === "every"; byMonomer(); });
  $("#sel-all").onclick = () => { state.mono.chosen = new Set(state.mono.counts.keys()); byMonomer(); };
  $("#sel-none").onclick = () => { state.mono.chosen = new Set(); byMonomer(); };
  $("#sel-find").oninput = e => { state.mono.query = e.target.value; monomerList(); };
  $("#sel-draw").onclick = drawTesting;
  $("#sel-clear").onclick = noTesting;
  $("#sel-save").onclick = e => { if (state.data && state.file) saveSelection(e.currentTarget); };
  $("#sel-open").onclick = () => $("#sel-file").click();
  $("#sel-file").onchange = e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (file && state.data && state.file) openSelection(file);
  };
  $("#sel-percent").max = String(100 * state.training.max_test);
  // What the compounds are used for: one by one, or all that the table shows
  $("#ev-observables").addEventListener("change", e => {
    const box = e.target.closest("input[type=checkbox]");
    if (box) {
      state.ticked = state.ticked.filter(name => name !== box.dataset.name);
      if (box.checked) state.ticked.push(box.dataset.name);
    }
    weightFields();
  });
  // Zooming the plot of the comparison, and the structure of a point
  $("#ev-zoomin").onclick = () => zoomPlot("evplot", 0.8);
  $("#ev-zoomout").onclick = () => zoomPlot("evplot", 1.25);
  $("#ev-zoomall").onclick = () => resetZoom("evplot");
  $("#ev-extras").onchange = e => calcShowing("sites", e.target.checked);
  $("#ev-clouds").onchange = e => calcShowing("clouds", e.target.checked);
  $("#ev-calcclose").onclick = () => {
    $("#ev-calc").hidden = true;
    if (state.ev) state.ev.marked = null;
    markPoint("evplot", null);
  };
  $("#mpw-setbar").addEventListener("click", e => {
    const button = e.target.closest("button[data-set]");
    if (button && state.data) useFor(compoundsShown().map(shown => shown.molecule), button.dataset.set);
  });
  $("#mpw-table").addEventListener("change", e => {
    const field = e.target.closest("input[data-cweight]");
    if (field && state.data) setWeight(state.data.molecules[+field.dataset.cweight], field);
  });
  $("#mpw-table").addEventListener("click", e => {
    const sorter = e.target.closest("button[data-sort]");
    if (sorter) { sortBy(sorter.dataset.sort); return; }
    // A weight is filled in without choosing the compound
    if (e.target.closest("input[data-cweight]")) return;
    // The boxes: one compound, or all that the table shows
    const box = e.target.closest("input[data-tick]"), all = e.target.closest("input[data-all]");
    if (box) { tick([state.data.molecules[+box.dataset.tick]], box.checked); return; }
    if (all) { tick(compoundsShown().map(shown => shown.molecule), all.checked); return; }
    const use = e.target.closest("button[data-use]");
    if (use) {
      const molecule = state.data.molecules[+use.dataset.use], order = Object.keys(SET_NAMES);
      const now = state.sets.get(selectionName(molecule)) || "train";
      useFor([molecule], order[(order.indexOf(now) + 1) % order.length]);
      return;
    }
    const row = e.target.closest("tr.pick");
    if (!row) return;
    state.picked = state.picked === +row.dataset.i ? -1 : +row.dataset.i;
    compoundTable();
    compoundDetail();
  });
}
