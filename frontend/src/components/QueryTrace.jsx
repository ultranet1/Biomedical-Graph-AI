import { useState } from "react";
import { TOOL_LABEL } from "../entities.js";
import Markdown from "./Markdown.jsx";

function argText(args) {
  return Object.values(args || {}).join(", ");
}

function Step({ step }) {
  const [open, setOpen] = useState(false);
  const state = step.pending ? "running" : step.ok ? "ok" : "failed";
  return (
    <li className={`step step--${state}`}>
      <button type="button" className="step__head" onClick={() => setOpen((v) => !v)} aria-expanded={open} disabled={step.pending}>
        <span className="step__mark" aria-hidden="true" />
        <span className="step__name">{TOOL_LABEL[step.name] || step.name}</span>
        <span className="step__args">{argText(step.args)}</span>
        <span className="step__who" title={step.source === "llm" ? "Chosen by the language model" : "Chosen by the keyword router"}>
          {step.source === "llm" ? "model" : "router"}
        </span>
      </button>
      {open && step.markdown && <Markdown className="prose prose--evidence">{step.markdown}</Markdown>}
    </li>
  );
}

export default function QueryTrace({ steps }) {
  if (!steps?.length) return null;
  return (
    <section className="trace" aria-label="Graph queries used for this answer">
      <h3 className="trace__title">Graph queries behind this answer</h3>
      <ol className="trace__list">
        {steps.map((s) => (
          <Step key={s.id} step={s} />
        ))}
      </ol>
    </section>
  );
}
