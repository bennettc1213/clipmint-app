// Library, Brand & Assets, AI & Antigravity Hub, Export & Publish, and Colab T4 GPU Settings views
import { delJSON, getJSON, postJSON, putJSON, uploadFile } from "./api.js";
import { $, $$, esc, fmtTime, getColorSchemePref, initRanges, setColorScheme, toast } from "./widgets.js";

// ---- Library & Channel Profiles ---------------------------------------------
export function renderLibraryView(State, ctx) {
  const root = $("#view-library");
  const profiles = State.settings?.profiles || [];
  const activeId = State.settings?.active_profile_id || "default";

  root.innerHTML = `
    <div class="stack">
      <div class="row-between">
        <div><h2>Library &amp; Channel Profiles</h2><p class="muted">Disk used: ${State.system?.disk?.total_data_mb || 0} MB across ${(State.projects || []).length} projects</p></div>
        <div class="row">
          <select id="libProfSel" style="width:auto;min-height:36px">${profiles.map((p) => `<option value="${esc(p.id)}" ${p.id === activeId ? "selected" : ""}>Profile: ${esc(p.name)}</option>`).join("")}</select>
          <button type="button" class="btn-sm" id="libNewProf">+ New profile</button>
        </div>
      </div>

      <div class="grid-3">
        ${(State.projects || []).map((p) => `
          <article class="card stack-sm">
            <div class="row-between">
              <h3 style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(p.name)}</h3>
              <span class="tag">${esc(p.detected_kind)}</span>
            </div>
            <p class="muted">${fmtTime(p.duration)} · ${p.clip_count} clips · ${p.rendered_count} rendered</p>
            <div class="row">
              <button type="button" class="btn-go btn-sm" style="flex:1" data-openproj="${esc(p.id)}">Open</button>
              <button type="button" class="btn-danger btn-sm" data-delproj="${esc(p.id)}">Delete</button>
            </div>
          </article>
        `).join("") || `<div class="card muted">No projects yet. Head to Create to start clipping.</div>`}
      </div>
    </div>
  `;

  $("#libProfSel").onchange = async (e) => {
    await putJSON("/api/settings", { active_profile_id: e.target.value });
    await ctx.refreshSystem();
    toast("Switched channel profile!");
  };
  $("#libNewProf").onclick = async () => {
    const name = prompt("New channel profile name:");
    if (!name?.trim()) return;
    const id = name.toLowerCase().replace(/[^a-z0-9]/g, "_").slice(0, 20) || `ch_${Date.now()}`;
    await postJSON("/api/profiles", { id, name: name.trim() });
    await putJSON("/api/settings", { active_profile_id: id });
    await ctx.refreshSystem();
    renderLibraryView(State, ctx);
    toast(`Created profile "${name.trim()}"`);
  };
  $$("[data-openproj]", root).forEach((b) => {
    b.onclick = async () => { await ctx.loadProjectById(b.dataset.openproj); ctx.navigate("clips"); };
  });
  $$("[data-delproj]", root).forEach((b) => {
    b.onclick = async () => {
      if (!confirm("Delete this project and its rendered outputs?")) return;
      await delJSON(`/api/projects/${b.dataset.delproj}`);
      await ctx.refreshSystem();
      renderLibraryView(State, ctx);
      toast("Project deleted.");
    };
  });
}

