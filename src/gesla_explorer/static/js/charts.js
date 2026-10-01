// Plotly chart builders. Colours come from CSS tokens so charts follow the
// light/dark theme and any later branding change.
import { cssVar, fmt } from "./format.js";

const PLOT_CONFIG = {
  responsive: true,
  displaylogo: false,
  modeBarButtonsToRemove: ["lasso2d", "select2d", "autoScale2d", "toggleSpikelines"],
  toImageButtonOptions: { format: "png", scale: 2, filename: "gesla_chart" },
};

function axis(extra = {}) {
  return {
    gridcolor: cssVar("--grid"),
    linecolor: cssVar("--border-strong"),
    tickcolor: cssVar("--border-strong"),
    ticks: "outside",
    ticklen: 4,
    showline: true,
    zeroline: false,
    automargin: true,
    ...extra,
  };
}

function baseLayout(extra = {}) {
  const family = getComputedStyle(document.body).fontFamily;
  return {
    margin: { l: 58, r: 14, t: 10, b: 42 },
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { family, size: 11.5, color: cssVar("--text-2") },
    hoverlabel: {
      bgcolor: cssVar("--surface"),
      bordercolor: cssVar("--border-strong"),
      font: { family, size: 12, color: cssVar("--text") },
    },
    showlegend: false,
    ...extra,
  };
}

export function purge(node) {
  if (node && node.data) Plotly.purge(node);
}

export function resize(node) {
  if (node && node.data && node.offsetParent !== null) Plotly.Plots.resize(node);
}

// ------------------------------------------------------------ time series
const GAP_MS = { hour: 3 * 3600e3, day: 2.5 * 86400e3, month: 45 * 86400e3 };

// Station times are UTC wall-clock strings; parse them as UTC (Date.parse
// would read "YYYY-MM-DDTHH:MM" as local time).
const parseUtc = (s) => Date.parse(s.length > 10 && !s.endsWith("Z") ? `${s}Z` : s);
const formatUtc = (ms) => new Date(ms).toISOString().slice(0, 19).replace("T", " ");

/** Insert null points across data gaps so lines are not drawn over missing periods. */
function withGaps(t, columns, bucket) {
  if (t.length < 2) return { t, columns };
  const times = t.map(parseUtc);
  let threshold = GAP_MS[bucket];
  if (!threshold) {
    const steps = [];
    for (let i = 1; i < Math.min(times.length, 2000); i++) steps.push(times[i] - times[i - 1]);
    steps.sort((a, b) => a - b);
    threshold = 6 * (steps[Math.floor(steps.length / 2)] || 3600e3);
  }
  const outT = [t[0]];
  const out = Object.fromEntries(Object.keys(columns).map((k) => [k, [columns[k][0]]]));
  for (let i = 1; i < t.length; i++) {
    if (times[i] - times[i - 1] > threshold) {
      outT.push(formatUtc((times[i] + times[i - 1]) / 2));
      for (const k of Object.keys(columns)) out[k].push(null);
    }
    outT.push(t[i]);
    for (const k of Object.keys(columns)) out[k].push(columns[k][i]);
  }
  return { t: outT, columns: out };
}

/** The min-max band as closed polygons, one per contiguous run of data
 * (separated by nulls). Filling "tonexty" between two traces instead would
 * draw wedges across gaps. */
function bandPolygons(t, low, high) {
  const xs = [];
  const ys = [];
  let start = 0;
  const flush = (end) => {
    if (end <= start) return;
    const seg = [];
    for (let i = start; i < end; i++) seg.push(i);
    for (const i of seg) { xs.push(t[i]); ys.push(high[i]); }
    for (const i of seg.reverse()) { xs.push(t[i]); ys.push(low[i]); }
    xs.push(null);
    ys.push(null);
  };
  for (let i = 0; i <= t.length; i++) {
    if (i === t.length || high[i] == null || low[i] == null) {
      flush(i);
      start = i + 1;
    }
  }
  return { x: xs, y: ys };
}

