// The station drawer: header, actions, and the Time series / Extremes &
// trends / Metadata tabs.
import { cancelAnalysis, ensureAnalysis, initAnalysis, resizeAnalysisCharts, setAnalysisStation } from "./analysis.js";
import { api } from "./api.js";
import { plotSeries, purge, resize } from "./charts.js";
import { el, fmt, placeholder, toast } from "./format.js";
import { focusStation, setActiveStation } from "./map.js";
import { publicUrl, toggleStation } from "./selection.js";
import { state } from "./state.js";

const $ = (id) => document.getElementById(id);

let record = null;
let group = null;
let controller = null;
let currentTab = "series";
let metadataFor = null;
const series = { bucket: null, defaultBucket: null, range: null, plot: null };

const BUCKET_LABELS = { hour: "hourly", day: "daily", month: "monthly", raw: "native-resolution" };

export function initPanel() {
  initAnalysis();
  $("drawer-close").addEventListener("click", closePanel);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && $("drawer").classList.contains("open")) closePanel();
  });
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => selectTab(tab.dataset.tab));
  });
  document.querySelectorAll("#bucket-buttons button").forEach((button) => {
    button.addEventListener("click", () => loadSeries(button.dataset.bucket, series.range));
  });
  $("series-reset").addEventListener("click", () => {
    series.range = null;
    loadSeries(series.defaultBucket, null);
  });
  $("station-select").addEventListener("click", () => record && toggleStation(record.id));
  $("station-link").addEventListener("click", copyLink);
  $("group-back").addEventListener("click", () => group && showChooser(group));
}

// ------------------------------------------------------------ open / close
function openDrawer() {
  $("drawer").classList.add("open");
  $("drawer").setAttribute("aria-hidden", "false");
  document.body.classList.add("drawer-open");
}

export function closePanel() {
  if (controller) controller.abort();
  cancelAnalysis();
  $("drawer").classList.remove("open");
  $("drawer").setAttribute("aria-hidden", "true");
  document.body.classList.remove("drawer-open");
  record = null;
  group = null;
  state.activeStationId = null;
  setActiveStation(null);
  setHash(null);
}

/** Entry point from a marker click: one or several records at one location. */
export function openGroup(stations) {
  group = stations;
  if (stations.length > 1) showChooser(stations);
  else openStation(stations[0].id);
}

function showChooser(stations) {
  if (controller) controller.abort();
  cancelAnalysis();
  record = null;
  openDrawer();
  const first = stations[0];
  $("drawer-eyebrow").replaceChildren(first.country || "");
  $("drawer-title").textContent = first.name || first.id;
  $("drawer-subtitle").textContent = `${stations.length} records at this location`;
  $("station-view").hidden = true;
  const chooser = $("group-chooser");
  chooser.hidden = false;
  chooser.replaceChildren(
    el("p", { class: "group-intro", text: "These records share exact coordinates, typically the same gauge from different providers, instruments or periods. Choose one:" }),
    ...stations.map((s) => el("button", { class: "group-item", type: "button", onclick: () => openStation(s.id) },
      el("div", { class: "group-item-title", text: s.contributor || s.id }),
      el("div", { class: "group-item-meta", text: [`${fmt.date(s.start)} to ${fmt.date(s.end)}`, s.years != null ? `${s.years} yr` : null, s.id].filter(Boolean).join(" · ") }))),
  );
  setActiveStation(first);
}

export function openStation(id, { focus = false, tab = null } = {}) {
  const next = state.byId.get(id);
  if (tab && ["series", "analysis", "metadata"].includes(tab)) currentTab = tab;
  if (!next) {
    toast("That station is not part of the current layer.", "error");
    return;
  }
  if (controller) controller.abort();
  controller = new AbortController();
  record = next;
  state.activeStationId = id;
  if (!group || !group.some((s) => s.id === id)) group = null;

  openDrawer();
  $("group-chooser").hidden = true;
  $("station-view").hidden = false;
  const back = $("group-back");
  back.hidden = !(group && group.length > 1);
  if (group && group.length > 1) back.textContent = `← All ${group.length} records at this location`;

  renderHeader(next);
  refreshSelectionButton();
  setActiveStation(next);
  if (focus) focusStation(next);
  setHash(next.id);

  metadataFor = null;
  setAnalysisStation(next);
  purge(series.plot);
  series.plot = null;
  series.range = null;
  series.bucket = null;
  series.defaultBucket = null;
  $("series-hint").textContent = "";
  loadSeries(null, null);
  selectTab(currentTab);
}