// ---- Brand & Assets ---------------------------------------------------------
export async function renderAssetsView(State, ctx) {
  const root = $("#view-assets");
  const pid = State.settings?.active_profile_id || "default";
  const assets = await getJSON(`/api/assets?profile_id=${encodeURIComponent(pid)}`);

  root.innerHTML = `
    <div class="stack">
      <div><h2>Brand Kits &amp; Media Assets</h2><p class="muted">Profile folder: <strong>${esc(pid)}</strong> · Music, trigger-word SFX (e.g. bruh.mp3), reaction memes by mood, logos &amp; stock B-roll.</p></div>
      <div class="grid-2">
        ${["music", "sounds", "logos", "broll"].map((cat) => `
          <div class="card stack-sm">
            <div class="row-between"><h3>${cat.toUpperCase()}</h3><button type="button" class="btn-sm" data-upcat="${cat}">Upload</button></div>
            <p class="muted">${(assets[cat] || []).map((f) => `${esc(f.name)} (${f.size_kb} KB)`).join(", ") || "No files yet."}</p>
          </div>
        `).join("")}
      </div>

      <div class="card stack-sm">
        <div class="row-between">
          <h3>Reaction Meme Library</h3>
          <div class="row">
            <select id="rxMood" style="width:auto;min-height:34px"><option>funny</option><option>hype</option><option>shock</option><option>fail</option><option>scared</option></select>
            <button type="button" class="btn-sm" id="rxUploadBtn">Upload meme / GIF</button>
          </div>
        </div>
        <p class="muted">${(assets.reactions || []).map((r) => `[${esc(r.mood)}] ${esc(r.name)}`).join(" · ") || "Drop meme images/GIFs/sounds per mood folder."}</p>
      </div>

      <div class="card stack-sm">
        <h3>Stock B-Roll Search (Pexels / Pixabay)</h3>
        <div class="row" style="flex-wrap:nowrap">
          <input id="sbQuery" placeholder="e.g. tokyo night neon, money counting, typing laptop">
          <button type="button" class="btn-go btn-sm" id="sbSearchBtn">Search</button>
        </div>
        <div id="sbResults" class="grid-3"></div>
      </div>

      <input type="file" id="assetFileIn" hidden>
    </div>
  `;

  let pendingCat = "music";
  const fileIn = $("#assetFileIn");
  $$("[data-upcat]", root).forEach((b) => { b.onclick = () => { pendingCat = b.dataset.upcat; fileIn.click(); }; });
  $("#rxUploadBtn").onclick = () => { pendingCat = "reactions"; fileIn.click(); };
  fileIn.onchange = async (e) => {
    const f = e.target.files?.[0]; if (!f) return;
    const mood = $("#rxMood")?.value || "funny";
    await uploadFile(`/api/assets/upload?category=${pendingCat}&profile_id=${encodeURIComponent(pid)}&mood=${encodeURIComponent(mood)}`, f);
    toast(`Uploaded ${f.name} to ${pendingCat}!`);
    renderAssetsView(State, ctx);
  };

  $("#sbSearchBtn").onclick = async () => {
    const q = $("#sbQuery").value.trim(); if (!q) return;
    const r = await getJSON(`/api/broll/search?q=${encodeURIComponent(q)}`);
    const box = $("#sbResults");
    box.innerHTML = (r.items || []).map((it) => `
      <div class="subcard stack-sm">
        ${it.thumbnail ? `<img src="${esc(it.thumbnail)}" alt="" style="width:100%;height:120px;object-fit:cover;border-radius:8px">` : ""}
        <div class="row-between"><span class="muted">${esc(it.source)} · ${it.duration}s</span><button type="button" class="btn-xs" data-dlb="${esc(it.download_url)}" data-dfn="${esc(it.id)}.mp4">Save</button></div>
      </div>
    `).join("") || `<p class="muted">No results — add a free Pexels or Pixabay key in Settings.</p>`;
    $$("[data-dlb]", box).forEach((b) => {
      b.onclick = async () => { await postJSON("/api/broll/download", { url: b.dataset.dlb, filename: b.dataset.dfn }); toast("Saved B-roll asset!"); };
    });
  };
}