export function plotSeries(node, data, { onRange } = {}) {
  const color = cssVar("--series");
  let traces;
  if (data.bucket === "raw") {
    const { t, columns } = withGaps(data.t, { v: data.v }, "raw");
    traces = [{
      x: t, y: columns.v, type: "scattergl", mode: "lines",
      line: { color, width: 1.2 }, hovertemplate: "%{y:.3f} m<extra></extra>",
    }];
  } else {
    const { t, columns } = withGaps(data.t, { mean: data.mean, min: data.min, max: data.max }, data.bucket);
    const label = { hour: "Hourly", day: "Daily", month: "Monthly" }[data.bucket];
    // Band: SVG polygons (WebGL fills are unreliable with gaps). The mean
    // line stays WebGL for speed with long series.
    const band = bandPolygons(t, columns.min, columns.max);
    traces = [
      {
        x: band.x, y: band.y, type: "scatter", mode: "lines", line: { width: 0 },
        fill: "toself", fillcolor: cssVar("--series-band"), hoverinfo: "skip",
      },
      {
        x: t, y: columns.mean, type: "scattergl", mode: "lines", line: { color, width: 1.3 },
        customdata: columns.min.map((m, i) => [m, columns.max[i]]),
        hovertemplate: `${label} mean %{y:.3f} m<br>range %{customdata[0]:.3f} to %{customdata[1]:.3f} m<extra></extra>`,
      },
    ];
  }
  const layout = baseLayout({
    height: 330,
    hovermode: "x unified",
    xaxis: axis({ type: "date" }),
    yaxis: axis({ title: { text: "Sea level (m, station datum)", standoff: 6 } }),
  });
  return Plotly.newPlot(node, traces, layout, PLOT_CONFIG).then(() => {
    node.on("plotly_relayout", (event) => {
      if (!onRange) return;
      if (event["xaxis.autorange"]) onRange(null);
      else if (event["xaxis.range[0]"] !== undefined) onRange([event["xaxis.range[0]"], event["xaxis.range[1]"]]);
      else if (Array.isArray(event["xaxis.range"])) onRange(event["xaxis.range"]);
    });
  });
}

// ----------------------------------------------------- annual statistics
function trendLabel(trend) {
  if (!trend) return "trend: needs ≥ 5 complete years";
  return `trend ${fmt.signed(trend.slope_mm_per_year, 2)} mm/yr ` +
    `(95% CI ${fmt.signed(trend.ci_low_mm_per_year, 2)} to ${fmt.signed(trend.ci_high_mm_per_year, 2)})`;
}

function yearTraces(years, values, used, completeness, yaxis, color, name) {
  const pick = (flag) => years.map((y, i) => (used[i] === flag ? i : -1)).filter((i) => i >= 0);
  const make = (idx, filled) => ({
    x: idx.map((i) => years[i]),
    y: idx.map((i) => values[i]),
    customdata: idx.map((i) => completeness[i]),
    type: "scatter",
    mode: "markers",
    yaxis,
    marker: filled
      ? { color, size: 6, line: { width: 0 } }
      : { color: "rgba(0,0,0,0)", size: 6, line: { color: cssVar("--incomplete"), width: 1.2 } },
    name: filled ? name : `${name} (excluded)`,
    hovertemplate: `%{x}: %{y:.3f} m<br>completeness %{customdata:.0f}%${filled ? "" : " (excluded)"}<extra></extra>`,
  });
  return [make(pick(false), false), make(pick(true), true)];
}

function trendTrace(trend, yaxis) {
  if (!trend) return [];
  return [{
    x: trend.line.x, y: trend.line.y, type: "scatter", mode: "lines", yaxis,
    line: { color: cssVar("--trend"), width: 1.6, dash: "dash" }, hoverinfo: "skip",
  }];
}

export function plotAnnual(node, result) {
  const a = result.annual;
  const used = a.year.map((_, i) => a.complete[i] && a.in_period[i]);
  const traces = [
    ...yearTraces(a.year, a.max, used, a.completeness, "y", cssVar("--gev"), "Annual maximum"),
    ...trendTrace(result.trends.annual_max, "y"),
    ...yearTraces(a.year, a.mean_raw, used, a.completeness, "y2", cssVar("--means"), "Annual mean"),
    ...trendTrace(result.trends.msl, "y2"),
  ];
  const annotation = (y, text) => ({
    text, xref: "paper", yref: "paper", x: 0, y, xanchor: "left", yanchor: "bottom",
    showarrow: false, font: { size: 11.5, color: cssVar("--text-2") },
  });
  const layout = baseLayout({
    height: 380,
    margin: { l: 58, r: 14, t: 22, b: 36 },
    hovermode: "closest",
    xaxis: axis({ anchor: "y2", tickformat: "d" }),
    yaxis: axis({ domain: [0.56, 1], title: { text: "Maximum (m)", standoff: 6 } }),
    yaxis2: axis({ domain: [0, 0.4], title: { text: "Mean (m)", standoff: 6 } }),
    annotations: [
      annotation(1.0, `<b>Annual maxima</b> · ${result.reference.label.toLowerCase()} · ${trendLabel(result.trends.annual_max)}`),
      annotation(0.42, `<b>Annual mean sea level</b> · station datum · ${trendLabel(result.trends.msl)}`),
    ],
    shapes: [{
      type: "rect", xref: "x", yref: "paper", layer: "below",
      x0: result.period.start_year - 0.5, x1: result.period.end_year + 0.5, y0: 0, y1: 1,
      fillcolor: cssVar("--accent-soft"), line: { width: 0 },
    }],
  });
  return Plotly.newPlot(node, traces, layout, PLOT_CONFIG);
}