function renderHeader(r) {
  const eyebrow = [r.country ? el("span", { text: r.country }) : null];
  if (r.badge) eyebrow.push(el("span", { class: "badge", text: r.badge }));
  $("drawer-eyebrow").replaceChildren(...eyebrow.filter(Boolean));
  $("drawer-title").textContent = r.name || r.id;
  $("drawer-subtitle").textContent = r.contributor || "";

  const fact = (label, value, cls) => el("div", {}, el("dt", { text: label }), el("dd", { class: cls, text: value, title: value }));
  const span = `${fmt.year(r.start) ?? "?"} – ${fmt.year(r.end) ?? "?"}`;
  $("drawer-facts").replaceChildren(
    fact("Station id", r.id, "mono"),
    fact("Record", r.years != null ? `${span} · ${r.years} yr` : span),
    fact("Location", fmt.coord(r.lat, r.lon)),
    fact("File size", fmt.bytes(r.bytes)),
  );
  // Straight to the public host when the collection has one; otherwise via the API.
  $("station-download").href = publicUrl(r) || api.fileUrl(state.layerId, r.id);
}

export function refreshSelectionButton() {
  if (!record) return;
  $("station-select").textContent = state.selection.has(record.id) ? "Remove from selection" : "Add to selection";
}

// ------------------------------------------------------------------- tabs
function selectTab(name) {
  currentTab = name;
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.setAttribute("aria-selected", String(tab.dataset.tab === name));
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.hidden = panel.dataset.panel !== name;
  });
  if (!record) return;
  setHash(record.id);
  if (name === "series") resize(series.plot);
  if (name === "analysis") {
    ensureAnalysis();
    resizeAnalysisCharts();
  }
  if (name === "metadata" && metadataFor !== record.id) loadMetadata();
}

// ------------------------------------------------------------ time series
function highlightBucket(bucket) {
  document.querySelectorAll("#bucket-buttons button").forEach((b) => {
    b.classList.toggle("active", b.dataset.bucket === bucket);
  });
}

async function loadSeries(bucket, range) {
  if (!record) return;
  const container = $("series-chart");
  const hint = $("series-hint");
  const current = record;
  hint.classList.remove("error");
  if (!series.plot) container.replaceChildren(placeholder("Loading time series… a first look at a long record can take a few seconds.", { loading: true }));
  else hint.textContent = "Loading…";

  const params = {};
  if (bucket) params.bucket = bucket;
  if (range) {
    params.start = range[0];
    params.end = range[1];
  }
  try {
    const data = await api.timeseries(state.layerId, current.id, params, controller.signal);
    if (record !== current) return;
    if (!series.defaultBucket || !bucket) series.defaultBucket = data.bucket;
    series.bucket = data.bucket;
    highlightBucket(data.bucket);
    if (!data.n) {
      purge(series.plot);
      series.plot = null;
      container.replaceChildren(placeholder("No usable observations in this window."));
      hint.textContent = "";
      return;
    }
    purge(series.plot);
    const plot = el("div");
    container.replaceChildren(plot);
    series.plot = plot;
    await plotSeries(plot, data, { onRange: (r) => { series.range = r; } });
    hint.textContent = `${data.n.toLocaleString()} ${BUCKET_LABELS[data.bucket]} points${range ? " in the selected window" : ""}. ` +
      "Band: min–max within each interval. Zoom in, then choose Hour or Raw for full resolution.";
  } catch (err) {
    if (err.name === "AbortError" || record !== current) return;
    if (series.plot && err.code === "too_many_points") {
      hint.textContent = err.message;
      hint.classList.add("error");
      highlightBucket(series.bucket);
      return;
    }
    purge(series.plot);
    series.plot = null;
    container.replaceChildren(placeholder(err.message || "Could not load the time series.", { error: true }));
    hint.textContent = "";
  }
}

// --------------------------------------------------------------- metadata
const QC_INFO = {
  1: ["Correct value", "var(--good)"],
  2: ["Interpolated", "#d4a017"],
  3: ["Doubtful", "#e67e22"],
  4: ["Spike / wrong value", "var(--bad)"],
  0: ["No quality control", "var(--muted)"],
  5: ["Missing", "var(--surface-3)"],
};

const HEADER_FIELDS = [
  ["site_name", "Site name"], ["site_code", "Site code"], ["country", "Country"],
  ["contributor", "Contributor"], ["contributor_website", "Contributor website"],
  ["contributor_contact", "Contributor contact"], ["originator", "Originator"],
  ["originator_website", "Originator website"], ["originator_contact", "Originator contact"],
  ["latitude", "Latitude"], ["longitude", "Longitude"], ["coordinate_system", "Coordinate system"],
  ["start_date", "Start"], ["end_date", "End"], ["number_of_years", "Number of years"],
  ["time_zone_hours", "Time zone (hours)"], ["datum_information", "Datum"], ["instrument", "Instrument"],
  ["precision", "Precision"], ["null_value", "Null value"], ["gauge_type", "Gauge type"],
  ["overall_record_quality", "Record quality"], ["creation_date_utc", "File created (UTC)"],
  ["format_version", "Format version"], ["note", "Note"],
];