// ---- AI & Google Antigravity Hub --------------------------------------------
export function renderAiView(State, ctx) {
  const root = $("#view-ai");
  const s = State.settings;
  const sys = State.system;
  const ag = sys?.ai?.antigravity || {};
  const mcpSnippet = JSON.stringify({
    mcpServers: {
      "clipmint-studio": {
        command: sys?.mcp_command || "python",
        args: sys?.mcp_args || ["-m", "clipmint_studio.integrations.mcp_server"],
      },
    },
  }, null, 2);

  root.innerHTML = `
    <div class="stack">
      <div><h2>Google Antigravity &amp; AI Fallback Ladder</h2><p class="muted">Run zero-API-key with Antigravity CLI/SDK/Handoff, or chain Gemini (multi-key), Groq, OpenRouter, Ollama, OpenAI &amp; Claude.</p></div>

      <div class="grid-2">
        <div class="card stack-sm">
          <div class="row-between"><h3>Google Antigravity Integration</h3><span class="tag mint">${ag.cli_available ? "agy CLI detected" : (ag.sdk_available ? "Python SDK ready" : "Handoff ready")}</span></div>
          <div class="row">
            <span class="tag ${ag.cli_available ? "mint" : ""}">CLI (agy): ${ag.cli_available ? "Found" : "Not on PATH"}</span>
            <span class="tag ${ag.sdk_available ? "mint" : ""}">SDK: ${ag.sdk_available ? "Installed" : "Optional"}</span>
            <span class="tag ${ag.language_server_connected ? "mint" : ""}">LS Bridge: ${ag.language_server_connected ? "Active" : "Standby"}</span>
          </div>
          <label class="field">Antigravity Mode
            <select id="agMode">
              <option value="auto" ${s.antigravity.mode === "auto" ? "selected" : ""}>Auto (CLI → SDK → fallback)</option>
              <option value="cli" ${s.antigravity.mode === "cli" ? "selected" : ""}>Antigravity CLI (agy -p)</option>
              <option value="sdk" ${s.antigravity.mode === "sdk" ? "selected" : ""}>google-antigravity Python SDK</option>
              <option value="handoff" ${s.antigravity.mode === "handoff" ? "selected" : ""}>Interactive Handoff (Zero API Key)</option>
            </select>
          </label>
          <div class="row">
            <button type="button" class="btn-sm" id="agSaveBtn">Save Antigravity mode</button>
            <button type="button" class="btn-mint btn-sm" id="agHandoffOpen">Open Handoff Bundle</button>
          </div>
        </div>

        <div class="card stack-sm">
          <div class="row-between"><h3>MCP Server for Antigravity Agents</h3><button type="button" class="btn-xs" id="copyMcpBtn">Copy config</button></div>
          <p class="muted">Drop this into your Antigravity MCP config so your agent can inspect, rank, coach, and render clips on Colab T4 directly.</p>
          <pre class="code-box">${esc(mcpSnippet)}</pre>
          <p class="muted">Skill path: <code class="mono">${esc(sys?.skill_path || "")}</code></p>
        </div>
      </div>

      <div class="card stack">
        <div class="row-between">
          <h3>Provider Fallback Ladder</h3>
          <label class="switch-row" style="gap:8px"><span>Strict (no cloud fallback)</span><input type="checkbox" id="aiStrict" ${s.strict_provider ? "checked" : ""}></label>
        </div>
        <div class="grid-2" id="provCards">
          ${Object.entries(s.providers || {}).map(([pname, pcfg]) => `
            <div class="subcard stack-sm" data-prov="${esc(pname)}">
              <div class="row-between">
                <strong>${esc(sys?.providers_meta?.[pname]?.name || pname)}</strong>
                <label class="switch-row" style="min-height:0;gap:6px"><span class="muted">On</span><input type="checkbox" class="pv-en" ${pcfg.enabled ? "checked" : ""}></label>
              </div>
              <input class="pv-key" type="password" placeholder="${pcfg.has_key ? `Saved (${pcfg.api_key}) — paste to replace` : (pname === "ollama" ? "No key needed" : "Paste API key")}">
              ${pname === "gemini" ? `<textarea class="pv-extra" rows="2" placeholder="Optional spare Gemini keys (one per line for rotation). Saved: ${pcfg.extra_key_count || 0}"></textarea>` : ""}
              ${["ollama", "custom"].includes(pname) ? `<input class="pv-base" value="${esc(pcfg.base_url || "")}" placeholder="Base URL">` : ""}
              <div class="row" style="flex-wrap:nowrap">
                <input class="pv-model" value="${esc(pcfg.model || "")}" placeholder="Model name">
                <button type="button" class="btn-xs pv-test">Models</button>
              </div>
              <div class="row-between">
                <span class="muted" style="font-size:11.5px">Used today: ${pcfg.daily_used || 0}${pcfg.daily_limit ? ` / ${pcfg.daily_limit}` : ""}</span>
                <button type="button" class="btn-sm btn-go pv-save">Save</button>
              </div>
            </div>
          `).join("")}
        </div>
      </div>
    </div>
  `;

  $("#agSaveBtn").onclick = async () => {
    await putJSON("/api/settings", { antigravity: { ...s.antigravity, mode: $("#agMode").value } });
    await ctx.refreshSystem();
    toast("Saved Antigravity configuration!");
  };
  $("#agHandoffOpen").onclick = () => ctx.openHandoffModal();
  $("#copyMcpBtn").onclick = async () => { await navigator.clipboard.writeText(mcpSnippet); toast("Copied MCP JSON config!"); };
  $("#aiStrict").onchange = async (e) => { await putJSON("/api/settings", { strict_provider: e.target.checked }); await ctx.refreshSystem(); };

  $$("[data-prov]", root).forEach((card) => {
    const pname = card.dataset.prov;
    card.querySelector(".pv-test").onclick = async () => {
      const r = await postJSON("/api/ai/models", {
        provider: pname,
        api_key: card.querySelector(".pv-key")?.value || "",
        base_url: card.querySelector(".pv-base")?.value || "",
      });
      if (!r.ok) return toast(r.error || "Could not list models", "err");
      toast(`Found ${r.models.length} models (top: ${r.models[0] || "none"})`);
      if (r.models.length && !card.querySelector(".pv-model").value) card.querySelector(".pv-model").value = r.models[0];
    };
    card.querySelector(".pv-save").onclick = async () => {
      const body = {
        enabled: card.querySelector(".pv-en").checked,
        model: card.querySelector(".pv-model").value.trim(),
      };
      const k = card.querySelector(".pv-key")?.value.trim();
      if (k) body.api_key = k;
      const b = card.querySelector(".pv-base")?.value.trim();
      if (b !== undefined) body.base_url = b;
      const ex = card.querySelector(".pv-extra")?.value.trim();
      if (ex) body.extra_keys = ex.split(/\n+/).map((x) => x.trim()).filter(Boolean);
      await putJSON("/api/settings", { providers: { [pname]: body } });
      await ctx.refreshSystem();
      toast(`Saved ${pname} provider!`);
    };
  });
}

