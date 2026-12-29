// ClipMint Studio — main application boot, state, router, SSE job monitor, and global actions
import { getJSON, postJSON, subscribeJobs } from "./api.js";
import { $, $$, initDialogLightDismiss, toast, toggleThemeQuick, updateThemeButton } from "./widgets.js";
import { renderCreateView } from "./views_create.js";
import { renderClipsView, renderTranscriptView } from "./views_clips.js";
import { renderEditorView, handleEditorKey } from "./views_editor.js";
import { renderAssetsView, renderAiView, renderLibraryView, renderPublishView, renderSettingsView } from "./views_hubs.js";

export const State = {
  view: "create",
  system: null,
  settings: null,
  projects: [],
  project: null,
  clip: null,
  activeJob: null,
  sourceUpload: null,
  subtitleText: "",
};

export async function refreshSystem() {
  const [sys, settings, projects] = await Promise.all([
    getJSON("/api/system"),
    getJSON("/api/settings"),
    getJSON("/api/projects"),
  ]);
  State.system = sys;
  State.settings = settings;
  State.projects = projects;
  updateHeaderPills();
}

export async function loadProjectById(id) {
  State.project = await getJSON(`/api/projects/${id}`);
  State.clip = State.project.clips?.[0] || null;
}

export function updateHeaderPills() {
  const cPill = $("#computePillTxt");
  const cDot = $("#computePill .dot");
  const aPill = $("#aiPillTxt");
  const aDot = $("#aiPill .dot");
  const target = State.settings?.default_render_target || "colab_t4";
  const colabOk = State.system?.colab?.authenticated;
  const localGpu = State.system?.local?.h264_nvenc;
  if (target.startsWith("colab_")) {
    const acc = target.replace("colab_", "").toUpperCase();
    cPill.textContent = colabOk ? `Colab ${acc} Ready` : `Colab ${acc} (Sign in)`;
    cDot.className = `dot ${colabOk ? "" : "warn"}`;
  } else if (target === "local_gpu") {
    cPill.textContent = localGpu ? "Local NVENC" : "Local GPU (Fallback CPU)";
    cDot.className = `dot ${localGpu ? "" : "warn"}`;
  } else {
    cPill.textContent = "Local CPU";
    cDot.className = "dot";
  }

  const primaryAi = State.system?.ai?.primary || "offline";
  const agHand = State.settings?.antigravity?.mode === "handoff";
  aPill.textContent = agHand ? "Antigravity Handoff" : (primaryAi === "offline" ? "Offline Scorer" : `AI: ${primaryAi}`);
  aDot.className = `dot ai ${primaryAi === "offline" && !agHand ? "warn" : ""}`;
}

export function navigate(view) {
  State.view = view;
  $$("#mainNav button").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
  $$("main .view").forEach((sec) => { sec.hidden = sec.id !== `view-${view}`; });
  window.scrollTo({ top: 0, behavior: "instant" });

  const renderers = {
    create: renderCreateView,
    library: renderLibraryView,
    clips: renderClipsView,
    transcript: renderTranscriptView,
    editor: renderEditorView,
    assets: renderAssetsView,
    ai: renderAiView,
    publish: renderPublishView,
    settings: renderSettingsView,
  };
  renderers[view]?.(State, navCtx);
}

const navCtx = {
  navigate,
  refreshSystem,
  loadProjectById,
  updateHeaderPills,
  openColabAuthModal() {
    const colab = State.system?.colab || {};
    $("#colabAuthReason").textContent = colab.reason || "Sign in once in your terminal to use Colab T4 GPU.";
    $("#colabAuthCmds").textContent = (colab.auth_commands || ["colab sessions"]).join("\n");
    $("#dlgColabAuth").showModal();
  },
  openHandoffModal: async (projectId) => {
    const id = projectId || State.project?.id;
    if (!id) return toast("Analyze a video first to build a handoff prompt.", "err");
    const r = await getJSON(`/api/projects/${id}/handoff-prompt`);
    $("#handoffPromptOut").value = r.prompt || "";
    $("#handoffJsonIn").value = "";
    $("#dlgHandoff").dataset.projectId = id;
    $("#dlgHandoff").showModal();
  },
  openQuickKeyModal: () => $("#dlgQuickKey").showModal(),
};

