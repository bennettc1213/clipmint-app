// UI utilities: theme override, native <dialog> light-dismiss fallback, range fill sync, toasts, formatters

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

export function fmtTime(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const m = Math.floor(s / 60);
  const r = Math.floor(s % 60);
  return `${m}:${String(r).padStart(2, "0")}`;
}

export function fmtTimeDec(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const m = Math.floor(s / 60);
  const r = (s % 60).toFixed(1).padStart(4, "0");
  return `${m}:${r}`;
}

export function debounce(fn, ms = 250) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

export function toast(msg, kind = "ok") {
  const tray = $("#toasts");
  if (!tray) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  tray.append(el);
  setTimeout(() => el.remove(), 3200);
}

// Theme controller aligned with Modern Web Guidance (meta color-scheme + system revert)
export function getColorSchemePref() {
  try {
    const v = localStorage.getItem("cm-color-scheme");
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

export function setColorScheme(mode) {
  const meta = document.querySelector('meta[name="color-scheme"]');
  try {
    if (mode === "light" || mode === "dark") {
      localStorage.setItem("cm-color-scheme", mode);
      meta.content = mode;
    } else {
      localStorage.removeItem("cm-color-scheme");
      meta.content = "light dark";
    }
  } catch {
    if (meta) meta.content = mode === "system" ? "light dark" : mode;
  }
  updateThemeButton();
}

export function toggleThemeQuick() {
  const sysDark = matchMedia("(prefers-color-scheme: dark)").matches;
  const stored = getColorSchemePref();
  const renderedDark = stored === "system" ? sysDark : stored === "dark";
  const target = renderedDark ? "light" : "dark";
  const targetMatchesSys = (target === "dark") === sysDark;
  setColorScheme(targetMatchesSys ? "system" : target);
}

export function updateThemeButton() {
  const btn = $("#themeToggle");
  if (!btn) return;
  const stored = getColorSchemePref();
  const renderedDark = stored === "system" ? matchMedia("(prefers-color-scheme: dark)").matches : stored === "dark";
  btn.textContent = renderedDark ? "☀" : "☾";
  btn.setAttribute("aria-label", renderedDark ? "Switch to light theme" : "Switch to dark theme");
}

window.addEventListener("storage", (e) => {
  if (e.key === "cm-color-scheme") {
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.content = e.newValue === "light" || e.newValue === "dark" ? e.newValue : "light dark";
    updateThemeButton();
  }
});

// Range slider CSS fill sync (for browsers without typed attr()/progress())
export function syncRange(inp) {
  inp.style.setProperty("--attr-min", inp.min || "0");
  inp.style.setProperty("--attr-max", inp.max || "100");
  inp.style.setProperty("--control-value", inp.value);
}

export function initRanges(root = document) {
  $$('input[type="range"]', root).forEach((inp) => {
    syncRange(inp);
    if (!inp.dataset.rbound) {
      inp.dataset.rbound = "1";
      inp.addEventListener("input", () => syncRange(inp));
    }
  });
}

// Fallback for <dialog closedby="any"> on browsers without native support
export function initDialogLightDismiss() {
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, d) => {
      const r = d.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    $$('dialog[closedby="any"]').forEach((d) => {
      let downOut = false;
      d.addEventListener("pointerdown", (e) => { downOut = outside(e, d); });
      d.addEventListener("pointerup", (e) => { if (downOut && outside(e, d)) d.close(); });
    });
  }
}

// Semantic progress ring helper
export function scoreRingHTML(score, size = 50) {
  const val = Math.max(0, Math.min(99, Number(score) || 0));
  const color = val >= 85 ? "#12b76a" : val >= 70 ? "#7fd858" : val >= 55 ? "#f5b83d" : "#f07a4f";
  return `
    <div class="progress-ring-wrapper" style="--size:${size}px">
      <progress value="${val}" max="100" aria-label="Virality score ${val} out of 100" class="progress-ring"
        style="--size:${size}px;--value:${val};--fill-color:${color}"></progress>
      <div class="progress-ring-content" aria-hidden="true">${val || "–"}</div>
    </div>`;
}
