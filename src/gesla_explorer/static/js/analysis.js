// "Extremes & trends" tab: parameter form, results, charts and exports.
// The analysis only runs when the tab is opened, so browsing stations costs
// the server nothing beyond the time-series view.
import { api } from "./api.js";
import { plotAnnual, plotReturnLevels, purge, resize } from "./charts.js";
import { downloadBlob, el, fmt, placeholder, toCsv } from "./format.js";
import { state } from "./state.js";

const REFERENCE_OPTIONS = [
  ["none", "Station datum"],
  ["period", "Remove period mean"],
  ["annual", "Remove annual means"],
];

let root;
let resultsNode;
let form;
let station = null;
let computedKey = null;
let controller = null;
let plotNodes = [];

export function initAnalysis() {
  root = document.getElementById("analysis-root");
}

function defaults() {
  return state.config?.analysis_defaults || {
    demean: "none", min_completeness: 75, pot_percentile: 99.5, decluster_hours: 72,
    return_periods: [5, 10, 50, 100, 1000],
  };
}

function recordYears(record) {
  return [fmt.year(record.start), fmt.year(record.end)];
}

export function setAnalysisStation(record) {
  cancelAnalysis();
  station = record;
  computedKey = null;
  purgeCharts();
  form = buildForm(record);
  resultsNode = el("div", {}, placeholder("Adjust the options if needed, then run the analysis."));
  root.replaceChildren(form, resultsNode);
}

export function cancelAnalysis() {
  if (controller) controller.abort();
  controller = null;
}

export function resizeAnalysisCharts() {
  plotNodes.forEach(resize);
}

/** Run with the current form values unless that result is already shown. */
export function ensureAnalysis() {
  if (!station) return;
  if (computedKey !== paramsKey(readParams())) run();
}

function purgeCharts() {
  plotNodes.forEach(purge);
  plotNodes = [];
}

// ------------------------------------------------------------------- form
function numberInput(name, value, attrs) {
  return el("input", { class: "control", type: "number", name, value, ...attrs });
}

function buildForm(record) {
  const d = defaults();
  const [first, last] = recordYears(record);
  const yearAttrs = { min: first ?? 1700, max: last ?? 2200, step: 1, inputmode: "numeric" };

  const node = el("form", { class: "analysis-form", novalidate: true },
    el("label", { class: "field" },
      el("span", { text: "Analysis period" }),
      el("div", { class: "period-inputs" },
        numberInput("start_year", first ?? "", { ...yearAttrs, "aria-label": "First year" }),
        el("span", { text: "–" }),
        numberInput("end_year", last ?? "", { ...yearAttrs, "aria-label": "Last year" })),
      el("small", {},
        el("a", { href: "#", onclick: (e) => { e.preventDefault(); resetPeriod(); }, text: "Use full record" }))),
    el("label", { class: "field" },
      el("span", { text: "Reference level" }),
      el("select", { class: "control", name: "demean" },
        ...REFERENCE_OPTIONS.map(([value, label]) => {
          const option = new Option(label, value);
          option.selected = value === d.demean;
          return option;
        })),
      el("small", { text: "Mean-sea-level trend always uses datum values." })),
    el("label", { class: "field" },
      el("span", { text: "Year completeness ≥" }),
      numberInput("min_completeness", d.min_completeness, { min: 0, max: 100, step: 5 }),
      el("small", { text: "% of expected samples; other years are excluded" })),
    el("details", {},
      el("summary", { text: "Peaks-over-threshold settings" }),
      el("div", { class: "advanced-grid" },
        el("label", { class: "field" },
          el("span", { text: "Threshold percentile" }),
          numberInput("pot_percentile", d.pot_percentile, { min: 90, max: 99.99, step: 0.1 }),
          el("small", { text: "of hourly maxima in complete years" })),
        el("label", { class: "field" },
          el("span", { text: "Declustering window (h)" }),
          numberInput("decluster_hours", d.decluster_hours, { min: 1, max: 720, step: 1 }),
          el("small", { text: "minimum gap between independent events" })))),
    el("div", { class: "form-actions" },
      el("p", { class: "hint", text: `Return periods: ${d.return_periods.join(", ")} years` }),
      el("button", { class: "btn btn-primary", type: "submit", text: "Run analysis" })),
  );
  node.addEventListener("submit", (event) => {
    event.preventDefault();
    run();
  });
  return node;
}

function resetPeriod() {
  const [first, last] = recordYears(station);
  form.elements.start_year.value = first ?? "";
  form.elements.end_year.value = last ?? "";
}