// ---- Export & Publish Calendar ----------------------------------------------
export async function renderPublishView(State, ctx) {
  const root = $("#view-publish");
  const proj = State.project;
  const plan = await getJSON("/api/post-plan");

  root.innerHTML = `
    <div class="stack">
      <div class="row-between">
        <div><h2>Export Queue &amp; Post Calendar</h2><p class="muted">Batch render on Colab T4 (one warm VM for all clips!), download ZIP, or schedule Shorts / Reels / TikTok.</p></div>
        ${proj ? `<div class="row"><button type="button" class="btn-mint" id="pubBatchGo">Batch Render Project</button><a href="/api/projects/${esc(proj.id)}/export-zip" style="text-decoration:none"><button type="button">Download ZIP</button></a></div>` : ""}
      </div>

      ${proj ? `<div class="card stack-sm"><h3>Clips in ${esc(proj.name)}</h3>${(proj.clips || []).map((c) => `
        <div class="row-between subcard">
          <div><strong>${esc(c.title)}</strong> <span class="muted">${fmtTime(c.start)}–${fmtTime(c.end)}</span> ${c.output_mp4 ? `<span class="tag mint">${esc(c.render_stats?.encoder || "Ready")} · ${c.render_stats?.size_mb || "?"} MB</span>` : `<span class="tag">Not rendered</span>`}</div>
          <button type="button" class="btn-xs" data-sched="${esc(c.id)}" data-stitle="${esc(c.title)}">+ Schedule</button>
        </div>
      `).join("")}</div>` : `<div class="card muted">Open a project to batch export or schedule clips.</div>`}

      <div class="card stack-sm">
        <h3>Post Plan (${plan.length})</h3>
        ${plan.map((item) => `
          <div class="row-between subcard">
            <div><span class="tag">${esc(item.platform)}</span> <strong>${esc(item.title)}</strong> <span class="muted">${esc(item.scheduled_at)}</span></div>
            <button type="button" class="btn-xs danger" data-delplan="${esc(item.id)}">Remove</button>
          </div>
        `).join("") || `<p class="muted">No scheduled posts yet.</p>`}
      </div>
    </div>
  `;

  if (proj) {
    $("#pubBatchGo").onclick = async () => {
      const target = State.settings?.default_render_target || "colab_t4";
      if (target.startsWith("colab_") && !State.system?.colab?.authenticated) { ctx.openColabAuthModal(); return; }
      await postJSON(`/api/projects/${proj.id}/render`, { clip_ids: proj.clips.filter((c) => c.selected).map((c) => c.id), target, quality: State.settings?.default_quality || "t4_ultra" });
      toast(`Started batch render on ${target}!`);
    };
    $$("[data-sched]", root).forEach((b) => {
      b.onclick = async () => {
        const dt = prompt("Schedule date/time (e.g. 2026-12-25 20:00):", "2026-12-25 20:00");
        if (!dt) return;
        await postJSON("/api/post-plan", { project_id: proj.id, clip_id: b.dataset.sched, platform: "youtube_shorts", title: b.dataset.stitle, scheduled_at: dt, status: "scheduled" });
        toast("Added to post calendar!");
        renderPublishView(State, ctx);
      };
    });
  }
  $$("[data-delplan]", root).forEach((b) => {
    b.onclick = async () => { await delJSON(`/api/post-plan/${b.dataset.delplan}`); renderPublishView(State, ctx); };
  });
}