function valueNode(key, value) {
  if (value == null || value === "") return "–";
  if (typeof value === "string" && /^https?:\/\//.test(value)) {
    return el("a", { href: value, target: "_blank", rel: "noopener noreferrer", text: value });
  }
  if (key.endsWith("_date")) return fmt.dateTime(value);
  return String(value);
}

async function loadMetadata() {
  const root = $("metadata-root");
  const current = record;
  root.replaceChildren(placeholder("Loading metadata…", { loading: true }));
  try {
    const [detail, summary] = await Promise.all([
      api.station(state.layerId, current.id, controller.signal),
      api.summary(state.layerId, current.id, controller.signal),
    ]);
    if (record !== current) return;
    metadataFor = current.id;
    root.replaceChildren(renderRecordSection(summary.record, detail.public_url), renderHeaderSection(detail.header));
  } catch (err) {
    if (err.name === "AbortError" || record !== current) return;
    root.replaceChildren(placeholder(err.message || "Could not load metadata.", { error: true }));
  }
}

function renderRecordSection(rec, publicUrl) {
  const counts = rec.qc_flag_counts || {};
  const total = Object.values(counts).reduce((a, b) => a + b, 0) || 1;
  const order = ["1", "2", "3", "4", "0", "5"].filter((k) => counts[k]);
  const bar = el("div", { class: "qc-bar", role: "img", "aria-label": "QC flag distribution" },
    ...order.map((k) => el("span", {
      style: `width:${(100 * counts[k]) / total}%;background:${QC_INFO[k][1]}`,
      title: `${QC_INFO[k][0]}: ${counts[k].toLocaleString()}`,
    })));
  const legend = el("div", { class: "qc-legend" },
    ...order.flatMap((k) => [
      el("span", { class: "swatch", style: `background:${QC_INFO[k][1]}` }),
      el("span", { text: `${k} · ${QC_INFO[k][0]}` }),
      el("span", { class: "count", text: `${counts[k].toLocaleString()} (${((100 * counts[k]) / total).toFixed(1)}%)` }),
    ]));
  const row = (label, value) => el("tr", {}, el("th", { text: label }), el("td", { text: value }));
  return el("section", { class: "section" },
    el("div", { class: "section-head" }, el("h3", { text: "Record" })),
    el("table", { class: "meta" }, el("tbody", {},
      row("Usable observations", `${fmt.int(rec.usable_rows)} of ${fmt.int(rec.total_rows)} rows (${fmt.pct(rec.usable_pct)})`),
      row("Sampling interval", rec.interval_minutes != null ? `${fmt.num(rec.interval_minutes, rec.interval_minutes % 1 ? 1 : 0)} min` : "–"),
      row("First usable", fmt.dateTime(rec.first_usable)),
      row("Last usable", fmt.dateTime(rec.last_usable)),
      publicUrl ? el("tr", {}, el("th", { text: "Download link" }), el("td", {}, valueNode("url", publicUrl))) : null)),
    el("div", { class: "section-head", style: "margin-top:14px" }, el("h3", { text: "Quality-control flags" })),
    bar, legend);
}

function renderHeaderSection(header) {
  const rows = HEADER_FIELDS
    .filter(([key]) => key in header)
    .map(([key, label]) => el("tr", {}, el("th", { text: label }), el("td", {}, valueNode(key, header[key]))));
  return el("section", { class: "section" },
    el("div", { class: "section-head" }, el("h3", { text: "File header" })),
    el("table", { class: "meta" }, el("tbody", {}, ...rows)));
}

// ------------------------------------------------------------- deep links
function setHash(stationId) {
  const params = new URLSearchParams();
  if (state.layerId) params.set("layer", state.layerId);
  if (stationId) params.set("station", stationId);
  if (stationId && currentTab !== "series") params.set("tab", currentTab);
  history.replaceState(null, "", stationId ? `#${params}` : window.location.pathname + window.location.search);
}

export function parseHash() {
  const params = new URLSearchParams(window.location.hash.slice(1));
  return { layer: params.get("layer"), station: params.get("station"), tab: params.get("tab") };
}

async function copyLink() {
  try {
    await navigator.clipboard.writeText(window.location.href);
    toast("Link to this station copied.");
  } catch {
    toast("Could not copy automatically; copy the address bar instead.", "error");
  }
}
