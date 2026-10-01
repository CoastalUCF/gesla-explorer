// Front-end settings. An embedding page can override any of these by
// defining window.GESLA_EXPLORER_CONFIG before this script loads.
const user = window.GESLA_EXPLORER_CONFIG || {};

export const CONFIG = {
  // Base URL of the API, relative to the page (keeps the app working when it
  // is mounted under a sub-path such as /gesla/).
  apiBase: user.apiBase ?? "api/",

  // Basemaps offered in the map's layer switcher (all usable without an API
  // key). For heavy production traffic, review each provider's terms or
  // point these at your own tile service.
  basemaps: user.basemaps ?? [
    {
      id: "light",
      label: "Light gray",
      url: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
      attribution: "Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ",
      maxNativeZoom: 16,
    },
    {
      id: "dark",
      label: "Dark gray",
      url: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
      attribution: "Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ",
      maxNativeZoom: 16,
    },
    {
      id: "ocean",
      label: "Ocean (bathymetry)",
      url: "https://server.arcgisonline.com/ArcGIS/rest/services/Ocean/World_Ocean_Base/MapServer/tile/{z}/{y}/{x}",
      attribution: "Tiles &copy; Esri &mdash; Sources: GEBCO, NOAA, CHS, OSU, UNH, CSUMB, National Geographic, DeLorme, NAVTEQ, and Esri",
      maxNativeZoom: 13,
    },
    {
      id: "osm",
      label: "OpenStreetMap",
      url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      maxNativeZoom: 19,
    },
  ],
  // Default basemap for light / dark system themes.
  defaultBasemap: user.defaultBasemap ?? { light: "light", dark: "dark" },
  // Optional place-name overlay (transparent labels).
  labels: user.labels ?? {
    light: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
    dark: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
  },

  initialView: user.initialView ?? { center: [25, 0], zoom: 2 },

  // Marker colour classes by record length (years); colours are CSS tokens.
  recordLengthBins: [
    { max: 10, label: "< 10 years", token: "--rl-1" },
    { max: 30, label: "10 – 30 years", token: "--rl-2" },
    { max: 60, label: "30 – 60 years", token: "--rl-3" },
    { max: Infinity, label: "≥ 60 years", token: "--rl-4" },
  ],

  // Longest selection list rendered in the selection card.
  maxListedSelection: 200,
};