function readParams() {
  const f = form.elements;
  const [first, last] = recordYears(station);
  const params = {
    demean: f.demean.value,
    min_completeness: f.min_completeness.value,
    pot_percentile: f.pot_percentile.value,
    decluster_hours: f.decluster_hours.value,
  };
  // Omit the period when it equals the full record so equivalent requests
  // share one cache entry (on the server and in any CDN in front of it).
  const start = Number(f.start_year.value) || null;
  const end = Number(f.end_year.value) || null;
  if (start && start !== first) params.start_year = start;
  if (end && end !== last) params.end_year = end;
  return params;
}

const paramsKey = (params) => `${station?.id}|${JSON.stringify(params)}`;

// ------------------------------------------------------------------- run
async function run() {
  const params = readParams();
  const key = paramsKey(params);
  cancelAnalysis();
  controller = new AbortController();
  const stationAtStart = station;
  purgeCharts();
  resultsNode.replaceChildren(placeholder("Running analysis… a first look at a long record can take a few seconds.", { loading: true }));
  try {
    const result = await api.analysis(state.layerId, station.id, params, controller.signal);
    if (station !== stationAtStart) return;
    computedKey = key;
    renderResult(result);
  } catch (err) {
    if (err.name === "AbortError") return;
    resultsNode.replaceChildren(placeholder(err.message || "The analysis failed.", { error: true }));
  }
}

// --------------------------------------------------------------- results
function kpi(label, value, sub) {
  return el("div", { class: "kpi" },
    el("div", { class: "kpi-label", text: label }),
    el("div", { class: "kpi-value", html: value }),
    el("div", { class: "kpi-sub", text: sub || " " }));
}

function trendKpi(label, trend) {
  if (!trend) return kpi(label, "–", "needs ≥ 5 complete years");
  return kpi(label,
    `${fmt.signed(trend.slope_mm_per_year, 2)} <small>mm/yr</small>`,
    `95% CI ${fmt.signed(trend.ci_low_mm_per_year, 1)} to ${fmt.signed(trend.ci_high_mm_per_year, 1)}`);
}

function levelCell(row) {
  if (!row || row.level == null) return el("td", { text: "–" });
  const ci = row.lower != null ? `[${row.lower.toFixed(2)} – ${row.upper.toFixed(2)}]` : "[CI n/a]";
  return el("td", {},
    `${row.level.toFixed(2)} m${row.extrapolated ? " †" : ""} `,
    el("span", { class: "ci", text: ci }));
}

function returnLevelTable(result) {
  const gev = result.extremes.gev_bm;
  const gpd = result.extremes.gpd_pot;
  const rows = result.return_levels.map((row) =>
    el("tr", { class: (row.gev?.extrapolated || row.gpd?.extrapolated) ? "extrapolated" : null },
      el("td", { text: `${fmt.period(row.period)} years` }),
      levelCell(row.gev),
      levelCell(row.gpd)));
  const notes = [];
  if (result.return_levels.some((r) => r.gev?.extrapolated || r.gpd?.extrapolated)) {
    notes.push("† Beyond four times the length of the data used: a strong extrapolation with large uncertainty.");
  }
  if (!gev.ok) notes.push(`GEV not fitted: ${gev.reason}.`);
  if (!gpd.ok) notes.push(`GPD not fitted: ${gpd.reason}.`);
  notes.push("Brackets: 95% confidence interval (delta method).");
  return el("div", {},
    el("table", { class: "data" },
      el("thead", {}, el("tr", {},
        el("th", { text: "Return period" }),
        el("th", {}, el("span", { class: "swatch", style: "background:var(--gev)" }), "GEV · annual maxima"),
        el("th", {}, el("span", { class: "swatch", style: "background:var(--gpd)" }), "GPD · peaks over threshold"))),
      el("tbody", {}, ...rows)),
    ...notes.map((text) => el("p", { class: "table-note", text })));
}

function paramRows(parameters, labels) {
  return Object.entries(labels).map(([name, label]) => {
    const p = parameters[name];
    return el("tr", {},
      el("td", { html: label }),
      el("td", { text: fmt.num(p.value, 4) }),
      el("td", { text: p.se != null ? `± ${fmt.num(p.se, 4)}` : "–" }));
  });
}