// ---- Colab T4 GPU & NVENC Tuning Settings -----------------------------------
export function renderSettingsView(State, ctx) {
  const root = $("#view-settings");
  const s = State.settings;
  const col = s.colab;
  const nv = s.nvenc;
  const colabSt = State.system?.colab || {};
  const local = State.system?.local || {};
  const themePref = getColorSchemePref();

  root.innerHTML = `
    <div class="stack">
      <div><h2>Colab T4 GPU Studio &amp; Settings</h2><p class="muted">Tune Google Colab CLI 0.8.1 session lifecycle and Turing T4 NVENC encoder parameters for maximum quality.</p></div>

      <div class="grid-2">
        <div class="card stack-sm">
          <div class="row-between">
            <h3>Google Colab CLI (${esc(colabSt.version || "not found")})</h3>
            <span class="tag ${colabSt.authenticated ? "mint" : "amber"}">${colabSt.authenticated ? "Authenticated" : "Sign-in needed"}</span>
          </div>
          <p class="muted">${colabSt.authenticated ? `Signed in via <strong>${esc((colabSt.auth_mode || col.auth_mode).toUpperCase())}</strong>${colabSt.email ? ` (${esc(colabSt.email)})` : ""} · Active sessions: ${(colabSt.sessions || []).join(", ") || "none"}` : esc(colabSt.reason || "Run `colab --auth=adc sessions` once to authenticate.")}</p>
          <div class="grid-2">
            <label class="field">Auth mode<select id="coAuth"><option value="oauth2" ${col.auth_mode === "oauth2" ? "selected" : ""}>oauth2</option><option value="adc" ${col.auth_mode === "adc" ? "selected" : ""}>adc (headless)</option></select></label>
            <label class="field">Accelerator<select id="coAcc"><option ${col.accelerator === "T4" ? "selected" : ""}>T4</option><option ${col.accelerator === "L4" ? "selected" : ""}>L4</option><option ${col.accelerator === "A100" ? "selected" : ""}>A100</option><option ${col.accelerator === "CPU" ? "selected" : ""}>CPU</option></select></label>
            <label class="field">Session name<input id="coName" value="${esc(col.session_name)}"></label>
            <label class="field">Idle auto-stop (min)<input id="coIdle" type="number" min="2" max="120" value="${col.auto_stop_idle_min}"></label>
          </div>
          <label class="switch-row"><span>Download URLs directly on Colab datacenter</span><input type="checkbox" id="coDl" ${col.download_on_colab ? "checked" : ""}></label>
          <label class="switch-row"><span>Request high-RAM machine (Pro/Pro+)</span><input type="checkbox" id="coHm" ${col.high_mem ? "checked" : ""}></label>
          <div class="row">
            <button type="button" class="btn-mint btn-sm" id="coStartBtn">Start ${esc(col.accelerator)} Session</button>
            <button type="button" class="btn-danger btn-sm" id="coStopBtn">Stop &amp; Release GPU</button>
            <button type="button" class="btn-sm" id="coCheckBtn">Re-check auth</button>
            <button type="button" class="btn-sm" id="coHelpBtn">Auth commands</button>
          </div>
        </div>

        <div class="card stack-sm">
          <h3>Local Hardware Probe</h3>
          <div class="row">
            <span class="tag ${local.ffmpeg ? "mint" : "danger"}">FFmpeg: ${local.ffmpeg ? "OK" : "Missing"}</span>
            <span class="tag ${local.libass ? "mint" : "danger"}">libass captions: ${local.libass ? "OK" : "Missing"}</span>
            <span class="tag ${local.yt_dlp ? "mint" : "amber"}">yt-dlp: ${local.yt_dlp ? "OK" : "Missing"}</span>
            <span class="tag ${local.h264_nvenc ? "mint" : ""}">Local NVENC: ${local.h264_nvenc ? local.gpu_name : "No"}</span>
            <span class="tag ${local.faster_whisper ? "mint" : ""}">Local Whisper: ${local.faster_whisper ? "OK" : "Use Colab T4"}</span>
          </div>
          <label class="field">Default render target
            <select id="defTarget">
              <option value="colab_t4" ${s.default_render_target === "colab_t4" ? "selected" : ""}>Colab T4 GPU</option>
              <option value="colab_l4" ${s.default_render_target === "colab_l4" ? "selected" : ""}>Colab L4 GPU</option>
              <option value="local_gpu" ${s.default_render_target === "local_gpu" ? "selected" : ""}>Local NVIDIA NVENC</option>
              <option value="local_cpu" ${s.default_render_target === "local_cpu" ? "selected" : ""}>Local CPU (libx264)</option>
            </select>
          </label>
          <label class="field">Interface theme
            <select id="uiTheme">
              <option value="system" ${themePref === "system" ? "selected" : ""}>System default</option>
              <option value="dark" ${themePref === "dark" ? "selected" : ""}>Dark (Studio)</option>
              <option value="light" ${themePref === "light" ? "selected" : ""}>Light</option>
            </select>
          </label>
          <label class="field">Pexels B-Roll API Key (optional)<input id="pxKey" type="password" placeholder="${s.has_pexels_key ? "Saved" : "Paste free Pexels key"}"></label>
          <label class="field">Pixabay B-Roll API Key (optional)<input id="pbKey" type="password" placeholder="${s.has_pixabay_key ? "Saved" : "Paste free Pixabay key"}"></label>
        </div>
      </div>

      <div class="card stack">
        <h3>Best-Potential T4 GPU NVENC &amp; Whisper Tuning</h3>
        <div class="grid-4">
          <label class="field">NVENC Codec<select id="nvCodec"><option value="h264_nvenc" ${nv.codec === "h264_nvenc" ? "selected" : ""}>H.264 NVENC</option><option value="hevc_nvenc" ${nv.codec === "hevc_nvenc" ? "selected" : ""}>HEVC NVENC</option></select></label>
          <label class="field">Preset<select id="nvPreset">${["p7", "p6", "p5", "p4"].map((p) => `<option ${nv.preset === p ? "selected" : ""}>${p}</option>`).join("")}</select></label>
          <label class="field">Whisper Model (T4)<select id="nvWhisp">${["large-v3-turbo", "large-v3", "distil-large-v3", "medium", "small"].map((m) => `<option ${nv.whisper_model === m ? "selected" : ""}>${m}</option>`).join("")}</select></label>
          <label class="field">Rate Control<select id="nvRc"><option value="vbr" ${nv.rc === "vbr" ? "selected" : ""}>VBR CQ</option><option value="constqp" ${nv.rc === "constqp" ? "selected" : ""}>ConstQP</option></select></label>
        </div>
        <div class="grid-3">
          <div class="field"><div class="field-head"><span>CQ Quality (lower = sharper)</span><output>${nv.cq}</output></div><input type="range" id="nvCq" min="14" max="28" value="${nv.cq}"></div>
          <div class="field"><div class="field-head"><span>AQ Strength</span><output>${nv.aq_strength}</output></div><input type="range" id="nvAq" min="1" max="15" value="${nv.aq_strength}"></div>
          <div class="field"><div class="field-head"><span>RC Lookahead frames</span><output>${nv.lookahead}</output></div><input type="range" id="nvLa" min="0" max="32" value="${nv.lookahead}"></div>
        </div>
        <div class="grid-3">
          <label class="switch-row"><span>Spatial AQ</span><input type="checkbox" id="nvSpAq" ${nv.spatial_aq ? "checked" : ""}></label>
          <label class="switch-row"><span>Temporal AQ</span><input type="checkbox" id="nvTpAq" ${nv.temporal_aq ? "checked" : ""}></label>
          <label class="switch-row"><span>2-pass EBU R128 loudnorm</span><input type="checkbox" id="nvLn2" ${nv.two_pass_loudnorm ? "checked" : ""}></label>
          <label class="switch-row"><span>CUDA hwaccel decode</span><input type="checkbox" id="nvHwDec" ${nv.hwaccel_decode ? "checked" : ""}></label>
          <label class="switch-row"><span>10-bit HEVC output</span><input type="checkbox" id="nv10" ${nv.ten_bit ? "checked" : ""}></label>
        </div>
        <div class="row-end"><button type="button" class="btn-mint" id="saveAllSettings">Save GPU &amp; app settings</button></div>
      </div>
    </div>
  `;
  initRanges(root);

  ["#nvCq", "#nvAq", "#nvLa"].forEach((id) => {
    $(id).oninput = (e) => { e.target.previousElementSibling.querySelector("output").textContent = e.target.value; };
  });
  $("#uiTheme").onchange = (e) => setColorScheme(e.target.value);
  $("#coHelpBtn").onclick = () => ctx.openColabAuthModal();
  $("#coCheckBtn").onclick = async () => { await ctx.refreshSystem(); renderSettingsView(State, ctx); toast("Refreshed Colab status."); };
  $("#coStartBtn").onclick = async () => {
    try { const r = await postJSON("/api/colab/start"); toast(`Started ${r.accelerator} session "${r.session}"!`); await ctx.refreshSystem(); renderSettingsView(State, ctx); }
    catch (e) { toast(e.message, "err"); ctx.openColabAuthModal(); }
  };
  $("#coStopBtn").onclick = async () => {
    const r = await postJSON("/api/colab/stop");
    toast(r.stopped ? `Stopped session ${r.session}` : "No running session to stop.");
    await ctx.refreshSystem(); renderSettingsView(State, ctx);
  };
  $("#saveAllSettings").onclick = async () => {
    const body = {
      default_render_target: $("#defTarget").value,
      colab: {
        ...col,
        auth_mode: $("#coAuth").value,
        accelerator: $("#coAcc").value,
        session_name: $("#coName").value.trim() || "clipmint-t4",
        auto_stop_idle_min: Number($("#coIdle").value || 15),
        download_on_colab: $("#coDl").checked,
        high_mem: $("#coHm").checked,
      },
      nvenc: {
        ...nv,
        codec: $("#nvCodec").value,
        preset: $("#nvPreset").value,
        whisper_model: $("#nvWhisp").value,
        rc: $("#nvRc").value,
        cq: Number($("#nvCq").value),
        aq_strength: Number($("#nvAq").value),
        lookahead: Number($("#nvLa").value),
        spatial_aq: $("#nvSpAq").checked,
        temporal_aq: $("#nvTpAq").checked,
        two_pass_loudnorm: $("#nvLn2").checked,
        hwaccel_decode: $("#nvHwDec").checked,
        ten_bit: $("#nv10").checked,
      },
    };
    const px = $("#pxKey").value.trim(); if (px) body.pexels_key = px;
    const pb = $("#pbKey").value.trim(); if (pb) body.pixabay_key = pb;
    await putJSON("/api/settings", body);
    await ctx.refreshSystem();
    toast("Settings saved!");
  };
}
