import { useEffect, useState } from "react";
import { api } from "../api.js";
import { ENTITY } from "../entities.js";
import EvidenceGraph from "./EvidenceGraph.jsx";
import Markdown from "./Markdown.jsx";

const HIDDEN_PROPS = new Set(["id", "name", "label", "search_text", "synonyms", "synthetic"]);

function NodeDetails({ node }) {
  const rows = Object.entries(node).filter(([k, v]) => !HIDDEN_PROPS.has(k) && v !== null && v !== "");
  return (
    <div className="details">
      <h2 className="details__title" style={{ "--accent": ENTITY[node.label]?.color }}>
        {node.name}
        <span>{ENTITY[node.label]?.noun || node.label}</span>
      </h2>
      {node.synonyms?.length > 0 && <p className="details__aka">Also known as {node.synonyms.join(", ")}</p>}
      <dl>
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt>{k.replaceAll("_", " ")}</dt>
            <dd>{String(v)}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export default function ExplorerView({ focusId, setFocusId, onAskAboutPatient }) {
  const [patients, setPatients] = useState([]);
  const [listError, setListError] = useState("");
  const [query, setQuery] = useState("");
  const [results, setResults] = useState(null);
  const [node, setNode] = useState(null);
  const [profile, setProfile] = useState(null);
  const [graph, setGraph] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.patients()
      .then(({ ok, body }) => (ok ? setPatients(body.patients) : setListError(body?.detail || body?.error || "The graph is not reachable.")))
      .catch((e) => setListError(e.message));
  }, []);

  useEffect(() => {
    if (!focusId && patients.length) setFocusId(patients[0].id);
  }, [focusId, patients, setFocusId]);

  useEffect(() => {
    if (!focusId) return;
    let live = true;
    setError("");
    api.node(focusId).then(({ ok, body }) => {
      if (!live) return;
      if (!ok) {
        setError(body?.error || "Could not load this record.");
        return;
      }
      setNode(body.node);
      setGraph(body.graph);
      if (body.node.label === "Patient") {
        // the profile graph also has the alert edges (interactions, contraindications)
        api.patient(focusId)
          .then(({ ok, body: p }) => {
            if (!live) return;
            setProfile(ok ? p : null);
            if (ok) setGraph(p.graph);
          })
          .catch((e) => live && setError(e.message));
      } else {
        setProfile(null);
      }
    }).catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [focusId]);

  async function onSearch(e) {
    e.preventDefault();
    if (!query.trim()) return;
    try {
      const { ok, body } = await api.search(query.trim());
      if (!ok) throw new Error(body?.detail || body?.error || "Search failed.");
      setResults(body.results || []);
    } catch (err) {
      setResults([]);
      setError(`Search failed: ${err.message}`);
    }
  }

  return (
    <div className="explore">
      <nav className="rail" aria-label="Browse the graph">
        <form className="search" onSubmit={onSearch} role="search">
          <label htmlFor="entity-search">Find a patient, disease, drug, treatment or symptom</label>
          <div className="search__row">
            <input id="entity-search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="e.g. Eliquis, CKD, dizziness" />
            <button type="submit" className="button button--small">Find</button>
          </div>
        </form>
        {results && (
          <ul className="rail__list" aria-label="Search results">
            {results.length === 0 && <li className="rail__note">Nothing matches “{query}”.</li>}
            {results.map((r) => (
              <li key={r.id}>
                <button type="button" className={focusId === r.id ? "is-current" : ""} onClick={() => setFocusId(r.id)}>
                  <span className="dot" style={{ background: ENTITY[r.label]?.color }} />
                  {r.name}
                  <small>{ENTITY[r.label]?.noun}</small>
                </button>
              </li>
            ))}
          </ul>
        )}
        <h2 className="rail__heading">Patients</h2>
        {listError && <p className="rail__note" role="alert">{listError}</p>}
        <ul className="rail__list">
          {patients.map((p) => (
            <li key={p.id}>
              <button type="button" className={focusId === p.id ? "is-current" : ""} onClick={() => setFocusId(p.id)}>
                <span className="patient-row">
                  <span>{p.name}</span>
                  {p.alert_count > 0 && (
                    <span className="alert-count" title={`${p.alert_count} medication safety alert${p.alert_count > 1 ? "s" : ""}`}>
                      {p.alert_count}
                    </span>
                  )}
                </span>
                <small>{p.id}, {p.age} {p.sex}, {p.diagnoses.slice(0, 2).join(", ")}{p.diagnoses.length > 2 ? "…" : ""}</small>
              </button>
            </li>
          ))}
        </ul>
      </nav>

      <section className="record" aria-live="polite">
        {error && <p className="turn__error" role="alert">{error}</p>}
        {profile?.ok ? (
          <>
            <Markdown className="prose prose--record">{profile.markdown}</Markdown>
            <button type="button" className="button" onClick={() => onAskAboutPatient(profile.data.patient)}>
              Ask about {profile.data.patient.name.split(" ")[0]}
            </button>
          </>
        ) : (
          node && <NodeDetails node={node} />
        )}
      </section>

      <aside className="evidence" aria-label="Connections">
        <header className="evidence__head">
          <h2>Connections</h2>
          <p>Click a node to open it.</p>
        </header>
        <EvidenceGraph graph={graph} onNodeClick={(n) => setFocusId(n.id)} emptyText="Choose a record to see what it connects to." />
      </aside>
    </div>
  );
}