function fitDetails(result) {
  const gev = result.extremes.gev_bm;
  const gpd = result.extremes.gpd_pot;
  const table = (...rows) => el("table", { class: "data" }, el("tbody", {}, ...rows));
  const row = (label, value) => el("tr", {}, el("td", { html: label }), el("td", { colspan: 2, text: value }));

  const gevBlock = gev.ok
    ? [el("h4", { text: "GEV · annual maxima" }), table(
      ...paramRows(gev.parameters, { location: "Location μ (m)", scale: "Scale σ (m)", shape: "Shape ξ" }),
      row("Years (blocks)", fmt.int(gev.n)),
      row("Log-likelihood", fmt.num(gev.log_likelihood, 2)),
      row("AIC", fmt.num(gev.aic, 2)))]
    : [el("h4", { text: "GEV · annual maxima" }), el("p", { class: "table-note", text: gev.reason })];

  const gpdBlock = gpd.ok
    ? [el("h4", { text: "GPD · peaks over threshold" }), table(
      row("Threshold u (m)", `${fmt.num(gpd.threshold, 3)} (${gpd.percentile}th pct.)`),
      ...paramRows(gpd.parameters, { scale: "Scale σ (m)", shape: "Shape ξ" }),
      row("Independent peaks", fmt.int(gpd.n_peaks)),
      row("Peaks per year λ", fmt.num(gpd.rate_per_year, 2)),
      row("Hours above u", fmt.int(gpd.n_exceedances)),
      row("Declustering window", `${gpd.decluster_hours} h`),
      row("Effective years", fmt.num(gpd.effective_years, 1)))]
    : [el("h4", { text: "GPD · peaks over threshold" }), el("p", { class: "table-note", text: gpd.reason })];

  return el("details", { class: "fit-details" },
    el("summary", { text: "Fitted parameters and diagnostics" }),
    el("div", { class: "fit-grid" }, el("div", {}, ...gevBlock), el("div", {}, ...gpdBlock)));
}

function exportButtons(result) {
  const base = `${result.station_id}_${result.period.start_year}-${result.period.end_year}_${result.reference.demean}`;
  const levelsCsv = () => {
    const columns = ["return_period_years", "gev_level_m", "gev_lower_m", "gev_upper_m",
      "gpd_level_m", "gpd_lower_m", "gpd_upper_m"];
    const rows = result.return_levels.map((r) => [
      r.period, r.gev?.level, r.gev?.lower, r.gev?.upper, r.gpd?.level, r.gpd?.lower, r.gpd?.upper,
    ]);
    downloadBlob(`${base}_return_levels.csv`, toCsv(columns, rows), "text/csv");
  };
  const annualCsv = () => {
    const a = result.annual;
    const columns = ["year", "annual_max_m", "annual_max_time", "annual_mean_datum_m", "completeness_pct", "used"];
    const rows = a.year.map((y, i) => [y, a.max[i], a.max_time[i], a.mean_raw[i], a.completeness[i],
      a.complete[i] && a.in_period[i]]);
    downloadBlob(`${base}_annual.csv`, toCsv(columns, rows), "text/csv");
  };
  const json = () => downloadBlob(`${base}_analysis.json`, JSON.stringify(result, null, 2), "application/json");
  return el("div", { class: "export-row" },
    el("button", { class: "btn btn-sm", type: "button", onclick: levelsCsv, text: "Return levels .csv" }),
    el("button", { class: "btn btn-sm", type: "button", onclick: annualCsv, text: "Annual values .csv" }),
    el("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: json, text: "Full results .json" }));
}

function section(title, note, ...children) {
  return el("section", { class: "section" },
    el("div", { class: "section-head" }, el("h3", { text: title }), note ? el("span", { class: "section-note", text: note }) : null),
    ...children);
}

function renderResult(result) {
  const p = result.period;
  const s = result.summary;
  const nodes = [];

  if (result.warnings.length) {
    nodes.push(el("div", { class: "callout" },
      el("strong", { text: "Please note" }),
      el("ul", {}, ...result.warnings.map((w) => el("li", { text: w })))));
  }

  nodes.push(el("div", { class: "kpis" },
    kpi("Complete years", `${p.n_complete_years} <small>/ ${p.n_years}</small>`, `${p.start_year} – ${p.end_year}`),
    trendKpi("Mean sea-level trend", result.trends.msl),
    trendKpi("Annual-max trend", result.trends.annual_max),
    kpi("Highest level", fmt.metres(s.max_m), fmt.date(s.max_time))));

  const rlPlot = el("div", { class: "chart chart-rl" });
  const annualPlot = el("div", { class: "chart chart-annual" });
  nodes.push(
    section("Return levels", result.reference.label, returnLevelTable(result)),
    section("Return-level curves", "shaded: 95% confidence", rlPlot),
    section("Annual maxima and mean sea level", "shaded: analysis period", annualPlot),
    section("Details", null, fitDetails(result)),
    section("Export", null, exportButtons(result)),
    el("p", { class: "method-note", text: `${result.methods_note} ${result.trends.caveat}` }),
  );
  resultsNode.replaceChildren(...nodes);

  plotNodes = [rlPlot, annualPlot];
  const periods = result.params.return_periods;
  plotReturnLevels(rlPlot, result, periods);
  plotAnnual(annualPlot, result);
}
