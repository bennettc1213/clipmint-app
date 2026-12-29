// Create Studio view: File drop / URL / SRT, Plain-English Prompt Bar, Live 9:16 Preview, Style Match, Render Engine picker
import { postJSON, uploadFile } from "./api.js";
import { $, $$, debounce, esc, fmtTime, toast } from "./widgets.js";

const CAPTION_OPTIONS = [
  ["hustle", "Hustle (Bold Pop)"], ["bounce", "Bounce (Comic)"], ["highlight", "Highlighter (Box)"],
  ["neon", "Neon (Glow)"], ["deepdive", "Deep Dive"], ["karaoke", "Karaoke"],
  ["cinema", "Cinema (Bebas)"], ["marker", "Marker"], ["clean", "Clean Pill"], ["off", "Captions Off"],
];

let previewTimer = null;

function drawLivePreview(canvas, cfg) {
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const aspectMap = { "9:16": [270, 480], "4:5": [320, 400], "1:1": [340, 340], "16:9": [420, 236] };
  const [W, H] = aspectMap[cfg.aspect] || aspectMap["9:16"];
  canvas.width = W; canvas.height = H;

  // Stage gradient
  const grad = ctx.createLinearGradient(0, 0, W, H);
  grad.addColorStop(0, "#151f1a"); grad.addColorStop(1, "#0b0e0d");
  ctx.fillStyle = grad; ctx.fillRect(0, 0, W, H);

  // Layout visualization
  if (cfg.layout === "stacked") {
    const th = Math.round(H * 0.38);
    ctx.fillStyle = "#203329"; ctx.fillRect(0, 0, W, th);
    ctx.fillStyle = "#18242e"; ctx.fillRect(0, th, W, H - th);
    ctx.strokeStyle = "#12b76a"; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(0, th); ctx.lineTo(W, th); ctx.stroke();
    ctx.fillStyle = "#c9e8d7"; ctx.font = "600 12px Inter, sans-serif"; ctx.textAlign = "center";
    ctx.fillText("WEBCAM PANEL", W / 2, th / 2 + 4);
    ctx.fillStyle = "#a6c5dd"; ctx.fillText("GAMEPLAY / ACTION", W / 2, th + (H - th) / 2);
  } else if (cfg.layout === "split") {
    ctx.fillStyle = "#202e28"; ctx.fillRect(0, 0, W, H / 2);
    ctx.fillStyle = "#1c262b"; ctx.fillRect(0, H / 2, W, H / 2);
    ctx.fillStyle = "#b8d4c5"; ctx.font = "600 12px Inter, sans-serif"; ctx.textAlign = "center";
    ctx.fillText("SPEAKER 1", W / 2, H * 0.25);
    ctx.fillText("SPEAKER 2", W / 2, H * 0.75);
  } else if (cfg.layout === "fit") {
    ctx.fillStyle = "#141a17"; ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = "#26362e"; ctx.fillRect(10, H * 0.28, W - 20, H * 0.44);
    ctx.fillStyle = "#d0e4d9"; ctx.font = "600 11px Inter, sans-serif"; ctx.textAlign = "center";
    ctx.fillText("ORIGINAL FRAME (BLURRED BG)", W / 2, H / 2 + 4);
  } else {
    ctx.fillStyle = "#1b2822"; ctx.fillRect(W * 0.14, H * 0.14, W * 0.72, H * 0.62);
    ctx.fillStyle = "#8da698"; ctx.font = "500 11px Inter, sans-serif"; ctx.textAlign = "center";
    ctx.fillText(cfg.layout === "center" ? "CENTER CROP" : "AUTO FACE TRACKING", W / 2, H * 0.44);
  }

  // Hook line banner
  if (!cfg.captionsOnly) {
    ctx.fillStyle = "rgba(0,0,0,0.72)";
    const bw = W - 40;
    ctx.beginPath(); ctx.roundRect(20, 26, bw, 30, 8); ctx.fill();
    ctx.fillStyle = "#fff"; ctx.font = "700 11px Montserrat, Inter, sans-serif"; ctx.textAlign = "center";
    ctx.fillText("3-WORD HOOK TITLE", W / 2, 45);
  }

  // Sample animated captions
  if (cfg.caption_style !== "off") {
    const cy = cfg.layout === "stacked" ? H * 0.39 : (cfg.layout === "split" ? H * 0.50 : H * 0.72);
    const fontMap = {
      hustle: "900 19px Montserrat, sans-serif", bounce: '400 22px "Luckiest Guy", sans-serif',
      highlight: '400 18px "Archivo Black", sans-serif', neon: "800 18px Poppins, sans-serif",
      deepdive: "700 15px Poppins, sans-serif", karaoke: "800 16px Montserrat, sans-serif",
      cinema: '400 25px "Bebas Neue", sans-serif', marker: '400 18px "Permanent Marker", sans-serif',
      clean: "700 14px Inter, sans-serif",
    };
    ctx.font = fontMap[cfg.caption_style] || fontMap.hustle;
    const hiColor = { hustle: "#ffd600", bounce: "#ffe600", highlight: "#a6ff00", neon: "#00e5ff", deepdive: "#6ef3ff", karaoke: "#19e08a", cinema: "#ffcc33", marker: "#ffe14d", clean: "#ffe14d" }[cfg.caption_style] || "#ffd600";
    const part1 = "MAKE IT ";
    const part2 = "VIRAL";
    const w1 = ctx.measureText(part1).width;
    const w2 = ctx.measureText(part2).width;
    const totW = w1 + w2;
    const startX = (W - totW) / 2;
    if (cfg.caption_style === "clean") {
      ctx.fillStyle = "rgba(0,0,0,0.68)"; ctx.beginPath(); ctx.roundRect(startX - 12, cy - 16, totW + 24, 30, 8); ctx.fill();
    } else if (cfg.caption_style === "highlight") {
      ctx.fillStyle = hiColor; ctx.beginPath(); ctx.roundRect(startX + w1 - 6, cy - 17, w2 + 12, 28, 6); ctx.fill();
    }
    ctx.textAlign = "left";
    ctx.strokeStyle = "#000"; ctx.lineWidth = cfg.caption_style === "clean" ? 0 : 4;
    ctx.lineJoin = "round";
    if (cfg.caption_style !== "clean") {
      ctx.strokeText(part1, startX, cy + 4);
      ctx.strokeText(part2, startX + w1, cy + 4);
    }
    ctx.fillStyle = "#ffffff";
    ctx.fillText(part1, startX, cy + 4);
    ctx.fillStyle = cfg.caption_style === "highlight" ? "#0e100f" : hiColor;
    ctx.fillText(part2, startX + w1, cy + 4);
  }

  // Brand logo dot
  ctx.fillStyle = "#12b76a";
  ctx.beginPath(); ctx.roundRect(W - 38, 12, 26, 16, 4); ctx.fill();
  ctx.fillStyle = "#03140b"; ctx.font = "800 8px Inter, sans-serif"; ctx.textAlign = "center";
  ctx.fillText("LOGO", W - 25, 23);

  // Progress bar
  ctx.fillStyle = "#ffffff28"; ctx.fillRect(0, H - 5, W, 5);
  ctx.fillStyle = "#12b76a"; ctx.fillRect(0, H - 5, W * 0.62, 5);
}

