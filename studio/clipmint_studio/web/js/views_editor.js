// Full Precision Studio Editor: Live Canvas + Drag Framing / Webcam Box / Zoom Aiming / Overlays
// CapCut-style multi-track timeline (Split/Delete/Speed/Vol/Undo/Redo) + 8 Inspector Tabs
import { mediaUrl, postJSON, putJSON, uploadFile } from "./api.js";
import { $, $$, esc, fmtTimeDec, initRanges, scoreRingHTML, toast } from "./widgets.js";

const FONTS = ["Montserrat", "Anton", "Bebas Neue", "Poppins", "Archivo Black", "Luckiest Guy", "Bangers", "Permanent Marker", "Inter"];
const CAP_STYLES = ["hustle", "bounce", "highlight", "neon", "deepdive", "karaoke", "cinema", "marker", "clean", "off"];
const LOOKS = ["original", "crisp", "warm", "moody", "vivid", "noir", "teal_orange", "retro"];
const TABS = [
  ["cap", "Captions"], ["elem", "Elements"], ["look", "Look"], ["smart", "Smart Edit"],
  ["audio", "Audio"], ["frame", "Frame"], ["brand", "Brand"], ["score", "Score & AI"],
];

let edState = {
  clip: null,
  project: null,
  videoEl: null,
  playing: false,
  raf: 0,
  curT: 0,
  selectedPieceIdx: 0,
  selectedOverlayId: null,
  selectedZoomId: null,
  canvasMode: "view", // view | webcam | aim_zoom | drag_ov
  dragStart: null,
  undoStack: [],
  redoStack: [],
  zoomPxPerSec: 45,
};

function snapshotUndo() {
  if (!edState.clip) return;
  edState.undoStack.push(JSON.stringify(edState.clip));
  if (edState.undoStack.length > 30) edState.undoStack.shift();
  edState.redoStack = [];
}

function getClipWords() {
  const c = edState.clip;
  const p = edState.project;
  if (!c || !p) return [];
  if (c.words_override) return c.words_override;
  const out = [];
  for (const sg of p.transcript || []) {
    for (const w of sg.words || []) {
      if (w.e > c.start && w.s < c.end) out.push(w);
    }
  }
  return out;
}

function canvasDimsForAspect(aspect) {
  if (aspect === "16:9") return [640, 360];
  if (aspect === "1:1") return [440, 440];
  if (aspect === "4:5") return [400, 500];
  return [360, 640];
}

