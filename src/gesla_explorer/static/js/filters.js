// Search box and filter controls in the top bar.
import { emit, state } from "./state.js";

const ids = {
  search: "search-input",
  country: "country-filter",
  contributor: "contributor-filter",
  years: "years-filter",
};
let debounce = null;

const $ = (key) => document.getElementById(ids[key]);

export function initFilters() {
  $("search").addEventListener("input", () => {
    clearTimeout(debounce);
    debounce = setTimeout(applyFilters, 200);
  });
  $("country").addEventListener("change", applyFilters);
  $("contributor").addEventListener("change", applyFilters);
  $("years").addEventListener("input", () => {
    clearTimeout(debounce);
    debounce = setTimeout(applyFilters, 200);
  });
}

function fillSelect(select, values, allLabel) {
  const previous = select.value;
  select.replaceChildren(new Option(allLabel, ""));
  for (const value of values) select.append(new Option(value, value));
  select.value = values.includes(previous) ? previous : "";
}

/** Rebuild option lists for the active layer's stations and re-apply filters. */
export function resetFilters(stations) {
  const countries = [...new Set(stations.map((s) => s.country).filter(Boolean))].sort();
  const contributors = [...new Set(stations.map((s) => s.contributor).filter(Boolean))].sort();
  fillSelect($("country"), countries, "All countries");
  fillSelect($("contributor"), contributors, "All contributors");
  applyFilters();
}

export function applyFilters() {
  const text = $("search").value.trim().toLowerCase();
  const country = $("country").value;
  const contributor = $("contributor").value;
  const minYears = Number($("years").value) || 0;

  const visible = new Set();
  for (const s of state.stations) {
    if (country && s.country !== country) continue;
    if (contributor && s.contributor !== contributor) continue;
    if (minYears && (s.years || 0) < minYears) continue;
    if (text) {
      const haystack = `${s.name || ""} ${s.code || ""} ${s.id} ${s.country || ""}`.toLowerCase();
      if (!haystack.includes(text)) continue;
    }
    visible.add(s.id);
  }
  state.visibleIds = visible;

  const total = state.stations.length;
  document.getElementById("station-count").textContent =
    visible.size === total
      ? `${total.toLocaleString()} stations`
      : `${visible.size.toLocaleString()} of ${total.toLocaleString()} stations`;
  emit("visible", visible);
}
