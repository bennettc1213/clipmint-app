// Clean REST + SSE API client for ClipMint Studio
export async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: opts.body instanceof FormData ? undefined : { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const j = await res.json();
      msg = j.detail || j.error || msg;
    } catch {}
    throw new Error(msg);
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return res.json();
  return res.text();
}

export const getJSON = (p) => api(p);
export const postJSON = (p, body) => api(p, { method: "POST", body: JSON.stringify(body ?? {}) });
export const putJSON = (p, body) => api(p, { method: "PUT", body: JSON.stringify(body ?? {}) });
export const delJSON = (p) => api(p, { method: "DELETE" });

export async function uploadFile(url, file) {
  const fd = new FormData();
  fd.append("file", file);
  return api(url, { method: "POST", body: fd });
}

export function subscribeJobs(onJob) {
  const es = new EventSource("/api/events");
  es.addEventListener("job", (e) => {
    try {
      onJob(JSON.parse(e.data));
    } catch {}
  });
  return es;
}

export function mediaUrl(absPath) {
  return `/api/media?path=${encodeURIComponent(absPath || "")}`;
}
