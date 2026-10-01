// Thin client for the JSON API (see docs/API.md).
import { CONFIG } from "./config.js";

export class ApiError extends Error {
  constructor(status, code, message, details) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details || {};
  }
}

const enc = encodeURIComponent;

export function apiUrl(path, params) {
  const url = new URL(CONFIG.apiBase + path, document.baseURI);
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value !== null && value !== undefined && value !== "") url.searchParams.set(key, value);
    }
  }
  return url.toString();
}

async function getJSON(path, { params, signal } = {}) {
  const response = await fetch(apiUrl(path, params), { signal, headers: { Accept: "application/json" } });
  if (!response.ok) {
    let body = {};
    try {
      body = await response.json();
    } catch {
      /* not JSON */
    }
    const e = body.error || {};
    throw new ApiError(response.status, e.code || "http_error",
      e.message || `Request failed (HTTP ${response.status})`, e.details);
  }
  return response.json();
}

const station = (layer, id) => `layers/${enc(layer)}/stations/${enc(id)}`;

export const api = {
  config: () => getJSON("config"),
  layers: () => getJSON("layers"),
  stations: (layer) => getJSON(`layers/${enc(layer)}/stations`),
  station: (layer, id, signal) => getJSON(station(layer, id), { signal }),
  summary: (layer, id, signal) => getJSON(`${station(layer, id)}/summary`, { signal }),
  timeseries: (layer, id, params, signal) => getJSON(`${station(layer, id)}/timeseries`, { params, signal }),
  analysis: (layer, id, params, signal) => getJSON(`${station(layer, id)}/analysis`, { params, signal }),
  fileUrl: (layer, id) => apiUrl(`${station(layer, id)}/file`),
  downloadUrl: (layer, kind) => apiUrl(`layers/${enc(layer)}/downloads/${kind}`),
};
