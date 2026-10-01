// Multi-station selection (drawn shapes and per-station toggles) and bulk downloads.
import { api } from "./api.js";
import { CONFIG } from "./config.js";
import { cancelDraw, clearShapes, currentMode, keepOnlyLastShape, startDraw } from "./draw.js";
import { downloadBlob, el, fmt, toCsv, toast } from "./format.js";
import { emit, state } from "./state.js";

const CSV_FIELDS = ["id", "name", "code", "country", "contributor", "lat", "lon",
  "start", "end", "years", "gauge_type", "quality", "bytes"];

let addMode = false;

const $ = (id) => document.getElementById(id);

export function initSelection() {
  document.querySelectorAll(".tool[data-tool]").forEach((button) => {
    button.addEventListener("click", () => {
      const tool = button.dataset.tool;
      if (currentMode() === tool) cancelDraw();
      else startDraw(tool);
    });
  });
  $("tool-add").addEventListener("click", () => {
    addMode = !addMode;
    $("tool-add").setAttribute("aria-pressed", String(addMode));
  });
  $("tool-clear").addEventListener("click", clearSelection);
  $("selection-close").addEventListener("click", clearSelection);
  $("download-zip").addEventListener("click", () => submitDownload("zip"));
  $("download-urls").addEventListener("click", () => submitDownload("urls"));
  $("download-csv").addEventListener("click", downloadCsv);
  $("download-frame").addEventListener("load", onDownloadFrameLoad);
}

/** Reflect the active drawing mode on the toolbar buttons. */
export function setToolMode(mode) {
  document.querySelectorAll(".tool[data-tool]").forEach((button) => {
    button.classList.toggle("active", button.dataset.tool === mode);
  });
}