function drawEditorFrame() {
  const cv = $("#edCanvas");
  const c = edState.clip;
  const v = edState.videoEl;
  if (!cv || !c) return;
  const [W, H] = canvasDimsForAspect(c.frame.aspect);
  if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
  const ctx = cv.getContext("2d");
  ctx.save();
  ctx.fillStyle = "#080b09";
  ctx.fillRect(0, 0, W, H);

  // CSS filter look approximation
  const lp = c.look || {};
  const presetFilters = {
    original: "", crisp: "contrast(1.12) saturate(1.1)", warm: "sepia(0.18) saturate(1.15)",
    moody: "brightness(0.92) contrast(1.18) saturate(0.84)", vivid: "contrast(1.15) saturate(1.4)",
    noir: "grayscale(1) contrast(1.28)", teal_orange: "contrast(1.14) saturate(1.18)", retro: "sepia(0.28) contrast(0.94)",
  };
  ctx.filter = `brightness(${lp.brightness ?? 1}) contrast(${lp.contrast ?? 1}) saturate(${lp.saturation ?? 1}) ${presetFilters[lp.preset] || ""}`.trim();

  const drawVid = () => {
    if (!v || v.readyState < 2 || !v.videoWidth) {
      ctx.fillStyle = "#18211c"; ctx.fillRect(0, 0, W, H);
      ctx.filter = "none";
      ctx.fillStyle = "#8ea396"; ctx.font = "500 13px Inter, sans-serif"; ctx.textAlign = "center";
      ctx.fillText("Load a local video file for live frame preview", W / 2, H / 2);
      return;
    }
    const vw = v.videoWidth, vh = v.videoHeight;
    const layout = c.frame.layout;
    if (layout === "fit") {
      ctx.save();
      ctx.filter += " blur(16px)";
      const bs = Math.max(W / vw, H / vh);
      ctx.drawImage(v, (W - vw * bs) / 2, (H - vh * bs) / 2, vw * bs, vh * bs);
      ctx.restore();
      const fs = Math.min(W / vw, H / vh);
      ctx.drawImage(v, (W - vw * fs) / 2, (H - vh * fs) / 2, vw * fs, vh * fs);
    } else if (layout === "stacked" && c.frame.webcam_box) {
      const wb = c.frame.webcam_box;
      const th = Math.round(H * (c.frame.split_ratio || 0.38));
      ctx.drawImage(v, wb.x * vw, wb.y * vh, wb.w * vw, wb.h * vh, 0, 0, W, th);
      ctx.drawImage(v, 0, 0, vw, vh, 0, th, W, H - th);
    } else {
      const bz = c.frame.base_zoom || 1;
      const relT = edState.curT - c.start;
      const actZ = (c.zooms || []).find((z) => z.enabled && relT >= z.start && relT <= z.end);
      const zf = bz * (actZ ? actZ.factor : 1);
      const ar = W / H;
      let cw = vw, ch = vh;
      if (vw / vh > ar) cw = vh * ar; else ch = vw / ar;
      cw /= zf; ch /= zf;
      const px = actZ ? actZ.aim_x : (c.frame.track_mode === "manual" ? c.frame.manual_pan_x : 0.5);
      const py = actZ ? actZ.aim_y : (c.frame.track_mode === "manual" ? c.frame.manual_pan_y : 0.45);
      const sx = Math.max(0, Math.min(vw - cw, px * vw - cw / 2));
      const sy = Math.max(0, Math.min(vh - ch, py * vh - ch / 2));
      ctx.drawImage(v, sx, sy, cw, ch, 0, 0, W, H);
    }
  };
  drawVid();
  ctx.filter = "none";

  // Vignette
  if ((lp.vignette || 0) > 0.02) {
    const g = ctx.createRadialGradient(W / 2, H / 2, W * 0.25, W / 2, H / 2, H * 0.7);
    g.addColorStop(0, "transparent"); g.addColorStop(1, `rgba(0,0,0,${lp.vignette * 0.75})`);
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
  }
  // Cinema bars
  if (lp.cinema_bars) {
    const bh = H * 0.085; ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, bh); ctx.fillRect(0, H - bh, W, bh);
  }

  // Overlays
  const relT = Math.max(0, edState.curT - c.start);
  for (const ov of c.overlays || []) {
    if (relT < ov.start || relT > ov.end) continue;
    ctx.save();
    ctx.globalAlpha = ov.opacity ?? 1;
    const x = ov.x * W, y = ov.y * H;
    const fs = Math.round(18 * (ov.scale || 1));
    ctx.font = `700 ${fs}px "${ov.font || "Montserrat"}", Inter, sans-serif`;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const label = ov.text || ov.kind.toUpperCase();
    const tw = ctx.measureText(label).width;
    if (ov.kind === "circle") {
      ctx.strokeStyle = ov.color || "#ffd600"; ctx.lineWidth = 4;
      ctx.beginPath(); ctx.arc(x, y, 36 * (ov.scale || 1), 0, Math.PI * 2); ctx.stroke();
    } else if (ov.kind === "box") {
      ctx.strokeStyle = ov.color || "#ffd600"; ctx.lineWidth = 4;
      ctx.strokeRect(x - 42 * (ov.scale || 1), y - 34 * (ov.scale || 1), 84 * (ov.scale || 1), 68 * (ov.scale || 1));
    } else {
      if (["title", "label", "marker", "lower", "number", "part", "comment", "subscribe", "follow"].includes(ov.kind)) {
        ctx.fillStyle = ov.kind === "subscribe" ? "#e52430" : ov.kind === "follow" ? "#12b76a" : ov.kind === "marker" ? "#ffe600" : (ov.bg_color || "#000a");
        ctx.beginPath(); ctx.roundRect(x - tw / 2 - 12, y - fs * 0.8, tw + 24, fs * 1.6, 8); ctx.fill();
      }
      ctx.fillStyle = ov.kind === "marker" ? "#0b0d0c" : (ov.color || "#fff");
      ctx.fillText(label, x, y);
    }
    if (ov.id === edState.selectedOverlayId) {
      ctx.strokeStyle = "#12b76a"; ctx.setLineDash([4, 3]); ctx.lineWidth = 2;
      ctx.strokeRect(x - tw / 2 - 16, y - fs, tw + 32, fs * 2);
    }
    ctx.restore();
  }

  // Hook line / persistent title
  if (c.smart_edit.persistent_title || (c.smart_edit.hook_line_enabled && relT <= c.smart_edit.hook_line_s)) {
    const ht = (c.hook_title || c.title || "").trim();
    if (ht) {
      ctx.fillStyle = "rgba(0,0,0,0.72)";
      ctx.beginPath(); ctx.roundRect(22, 22, W - 44, 34, 8); ctx.fill();
      ctx.fillStyle = "#fff"; ctx.font = "800 13px Montserrat, sans-serif"; ctx.textAlign = "center";
      ctx.fillText(ht.slice(0, 40), W / 2, 43);
    }
  }

  // Active word captions
  const cap = c.captions;
  if (cap.style !== "off") {
    const words = getClipWords();
    const activeIdx = words.findIndex((w) => edState.curT >= w.s && edState.curT <= w.e + 0.08);
    if (activeIdx >= 0 || words.length > 0) {
      const idx = activeIdx >= 0 ? activeIdx : 0;
      const per = Math.max(1, cap.words_per_line || 3);
      const grpStart = Math.floor(idx / per) * per;
      const grp = words.slice(grpStart, grpStart + per);
      const cy = cap.position === "top" ? H * 0.22 : cap.position === "middle" ? H * 0.5 : cap.position === "bottom" ? H * 0.78 : H * (cap.y_pct / 100);
      const px = Math.max(14, Math.round(24 * (cap.size_pct / 100)));
      ctx.font = `800 ${px}px "${cap.font || "Montserrat"}", sans-serif`;
      ctx.textAlign = "center";
      const lineStr = grp.map((w) => cap.uppercase ? w.w.toUpperCase() : w.w).join(" ");
      if (cap.box_enabled && ["clean", "highlight"].includes(cap.style)) {
        const bw = ctx.measureText(lineStr).width + 20;
        ctx.fillStyle = cap.box_color || "rgba(0,0,0,0.65)";
        ctx.beginPath(); ctx.roundRect(W / 2 - bw / 2, cy - px * 0.78, bw, px * 1.45, 8); ctx.fill();
      }
      let drawX = W / 2 - ctx.measureText(lineStr).width / 2;
      ctx.textAlign = "left";
      grp.forEach((w, j) => {
        const tok = (cap.uppercase ? w.w.toUpperCase() : w.w) + " ";
        const isAct = (grpStart + j) === idx;
        ctx.lineWidth = 4; ctx.strokeStyle = cap.outline_color || "#000";
        if (!(cap.style === "clean" && cap.box_enabled)) ctx.strokeText(tok, drawX, cy);
        ctx.fillStyle = isAct ? (cap.hi_color || "#ffd600") : (cap.fg_color || "#fff");
        ctx.fillText(tok, drawX, cy);
        drawX += ctx.measureText(tok).width;
      });
    }
  }

  // Brand CTA end card
  const clipDur = Math.max(0.5, c.end - c.start);
  if (c.brand.cta_enabled && relT >= clipDur - c.brand.cta_duration_s) {
    ctx.fillStyle = "rgba(10,14,12,0.84)"; ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = "#fff"; ctx.font = "700 20px Inter Tight, sans-serif"; ctx.textAlign = "center";
    ctx.fillText(c.brand.cta_text || "Follow for more", W / 2, H / 2 - 6);
    if (c.brand.cta_handle) {
      ctx.fillStyle = "#12b76a"; ctx.font = "600 14px Inter, sans-serif";
      ctx.fillText(c.brand.cta_handle, W / 2, H / 2 + 20);
    }
  }

  // Progress bar
  if (c.smart_edit.progress_bar) {
    const py = c.smart_edit.progress_pos === "top" ? 0 : H - 5;
    ctx.fillStyle = "#ffffff28"; ctx.fillRect(0, py, W, 5);
    ctx.fillStyle = c.smart_edit.progress_color || "#12b76a";
    ctx.fillRect(0, py, W * Math.min(1, relT / clipDur), 5);
  }

  // Platform Safe-Zone guide (TikTok / Shorts / Reels UI chrome)
  if (c.frame.show_safe_zones) {
    ctx.strokeStyle = "rgba(255,80,100,0.7)"; ctx.setLineDash([5, 4]); ctx.lineWidth = 1.5;
    ctx.strokeRect(12, H * 0.10, W - 70, H * 0.72);
    ctx.fillStyle = "rgba(255,80,100,0.16)";
    ctx.fillRect(W - 56, H * 0.45, 56, H * 0.40);
    ctx.fillRect(0, H * 0.84, W, H * 0.16);
    ctx.setLineDash([]);
    ctx.fillStyle = "#ff8fa0"; ctx.font = "600 10px Inter, sans-serif"; ctx.textAlign = "left";
    ctx.fillText("Safe Zone (UI Chrome Avoided)", 16, H * 0.10 + 13);
  }

  // Webcam mark helper banner
  if (edState.canvasMode === "webcam") {
    ctx.fillStyle = "rgba(18,183,106,0.9)"; ctx.fillRect(0, 0, W, 24);
    ctx.fillStyle = "#03140b"; ctx.font = "700 11px Inter, sans-serif"; ctx.textAlign = "center";
    ctx.fillText("DRAG BOX OVER WEBCAM ON SOURCE FRAME", W / 2, 16);
  } else if (edState.canvasMode === "aim_zoom") {
    ctx.fillStyle = "rgba(255,79,163,0.9)"; ctx.fillRect(0, 0, W, 24);
    ctx.fillStyle = "#fff"; ctx.font = "700 11px Inter, sans-serif"; ctx.textAlign = "center";
    ctx.fillText("CLICK WHERE ZOOM SHOULD AIM", W / 2, 16);
  }

  ctx.restore();
}

