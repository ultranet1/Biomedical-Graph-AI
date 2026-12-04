import { useEffect, useMemo, useRef, useState } from "react";
import { api, streamChat } from "../api.js";
import { ENTITY } from "../entities.js";
import EvidenceGraph from "./EvidenceGraph.jsx";
import Markdown from "./Markdown.jsx";
import QueryTrace from "./QueryTrace.jsx";

let seq = 0;
const nextId = () => `m${Date.now()}_${seq++}`;

function mergeGraph(current, extra) {
  const nodes = new Map((current?.nodes || []).map((n) => [n.id, n]));
  (extra?.nodes || []).forEach((n) => nodes.set(n.id, { ...nodes.get(n.id), ...n }));
  const key = (l) => `${l.source}|${l.target}|${l.type}`;
  const links = new Map((current?.links || []).map((l) => [key(l), l]));
  (extra?.links || []).forEach((l) => links.set(key(l), l));
  return { nodes: [...nodes.values()], links: [...links.values()] };
}

function EntityChips({ entities }) {
  if (!entities?.length) return null;
  return (
    <ul className="chips" aria-label="Recognised in your question">
      {entities.map((e) => (
        <li key={e.id} className="chip" style={{ "--chip": ENTITY[e.label]?.color, "--chip-tint": ENTITY[e.label]?.tint }}>
          {e.name}
        </li>
      ))}
    </ul>
  );
}

function Answer({ msg, selected, onSelect }) {
  return (
    <article className={`turn turn--assistant${selected ? " is-selected" : ""}`}>
      <EntityChips entities={msg.entities} />
      {msg.content ? (
        <Markdown>{msg.content}</Markdown>
      ) : (
        msg.pending && <p className="turn__status" role="status">{msg.status || "Starting"}…</p>
      )}
      {msg.error && <p className="turn__error" role="alert">{msg.error}</p>}
      {!msg.pending && (msg.steps.length > 0 || msg.graph?.nodes?.length > 0) && !selected && (
        <button type="button" className="link-button" onClick={onSelect}>
          Show the evidence for this answer
        </button>
      )}
    </article>
  );
}

