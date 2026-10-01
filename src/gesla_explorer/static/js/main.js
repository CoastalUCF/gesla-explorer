// Application bootstrap: wires the modules together and loads the data.
import { api } from "./api.js";
import { initDraw, isDrawing } from "./draw.js";
import { initFilters, resetFilters } from "./filters.js";
import { toast } from "./format.js";
import { initMap, setSelection, setStations, setVisible } from "./map.js";
import { closePanel, initPanel, openGroup, openStation, parseHash, refreshSelectionButton } from "./panel.js";
import { initSelection, resetSelection, selectInPolygon, setToolMode } from "./selection.js";
import { emit, on, recordsFromCatalog, state } from "./state.js";

const $ = (id) => document.getElementById(id);

async function loadLayer(layerId) {
  closePanel();
  state.layerId = layerId;
  $("layer-select").value = layerId;
  $("station-count").textContent = "Loading stations…";
  try {
    const doc = await api.stations(layerId);
    state.stations = recordsFromCatalog(doc);
    state.byId = new Map(state.stations.map((s) => [s.id, s]));
  } catch (err) {
    $("station-count").textContent = "Could not load stations";
    toast(`Could not load stations: ${err.message}`, "error", 8000);
    return;
  }
  resetSelection();
  setStations(state.stations);
  resetFilters(state.stations); // emits "visible"
  emit("stations", state.stations);
}

function populateLayerSelect(layers) {
  const select = $("layer-select");
  select.replaceChildren(...layers.map((layer) => {
    const option = new Option(layer.label, layer.id);
    option.title = `${layer.station_count.toLocaleString()} stations. ${layer.description || ""}`.trim();
    return option;
  }));
  select.hidden = layers.length < 2;
  select.addEventListener("change", () => loadLayer(select.value));
}

async function boot() {
  const map = initMap({ onStationGroupClick: openGroup, isDrawing });
  initDraw(map, { onComplete: selectInPolygon, onModeChange: setToolMode });
  initSelection();
  initFilters();
  initPanel();

  on("visible", setVisible);
  on("selection", (ids) => {
    setSelection(ids);
    refreshSelectionButton();
  });
  on("open", (id) => openStation(id, { focus: true }));

  let layersDoc;
  try {
    [state.config, layersDoc] = await Promise.all([api.config(), api.layers()]);
  } catch (err) {
    $("station-count").textContent = "Server unavailable";
    toast(`Could not reach the server: ${err.message}`, "error", 10000);
    return;
  }

  state.layers = layersDoc.layers || [];
  if (!state.layers.length) {
    $("empty-state").hidden = false;
    $("station-count").textContent = "No data";
    $("layer-select").hidden = true;
    return;
  }
  populateLayerSelect(state.layers);

  const hash = parseHash();
  const initial = state.layers.some((l) => l.id === hash.layer) ? hash.layer : layersDoc.default;
  await loadLayer(initial);
  if (hash.station && state.byId.has(hash.station)) {
    openStation(hash.station, { focus: true, tab: hash.tab });
  }
}

boot();