export function renderCreateView(State, ctx) {
  const root = $("#view-create");
  const prof = State.settings?.profiles?.find((p) => p.id === State.settings.active_profile_id) || State.settings?.profiles?.[0];
  const savedPrompts = prof?.saved_prompts || [];
  const defaultTarget = State.settings?.default_render_target || "colab_t4";
  const defaultQuality = State.settings?.default_quality || "t4_ultra";

  root.innerHTML = `
    <div class="stack" style="gap:20px">
      <div class="row-between">
        <div class="stack-sm" style="gap:4px">
          <h1>Long video in. <span style="color:var(--mint-text)">Precision viral clips</span> out.</h1>
          <p class="muted">Clean Studio editor + full power controls + Google Antigravity + Colab T4 GPU NVENC P7 rendering.</p>
        </div>
        <div class="row">
          <span class="tag mint">Colab T4: ${State.system?.colab?.authenticated ? "Connected" : "Sign in ready"}</span>
          <span class="tag blue">AI: ${esc(State.system?.ai?.primary || "offline")}</span>
        </div>
      </div>

      <div class="create-grid">
        <div class="card stack">
          <div class="row-between">
            <h3>1. Source media</h3>
            <div class="seg-tabs" role="tablist">
              <button type="button" data-src="file" class="on">Local file</button>
              <button type="button" data-src="url">YouTube / Twitch URL</button>
            </div>
          </div>

          <div id="srcFilePane">
            <div class="dropzone" id="crDrop" tabindex="0" role="button" aria-label="Choose a video file">
              <strong>${State.sourceUpload ? esc(State.sourceUpload.filename) : "Drop a video or audio file"}</strong>
              <span>${State.sourceUpload ? `${fmtTime(State.sourceUpload.duration)} · ${State.sourceUpload.width}×${State.sourceUpload.height} · ${(State.sourceUpload.size_bytes / 1048576).toFixed(1)} MB` : "MP4, MOV, MKV, WebM, MP3, WAV · click or drag & drop"}</span>
            </div>
            <input type="file" id="crFileInput" accept="video/*,audio/*" hidden>
          </div>

          <div id="srcUrlPane" hidden class="stack-sm">
            <div class="row" style="flex-wrap:nowrap">
              <input id="crUrlInput" placeholder="https://www.youtube.com/watch?v=... or Twitch VOD link">
              <button type="button" id="crResolveBtn">Inspect</button>
            </div>
            <div id="crUrlMeta" class="subcard muted" hidden></div>
            <p class="muted">Tip: when Colab T4 is selected, the video downloads directly on Google's datacenter network — zero home upload wait.</p>
          </div>

          <div class="row-between">
            <div class="row">
              <button type="button" class="btn-sm" id="crSrtBtn">Import .SRT / .VTT captions</button>
              <span class="muted" id="crSrtNote">${State.subtitleText ? "Captions loaded" : "Optional — skips Whisper"}</span>
            </div>
            <input type="file" id="crSrtInput" accept=".srt,.vtt,text/vtt" hidden>
          </div>

          <hr style="border:0;border-top:1px solid var(--line);margin:2px 0">

          <h3>2. Describe what you want (plain English)</h3>
          <textarea id="crPrompt" rows="2" placeholder='e.g. "give me 4 funny clips around 35s, webcam on top, bounce captions in yellow, cut dead air, cold open"'>${esc(State.draftPrompt || "")}</textarea>
          <div id="crPromptTags" class="row"></div>
          <div class="row">
            <span class="muted" style="font-size:12px">Saved:</span>
            ${savedPrompts.map((p) => `<button type="button" class="btn-chip" data-sp="${esc(p)}">${esc(p.slice(0, 44))}${p.length > 44 ? "…" : ""}</button>`).join("")}
          </div>

          <hr style="border:0;border-top:1px solid var(--line);margin:2px 0">

          <h3>3. Controls &amp; Render Engine</h3>
          <div class="grid-3">
            <label class="field">Content kind
              <select id="crKind">
                <option value="auto">Auto detect</option>
                <option value="stream">Stream / Gaming</option>
                <option value="podcast">Podcast / Interview</option>
                <option value="vlog">Vlog</option>
                <option value="tutorial">Tutorial / Edu</option>
                <option value="sports">Sports / Action</option>
                <option value="comedy">Comedy</option>
                <option value="talking_head">Talking Head</option>
              </select>
            </label>
            <label class="field">Clip count
              <select id="crCount">
                <option value="auto">Auto (1 / ~4 min)</option>
                <option value="1">1 clip</option><option value="3">3 clips</option>
                <option value="5">5 clips</option><option value="8">8 clips</option>
                <option value="12">12 clips</option><option value="20">20 clips</option>
              </select>
            </label>
            <label class="field">Clip length
              <select id="crLen">
                <option value="auto">Auto (25–65s)</option>
                <option value="15-30">Under 30s</option>
                <option value="30-60">30–60s</option>
                <option value="60-90">60–90s</option>
                <option value="90-180">90s–3m</option>
              </select>
            </label>
            <label class="field">Aspect ratio
              <select id="crAspect">
                <option value="9:16">9:16 Vertical</option>
                <option value="4:5">4:5 Portrait</option>
                <option value="1:1">1:1 Square</option>
                <option value="16:9">16:9 Wide</option>
              </select>
            </label>
            <label class="field">Layout
              <select id="crLayout">
                <option value="auto">Auto</option>
                <option value="fill">Follow face</option>
                <option value="stacked">Webcam + Gameplay</option>
                <option value="split">Two-speaker split</option>
                <option value="fit">Blur fit</option>
                <option value="center">Center crop</option>
              </select>
            </label>
            <label class="field">Caption style
              <select id="crCap">${CAPTION_OPTIONS.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select>
            </label>
            <label class="field">Spoken language lock
              <select id="crLang">
                <option value="en">English (locked)</option>
                <option value="auto">Auto detect</option>
                <option value="hi">Hindi → Hinglish</option>
                <option value="bn">Bengali</option>
                <option value="es">Spanish</option>
                <option value="pt">Portuguese</option>
                <option value="fr">French</option>
                <option value="de">German</option>
                <option value="ja">Japanese</option>
                <option value="ko">Korean</option>
                <option value="zh">Chinese</option>
                <option value="ar">Arabic (RTL)</option>
                <option value="ur">Urdu (RTL)</option>
                <option value="ru">Russian</option>
              </select>
            </label>
            <label class="field">Compute engine
              <select id="crTarget">
                <option value="colab_t4" ${defaultTarget === "colab_t4" ? "selected" : ""}>Colab T4 GPU (NVENC P7)</option>
                <option value="colab_l4" ${defaultTarget === "colab_l4" ? "selected" : ""}>Colab L4 GPU (NVENC)</option>
                <option value="colab_a100" ${defaultTarget === "colab_a100" ? "selected" : ""}>Colab A100 GPU</option>
                <option value="local_gpu" ${defaultTarget === "local_gpu" ? "selected" : ""}>Local NVIDIA NVENC</option>
                <option value="local_cpu" ${defaultTarget === "local_cpu" ? "selected" : ""}>Local CPU (libx264)</option>
              </select>
            </label>
            <label class="field">Render quality
              <select id="crQuality">
                <option value="t4_ultra" ${defaultQuality === "t4_ultra" ? "selected" : ""}>T4 Ultra Master (AQ P7)</option>
                <option value="balanced" ${defaultQuality === "balanced" ? "selected" : ""}>Balanced Social</option>
                <option value="draft" ${defaultQuality === "draft" ? "selected" : ""}>Fast Draft Preview</option>
                <option value="archival" ${defaultQuality === "archival" ? "selected" : ""}>Lossless Archival</option>
              </select>
            </label>
          </div>

          <label class="switch-row">
            <span>Captions-only full video (no cutting or ranking)</span>
            <input type="checkbox" id="crCapOnly">
          </label>

          <div class="row-between" style="padding-top:6px">
            <button type="button" class="btn-sm" id="crStyleMatchBtn">Style match from reference video…</button>
            <button type="button" class="btn-mint" id="crStartBtn" style="min-height:46px;padding:0 24px;font-size:15px">Find &amp; prepare clips →</button>
          </div>
          <div id="crStyleOut" class="subcard muted" hidden></div>
        </div>

        <aside class="preview-phone-wrap">
          <div class="card stack-sm">
            <div class="row-between">
              <h3>Live layout preview</h3>
              <span class="tag" id="crPrevBadge">9:16 · Auto</span>
            </div>
            <div class="phone-frame"><canvas id="crPreviewCanvas"></canvas></div>
            <p class="muted" style="text-align:center">Preview updates live from your prompt and dropdowns.</p>
          </div>

          <div class="card stack-sm">
            <h3>Style match quick URL</h3>
            <div class="row" style="flex-wrap:nowrap">
              <input id="smUrl" placeholder="Short / Reel / TikTok link to copy look">
              <button type="button" class="btn-sm" id="smGoBtn">Analyze</button>
            </div>
          </div>
        </aside>
      </div>
    </div>
  `;

  let sourceMode = "file";
  const updatePreview = () => {
    const cfg = {
      aspect: $("#crAspect").value,
      layout: $("#crLayout").value,
      caption_style: $("#crCap").value,
      captionsOnly: $("#crCapOnly").checked,
    };
    $("#crPrevBadge").textContent = `${cfg.aspect} · ${cfg.layout}`;
    drawLivePreview($("#crPreviewCanvas"), cfg);
  };
  updatePreview();

  // Source tabs
  $$("[data-src]", root).forEach((b) => {
    b.onclick = () => {
      sourceMode = b.dataset.src;
      $$("[data-src]", root).forEach((x) => x.classList.toggle("on", x === b));
      $("#srcFilePane").hidden = sourceMode !== "file";
      $("#srcUrlPane").hidden = sourceMode !== "url";
    };
  });

  // File drop & upload
  const drop = $("#crDrop");
  const fileIn = $("#crFileInput");
  const handleFile = async (file) => {
    if (!file) return;
    drop.innerHTML = `<strong>Uploading ${esc(file.name)}…</strong><span>Probing duration, codec &amp; audio…</span>`;
    try {
      const info = await uploadFile("/api/upload-media", file);
      State.sourceUpload = info;
      drop.innerHTML = `<strong>${esc(info.filename)}</strong><span>${fmtTime(info.duration)} · ${info.width}×${info.height} · ${(info.size_bytes / 1048576).toFixed(1)} MB</span>`;
      toast(`Loaded ${info.filename}`);
    } catch (e) {
      toast(e.message, "err");
    }
  };
  drop.onclick = () => fileIn.click();
  drop.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") fileIn.click(); };
  fileIn.onchange = (e) => handleFile(e.target.files?.[0]);
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => handleFile(e.dataTransfer.files?.[0]));

  // URL inspect
  $("#crResolveBtn").onclick = async () => {
    const url = $("#crUrlInput").value.trim();
    if (!url) return;
    const box = $("#crUrlMeta");
    box.hidden = false; box.textContent = "Inspecting URL with yt-dlp…";
    try {
      const meta = await postJSON("/api/resolve-url", { url });
      box.innerHTML = `<strong>${esc(meta.title)}</strong><br>${esc(meta.uploader)} · ${fmtTime(meta.duration)} · ${meta.formats} formats available`;
    } catch (e) {
      box.textContent = `Could not inspect URL: ${e.message}`;
    }
  };

  // SRT/VTT import
  $("#crSrtBtn").onclick = () => $("#crSrtInput").click();
  $("#crSrtInput").onchange = async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    State.subtitleText = await f.text();
    $("#crSrtNote").textContent = `Loaded ${f.name}`;
    toast(`Imported captions from ${f.name}`);
  };

  // Live prompt parser tags
  const parseLive = debounce(async () => {
    const prompt = $("#crPrompt").value.trim();
    State.draftPrompt = $("#crPrompt").value;
    if (!prompt) { $("#crPromptTags").innerHTML = ""; return; }
    try {
      const spec = await postJSON("/api/prompt/parse", { prompt });
      $("#crPromptTags").innerHTML = (spec.summary_tags || []).map((t) => `<span class="tag mint">${esc(t)}</span>`).join("");
      if (spec.aspect) $("#crAspect").value = spec.aspect;
      if (spec.layout) $("#crLayout").value = spec.layout;
      if (spec.caption_style) $("#crCap").value = spec.caption_style;
      if (spec.content_kind) $("#crKind").value = spec.content_kind;
      if (spec.num_clips && [...$("#crCount").options].some((o) => o.value === String(spec.num_clips))) {
        $("#crCount").value = String(spec.num_clips);
      }
      updatePreview();
    } catch {}
  }, 220);
  if (State.draftPrompt) parseLive();
  $("#crPrompt").addEventListener("input", parseLive);
  $$("[data-sp]", root).forEach((b) => { b.onclick = () => { $("#crPrompt").value = b.dataset.sp; parseLive(); }; });
  ["#crAspect", "#crLayout", "#crCap", "#crCapOnly"].forEach((s) => $(s).addEventListener("change", updatePreview));

  // Style match quick check
  const runStyleMatch = async (url, path) => {
    const out = $("#crStyleOut");
    out.hidden = false; out.textContent = "Analyzing cut cadence, pacing & color profile…";
    try {
      const r = await postJSON("/api/style-match", { url, media_path: path });
      out.innerHTML = `<strong>Style matched:</strong> ${esc(r.summary)}<br>Cuts/min: ${r.metrics.cuts_per_min} · Silence: ${r.metrics.silence_ratio_pct}% · Recommended look: <b>${esc(r.suggested_patch.look.preset)}</b>`;
      toast("Style match analyzed!");
    } catch (e) {
      out.textContent = `Style match error: ${e.message}`;
    }
  };
  $("#smGoBtn").onclick = () => runStyleMatch($("#smUrl").value.trim(), "");
  $("#crStyleMatchBtn").onclick = () => {
    if (State.sourceUpload?.path) runStyleMatch("", State.sourceUpload.path);
    else toast("Load a local video or enter a Style Match URL on the right.", "err");
  };

  // Start pipeline
  $("#crStartBtn").onclick = async () => {
    const target = $("#crTarget").value;
    if (target.startsWith("colab_") && !State.system?.colab?.authenticated) {
      ctx.openColabAuthModal();
      return;
    }
    const url = sourceMode === "url" ? $("#crUrlInput").value.trim() : "";
    const media_path = sourceMode === "file" ? (State.sourceUpload?.path || "") : "";
    if (!url && !media_path) {
      toast("Drop a local video file or paste a URL first.", "err");
      return;
    }
    const lenVal = $("#crLen").value;
    const [min_d, max_d] = lenVal === "auto" ? [null, null] : lenVal.split("-").map(Number);
    const cntVal = $("#crCount").value;
    const payload = {
      name: State.sourceUpload?.title || "",
      media_path,
      url,
      prompt: $("#crPrompt").value.trim(),
      language: $("#crLang").value,
      content_kind: $("#crKind").value,
      profile_id: State.settings?.active_profile_id || "default",
      captions_only: $("#crCapOnly").checked,
      render_target: target,
      quality: $("#crQuality").value,
      aspect: $("#crAspect").value,
      layout: $("#crLayout").value,
      caption_style: $("#crCap").value,
      subtitle_text: State.subtitleText,
      auto_clips: cntVal === "auto",
      num_clips: cntVal === "auto" ? null : Number(cntVal),
      min_duration: min_d,
      max_duration: max_d,
    };
    try {
      const r = await postJSON("/api/projects/analyze", payload);
      State.project = r.project;
      State.activeJob = r.job;
      toast("Pipeline started! Watching progress below…");
    } catch (e) {
      toast(e.message, "err");
    }
  };
}