function EmptyState({ examples, onAsk }) {
  const groups = useMemo(() => {
    const map = new Map();
    examples.forEach((e) => map.set(e.group, [...(map.get(e.group) || []), e.question]));
    return [...map.entries()];
  }, [examples]);
  return (
    <div className="empty">
      <h1 className="empty__title">Ask about a patient, a drug or a disease</h1>
      <p className="empty__lede">
        Answers are built from a knowledge graph linking twelve synthetic patients to their diagnoses, medications,
        treatments and symptoms, and drugs to their interactions, contraindications and side effects.
      </p>
      <div className="examples">
        {groups.map(([group, questions]) => (
          <section key={group} className="examples__group" style={{ "--accent": ENTITY[group]?.color || "#14233A" }}>
            <h2>{group === "Cohort" ? "Groups of patients" : group}</h2>
            <ul>
              {questions.map((q) => (
                <li key={q}>
                  <button type="button" onClick={() => onAsk(q)}>{q}</button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}

export default function ChatView({ messages, setMessages, patientContext, clearPatientContext, onOpenNode }) {
  const [input, setInput] = useState("");
  const [examples, setExamples] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const abortRef = useRef(null);
  const endRef = useRef(null);
  const inputRef = useRef(null);
  const busy = messages.some((m) => m.pending);

  useEffect(() => {
    api.examples().then(({ body }) => setExamples(body?.examples || [])).catch(() => setExamples([]));
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages]);

  const assistantMessages = messages.filter((m) => m.role === "assistant");
  const selected = assistantMessages.find((m) => m.id === selectedId) || assistantMessages[assistantMessages.length - 1];

  const update = (id, fn) => setMessages((all) => all.map((m) => (m.id === id ? fn(m) : m)));

  async function ask(text) {
    const question = text.trim();
    if (!question || busy) return;
    const history = messages
      .filter((m) => m.content && !m.error)
      .map((m) => ({ role: m.role, content: m.content }));
    const answerId = nextId();
    setMessages((all) => [
      ...all,
      { id: nextId(), role: "user", content: question },
      { id: answerId, role: "assistant", content: "", steps: [], graph: { nodes: [], links: [] }, pending: true, status: "Starting" },
    ]);
    setSelectedId(answerId);
    setInput("");
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await streamChat({
        message: question,
        history,
        patientId: patientContext?.id,
        signal: controller.signal,
        onEvent: (ev) => {
          switch (ev.type) {
            case "entities":
              update(answerId, (m) => ({ ...m, entities: ev.entities }));
              break;
            case "status":
              update(answerId, (m) => ({ ...m, status: ev.message }));
              break;
            case "tool_call":
              update(answerId, (m) => ({ ...m, steps: [...m.steps, { ...ev, pending: true }] }));
              break;
            case "tool_result":
              update(answerId, (m) => ({
                ...m,
                steps: m.steps.map((s) => (s.id === ev.id ? { ...s, ...ev, pending: false } : s)),
                graph: ev.ok ? mergeGraph(m.graph, ev.graph) : m.graph,
              }));
              break;
            case "token":
              update(answerId, (m) => ({ ...m, content: m.content + ev.content }));
              break;
            case "error":
              update(answerId, (m) => ({ ...m, error: ev.message }));
              break;
            case "done":
              update(answerId, (m) => ({ ...m, pending: false, graph: ev.graph, llm: ev.llm, elapsed: ev.elapsed_ms }));
              break;
            default:
          }
        },
      });
    } catch (err) {
      const stopped = err.name === "AbortError";
      update(answerId, (m) => ({ ...m, error: stopped ? "Stopped." : `Could not reach the server: ${err.message}` }));
    } finally {
      update(answerId, (m) => ({ ...m, pending: false, steps: m.steps.map((s) => ({ ...s, pending: false })) }));
      abortRef.current = null;
      inputRef.current?.focus();
    }
  }

  function onKeyDown(e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      ask(input);
    }
  }

  const answeredBy = selected && !selected.pending && selected.llm
    ? selected.llm.used
      ? `Written by ${selected.llm.model} from the graph results`
      : "Shown straight from the graph results (no language model used)"
    : null;

  return (
    <div className="chat">
      <section className="conversation" aria-label="Conversation">
        <div className="conversation__scroll">
          {messages.length === 0 ? (
            <EmptyState examples={examples} onAsk={ask} />
          ) : (
            messages.map((m) =>
              m.role === "user" ? (
                <p key={m.id} className="turn turn--user">{m.content}</p>
              ) : (
                <Answer key={m.id} msg={m} selected={selected?.id === m.id} onSelect={() => setSelectedId(m.id)} />
              )
            )
          )}
          <div ref={endRef} />
        </div>

        <form className="composer" onSubmit={(e) => { e.preventDefault(); ask(input); }}>
          {patientContext && (
            <p className="composer__context">
              <span className="chip" style={{ "--chip": ENTITY.Patient.color, "--chip-tint": ENTITY.Patient.tint }}>
                {patientContext.name} ({patientContext.id})
              </span>
              questions without a name are about this patient
              <button type="button" className="link-button" onClick={clearPatientContext}>Clear</button>
            </p>
          )}
          <label htmlFor="question" className="visually-hidden">Your question</label>
          <textarea
            id="question"
            ref={inputRef}
            rows={2}
            value={input}
            maxLength={2000}
            placeholder="e.g. Is it safe to add naproxen for P005?"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
          />
          {busy ? (
            <button type="button" className="button button--quiet" onClick={() => abortRef.current?.abort()}>Stop</button>
          ) : (
            <button type="submit" className="button" disabled={!input.trim()}>Ask</button>
          )}
        </form>
        <p className="disclaimer">Synthetic data for demonstration. Not for clinical decisions.</p>
      </section>

      <aside className="evidence" aria-label="Evidence">
        <header className="evidence__head">
          <h2>Evidence</h2>
          {answeredBy && (
            <p>
              {answeredBy}
              {selected.elapsed ? ` in ${(selected.elapsed / 1000).toFixed(1)} s` : ""}.
            </p>
          )}
        </header>
        <EvidenceGraph
          graph={selected?.graph}
          onNodeClick={onOpenNode}
          emptyText="The records and relationships used for each answer appear here. Click any node to open it in Explore."
        />
        <QueryTrace steps={selected?.steps} />
      </aside>
    </div>
  );
}
