// The station map: every station drawn on a single canvas (fast for ~10k
// points), coloured by record length, with selected stations highlighted.
// Records that share exact coordinates (the same gauge split across files)
// are drawn as one marker; clicking it lists the records.
import { CONFIG } from "./config.js";
import { cssVar, el } from "./format.js";

let map;
let renderer;
let markerLayer;
let activeRing = null;
const groups = new Map(); // "lat,lon" -> { stations, marker }
let selection = new Set();
let isBusy = () => false;
let onGroupClick = () => {};

const COORD_PRECISION = 5; // ~1 m: only merges genuinely co-located records

export function initMap({ onStationGroupClick, isDrawing }) {
  onGroupClick = onStationGroupClick;
  isBusy = isDrawing;

  map = L.map("map", {
    worldCopyJump: true,
    minZoom: 2,
    zoomControl: false,
    preferCanvas: true,
  }).setView(CONFIG.initialView.center, CONFIG.initialView.zoom);

  L.control.zoom({ position: "bottomright" }).addTo(map);
  L.control.scale({ position: "bottomright", imperial: false }).addTo(map);
  addBasemaps();

  renderer = L.canvas({ padding: 0.5, tolerance: 5 });
  markerLayer = L.layerGroup().addTo(map);
  map.on("zoomend", restyleAll);
  renderLegend();
  return map;
}

export function getMap() {
  return map;
}

const BASEMAP_STORAGE_KEY = "gesla-explorer:basemap";

function readStored(key) {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null; // storage can be unavailable (private mode, blocked site data)
  }
}

function writeStored(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* ignore */
  }
}

function addBasemaps() {
  const scheme = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  const layers = {};
  const byLabel = {};
  for (const spec of CONFIG.basemaps) {
    const layer = L.tileLayer(spec.url, {
      attribution: spec.attribution,
      maxNativeZoom: spec.maxNativeZoom ?? 18,
      maxZoom: 19,
    });
    layers[spec.id] = layer;
    byLabel[spec.label] = layer;
  }
  const preferred = readStored(BASEMAP_STORAGE_KEY);
  const initial = layers[preferred] ? preferred : CONFIG.defaultBasemap[scheme];
  (layers[initial] || Object.values(layers)[0]).addTo(map);

  const overlays = {};
  if (CONFIG.labels?.[scheme]) {
    // Own pane: above the basemap, below the station markers, never clickable.
    const pane = map.createPane("labels");
    pane.style.zIndex = 350;
    pane.style.pointerEvents = "none";
    overlays["Place names"] = L.tileLayer(CONFIG.labels[scheme], { maxNativeZoom: 16, maxZoom: 19, pane: "labels" });
  }
  L.control.layers(byLabel, overlays, { position: "bottomright", collapsed: true }).addTo(map);
  map.on("baselayerchange", (event) => {
    const id = Object.keys(layers).find((key) => layers[key] === event.layer);
    if (id) writeStored(BASEMAP_STORAGE_KEY, id);
  });
}

function markerRadius() {
  const z = map.getZoom();
  if (z <= 2) return 2.8;
  if (z <= 4) return 3.6;
  if (z <= 6) return 4.6;
  if (z <= 8) return 5.6;
  return 6.8;
}

function binToken(years) {
  const y = years ?? 0;
  return CONFIG.recordLengthBins.find((bin) => y < bin.max).token;
}

function styleFor(group) {
  const selected = group.stations.some((s) => selection.has(s.id));
  const years = Math.max(...group.stations.map((s) => s.years || 0));
  return {
    renderer,
    radius: markerRadius() + (selected ? 1.4 : 0),
    color: selected ? cssVar("--select") : cssVar("--marker-stroke"),
    weight: selected ? 2 : 0.9,
    fillColor: selected ? cssVar("--select") : cssVar(binToken(years)),
    fillOpacity: 0.92,
    opacity: 1,
  };
}

function tooltipFor(group) {
  const first = group.stations[0];
  const count = group.stations.length;
  const meta = [first.country, count > 1 ? `${count} records` : first.years != null ? `${first.years} yr` : null]
    .filter(Boolean)
    .join(" · ");
  return el("div", {}, el("strong", { text: first.name || first.id }), el("div", { class: "tip-meta", text: meta }));
}

/** Rebuild all markers for a new station list (e.g. after a layer switch). */
export function setStations(stations) {
  markerLayer.clearLayers();
  groups.clear();
  for (const station of stations) {
    if (station.lat == null || station.lon == null) continue;
    const key = `${station.lat.toFixed(COORD_PRECISION)},${station.lon.toFixed(COORD_PRECISION)}`;
    if (!groups.has(key)) groups.set(key, { stations: [], marker: null });
    groups.get(key).stations.push(station);
  }
  for (const group of groups.values()) {
    group.stations.sort((a, b) => (a.start || "").localeCompare(b.start || ""));
    const { lat, lon } = group.stations[0];
    const marker = L.circleMarker([lat, lon], styleFor(group));
    marker.bindTooltip(() => tooltipFor(group), {
      direction: "top", offset: [0, -6], className: "station-tip", opacity: 1,
    });
    marker.on("click", () => {
      if (!isBusy()) onGroupClick(group.stations);
    });
    group.marker = marker;
  }
}

/** Show only groups containing at least one visible station. */
export function setVisible(visibleIds) {
  markerLayer.clearLayers();
  const layers = [];
  for (const group of groups.values()) {
    if (group.stations.some((s) => visibleIds.has(s.id))) layers.push(group.marker);
  }
  layers.forEach((layer) => markerLayer.addLayer(layer));
}

export function setSelection(ids) {
  selection = ids;
  restyleAll();
}

function restyleAll() {
  for (const group of groups.values()) group.marker.setStyle(styleFor(group));
}

/** A ring around the station currently open in the drawer. */
export function setActiveStation(station) {
  if (activeRing) {
    activeRing.remove();
    activeRing = null;
  }
  if (!station || station.lat == null) return;
  activeRing = L.circleMarker([station.lat, station.lon], {
    renderer,
    radius: 11,
    color: cssVar("--accent"),
    weight: 2.5,
    fill: false,
    interactive: false,
  }).addTo(map);
}

/** Fly to a station, centring it in the part of the map not covered by the drawer. */
export function focusStation(station) {
  if (!station || station.lat == null) return;
  const zoom = Math.max(map.getZoom(), 6);
  const drawer = document.getElementById("drawer");
  const mapWidth = map.getSize().x;
  const covered = drawer.classList.contains("open") ? drawer.offsetWidth : 0;
  let target = L.latLng(station.lat, station.lon);
  if (covered && covered < mapWidth * 0.7) {
    const point = map.project(target, zoom).add([covered / 2, 0]);
    target = map.unproject(point, zoom);
  }
  map.flyTo(target, zoom, { duration: 0.6 });
}

function renderLegend() {
  const legend = document.getElementById("legend");
  legend.replaceChildren(
    el("div", { class: "legend-title", text: "Record length" }),
    ...CONFIG.recordLengthBins.map((bin) =>
      el("div", { class: "legend-row" },
        el("span", { class: "legend-dot", style: `background:${cssVar(bin.token)}` }),
        bin.label)),
    el("div", { class: "legend-row" },
      el("span", { class: "legend-dot", style: `background:${cssVar("--select")}` }),
      "Selected"),
  );
}
