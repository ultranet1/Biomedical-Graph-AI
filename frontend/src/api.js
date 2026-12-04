async function getJSON(path) {
  const res = await fetch(path);
  let body = null;
  try {
    body = await res.json();
  } catch {
    // not JSON (e.g. a proxy error page)
  }
  if (!res.ok && !body) throw new Error(`Request failed (HTTP ${res.status})`);
  return { ok: res.ok, status: res.status, body };
}

export const api = {
  health: () => getJSON("/api/health"),
  stats: () => getJSON("/api/stats"),
  examples: () => getJSON("/api/examples"),
  patients: () => getJSON("/api/patients"),
  patient: (id) => getJSON(`/api/patients/${encodeURIComponent(id)}`),
  search: (q) => getJSON(`/api/search?q=${encodeURIComponent(q)}`),
  node: (id, limit = 80) => getJSON(`/api/graph/${encodeURIComponent(id)}?limit=${limit}`),
};

// streams /api/chat; the server sends one JSON event per line
export async function streamChat({ message, history, patientId, signal, onEvent }) {
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, history, patient_id: patientId || null }),
    signal,
  });
  if (!res.ok || !res.body) {
    let detail = "";
    try {
      detail = (await res.json()).error;
    } catch {
      // keep the status code message
    }
    throw new Error(detail || `The server answered HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, cut).trim();
      buffer = buffer.slice(cut + 1);
      if (line) onEvent(JSON.parse(line));
    }
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer));
}