// ------------------------------------------------------ return levels
function curveTraces(curve, color, band, name) {
  const traces = [];
  const hasBand = curve.lower.length && curve.lower.every((v) => v != null) && curve.upper.every((v) => v != null);
  if (hasBand) {
    traces.push({ x: curve.period, y: curve.upper, type: "scatter", mode: "lines", line: { width: 0 }, hoverinfo: "skip", showlegend: false });
    traces.push({
      x: curve.period, y: curve.lower, type: "scatter", mode: "lines", line: { width: 0 },
      fill: "tonexty", fillcolor: band, hoverinfo: "skip", name: `${name} 95% CI`, showlegend: false,
    });
  }
  traces.push({
    x: curve.period, y: curve.level, type: "scatter", mode: "lines", name,
    line: { color, width: 2 },
    hovertemplate: `${name}<br>%{x:.1f}-year: %{y:.3f} m<extra></extra>`,
  });
  return traces;
}

export function plotReturnLevels(node, result, periods) {
  const gev = result.extremes.gev_bm;
  const gpd = result.extremes.gpd_pot;
  const gevColor = cssVar("--gev");
  const gpdColor = cssVar("--gpd");
  const traces = [];
  let maxPeriod = 2000;
  if (gev.ok) {
    traces.push(...curveTraces(gev.curve, gevColor, cssVar("--gev-band"), "GEV (annual maxima)"));
    traces.push({
      x: gev.empirical.period, y: gev.empirical.value, customdata: gev.empirical.year,
      type: "scatter", mode: "markers", name: "Annual maxima",
      marker: { color: gevColor, size: 6, line: { color: cssVar("--surface"), width: 0.8 } },
      hovertemplate: "Annual maximum %{customdata}<br>%{y:.3f} m, plotting position %{x:.1f} yr<extra></extra>",
    });
    maxPeriod = Math.max(maxPeriod, ...gev.empirical.period);
  }
  if (gpd.ok) {
    traces.push(...curveTraces(gpd.curve, gpdColor, cssVar("--gpd-band"), "GPD (peaks over threshold)"));
    traces.push({
      x: gpd.empirical.period, y: gpd.empirical.value, customdata: gpd.empirical.time.map(fmt.date),
      type: "scatter", mode: "markers", name: "Declustered peaks",
      marker: { color: gpdColor, size: 5, symbol: "diamond", line: { color: cssVar("--surface"), width: 0.6 } },
      hovertemplate: "Peak %{customdata}<br>%{y:.3f} m, plotting position %{x:.1f} yr<extra></extra>",
    });
    maxPeriod = Math.max(maxPeriod, ...gpd.empirical.period);
  }
  const shapes = periods.map((p) => ({
    type: "line", xref: "x", yref: "paper", x0: p, x1: p, y0: 0, y1: 1, layer: "below",
    line: { color: cssVar("--border-strong"), width: 1, dash: "dot" },
  }));
  const layout = baseLayout({
    height: 360,
    margin: { l: 58, r: 14, t: 34, b: 44 },
    hovermode: "closest",
    showlegend: true,
    // Plotly reverses the legend by default when filled bands are present.
    legend: { orientation: "h", x: 0, y: 1.02, yanchor: "bottom", traceorder: "normal", font: { size: 11 } },
    xaxis: axis({
      type: "log",
      title: { text: "Return period (years)", standoff: 6 },
      tickvals: [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000],
      range: [0, Math.log10(maxPeriod * 1.1)],
    }),
    yaxis: axis({ title: { text: `Return level (m, ${result.reference.label.toLowerCase()})`, standoff: 6 } }),
    shapes,
  });
  return Plotly.newPlot(node, traces, layout, PLOT_CONFIG);
}
