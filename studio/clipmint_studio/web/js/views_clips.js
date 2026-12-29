// Clips Grid (scorecards, batch select, Find & Replace, custom clip) & Transcript Studio views
import { mediaUrl, postJSON, putJSON } from "./api.js";
import { $, $$, esc, fmtTime, scoreRingHTML, toast } from "./widgets.js";

function scorecardBarsHTML(sc) {
  const fields = [
    ["Hook", sc.hook], ["Moment", sc.moment], ["Look", sc.look],
    ["Energy", sc.energy], ["Pace", sc.pace], ["Chat", sc.chat],
  ].filter(([, v]) => v != null && v > 0);
  if (!fields.length) return "";
  return `<div class="score-bars">${fields.map(([k, v]) => `
    <div class="sb-item">
      <div class="row-between"><span>${k}</span><strong>${v}</strong></div>
      <div class="sb-track"><i style="width:${Math.min(100, v)}%"></i></div>
    </div>`).join("")}</div>`;
}

export function renderClipsView(State, ctx) {
  const root = $("#view-clips");
  const proj = State.project;
  if (!proj) {
    root.innerHTML = `<div class="card stack" style="text-align:center;padding:48px"><h2>No project loaded</h2><p class="muted">Create a project or open one from Library.</p><div><button class="btn-go" id="clGoCreate">Go to Create</button></div></div>`;
    $("#clGoCreate").onclick = () => ctx.navigate("create");
    return;
  }

  let clips = [...(proj.clips || [])];
  root.innerHTML = `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2>${esc(proj.name)}</h2>
          <p class="muted">${clips.length} clips · Kind: <strong>${esc(proj.detected_kind)}</strong> · Lang: ${esc(proj.detected_language || proj.language)}</p>
        </div>
        <div class="row">
          <select id="clSort" style="width:auto;min-height:36px">
            <option value="score">Sort: Virality score</option>
            <option value="hook">Sort: Strongest hook</option>
            <option value="energy">Sort: Most energy</option>
            <option value="time">Sort: Timeline order</option>
            <option value="short">Sort: Shortest first</option>
          </select>
          <button type="button" class="btn-sm" id="clHandoffBtn">Antigravity Handoff</button>
          <button type="button" class="btn-sm" id="clFindToggle">Find &amp; Replace</button>
          <button type="button" class="btn-mint" id="clRenderBatch">Render selected (${clips.filter((c) => c.selected).length})</button>
          <a href="/api/projects/${esc(proj.id)}/export-zip" style="text-decoration:none"><button type="button" class="btn-sm">Download ZIP</button></a>
        </div>
      </div>

      <div id="clFindBox" class="card row" hidden>
        <input id="clFind" placeholder="Find word (e.g. clip mint)" style="max-width:260px">
        <input id="clRep" placeholder="Replace with (e.g. ClipMint)" style="max-width:260px">
        <button type="button" class="btn-go btn-sm" id="clFindGo">Replace in all clips</button>
      </div>

      <div class="clips-grid" id="clGrid"></div>
    </div>
  `;

  const paintGrid = () => {
    const mode = $("#clSort").value;
    const sorted = [...(proj.clips || [])].sort((a, b) => {
      if (mode === "hook") return (b.scorecard?.hook || 0) - (a.scorecard?.hook || 0);
      if (mode === "energy") return (b.scorecard?.energy || 0) - (a.scorecard?.energy || 0);
      if (mode === "time") return a.start - b.start;
      if (mode === "short") return (a.end - a.start) - (b.end - b.start);
      return (b.scorecard?.total || 0) - (a.scorecard?.total || 0);
    });
    const grid = $("#clGrid");
    if (!sorted.length) {
      grid.innerHTML = `<div class="card muted">No clips yet. Use Antigravity Handoff or open Transcript Studio to cut custom clips.</div>`;
      return;
    }
    grid.innerHTML = sorted.map((c) => `
      <article class="clip-card" data-cid="${esc(c.id)}">
        <div class="clip-thumb" data-open="${esc(c.id)}">
          ${c.cover_jpg ? `<img src="${mediaUrl(c.cover_jpg)}" alt="${esc(c.title)}">` : `<div style="display:grid;place-items:center;height:100%;color:#8da095;font-size:13px">${esc(c.captions?.style || "hustle").toUpperCase()} · ${esc(c.frame?.aspect || "9:16")}</div>`}
          <input type="checkbox" class="sel-box" data-sel="${esc(c.id)}" ${c.selected ? "checked" : ""} aria-label="Select clip">
          <span class="badge-tr">${fmtTime(c.start)}–${fmtTime(c.end)} (${Math.round(c.end - c.start)}s)</span>
          <div class="ring-pos">${scoreRingHTML(c.scorecard?.total || 0, 48)}</div>
        </div>
        <div class="clip-body">
          <div class="row-between">
            <h3 style="font-size:15px">${esc(c.title)}</h3>
          </div>
          <div class="row">
            <span class="tag">${esc(c.scorecard?.grade || "Clip")}</span>
            ${c.output_mp4 ? `<span class="tag mint">Rendered</span>` : `<span class="tag">Draft</span>`}
            ${c.reaction_mood ? `<span class="tag amber">${esc(c.reaction_mood)}</span>` : ""}
          </div>
          ${scorecardBarsHTML(c.scorecard || {})}
          <p class="muted" style="font-size:12.5px">${esc(c.scorecard?.why || "")}</p>
          <div class="row" style="margin-top:auto">
            <button type="button" class="btn-go btn-sm" style="flex:1" data-open="${esc(c.id)}">Open Editor</button>
            ${c.output_mp4 ? `<a href="${mediaUrl(c.output_mp4)}" download="${esc(c.id)}.mp4" style="text-decoration:none"><button type="button" class="btn-sm">MP4</button></a>` : ""}
          </div>
        </div>
      </article>
    `).join("");

    $$("[data-open]", grid).forEach((el) => {
      el.onclick = (e) => {
        if (e.target.matches("input.sel-box")) return;
        const found = proj.clips.find((x) => x.id === el.dataset.open);
        if (found) { State.clip = found; ctx.navigate("editor"); }
      };
    });
    $$("[data-sel]", grid).forEach((cb) => {
      cb.onchange = async () => {
        const found = proj.clips.find((x) => x.id === cb.dataset.sel);
        if (!found) return;
        found.selected = cb.checked;
        await putJSON(`/api/projects/${proj.id}/clips/${found.id}`, found);
        $("#clRenderBatch").textContent = `Render selected (${proj.clips.filter((c) => c.selected).length})`;
      };
    });
  };
  paintGrid();

  $("#clSort").onchange = paintGrid;
  $("#clFindToggle").onclick = () => { $("#clFindBox").hidden = !$("#clFindBox").hidden; };
  $("#clHandoffBtn").onclick = () => ctx.openHandoffModal(proj.id);

  $("#clFindGo").onclick = async () => {
    const find = $("#clFind").value.trim();
    const replace = $("#clRep").value;
    if (!find) return;
    const r = await postJSON(`/api/projects/${proj.id}/find-replace`, { find, replace });
    State.project = r.project;
    toast(`Replaced ${r.replacements} occurrence(s) across transcript & clips!`);
    paintGrid();
  };

  $("#clRenderBatch").onclick = async () => {
    const ids = proj.clips.filter((c) => c.selected).map((c) => c.id);
    if (!ids.length) return toast("Select at least one clip.", "err");
    const target = State.settings?.default_render_target || "local_cpu";
    if (target.startsWith("colab_") && !State.system?.colab?.authenticated) {
      ctx.openColabAuthModal();
      return;
    }
    try {
      await postJSON(`/api/projects/${proj.id}/render`, { clip_ids: ids, target, quality: State.settings?.default_quality || "t4_ultra" });
      toast(`Queued ${ids.length} clip(s) on ${target}!`);
    } catch (e) {
      toast(e.message, "err");
    }
  };
}

