// Shared application state plus a minimal publish/subscribe bus.
//
// Events:
//   "stations"   the station list of the active layer was (re)loaded
//   "visible"    the filtered, visible station set changed
//   "selection"  the set of selected stations changed
//   "open"       a station should be opened in the drawer (detail: station id)

export const state = {
  config: null,          // /api/config
  layers: [],            // /api/layers -> layers
  layerId: null,
  stations: [],          // records of the active layer ({id, name, lat, lon, ...})
  byId: new Map(),
  visibleIds: new Set(),
  selection: new Set(),
  activeStationId: null,
};

const handlers = new Map();

export function on(event, handler) {
  if (!handlers.has(event)) handlers.set(event, new Set());
  handlers.get(event).add(handler);
  return () => handlers.get(event).delete(handler);
}

export function emit(event, detail) {
  for (const handler of handlers.get(event) || []) {
    try {
      handler(detail);
    } catch (err) {
      console.error(`Error in "${event}" handler`, err);
    }
  }
}

/** Convert the column-oriented catalog payload to an array of objects. */
export function recordsFromCatalog(doc) {
  const { fields, rows } = doc;
  return rows.map((row) => {
    const record = {};
    fields.forEach((field, i) => {
      record[field] = row[i];
    });
    return record;
  });
}
