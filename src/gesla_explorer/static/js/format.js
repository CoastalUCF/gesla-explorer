// Formatting and small DOM helpers shared by all modules.

const isNum = (v) => typeof v === "number" && Number.isFinite(v);

export const fmt = {
  num(v, digits = 2) {
    return isNum(v) ? v.toFixed(digits) : "–";
  },
  metres(v, digits = 2) {
    return isNum(v) ? `${v.toFixed(digits)} m` : "–";
  },
  signed(v, digits = 1) {
    if (!isNum(v)) return "–";
    const s = v.toFixed(digits);
    return v > 0 ? `+${s}` : s.replace("-", "−");
  },
  int(v) {
    return isNum(v) ? Math.round(v).toLocaleString() : "–";
  },
  pct(v, digits = 1) {
    return isNum(v) ? `${v.toFixed(digits)}%` : "–";
  },
  bytes(b) {
    if (!isNum(b)) return "–";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    let value = b;
    while (value >= 1024 && i < units.length - 1) {
      value /= 1024;
      i += 1;
    }
    return `${value.toFixed(value < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
  },
  date(iso) {
    return iso ? String(iso).slice(0, 10) : "–";
  },
  dateTime(iso) {
    return iso ? String(iso).replace("T", " ").slice(0, 16) : "–";
  },
  year(iso) {
    return iso ? Number(String(iso).slice(0, 4)) : null;
  },
  coord(lat, lon) {
    if (!isNum(lat) || !isNum(lon)) return "–";
    return `${Math.abs(lat).toFixed(3)}°${lat >= 0 ? "N" : "S"}, ${Math.abs(lon).toFixed(3)}°${lon >= 0 ? "E" : "W"}`;
  },
  period(t) {
    return t >= 1000 ? t.toLocaleString() : String(t);
  },
};

/** Tiny element builder: el("div", { class: "x", text: "hi" }, child, ...). */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** Resolved value of a CSS custom property (charts cannot use var() directly). */
export function cssVar(name, fallback = "#888") {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

export function downloadBlob(filename, content, type = "text/plain") {
  const blob = content instanceof Blob ? content : new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const link = el("a", { href: url, download: filename });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export function toCsv(columns, rows) {
  const cell = (v) => {
    if (v == null) return "";
    const s = String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.join(","), ...rows.map((r) => r.map(cell).join(","))].join("\n") + "\n";
}

let toastTimer = null;
export function toast(message, kind = "info", timeout = 4000) {
  const node = document.getElementById("toast");
  node.textContent = message;
  node.className = `toast${kind === "error" ? " error" : ""}`;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.hidden = true;
  }, timeout);
}

export function placeholder(message, { loading = false, error = false } = {}) {
  return el("div", { class: `placeholder${error ? " error" : ""}` },
    el("div", {}, loading ? el("span", { class: "spinner", "aria-hidden": "true" }) : null, message));
}