// ------------------------------------------------------------ geometry
function pointInPolygon(lat, lon, polygon) {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [yi, xi] = polygon[i];
    const [yj, xj] = polygon[j];
    if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** Polygons drawn across the antimeridian can have longitudes beyond ±180. */
function insideWrapped(lat, lon, polygon) {
  return pointInPolygon(lat, lon, polygon)
    || pointInPolygon(lat, lon + 360, polygon)
    || pointInPolygon(lat, lon - 360, polygon);
}

export function selectInPolygon(polygon) {
  const lats = polygon.map((p) => p[0]);
  const minLat = Math.min(...lats);
  const maxLat = Math.max(...lats);
  const found = [];
  for (const s of state.stations) {
    if (!state.visibleIds.has(s.id) || s.lat == null || s.lat < minLat || s.lat > maxLat) continue;
    if (insideWrapped(s.lat, s.lon, polygon)) found.push(s.id);
  }
  if (!addMode) {
    keepOnlyLastShape();
    state.selection = new Set(found);
    if (!found.length) clearShapes();
  } else {
    found.forEach((id) => state.selection.add(id));
  }
  toast(found.length
    ? `${found.length.toLocaleString()} station${found.length === 1 ? "" : "s"} ${addMode ? "added" : "selected"}`
    : "No visible stations inside that shape");
  changed();
}

export function toggleStation(id) {
  if (state.selection.has(id)) state.selection.delete(id);
  else state.selection.add(id);
  changed();
}

export function clearSelection() {
  cancelDraw();
  clearShapes();
  if (state.selection.size) {
    state.selection = new Set();
    changed();
  }
}

/** Drop selected ids that no longer exist (after a layer switch). */
export function resetSelection() {
  clearShapes();
  state.selection = new Set();
  changed();
}

function changed() {
  render();
  emit("selection", state.selection);
}

// ----------------------------------------------------------------- card
function selectedRecords() {
  return [...state.selection].map((id) => state.byId.get(id)).filter(Boolean);
}

function render() {
  const card = $("selection-card");
  const records = selectedRecords();
  if (!records.length) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  records.sort((a, b) => (a.name || a.id).localeCompare(b.name || b.id));
  const totalBytes = records.reduce((sum, r) => sum + (r.bytes || 0), 0);

  $("selection-title").textContent =
    `${records.length.toLocaleString()} station${records.length === 1 ? "" : "s"} selected`;
  $("selection-size").textContent = `${fmt.bytes(totalBytes)} of station files (zip is ~5× smaller)`;

  const items = records.slice(0, CONFIG.maxListedSelection).map((r) =>
    el("li", { title: r.id, onclick: () => emit("open", r.id) },
      el("div", {},
        el("div", { class: "item-name", text: r.name || r.id }),
        el("div", { class: "item-meta", text: [r.country, r.years != null ? `${r.years} yr` : null, fmt.bytes(r.bytes)].filter(Boolean).join(" · ") })),
      el("button", {
        class: "icon-btn small", type: "button", "aria-label": `Remove ${r.name || r.id}`,
        onclick: (event) => { event.stopPropagation(); toggleStation(r.id); },
        html: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 5l10 10M15 5L5 15"></path></svg>',
      })));
  if (records.length > CONFIG.maxListedSelection) {
    items.push(el("li", { class: "more", text: `and ${(records.length - CONFIG.maxListedSelection).toLocaleString()} more…` }));
  }
  $("selection-list").replaceChildren(...items);

  const limits = state.config?.limits || {};
  const tooMany = records.length > (limits.max_bulk_stations ?? Infinity);
  const tooBig = totalBytes > (limits.max_bulk_bytes ?? Infinity);
  const zip = $("download-zip");
  zip.disabled = tooMany || tooBig;
  $("download-urls").disabled = records.length > (limits.max_url_list_stations ?? Infinity);

  const note = $("selection-note");
  if (tooMany || tooBig) {
    note.hidden = false;
    note.textContent = tooMany
      ? `A single archive can hold up to ${limits.max_bulk_stations.toLocaleString()} stations. Narrow the selection, or download a URL list instead.`
      : `A single archive can hold up to ${fmt.bytes(limits.max_bulk_bytes)}. Narrow the selection, or download a URL list instead.`;
  } else {
    note.hidden = true;
  }
}

// ------------------------------------------------------------ downloads
function submitDownload(kind) {
  const ids = selectedRecords().map((r) => r.id);
  if (!ids.length) return;
  // A regular form POST lets the browser stream the file straight to disk
  // (with its own progress indicator) instead of buffering it in memory.
  const form = el("form", { method: "POST", action: api.downloadUrl(state.layerId, kind), target: "download-frame" },
    el("input", { type: "hidden", name: "station_ids", value: ids.join(",") }));
  document.body.append(form);
  form.submit();
  form.remove();
  toast(kind === "zip" ? "Preparing archive… the download will start shortly." : "Preparing URL list…");
}

function onDownloadFrameLoad(event) {
  // Successful downloads never load a page into the frame; an error response does.
  try {
    const text = event.target.contentDocument?.body?.textContent || "";
    if (!text.trim()) return;
    const body = JSON.parse(text);
    if (body.error) toast(body.error.message, "error", 7000);
  } catch {
    /* not a JSON error page */
  }
}

// Permanent public link for a station, when its collection has one (see layers.json).
export function publicUrl(record) {
  const base = state.config?.public_urls?.[record.collection];
  if (!base) return "";
  const id = encodeURIComponent(record.id);
  return base.includes("{id}") ? base.replaceAll("{id}", id) : base + id;
}

function downloadCsv() {
  const rows = selectedRecords().map((r) => [...CSV_FIELDS.map((f) => r[f]), publicUrl(r)]);
  const stamp = new Date().toISOString().slice(0, 10).replaceAll("-", "");
  downloadBlob(`stations_${state.layerId}_${rows.length}_${stamp}.csv`, "﻿" + toCsv([...CSV_FIELDS, "download_url"], rows), "text/csv");
}