function renderTimeline() {
  const c = edState.clip;
  const inner = $("#tlInner");
  if (!c || !inner) return;
  const dur = Math.max(2, c.end - c.start);
  const px = edState.zoomPxPerSec;
  const totalW = Math.max(760, Math.round(dur * px));
  inner.style.width = `${totalW}px`;

  // Ruler ticks
  const ruler = $("#tlRuler");
  let ticks = "";
  const step = px >= 60 ? 1 : (px >= 30 ? 2 : 5);
  for (let t = 0; t <= dur; t += step) {
    ticks += `<span style="left:${t * px}px">${t}s</span>`;
  }
  ruler.innerHTML = ticks;

  // Video pieces track
  const pieces = c.pieces?.length ? c.pieces : [{ id: "p0", start: c.start, end: c.end, speed: 1, volume: 1, deleted: false }];
  if (!c.pieces?.length) c.pieces = pieces;
  $("#tlVid").innerHTML = pieces.map((p, i) => {
    const left = Math.max(0, (p.start - c.start) * px);
    const width = Math.max(18, (p.end - p.start) * px);
    return `<div class="tl-piece${i === edState.selectedPieceIdx ? " on" : ""}${p.deleted ? " del" : ""}" data-pi="${i}" style="left:${left}px;width:${width}px">
      <span>${p.speed !== 1 ? `${p.speed}x` : `#${i + 1}`}</span>
      <span>${Math.round(p.volume * 100)}%</span>
    </div>`;
  }).join("");

  // Waveform bar (silences/energy inside clip)
  const wcv = $("#tlWaveCanvas");
  if (wcv) {
    wcv.width = totalW; wcv.height = 24;
    const wctx = wcv.getContext("2d");
    const ec = edState.project?.energy_curve || [];
    const pdur = edState.project?.media?.duration || dur;
    wctx.clearRect(0, 0, totalW, 24);
    wctx.fillStyle = "#12b76a88";
    if (ec.length) {
      const lo = Math.floor((c.start / pdur) * ec.length);
      const hi = Math.ceil((c.end / pdur) * ec.length);
      const slice = ec.slice(lo, Math.max(lo + 1, hi));
      const bw = totalW / slice.length;
      slice.forEach((v, i) => {
        const h = Math.max(2, v * 22);
        wctx.fillRect(i * bw, (24 - h) / 2, Math.max(1, bw - 0.5), h);
      });
    }
  }

  // Words track
  const words = getClipWords().slice(0, 120);
  $("#tlCap").innerHTML = words.map((w, i) => {
    const left = Math.max(0, (w.s - c.start) * px);
    const width = Math.max(16, (w.e - w.s) * px);
    return `<div class="tl-word" data-ws="${w.s}" style="left:${left}px;width:${width}px">${esc(w.w)}</div>`;
  }).join("");

  // Overlays track
  $("#tlOv").innerHTML = (c.overlays || []).map((ov) => `
    <div class="tl-ov" data-ovid="${esc(ov.id)}" style="left:${Math.max(0, ov.start * px)}px;width:${Math.max(22, (ov.end - ov.start) * px)}px">${esc(ov.text || ov.kind)}</div>
  `).join("");

  // Zoom keyframes track
  $("#tlZm").innerHTML = (c.zooms || []).map((z) => `
    <div class="tl-zm${z.source === "auto_action" ? " action" : ""}" data-zid="${esc(z.id)}" style="left:${Math.max(0, z.start * px)}px;width:${Math.max(20, (z.end - z.start) * px)}px">${z.factor.toFixed(2)}×</div>
  `).join("");

  updatePlayhead();

  $$("[data-pi]", $("#tlVid")).forEach((el) => {
    el.onclick = () => {
      edState.selectedPieceIdx = Number(el.dataset.pi);
      const pc = c.pieces[edState.selectedPieceIdx];
      if (pc) {
        $("#tlSpeed").value = String(pc.speed || 1);
        $("#tlVol").value = String(Math.round((pc.volume ?? 1) * 100));
      }
      renderTimeline();
    };
  });
  $$("[data-ws]", $("#tlCap")).forEach((el) => {
    el.onclick = () => seekTo(Number(el.dataset.ws));
  });
  $$("[data-ovid]", $("#tlOv")).forEach((el) => {
    el.onclick = () => { edState.selectedOverlayId = el.dataset.ovid; drawEditorFrame(); };
  });
  $$("[data-zid]", $("#tlZm")).forEach((el) => {
    el.onclick = () => { edState.selectedZoomId = el.dataset.zid; toast("Selected zoom — click video in Aim mode to move focus"); };
  });
}

function updatePlayhead() {
  const c = edState.clip;
  if (!c) return;
  const rel = Math.max(0, Math.min(c.end - c.start, edState.curT - c.start));
  const ph = $("#tlPh");
  if (ph) ph.style.left = `${rel * edState.zoomPxPerSec}px`;
  const seek = $("#edSeek");
  if (seek) seek.value = String(Math.round((rel / Math.max(0.1, c.end - c.start)) * 1000));
  const lbl = $("#edTime");
  if (lbl) lbl.textContent = `${fmtTimeDec(rel)} / ${fmtTimeDec(c.end - c.start)}`;
}

function seekTo(t) {
  const c = edState.clip;
  if (!c) return;
  edState.curT = Math.max(c.start, Math.min(c.end, t));
  if (edState.videoEl && edState.videoEl.src) {
    try { edState.videoEl.currentTime = edState.curT; } catch {}
  }
  updatePlayhead();
  drawEditorFrame();
}

function togglePlay() {
  const c = edState.clip;
  const v = edState.videoEl;
  if (!c) return;
  edState.playing = !edState.playing;
  $("#edPlay").textContent = edState.playing ? "⏸" : "▶";
  if (edState.playing) {
    if (v && v.src) { v.currentTime = edState.curT; v.play().catch(() => {}); }
    const lastTs = { t: performance.now() };
    const tick = (now) => {
      if (!edState.playing) return;
      const dt = (now - lastTs.t) / 1000;
      lastTs.t = now;
      edState.curT = (v && !v.paused && v.readyState >= 2) ? v.currentTime : (edState.curT + dt);
      if (edState.curT >= c.end) { edState.curT = c.start; if (v) v.currentTime = c.start; }
      updatePlayhead();
      drawEditorFrame();
      edState.raf = requestAnimationFrame(tick);
    };
    edState.raf = requestAnimationFrame(tick);
  } else {
    cancelAnimationFrame(edState.raf);
    v?.pause();
  }
}

export function handleEditorKey(e) {
  if (!edState.clip) return;
  if (e.code === "Space") { e.preventDefault(); togglePlay(); }
  else if (e.key === "j" || e.key === "J") seekTo(edState.curT - 2);
  else if (e.key === "l" || e.key === "L") seekTo(edState.curT + 2);
  else if (e.key === "ArrowLeft") seekTo(edState.curT - 0.05);
  else if (e.key === "ArrowRight") seekTo(edState.curT + 0.05);
  else if (e.key === "s" || e.key === "S") splitAtPlayhead();
  else if (e.key === "Delete") deleteSelectedPiece();
  else if (e.key === "z" && !e.ctrlKey && !e.metaKey) addZoomAtPlayhead();
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
    e.preventDefault();
    if (e.shiftKey) redoEdit(); else undoEdit();
  }
}

function splitAtPlayhead() {
  const c = edState.clip;
  if (!c) return;
  const idx = c.pieces.findIndex((p) => !p.deleted && edState.curT > p.start + 0.15 && edState.curT < p.end - 0.15);
  if (idx < 0) return toast("Move playhead inside a piece to split.", "err");
  snapshotUndo();
  const p = c.pieces[idx];
  const left = { ...p, end: Number(edState.curT.toFixed(2)) };
  const right = { ...p, id: `seg_${Date.now().toString(36)}`, start: Number(edState.curT.toFixed(2)) };
  c.pieces.splice(idx, 1, left, right);
  edState.selectedPieceIdx = idx + 1;
  renderTimeline();
  toast("Split piece!");
}

function deleteSelectedPiece() {
  const c = edState.clip;
  if (!c || !c.pieces[edState.selectedPieceIdx]) return;
  snapshotUndo();
  c.pieces[edState.selectedPieceIdx].deleted = !c.pieces[edState.selectedPieceIdx].deleted;
  renderTimeline();
}

function undoEdit() {
  if (!edState.undoStack.length) return;
  edState.redoStack.push(JSON.stringify(edState.clip));
  edState.clip = JSON.parse(edState.undoStack.pop());
  renderTimeline(); drawEditorFrame();
}

function redoEdit() {
  if (!edState.redoStack.length) return;
  edState.undoStack.push(JSON.stringify(edState.clip));
  edState.clip = JSON.parse(edState.redoStack.pop());
  renderTimeline(); drawEditorFrame();
}

function addZoomAtPlayhead() {
  const c = edState.clip;
  if (!c) return;
  snapshotUndo();
  const rel = Math.max(0, edState.curT - c.start);
  const z = { id: `zm_${Date.now().toString(36)}`, start: Number(rel.toFixed(2)), end: Number(Math.min(c.end - c.start, rel + 2.0).toFixed(2)), factor: 1.4, aim_x: 0.5, aim_y: 0.42, easing: "smooth", source: "manual", enabled: true };
  c.zooms.push(z);
  edState.selectedZoomId = z.id;
  renderTimeline(); drawEditorFrame();
  toast("Added 1.4× zoom keyframe!");
}

async function saveClip(quiet = false) {
  const p = edState.project, c = edState.clip;
  if (!p || !c) return;
  const saved = await putJSON(`/api/projects/${p.id}/clips/${c.id}`, c);
  const idx = p.clips.findIndex((x) => x.id === c.id);
  if (idx >= 0) p.clips[idx] = saved;
  if (!quiet) toast("Clip recipe saved!");
}

function renderInspectorPane(tab, State, ctx) {
  const c = edState.clip;
  const p = edState.project;
  const pane = $("#edInspector");
  if (!pane || !c) return;

  if (tab === "cap") {
    const cap = c.captions;
    const words = getClipWords().slice(0, 60);
    pane.innerHTML = `
      <div class="sec-label">Caption template</div>
      <div class="tpl-grid">${CAP_STYLES.map((st) => `<button type="button" class="tpl-btn${cap.style === st ? " on" : ""}" data-capst="${st}"><strong>${st}</strong></button>`).join("")}</div>
      <div class="grid-2">
        <label class="field">Font<select id="cpFont">${FONTS.map((f) => `<option ${cap.font === f ? "selected" : ""}>${f}</option>`).join("")}</select></label>
        <label class="field">Position
          <select id="cpPos">
            ${["auto", "top", "middle", "bottom", "custom"].map((v) => `<option value="${v}" ${cap.position === v ? "selected" : ""}>${v}</option>`).join("")}
          </select>
        </label>
      </div>
      <div class="grid-3">
        <label class="field">Text<input type="color" id="cpFg" value="${esc(cap.fg_color)}"></label>
        <label class="field">Active<input type="color" id="cpHi" value="${esc(cap.hi_color)}"></label>
        <label class="field">Keyword<input type="color" id="cpKw" value="${esc(cap.kw_color)}"></label>
      </div>
      <div class="field"><div class="field-head"><span>Size</span><output>${cap.size_pct}%</output></div><input type="range" id="cpSize" min="60" max="170" value="${cap.size_pct}"></div>
      <div class="field"><div class="field-head"><span>Y Height</span><output>${cap.y_pct}%</output></div><input type="range" id="cpY" min="20" max="90" value="${cap.y_pct}"></div>
      <div class="field"><div class="field-head"><span>Words / line</span><output>${cap.words_per_line}</output></div><input type="range" id="cpWpl" min="1" max="8" value="${cap.words_per_line}"></div>
      <label class="switch-row"><span>Uppercase</span><input type="checkbox" id="cpUpper" ${cap.uppercase ? "checked" : ""}></label>
      <label class="switch-row"><span>Dark box behind captions / hook</span><input type="checkbox" id="cpBox" ${cap.box_enabled ? "checked" : ""}></label>
      <label class="switch-row"><span>AI keyword highlights</span><input type="checkbox" id="cpKwOn" ${cap.ai_keywords ? "checked" : ""}></label>
      <label class="switch-row"><span>Hindi → Roman Hinglish</span><input type="checkbox" id="cpHing" ${cap.hinglish ? "checked" : ""}></label>
      <label class="switch-row"><span>Right-to-Left (Arabic / Urdu)</span><input type="checkbox" id="cpRtl" ${cap.rtl ? "checked" : ""}></label>
      <label class="field">Custom keywords (comma-separated)<input id="cpKwList" value="${esc((cap.keywords || []).join(", "))}"></label>
      <div class="row" style="flex-wrap:nowrap">
        <select id="cpTrLang"><option value="original">Translate captions…</option><option>Hinglish</option><option>Spanish</option><option>French</option><option>German</option><option>Portuguese</option><option>Arabic</option><option>Urdu</option><option>Hindi</option><option>Bengali</option><option>Japanese</option><option>Korean</option></select>
        <button type="button" class="btn-sm" id="cpTrBtn">Translate</button>
      </div>
      <div class="row">
        <a href="/api/projects/${esc(p.id)}/clips/${esc(c.id)}/captions.srt" style="text-decoration:none"><button type="button" class="btn-xs">SRT</button></a>
        <a href="/api/projects/${esc(p.id)}/clips/${esc(c.id)}/captions.ass" style="text-decoration:none"><button type="button" class="btn-xs">ASS</button></a>
        <a href="/api/projects/${esc(p.id)}/clips/${esc(c.id)}/captions.vtt" style="text-decoration:none"><button type="button" class="btn-xs">VTT</button></a>
      </div>
      <div class="sec-label">Fix words (click time to seek)</div>
      <div class="stack-sm" style="max-height:210px;overflow-y:auto">
        ${words.map((w, i) => `<div class="word-row"><span class="muted mono" style="cursor:pointer" data-seek="${w.s}">${fmtTimeDec(w.s - c.start)}</span><input data-wi="${i}" value="${esc(w.w)}"><button type="button" class="btn-xs" data-fixall="${esc(w.w)}" title="Fix word everywhere">All</button></div>`).join("")}
      </div>
    `;
    $$("[data-capst]", pane).forEach((b) => { b.onclick = () => { cap.style = b.dataset.capst; renderInspectorPane("cap", State, ctx); drawEditorFrame(); }; });
    $("#cpFont").onchange = (e) => { cap.font = e.target.value; drawEditorFrame(); };
    $("#cpPos").onchange = (e) => { cap.position = e.target.value; drawEditorFrame(); };
    $("#cpFg").oninput = (e) => { cap.fg_color = e.target.value; drawEditorFrame(); };
    $("#cpHi").oninput = (e) => { cap.hi_color = e.target.value; drawEditorFrame(); };
    $("#cpKw").oninput = (e) => { cap.kw_color = e.target.value; drawEditorFrame(); };
    $("#cpSize").oninput = (e) => { cap.size_pct = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = `${cap.size_pct}%`; drawEditorFrame(); };
    $("#cpY").oninput = (e) => { cap.y_pct = Number(e.target.value); cap.position = "custom"; e.target.previousElementSibling.querySelector("output").textContent = `${cap.y_pct}%`; drawEditorFrame(); };
    $("#cpWpl").oninput = (e) => { cap.words_per_line = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = String(cap.words_per_line); drawEditorFrame(); };
    $("#cpUpper").onchange = (e) => { cap.uppercase = e.target.checked; drawEditorFrame(); };
    $("#cpBox").onchange = (e) => { cap.box_enabled = e.target.checked; drawEditorFrame(); };
    $("#cpKwOn").onchange = (e) => { cap.ai_keywords = e.target.checked; };
    $("#cpHing").onchange = (e) => { cap.hinglish = e.target.checked; drawEditorFrame(); };
    $("#cpRtl").onchange = (e) => { cap.rtl = e.target.checked; drawEditorFrame(); };
    $("#cpKwList").onchange = (e) => { cap.keywords = e.target.value.split(",").map((x) => x.trim()).filter(Boolean); };
    $("#cpTrBtn").onclick = async () => {
      const lang = $("#cpTrLang").value;
      if (lang === "original") return;
      try {
        const r = await postJSON(`/api/projects/${p.id}/clips/${c.id}/translate`, { target_language: lang });
        c.words_override = r.words;
        toast(`Translated via ${r.engine}!`);
        renderInspectorPane("cap", State, ctx); drawEditorFrame();
      } catch (err) { toast(err.message, "err"); }
    };
    $$("[data-seek]", pane).forEach((s) => { s.onclick = () => seekTo(Number(s.dataset.seek)); });
    $$("[data-wi]", pane).forEach((inp) => {
      inp.onchange = () => {
        if (!c.words_override) c.words_override = getClipWords().map((x) => ({ ...x }));
        c.words_override[Number(inp.dataset.wi)].w = inp.value;
        drawEditorFrame();
      };
    });
    $$("[data-fixall]", pane).forEach((btn) => {
      btn.onclick = async () => {
        const from = btn.dataset.fixall;
        const to = btn.previousElementSibling.value;
        if (!to || to === from) return;
        const r = await postJSON(`/api/projects/${p.id}/find-replace`, { find: from, replace: to });
        State.project = r.project; edState.project = r.project;
        toast(`Fixed "${from}" → "${to}" (${r.replacements} places)`);
      };
    });
  } else if (tab === "elem") {
    const addBtns = [
      ["title", "Title"], ["text", "Text"], ["label", "Label pill"], ["marker", "Highlighter"],
      ["lower", "Lower third"], ["number", "#1 Badge"], ["part", "Part label"], ["arrow", "Arrow →"],
      ["circle", "Circle"], ["box", "Box"], ["comment", "Comment"], ["subscribe", "Subscribe"], ["follow", "Follow"],
    ];
    pane.innerHTML = `
      <div class="sec-label">Add element at playhead</div>
      <div class="grid-3">${addBtns.map(([k, l]) => `<button type="button" class="btn-sm" data-addov="${k}">${l}</button>`).join("")}</div>
      <div class="row">
        ${["🔥", "😂", "🤯", "💰", "👀", "✅", "🚀", "💯", "⚠️", "🎯"].map((em) => `<button type="button" class="btn-xs" data-addem="${em}">${em}</button>`).join("")}
      </div>
      <button type="button" class="btn-sm" id="ovBrollBtn">+ Upload B-roll image / video cutaway</button>
      <input type="file" id="ovBrollFile" accept="image/*,video/*" hidden>
      <div class="sec-label">Active overlays (${(c.overlays || []).length})</div>
      <div class="stack-sm">
        ${(c.overlays || []).map((ov) => `
          <div class="subcard row-between">
            <input data-ovtxt="${esc(ov.id)}" value="${esc(ov.text || ov.kind)}" style="flex:1;min-height:32px">
            <span class="muted mono">${ov.start.toFixed(1)}–${ov.end.toFixed(1)}s</span>
            <button type="button" class="btn-xs danger" data-ovdel="${esc(ov.id)}">✕</button>
          </div>
        `).join("") || `<p class="muted">No overlays yet.</p>`}
      </div>
    `;
    $$("[data-addov]", pane).forEach((b) => {
      b.onclick = () => {
        const rel = Math.max(0, edState.curT - c.start);
        c.overlays.push({ id: `ov_${Date.now().toString(36)}`, kind: b.dataset.addov, text: b.textContent, start: Number(rel.toFixed(2)), end: Number(Math.min(c.end - c.start, rel + 3).toFixed(2)), x: 0.5, y: 0.28, scale: 1, color: "#ffffff", bg_color: "#0e1210dd", font: "Montserrat", opacity: 1 });
        renderInspectorPane("elem", State, ctx); renderTimeline(); drawEditorFrame();
      };
    });
    $$("[data-addem]", pane).forEach((b) => {
      b.onclick = () => {
        const rel = Math.max(0, edState.curT - c.start);
        c.overlays.push({ id: `ov_${Date.now().toString(36)}`, kind: "sticker", text: b.dataset.addem, start: Number(rel.toFixed(2)), end: Number(Math.min(c.end - c.start, rel + 2).toFixed(2)), x: 0.72, y: 0.25, scale: 1.6, color: "#ffffff", opacity: 1 });
        renderInspectorPane("elem", State, ctx); renderTimeline(); drawEditorFrame();
      };
    });
    $("#ovBrollBtn").onclick = () => $("#ovBrollFile").click();
    $("#ovBrollFile").onchange = async (e) => {
      const f = e.target.files?.[0]; if (!f) return;
      const r = await uploadFile(`/api/assets/upload?category=broll&profile_id=${encodeURIComponent(p.profile_id || "default")}`, f);
      const rel = Math.max(0, edState.curT - c.start);
      c.overlays.push({ id: `ov_${Date.now().toString(36)}`, kind: "broll", text: r.name, asset_path: r.path, mode: "pip", start: Number(rel.toFixed(2)), end: Number(Math.min(c.end - c.start, rel + 3.5).toFixed(2)), x: 0.5, y: 0.26, scale: 1, opacity: 1 });
      toast(`Added B-roll ${r.name}`);
      renderInspectorPane("elem", State, ctx); renderTimeline();
    };
    $$("[data-ovtxt]", pane).forEach((i) => {
      i.oninput = () => { const o = c.overlays.find((x) => x.id === i.dataset.ovtxt); if (o) { o.text = i.value; drawEditorFrame(); } };
    });
    $$("[data-ovdel]", pane).forEach((b) => {
      b.onclick = () => { c.overlays = c.overlays.filter((x) => x.id !== b.dataset.ovdel); renderInspectorPane("elem", State, ctx); renderTimeline(); drawEditorFrame(); };
    });
  } else if (tab === "look") {
    const lk = c.look;
    pane.innerHTML = `
      <div class="sec-label">Color preset</div>
      <div class="grid-4">${LOOKS.map((l) => `<button type="button" class="btn-sm${lk.preset === l ? " btn-mint" : ""}" data-lk="${l}">${l.replace("_", " ")}</button>`).join("")}</div>
      <div class="field"><div class="field-head"><span>Brightness</span><output>${lk.brightness.toFixed(2)}</output></div><input type="range" id="lkB" min="0.6" max="1.4" step="0.02" value="${lk.brightness}"></div>
      <div class="field"><div class="field-head"><span>Contrast</span><output>${lk.contrast.toFixed(2)}</output></div><input type="range" id="lkC" min="0.6" max="1.5" step="0.02" value="${lk.contrast}"></div>
      <div class="field"><div class="field-head"><span>Saturation</span><output>${lk.saturation.toFixed(2)}</output></div><input type="range" id="lkS" min="0" max="2" step="0.05" value="${lk.saturation}"></div>
      <div class="field"><div class="field-head"><span>Temperature</span><output>${lk.temperature.toFixed(2)}</output></div><input type="range" id="lkT" min="-1" max="1" step="0.05" value="${lk.temperature}"></div>
      <div class="field"><div class="field-head"><span>Sharpen</span><output>${lk.sharpen.toFixed(2)}</output></div><input type="range" id="lkSh" min="0" max="1.5" step="0.05" value="${lk.sharpen}"></div>
      <div class="field"><div class="field-head"><span>Vignette</span><output>${Math.round(lk.vignette * 100)}%</output></div><input type="range" id="lkV" min="0" max="1" step="0.05" value="${lk.vignette}"></div>
      <div class="field"><div class="field-head"><span>Film grain</span><output>${Math.round(lk.grain * 100)}%</output></div><input type="range" id="lkG" min="0" max="1" step="0.05" value="${lk.grain}"></div>
      <label class="switch-row"><span>Cinematic black bars</span><input type="checkbox" id="lkBars" ${lk.cinema_bars ? "checked" : ""}></label>
      <label class="field">Cut transition<select id="lkTr">${["zoom", "flash", "whip", "glitch", "dip", "none"].map((x) => `<option ${lk.transition === x ? "selected" : ""}>${x}</option>`).join("")}</select></label>
    `;
    $$("[data-lk]", pane).forEach((b) => { b.onclick = () => { lk.preset = b.dataset.lk; renderInspectorPane("look", State, ctx); drawEditorFrame(); }; });
    const bindRng = (id, key, fmtFn) => { $(id).oninput = (e) => { lk[key] = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = fmtFn(lk[key]); drawEditorFrame(); }; };
    bindRng("#lkB", "brightness", (v) => v.toFixed(2));
    bindRng("#lkC", "contrast", (v) => v.toFixed(2));
    bindRng("#lkS", "saturation", (v) => v.toFixed(2));
    bindRng("#lkT", "temperature", (v) => v.toFixed(2));
    bindRng("#lkSh", "sharpen", (v) => v.toFixed(2));
    bindRng("#lkV", "vignette", (v) => `${Math.round(v * 100)}%`);
    bindRng("#lkG", "grain", (v) => `${Math.round(v * 100)}%`);
    $("#lkBars").onchange = (e) => { lk.cinema_bars = e.target.checked; drawEditorFrame(); };
    $("#lkTr").onchange = (e) => { lk.transition = e.target.value; };
  } else if (tab === "smart") {
    const se = c.smart_edit;
    pane.innerHTML = `
      <label class="switch-row"><span>Cut dead-air pauses (jump cuts)</span><input type="checkbox" id="seCut" ${se.cut_pauses ? "checked" : ""}></label>
      <div class="grid-2">
        <div class="field"><div class="field-head"><span>Min pause</span><output>${se.min_pause_s}s</output></div><input type="range" id="seMinP" min="0.2" max="2" step="0.05" value="${se.min_pause_s}"></div>
        <div class="field"><div class="field-head"><span>Silence dB</span><output>${se.silence_db}</output></div><input type="range" id="seDb" min="-50" max="-18" step="1" value="${se.silence_db}"></div>
      </div>
      <label class="switch-row"><span>Keep dramatic beat before payoff</span><input type="checkbox" id="seBeat" ${se.keep_dramatic_beat ? "checked" : ""}></label>
      <label class="switch-row"><span>Remove filler words ("um", "uh")</span><input type="checkbox" id="seFill" ${se.remove_fillers ? "checked" : ""}></label>
      <label class="switch-row"><span>Cold-open hook replay + white flash</span><input type="checkbox" id="seCo" ${se.cold_open_replay ? "checked" : ""}></label>
      <label class="switch-row"><span>Auto punch-in zooms on emphasis</span><input type="checkbox" id="sePunch" ${se.auto_punch_ins ? "checked" : ""}></label>
      <div class="row">
        <button type="button" class="btn-sm" id="seAddZm">+ Manual Zoom at playhead</button>
        <button type="button" class="btn-sm" id="seAimZm">Aim zoom on video</button>
        <button type="button" class="btn-sm" id="seFindAct">Find gameplay action zooms</button>
      </div>
      <div class="sec-label">Hook line &amp; Title</div>
      <label class="switch-row"><span>Show hook line on opening</span><input type="checkbox" id="seHook" ${se.hook_line_enabled ? "checked" : ""}></label>
      <label class="switch-row"><span>Keep title across whole clip</span><input type="checkbox" id="seTitle" ${se.persistent_title ? "checked" : ""}></label>
      <label class="field">Hook / Top title text<input id="seHookTxt" value="${esc(c.hook_title)}"></label>
      <div class="sec-label">Progress bar</div>
      <label class="switch-row"><span>Show progress bar</span><input type="checkbox" id="seProg" ${se.progress_bar ? "checked" : ""}></label>
      <div class="grid-2">
        <label class="field">Color<input type="color" id="seProgCol" value="${esc(se.progress_color)}"></label>
        <label class="field">Placement<select id="seProgPos"><option value="bottom" ${se.progress_pos === "bottom" ? "selected" : ""}>Bottom</option><option value="top" ${se.progress_pos === "top" ? "selected" : ""}>Top</option></select></label>
      </div>
      <div class="sec-label">Trim exact source bounds</div>
      <div class="grid-2">
        <label class="field">Start (s)<input type="number" id="seS" step="0.1" value="${c.start}"></label>
        <label class="field">End (s)<input type="number" id="seE" step="0.1" value="${c.end}"></label>
      </div>
    `;
    $("#seCut").onchange = (e) => { se.cut_pauses = e.target.checked; };
    $("#seMinP").oninput = (e) => { se.min_pause_s = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = `${se.min_pause_s}s`; };
    $("#seDb").oninput = (e) => { se.silence_db = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = String(se.silence_db); };
    $("#seBeat").onchange = (e) => { se.keep_dramatic_beat = e.target.checked; };
    $("#seFill").onchange = (e) => { se.remove_fillers = e.target.checked; };
    $("#seCo").onchange = (e) => { se.cold_open_replay = e.target.checked; };
    $("#sePunch").onchange = (e) => { se.auto_punch_ins = e.target.checked; };
    $("#seHook").onchange = (e) => { se.hook_line_enabled = e.target.checked; drawEditorFrame(); };
    $("#seTitle").onchange = (e) => { se.persistent_title = e.target.checked; drawEditorFrame(); };
    $("#seHookTxt").oninput = (e) => { c.hook_title = e.target.value; drawEditorFrame(); };
    $("#seProg").onchange = (e) => { se.progress_bar = e.target.checked; drawEditorFrame(); };
    $("#seProgCol").oninput = (e) => { se.progress_color = e.target.value; drawEditorFrame(); };
    $("#seProgPos").onchange = (e) => { se.progress_pos = e.target.value; drawEditorFrame(); };
    $("#seS").onchange = (e) => { c.start = Math.max(0, Number(e.target.value)); renderTimeline(); drawEditorFrame(); };
    $("#seE").onchange = (e) => { c.end = Math.max(c.start + 1, Number(e.target.value)); renderTimeline(); drawEditorFrame(); };
    $("#seAddZm").onclick = addZoomAtPlayhead;
    $("#seAimZm").onclick = () => { edState.canvasMode = edState.canvasMode === "aim_zoom" ? "view" : "aim_zoom"; drawEditorFrame(); toast("Click the preview frame to aim the zoom!"); };
    $("#seFindAct").onclick = async () => {
      try {
        const r = await postJSON(`/api/projects/${p.id}/clips/${c.id}/action-zooms`);
        c.zooms = [...c.zooms.filter((z) => z.source !== "auto_action"), ...r.zooms];
        renderTimeline();
        toast(`Found ${r.zooms.length} action zoom(s)!`);
      } catch (err) { toast(err.message, "err"); }
    };
  } else if (tab === "audio") {
    const au = c.audio;
    pane.innerHTML = `
      <label class="field">Voice boost over game/background
        <select id="auVb">
          <option value="off" ${au.voice_boost === "off" ? "selected" : ""}>Off</option>
          <option value="light" ${au.voice_boost === "light" ? "selected" : ""}>Light (EQ + gentle mid focus)</option>
          <option value="strong" ${au.voice_boost === "strong" ? "selected" : ""}>Strong (mid/side game ducking + presence)</option>
        </select>
      </label>
      <label class="field">Target loudness (2-pass EBU R128)
        <select id="auLn">
          <option value="social_14" ${au.loudness === "social_14" ? "selected" : ""}>−14 LUFS (Shorts / TikTok / Reels)</option>
          <option value="podcast_16" ${au.loudness === "podcast_16" ? "selected" : ""}>−16 LUFS (Podcast)</option>
          <option value="gaming_11" ${au.loudness === "gaming_11" ? "selected" : ""}>−11 LUFS (Loud gaming)</option>
          <option value="off" ${au.loudness === "off" ? "selected" : ""}>Off</option>
        </select>
      </label>
      <div class="field"><div class="field-head"><span>Master gain</span><output>${au.master_gain_db} dB</output></div><input type="range" id="auMg" min="-12" max="12" step="0.5" value="${au.master_gain_db}"></div>
      <div class="sec-label">Music &amp; Ducking</div>
      <label class="switch-row"><span>Background music bed</span><input type="checkbox" id="auMus" ${au.music_enabled ? "checked" : ""}></label>
      <label class="switch-row"><span>Auto-duck music under speech</span><input type="checkbox" id="auDuck" ${au.music_ducking ? "checked" : ""}></label>
      <div class="field"><div class="field-head"><span>Music level</span><output>${Math.round(au.music_volume * 100)}%</output></div><input type="range" id="auMv" min="0" max="0.6" step="0.02" value="${au.music_volume}"></div>
      <div class="sec-label">Sound Effects</div>
      <label class="field">Built-in SFX (whoosh / boom / impact)
        <select id="auSfx">
          <option value="subtle" ${au.sfx_mode === "subtle" ? "selected" : ""}>Subtle</option>
          <option value="punchy" ${au.sfx_mode === "punchy" ? "selected" : ""}>Punchy</option>
          <option value="off" ${au.sfx_mode === "off" ? "selected" : ""}>Off</option>
        </select>
      </label>
      <label class="switch-row"><span>Trigger custom word sounds from Assets</span><input type="checkbox" id="auCust" ${au.custom_sounds_enabled ? "checked" : ""}></label>
    `;
    $("#auVb").onchange = (e) => { au.voice_boost = e.target.value; };
    $("#auLn").onchange = (e) => { au.loudness = e.target.value; };
    $("#auMg").oninput = (e) => { au.master_gain_db = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = `${au.master_gain_db} dB`; };
    $("#auMus").onchange = (e) => { au.music_enabled = e.target.checked; };
    $("#auDuck").onchange = (e) => { au.music_ducking = e.target.checked; };
    $("#auMv").oninput = (e) => { au.music_volume = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = `${Math.round(au.music_volume * 100)}%`; };
    $("#auSfx").onchange = (e) => { au.sfx_mode = e.target.value; };
    $("#auCust").onchange = (e) => { au.custom_sounds_enabled = e.target.checked; };
  } else if (tab === "frame") {
    const fr = c.frame;
    pane.innerHTML = `
      <div class="grid-2">
        <label class="field">Aspect<select id="frAsp">${["9:16", "4:5", "1:1", "16:9"].map((a) => `<option ${fr.aspect === a ? "selected" : ""}>${a}</option>`).join("")}</select></label>
        <label class="field">Resolution<select id="frRes">${["720p", "1080p", "1440p", "source"].map((a) => `<option ${fr.resolution === a ? "selected" : ""}>${a}</option>`).join("")}</select></label>
        <label class="field">FPS<select id="frFps">${["source", "30", "60"].map((a) => `<option ${fr.fps === a ? "selected" : ""}>${a}</option>`).join("")}</select></label>
        <label class="field">Layout<select id="frLay">${["auto", "fill", "stacked", "split", "fit", "center"].map((a) => `<option ${fr.layout === a ? "selected" : ""}>${a}</option>`).join("")}</select></label>
      </div>
      <label class="field">Speaker tracking<select id="frTrk">${["face", "speaker", "manual", "center"].map((a) => `<option ${fr.track_mode === a ? "selected" : ""}>${a}</option>`).join("")}</select></label>
      <div class="field"><div class="field-head"><span>Base zoom</span><output>${Math.round(fr.base_zoom * 100)}%</output></div><input type="range" id="frBz" min="1" max="1.9" step="0.05" value="${fr.base_zoom}"></div>
      <div class="field"><div class="field-head"><span>Webcam / Gameplay split ratio</span><output>${Math.round(fr.split_ratio * 100)}%</output></div><input type="range" id="frSr" min="0.24" max="0.62" step="0.02" value="${fr.split_ratio}"></div>
      <label class="switch-row"><span>Show TikTok / Shorts / Reels safe-zone</span><input type="checkbox" id="frSafe" ${fr.show_safe_zones ? "checked" : ""}></label>
      <div class="row">
        <button type="button" class="btn-sm" id="frMarkWb">Mark webcam box</button>
        <button type="button" class="btn-sm" id="frWbAll">Use webcam box for all clips</button>
      </div>
    `;
    $("#frAsp").onchange = (e) => { fr.aspect = e.target.value; drawEditorFrame(); };
    $("#frRes").onchange = (e) => { fr.resolution = e.target.value; };
    $("#frFps").onchange = (e) => { fr.fps = e.target.value; };
    $("#frLay").onchange = (e) => { fr.layout = e.target.value; drawEditorFrame(); };
    $("#frTrk").onchange = (e) => { fr.track_mode = e.target.value; drawEditorFrame(); };
    $("#frBz").oninput = (e) => { fr.base_zoom = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = `${Math.round(fr.base_zoom * 100)}%`; drawEditorFrame(); };
    $("#frSr").oninput = (e) => { fr.split_ratio = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = `${Math.round(fr.split_ratio * 100)}%`; drawEditorFrame(); };
    $("#frSafe").onchange = (e) => { fr.show_safe_zones = e.target.checked; drawEditorFrame(); };
    $("#frMarkWb").onclick = () => { edState.canvasMode = edState.canvasMode === "webcam" ? "view" : "webcam"; drawEditorFrame(); toast("Drag on the video frame to mark your webcam."); };
    $("#frWbAll").onclick = async () => {
      if (!fr.webcam_box) return toast("Mark a webcam box first.", "err");
      await postJSON(`/api/projects/${p.id}/apply-webcam-all`, { webcam_box: fr.webcam_box });
      toast("Applied webcam box to every clip in this project!");
    };
  } else if (tab === "brand") {
    const br = c.brand;
    pane.innerHTML = `
      <div class="sec-label">Logo watermark</div>
      <div class="row">
        <button type="button" class="btn-sm" id="brUpload">Upload logo PNG/SVG</button>
        <button type="button" class="btn-sm btn-danger" id="brClear">Clear</button>
        <input type="file" id="brFile" accept="image/*" hidden>
      </div>
      <label class="field">Logo corner<select id="brPos">${["tl", "tr", "bl", "br"].map((v) => `<option value="${v}" ${br.logo_pos === v ? "selected" : ""}>${v.toUpperCase()}</option>`).join("")}</select></label>
      <div class="field"><div class="field-head"><span>Logo size</span><output>${br.logo_size_pct}%</output></div><input type="range" id="brSz" min="6" max="28" value="${br.logo_size_pct}"></div>
      <div class="field"><div class="field-head"><span>Logo opacity</span><output>${Math.round(br.logo_opacity * 100)}%</output></div><input type="range" id="brOp" min="0.2" max="1" step="0.05" value="${br.logo_opacity}"></div>
      <div class="sec-label">End-card Call To Action</div>
      <label class="switch-row"><span>Show end card</span><input type="checkbox" id="brCta" ${br.cta_enabled ? "checked" : ""}></label>
      <label class="field">CTA text<input id="brCtaTxt" value="${esc(br.cta_text)}"></label>
      <label class="field">Handle<input id="brHandle" value="${esc(br.cta_handle)}" placeholder="@yourchannel"></label>
    `;
    $("#brUpload").onclick = () => $("#brFile").click();
    $("#brFile").onchange = async (e) => {
      const f = e.target.files?.[0]; if (!f) return;
      const r = await uploadFile(`/api/assets/upload?category=logos&profile_id=${encodeURIComponent(p.profile_id || "default")}`, f);
      br.logo_path = r.path;
      toast(`Logo uploaded: ${r.name}`);
    };
    $("#brClear").onclick = () => { br.logo_path = null; toast("Logo removed."); };
    $("#brPos").onchange = (e) => { br.logo_pos = e.target.value; };
    $("#brSz").oninput = (e) => { br.logo_size_pct = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = `${br.logo_size_pct}%`; };
    $("#brOp").oninput = (e) => { br.logo_opacity = Number(e.target.value); e.target.previousElementSibling.querySelector("output").textContent = `${Math.round(br.logo_opacity * 100)}%`; };
    $("#brCta").onchange = (e) => { br.cta_enabled = e.target.checked; drawEditorFrame(); };
    $("#brCtaTxt").oninput = (e) => { br.cta_text = e.target.value; drawEditorFrame(); };
    $("#brHandle").oninput = (e) => { br.cta_handle = e.target.value; drawEditorFrame(); };
  } else if (tab === "score") {
    const sc = c.scorecard || {};
    const seo = c.seo || {};
    pane.innerHTML = `
      <div class="row" style="gap:14px">
        ${scoreRingHTML(sc.total || 0, 56)}
        <div><strong>${esc(sc.grade || "Clip")}</strong><p class="muted">${esc(sc.why || "")}</p></div>
      </div>
      <button type="button" class="btn-mint" id="aiCoachBtn">Review clip &amp; generate SEO with AI</button>
      <div id="aiCoachBody" class="stack-sm">
        ${(seo.hook_variants || []).length ? `<div class="sec-label">Hook A/B variants</div><div class="row">${seo.hook_variants.map((h) => `<button type="button" class="btn-chip" data-usehook="${esc(h)}">${esc(h)}</button>`).join("")}</div>` : ""}
        ${(seo.coach_tips || []).length ? `<div class="sec-label">Coach tips</div><ul style="margin:0;padding-left:18px;font-size:12.5px">${seo.coach_tips.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}
        <label class="field">YouTube Shorts Title<input id="seoYt" value="${esc(seo.youtube_title || c.title)}"></label>
        <label class="field">TikTok Caption<textarea id="seoTt" rows="2">${esc(seo.tiktok_caption || "")}</textarea></label>
        <label class="field">Reels Caption<textarea id="seoIg" rows="2">${esc(seo.reels_caption || "")}</textarea></label>
        <label class="field">LinkedIn / X<textarea id="seoX" rows="2">${esc(seo.x_post || seo.linkedin_post || "")}</textarea></label>
      </div>
    `;
    $("#aiCoachBtn").onclick = async () => {
      $("#aiCoachBtn").textContent = "Thinking…";
      try {
        const r = await postJSON(`/api/projects/${p.id}/clips/${c.id}/coach`);
        c.seo = r.seo;
        toast(`AI Coach complete (${r.engine})!`);
        renderInspectorPane("score", State, ctx);
      } catch (err) { toast(err.message, "err"); }
    };
    $$("[data-usehook]", pane).forEach((b) => { b.onclick = () => { c.hook_title = b.dataset.usehook; drawEditorFrame(); toast("Applied hook title!"); }; });
    $("#seoYt").oninput = (e) => { c.seo.youtube_title = e.target.value; c.title = e.target.value; };
    $("#seoTt").oninput = (e) => { c.seo.tiktok_caption = e.target.value; };
    $("#seoIg").oninput = (e) => { c.seo.reels_caption = e.target.value; };
    $("#seoX").oninput = (e) => { c.seo.x_post = e.target.value; };
  }
  initRanges(pane);
}

export function renderEditorView(State, ctx) {
  const root = $("#view-editor");
  const proj = State.project;
  const clip = State.clip || proj?.clips?.[0];
  if (!proj || !clip) {
    root.innerHTML = `<div class="view"><div class="card stack" style="text-align:center;padding:48px"><h2>No clip selected</h2><p class="muted">Select a clip from Clips to open the precision studio editor.</p><div><button class="btn-go" id="edGoClips">Open Clips</button></div></div></div>`;
    $("#edGoClips").onclick = () => ctx.navigate("clips");
    return;
  }
  edState.project = proj;
  edState.clip = clip;
  edState.curT = clip.start;
  edState.playing = false;
  cancelAnimationFrame(edState.raf);

  root.innerHTML = `
    <div class="editor-shell">
      <div class="editor-bar">
        <button type="button" class="btn-sm" id="edBack">← Clips</button>
        <h2>${esc(clip.title)}</h2>
        <button type="button" class="btn-sm" id="edApplyAll">Apply style to all</button>
        <button type="button" class="btn-sm" id="edSave">Save</button>
        <button type="button" class="btn-sm" id="edRenderLocal">Fast Local Render</button>
        <button type="button" class="btn-mint btn-sm" id="edRenderTarget">Render (${esc(State.settings?.default_render_target || "colab_t4")})</button>
      </div>
      <div class="editor-body">
        <div class="editor-stage-col">
          <div class="canvas-area">
            <canvas id="edCanvas"></canvas>
            <video id="edVideo" muted playsinline preload="metadata" hidden></video>
          </div>
          <div class="transport">
            <button type="button" class="icon-btn" id="edPlay" style="background:#ffffff18;color:#fff;border-color:#ffffff24">▶</button>
            <input type="range" id="edSeek" min="0" max="1000" value="0" aria-label="Seek playhead">
            <span id="edTime">0:00.0 / 0:00.0</span>
          </div>
          <div class="timeline">
            <div class="tl-bar">
              <button type="button" id="tlUndo">↶ Undo</button>
              <button type="button" id="tlRedo">↷ Redo</button>
              <button type="button" id="tlSplit">Split (S)</button>
              <button type="button" id="tlDel">Delete (Del)</button>
              <label style="display:inline-flex;align-items:center;gap:4px;font-size:11.5px">Speed
                <select id="tlSpeed" style="width:auto;min-height:24px;padding:1px 6px;font-size:11.5px;background:#1a201d">
                  <option value="0.5">0.5×</option><option value="0.75">0.75×</option><option value="1" selected>1×</option>
                  <option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option><option value="3">3×</option>
                </select>
              </label>
              <label style="display:inline-flex;align-items:center;gap:4px;font-size:11.5px">Vol
                <input type="range" id="tlVol" min="0" max="200" value="100" style="width:74px">
              </label>
              <label style="margin-left:auto;display:inline-flex;align-items:center;gap:4px;font-size:11.5px">Zoom
                <input type="range" id="tlZoom" min="15" max="120" value="45" style="width:80px">
              </label>
            </div>
            <div class="tl-scroll">
              <div class="tl-inner" id="tlInner">
                <div class="tl-ruler" id="tlRuler"></div>
                <div class="tl-track tl-track-vid" id="tlVid"></div>
                <div class="tl-track tl-track-wave"><canvas id="tlWaveCanvas" style="width:100%;height:24px;display:block"></canvas></div>
                <div class="tl-track tl-track-cap" id="tlCap"></div>
                <div class="tl-track tl-track-ov" id="tlOv"></div>
                <div class="tl-track tl-track-zm" id="tlZm"></div>
                <div class="tl-ph" id="tlPh"></div>
              </div>
            </div>
          </div>
        </div>
        <aside class="editor-side">
          <div class="tablist" role="tablist" aria-label="Editor inspector">
            ${TABS.map(([id, label], i) => `<button type="button" role="tab" data-tab="${id}" aria-selected="${i === 0 ? "true" : "false"}">${label}</button>`).join("")}
          </div>
          <div class="inspector-scroll" id="edInspector"></div>
        </aside>
      </div>
    </div>
  `;

  const videoEl = $("#edVideo");
  edState.videoEl = videoEl;
  if (proj.media?.path) {
    videoEl.src = mediaUrl(proj.media.path);
    videoEl.onloadeddata = () => seekTo(clip.start);
  }
  drawEditorFrame();
  renderTimeline();
  renderInspectorPane("cap", State, ctx);
  initRanges(root);

  // Canvas pointer interactions (webcam box drag, zoom aiming, manual pan)
  const cv = $("#edCanvas");
  cv.onpointerdown = (e) => {
    const r = cv.getBoundingClientRect();
    const nx = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
    const ny = Math.max(0, Math.min(1, (e.clientY - r.top) / r.height));
    if (edState.canvasMode === "aim_zoom") {
      const z = clip.zooms.find((x) => x.id === edState.selectedZoomId) || clip.zooms[clip.zooms.length - 1];
      if (z) { z.aim_x = Number(nx.toFixed(3)); z.aim_y = Number(ny.toFixed(3)); toast(`Zoom aimed at (${Math.round(nx * 100)}%, ${Math.round(ny * 100)}%)`); }
      edState.canvasMode = "view";
      drawEditorFrame();
    } else if (edState.canvasMode === "webcam") {
      edState.dragStart = { x: nx, y: ny };
    } else if (clip.frame.track_mode === "manual") {
      clip.frame.manual_pan_x = nx; clip.frame.manual_pan_y = ny; drawEditorFrame();
    }
  };
  cv.onpointerup = (e) => {
    if (edState.canvasMode === "webcam" && edState.dragStart) {
      const r = cv.getBoundingClientRect();
      const nx = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
      const ny = Math.max(0, Math.min(1, (e.clientY - r.top) / r.height));
      const x = Math.min(edState.dragStart.x, nx), y = Math.min(edState.dragStart.y, ny);
      const w = Math.max(0.12, Math.abs(nx - edState.dragStart.x));
      const h = Math.max(0.12, Math.abs(ny - edState.dragStart.y));
      clip.frame.webcam_box = { x: Number(x.toFixed(3)), y: Number(y.toFixed(3)), w: Number(w.toFixed(3)), h: Number(h.toFixed(3)) };
      clip.frame.layout = "stacked";
      edState.dragStart = null; edState.canvasMode = "view";
      drawEditorFrame(); toast("Webcam box saved! Switch Frame tab to apply to all clips.");
    }
  };

  // Tabs
  $$("[role='tab']", root).forEach((tb) => {
    tb.onclick = () => {
      $$("[role='tab']", root).forEach((x) => x.setAttribute("aria-selected", String(x === tb)));
      renderInspectorPane(tb.dataset.tab, State, ctx);
    };
  });

  // Transport & timeline bar
  $("#edPlay").onclick = togglePlay;
  $("#edSeek").oninput = (e) => seekTo(clip.start + (Number(e.target.value) / 1000) * (clip.end - clip.start));
  $("#tlRuler").onclick = (e) => {
    const r = $("#tlRuler").getBoundingClientRect();
    seekTo(clip.start + (e.clientX - r.left) / edState.zoomPxPerSec);
  };
  $("#tlUndo").onclick = undoEdit;
  $("#tlRedo").onclick = redoEdit;
  $("#tlSplit").onclick = splitAtPlayhead;
  $("#tlDel").onclick = deleteSelectedPiece;
  $("#tlSpeed").onchange = (e) => { const pc = clip.pieces[edState.selectedPieceIdx]; if (pc) { pc.speed = Number(e.target.value); renderTimeline(); } };
  $("#tlVol").oninput = (e) => { const pc = clip.pieces[edState.selectedPieceIdx]; if (pc) { pc.volume = Number(e.target.value) / 100; renderTimeline(); } };
  $("#tlZoom").oninput = (e) => { edState.zoomPxPerSec = Number(e.target.value); renderTimeline(); };

  // Header actions
  $("#edBack").onclick = () => { cancelAnimationFrame(edState.raf); videoEl.pause(); ctx.navigate("clips"); };
  $("#edSave").onclick = () => saveClip(false);
  $("#edApplyAll").onclick = async () => {
    await saveClip(true);
    const r = await postJSON(`/api/projects/${proj.id}/apply-style-all`, { source_clip_id: clip.id });
    toast(`Applied style to ${r.updated} other clip(s)!`);
  };
  $("#edRenderLocal").onclick = async () => {
    await saveClip(true);
    const target = State.system?.local?.h264_nvenc ? "local_gpu" : "local_cpu";
    await postJSON(`/api/projects/${proj.id}/render`, { clip_ids: [clip.id], target, quality: "balanced" });
    toast(`Rendering clip locally (${target})…`);
  };
  $("#edRenderTarget").onclick = async () => {
    await saveClip(true);
    const target = State.settings?.default_render_target || "colab_t4";
    if (target.startsWith("colab_") && !State.system?.colab?.authenticated) { ctx.openColabAuthModal(); return; }
    await postJSON(`/api/projects/${proj.id}/render`, { clip_ids: [clip.id], target, quality: State.settings?.default_quality || "t4_ultra" });
    toast(`Queued render on ${target}!`);
  };
}