function updateJobBar(job) {
  const bar = $("#liveJobBar");
  if (!job) { bar.hidden = true; return; }
  const active = ["queued", "running", "paused"].includes(job.status);
  bar.hidden = !active;
  if (!active) return;
  const pct = Math.round((job.progress || 0) * 100);
  $("#ljbTitle").textContent = `${job.kind.toUpperCase()} · ${job.target}`;
  $("#ljbMsg").textContent = job.message || job.status;
  $("#ljbFill").style.width = `${pct}%`;
  $("#ljbPct").textContent = `${pct}%`;
  $("#ljbPause").textContent = job.status === "paused" ? "Resume" : "Pause";
}

async function handleJobUpdate(job) {
  State.activeJob = job;
  updateJobBar(job);

  if (job.status === "completed") {
    toast(job.message || "Job completed!", "ok");
    if (job.project_id) {
      await loadProjectById(job.project_id);
      if (job.kind === "analyze") navigate("clips");
      else if (State.view === "clips" || State.view === "editor" || State.view === "publish") navigate(State.view);
    }
    await refreshSystem();
  } else if (job.status === "failed") {
    toast(job.error || "Job failed", "err");
    if (job.error_code === "COLAB_AUTH_REQUIRED") {
      await refreshSystem();
      navCtx.openColabAuthModal();
    } else if (job.error_code === "AI_QUOTA_EXHAUSTED") {
      navCtx.openQuickKeyModal();
    }
  }
}

async function boot() {
  initDialogLightDismiss();
  updateThemeButton();
  await refreshSystem();

  // Auto-load most recent project if available
  if (State.projects.length && !State.project) {
    try { await loadProjectById(State.projects[0].id); } catch {}
  }

  // Header & dialog handlers
  $("#brandHome").onclick = () => navigate("create");
  $$("#mainNav button").forEach((b) => { b.onclick = () => navigate(b.dataset.view); });
  $("#computePill").onclick = () => navigate("settings");
  $("#aiPill").onclick = () => navigate("ai");
  $("#themeToggle").onclick = () => toggleThemeQuick();
  $("#keysBtn").onclick = () => $("#dlgShortcuts").showModal();

  $("#ljbPause").onclick = async () => {
    if (!State.activeJob) return;
    if (State.activeJob.status === "paused") await postJSON(`/api/jobs/${State.activeJob.id}/resume`);
    else await postJSON(`/api/jobs/${State.activeJob.id}/pause`);
  };
  $("#ljbStop").onclick = async () => {
    if (!State.activeJob) return;
    await postJSON(`/api/jobs/${State.activeJob.id}/cancel`);
  };

  $("#quickKeySave").onclick = async () => {
    const key = $("#quickKeyInput").value.trim();
    if (!key) return;
    const r = await postJSON("/api/ai/quick-key", { api_key: key });
    $("#quickKeyInput").value = "";
    $("#dlgQuickKey").close();
    toast(`Added key for ${r.provider}!`, "ok");
    await refreshSystem();
  };

  $("#colabRecheckBtn").onclick = async () => {
    const st = await getJSON("/api/colab/status");
    State.system.colab = st;
    updateHeaderPills();
    toast(st.authenticated ? "Colab CLI authenticated!" : "Still not signed in.", st.authenticated ? "ok" : "err");
    if (st.authenticated) $("#dlgColabAuth").close();
  };

  $("#handoffCopyBtn").onclick = async () => {
    await navigator.clipboard.writeText($("#handoffPromptOut").value);
    toast("Prompt copied! Paste it into Google Antigravity chat.");
  };

  $("#handoffImportBtn").onclick = async () => {
    const pid = $("#dlgHandoff").dataset.projectId;
    const txt = $("#handoffJsonIn").value.trim();
    if (!pid || !txt) return;
    try {
      const r = await postJSON(`/api/projects/${pid}/handoff-import`, { json_text: txt });
      State.project = r.project;
      State.clip = State.project.clips?.[0] || null;
      $("#dlgHandoff").close();
      toast(`Imported ${r.imported} clips from Antigravity!`);
      navigate("clips");
    } catch (e) {
      toast(e.message, "err");
    }
  };

  // Global keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    const tag = (e.target.tagName || "").toLowerCase();
    const typing = tag === "input" || tag === "textarea" || tag === "select" || e.target.isContentEditable;
    if (e.key === "?" && !typing) { e.preventDefault(); $("#dlgShortcuts").showModal(); return; }
    if (State.view === "editor" && !typing) handleEditorKey(e);
  });

  subscribeJobs(handleJobUpdate);
  navigate("create");
}

boot().catch((err) => {
  console.error(err);
  toast("Failed to connect to ClipMint Studio backend", "err");
});
