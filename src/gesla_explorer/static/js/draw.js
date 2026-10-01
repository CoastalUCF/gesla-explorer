// Lightweight polygon / rectangle drawing on the Leaflet map.
//
// Polygon: click to add vertices; double-click, press Enter or click the
// first vertex to finish; Backspace removes the last vertex; Esc cancels.
// Rectangle: press, drag and release.
import { cssVar } from "./format.js";

let map;
let onComplete = () => {};
let onModeChange = () => {};
let mode = null;
let points = [];
let path = null;
let guide = null;
let rect = null;
let rectStart = null;
let shapes;

const CLOSE_PIXELS = 10;

const hints = {
  polygon: "Click to add points. <kbd>Double-click</kbd> or <kbd>Enter</kbd> to finish, " +
    "<kbd>Backspace</kbd> to undo a point, <kbd>Esc</kbd> to cancel.",
  rectangle: "Press and drag on the map to draw a rectangle. <kbd>Esc</kbd> to cancel.",
};

export function initDraw(leafletMap, callbacks) {
  map = leafletMap;
  onComplete = callbacks.onComplete;
  onModeChange = callbacks.onModeChange || (() => {});
  shapes = L.layerGroup().addTo(map);
  document.addEventListener("keydown", onKey);
}

export function isDrawing() {
  return mode !== null;
}

export function currentMode() {
  return mode;
}

function shapeStyle(preview = false) {
  return {
    color: cssVar("--select"),
    weight: 2,
    dashArray: preview ? "5 5" : "6 4",
    fillColor: cssVar("--select"),
    fillOpacity: preview ? 0.06 : 0.08,
    interactive: false,
  };
}

export function startDraw(newMode) {
  cancelDraw();
  mode = newMode;
  map.getContainer().classList.add("is-drawing");
  map.doubleClickZoom.disable();
  const hint = document.getElementById("draw-hint");
  hint.innerHTML = hints[newMode];
  hint.hidden = false;
  if (newMode === "polygon") {
    map.on("click", onPolygonClick);
    map.on("mousemove", onPolygonMove);
    map.on("dblclick", finishPolygon);
  } else {
    map.dragging.disable();
    map.boxZoom.disable();
    map.on("mousedown", onRectDown);
    map.on("mousemove", onRectMove);
    map.on("mouseup", onRectUp);
  }
  onModeChange(mode);
}

export function cancelDraw() {
  if (!mode) return;
  map.off("click", onPolygonClick);
  map.off("mousemove", onPolygonMove);
  map.off("dblclick", finishPolygon);
  map.off("mousedown", onRectDown);
  map.off("mousemove", onRectMove);
  map.off("mouseup", onRectUp);
  map.dragging.enable();
  map.boxZoom.enable();
  // Re-enable double-click zoom after the current event loop so the
  // finishing double-click itself does not zoom the map.
  setTimeout(() => map.doubleClickZoom.enable(), 0);
  map.getContainer().classList.remove("is-drawing");
  document.getElementById("draw-hint").hidden = true;
  [path, guide, rect].forEach((layer) => layer && layer.remove());
  path = guide = rect = null;
  points = [];
  rectStart = null;
  mode = null;
  onModeChange(null);
}

export function clearShapes() {
  shapes.clearLayers();
}

/** Remove every completed shape except the most recent one. */
export function keepOnlyLastShape() {
  shapes.getLayers().slice(0, -1).forEach((layer) => shapes.removeLayer(layer));
}

function complete(latlngs) {
  const vertices = latlngs.map((p) => [p.lat, p.lng]);
  L.polygon(latlngs, shapeStyle(false)).addTo(shapes);
  cancelDraw();
  onComplete(vertices);
}

// ------------------------------------------------------------------ polygon
function onPolygonClick(e) {
  if (points.length >= 3) {
    const first = map.latLngToContainerPoint(points[0]);
    if (first.distanceTo(e.containerPoint) <= CLOSE_PIXELS) {
      finishPolygon();
      return;
    }
  }
  points.push(e.latlng);
  if (!path) {
    path = L.polygon(points, shapeStyle(true)).addTo(map);
    guide = L.polyline([], { ...shapeStyle(true), fill: false }).addTo(map);
  } else {
    path.setLatLngs(points);
  }
}

function onPolygonMove(e) {
  if (!guide || !points.length) return;
  guide.setLatLngs([points[points.length - 1], e.latlng]);
}

function finishPolygon() {
  // The two clicks of a double-click added (near-)duplicate trailing points.
  while (points.length >= 2) {
    const a = map.latLngToContainerPoint(points[points.length - 1]);
    const b = map.latLngToContainerPoint(points[points.length - 2]);
    if (a.distanceTo(b) > 3) break;
    points.pop();
  }
  if (points.length < 3) return;
  complete([...points]);
}

// ---------------------------------------------------------------- rectangle
function onRectDown(e) {
  rectStart = e.latlng;
  rect = L.rectangle([rectStart, rectStart], shapeStyle(true)).addTo(map);
}

function onRectMove(e) {
  if (rectStart && rect) rect.setBounds(L.latLngBounds(rectStart, e.latlng));
}

function onRectUp(e) {
  if (!rectStart) return;
  const bounds = L.latLngBounds(rectStart, e.latlng);
  const size = map.latLngToContainerPoint(bounds.getNorthEast())
    .distanceTo(map.latLngToContainerPoint(bounds.getSouthWest()));
  if (size < 6) {
    // A click rather than a drag: start again.
    rect.remove();
    rect = null;
    rectStart = null;
    return;
  }
  complete([bounds.getSouthWest(), bounds.getNorthWest(), bounds.getNorthEast(), bounds.getSouthEast()]);
}

// --------------------------------------------------------------- keyboard
function onKey(e) {
  if (!mode) return;
  if (e.key === "Escape") {
    // Registered before the drawer's own Escape handler: consume the key so
    // cancelling a drawing does not also close the station panel.
    e.stopImmediatePropagation();
    cancelDraw();
  } else if (mode === "polygon" && e.key === "Enter") {
    finishPolygon();
  } else if (mode === "polygon" && e.key === "Backspace" && points.length) {
    e.preventDefault();
    points.pop();
    if (path) path.setLatLngs(points);
    if (guide) guide.setLatLngs([]);
  }
}