export function renderTranscriptView(State, ctx) {
  const root = $("#view-transcript");
  const proj = State.project;
  if (!proj) {
    root.innerHTML = `<div class="card stack" style="text-align:center;padding:48px"><h2>No transcript loaded</h2><p class="muted">Analyze a video first.</p></div>`;
    return;
  }

  root.innerHTML = `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2>Transcript Studio</h2>
          <p class="muted">${(proj.transcript || []).length} segments · Highlight any text or enter timestamps to create a custom clip.</p>
        </div>
        <div class="row">
          <input id="txSearch" placeholder="Search spoken words…" style="width:240px;min-height:36px">
          <button type="button" class="btn-mint btn-sm" id="txMakeClip">Turn selection into clip</button>
        </div>
      </div>

      <div class="card stack-sm">
        <div class="row">
          <label class="field" style="width:130px">Custom start (s)<input id="txCS" type="number" step="0.1" value="0"></label>
          <label class="field" style="width:130px">Custom end (s)<input id="txCE" type="number" step="0.1" value="30"></label>
          <label class="field" style="flex:1">Title<input id="txCT" placeholder="My custom moment"></label>
          <button type="button" class="btn-go btn-sm" id="txAddCustom" style="align-self:end;min-height:40px">Add custom clip</button>
        </div>
      </div>

      ${proj.energy_curve?.length ? `
        <div class="card stack-sm">
          <span class="sec-label" style="margin:0">Audio Energy Curve</span>
          <canvas id="txWave" width="1200" height="64" style="width:100%;height:56px;border-radius:8px;background:var(--surface-2)"></canvas>
        </div>` : ""}

      <div class="card">
        <div class="tx-list" id="txList"></div>
      </div>
    </div>
  `;

  if (proj.energy_curve?.length) {
    const cv = $("#txWave");
    const c = cv.getContext("2d");
    const pts = proj.energy_curve;
    c.fillStyle = "#12b76a";
    const bw = cv.width / pts.length;
    pts.forEach((v, i) => {
      const h = Math.max(2, v * (cv.height - 6));
      c.fillRect(i * bw, cv.height - h, Math.max(1, bw - 0.5), h);
    });
  }

  const paintList = (query = "") => {
    const q = query.trim().toLowerCase();
    const list = $("#txList");
    const clips = proj.clips || [];
    list.innerHTML = (proj.transcript || []).map((sg) => {
      const inClip = clips.some((c) => c.end > sg.s && c.start < sg.e);
      const wordsHtml = (sg.words?.length ? sg.words : [{ w: sg.text, s: sg.s, e: sg.e }]).map((w) => {
        const hit = q && w.w.toLowerCase().includes(q);
        return `<span class="tx-word${hit ? " hit" : ""}" data-s="${w.s}" data-e="${w.e}">${esc(w.w)}</span>`;
      }).join(" ");
      return `<div class="tx-seg${inClip ? " inclip" : ""}">
        <span class="muted mono">${fmtTime(sg.s)}</span>
        <div>${wordsHtml}</div>
      </div>`;
    }).join("") || `<p class="muted">No transcript segments yet.</p>`;

    $$(".tx-word", list).forEach((sp) => {
      sp.onclick = () => {
        $("#txCS").value = Number(sp.dataset.s).toFixed(1);
        $("#txCE").value = Math.min(proj.media.duration || Number(sp.dataset.e) + 25, Number(sp.dataset.s) + 30).toFixed(1);
      };
    });
  };
  paintList();
  $("#txSearch").addEventListener("input", (e) => paintList(e.target.value));

  $("#txAddCustom").onclick = async () => {
    const start = Number($("#txCS").value || 0);
    const end = Number($("#txCE").value || 30);
    const title = $("#txCT").value.trim() || "Custom Clip";
    const c = await postJSON(`/api/projects/${proj.id}/clips/custom`, { start, end, title });
    proj.clips.push(c);
    State.clip = c;
    toast(`Created "${c.title}" (${fmtTime(start)}–${fmtTime(end)})`);
    ctx.navigate("editor");
  };

  $("#txMakeClip").onclick = async () => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed) return toast("Highlight a passage in the transcript first.", "err");
    const nodeA = sel.anchorNode?.parentElement?.closest?.(".tx-word");
    const nodeB = sel.focusNode?.parentElement?.closest?.(".tx-word");
    if (!nodeA || !nodeB) return toast("Highlight words inside the transcript list.", "err");
    const s = Math.min(Number(nodeA.dataset.s), Number(nodeB.dataset.s));
    const e = Math.max(Number(nodeA.dataset.e), Number(nodeB.dataset.e));
    const snippet = sel.toString().trim().slice(0, 48) || "Highlighted Clip";
    const c = await postJSON(`/api/projects/${proj.id}/clips/custom`, { start: s, end: e, title: snippet });
    proj.clips.push(c);
    State.clip = c;
    toast(`Created clip from passage!`);
    ctx.navigate("editor");
  };
}
