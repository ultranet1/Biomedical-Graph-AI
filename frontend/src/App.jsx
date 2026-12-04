import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import ChatView from "./components/ChatView.jsx";
import ExplorerView from "./components/ExplorerView.jsx";

function Status() {
  const [health, setHealth] = useState(null);

  useEffect(() => {
    let live = true;
    const load = () =>
      api.health()
        .then(({ body }) => live && setHealth(body))
        .catch(() => live && setHealth({ neo4j: { ok: false, error: "backend not reachable" }, llm: { ok: false } }));
    load();
    const timer = setInterval(load, 30000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, []);

  if (!health) return <p className="status">Checking services…</p>;
  const graphText = !health.neo4j?.ok
    ? "Graph offline"
    : health.neo4j.seeded
      ? `Graph ready, ${health.neo4j.patients} patients`
      : "Graph empty: run setup.sh";
  const llmText = health.llm?.ok
    ? `${health.llm.model} ready`
    : health.llm?.provider === "none"
      ? "No language model: graph answers only"
      : "Model not ready: answers come straight from the graph";
  return (
    <ul className="status" aria-label="Service status">
      <li className={health.neo4j?.ok && health.neo4j.seeded ? "is-ok" : "is-bad"} title={health.neo4j?.error || ""}>{graphText}</li>
      <li className={health.llm?.ok ? "is-ok" : "is-warn"} title={health.llm?.error || ""}>{llmText}</li>
    </ul>
  );
}

export default function App() {
  const [view, setView] = useState("ask");
  const [messages, setMessages] = useState([]);
  const [patientContext, setPatientContext] = useState(null);
  const [focusId, setFocusId] = useState(null);

  const openNode = useCallback((node) => {
    setFocusId(node.id);
    setView("explore");
  }, []);

  const askAboutPatient = useCallback((patient) => {
    setPatientContext({ id: patient.id, name: patient.name });
    setView("ask");
  }, []);

  return (
    <div className="app">
      <header className="masthead">
        <div className="brand">
          <svg viewBox="0 0 32 32" width="26" height="26" aria-hidden="true">
            <path d="M9 10L23 9L16 23Z" fill="none" stroke="#14233A" strokeWidth="1.5" />
            <circle cx="9" cy="10" r="4.5" fill="#0E7C7B" />
            <circle cx="23" cy="9" r="4.5" fill="#2E5BBA" />
            <circle cx="16" cy="23" r="4.5" fill="#8E3B6B" />
          </svg>
          <span>Biomedical Graph AI</span>
        </div>
        <nav className="tabs" aria-label="Views">
          <button type="button" aria-current={view === "ask" ? "page" : undefined} onClick={() => setView("ask")}>Ask</button>
          <button type="button" aria-current={view === "explore" ? "page" : undefined} onClick={() => setView("explore")}>Explore</button>
        </nav>
        <Status />
      </header>
      <main className="main">
        {view === "ask" ? (
          <ChatView
            messages={messages}
            setMessages={setMessages}
            patientContext={patientContext}
            clearPatientContext={() => setPatientContext(null)}
            onOpenNode={openNode}
          />
        ) : (
          <ExplorerView focusId={focusId} setFocusId={setFocusId} onAskAboutPatient={askAboutPatient} />
        )}
      </main>
    </div>
  );
}
