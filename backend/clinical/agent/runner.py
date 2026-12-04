import json
import logging
import time

from django.conf import settings

from ..graph.client import GraphError, GraphUnavailable
from ..graph.results import GraphBuilder, ToolResult
from . import prompts, router, tools
from .llm import LLMError, recover_text_tool_calls

logger = logging.getLogger(__name__)

TOOL_RESULT_CHARS = 2500
EVIDENCE_CHARS = 7000
HISTORY_CHARS = 600


class ClinicalAgent:
    """Plans graph queries with the LLM (falling back to the keyword router), then answers from the results."""

    def __init__(self, cg, llm, config=None):
        self.cg = cg
        self.llm = llm
        cfg = config or settings.AGENT
        self.max_steps = cfg.get("MAX_STEPS", 3)
        self.history_turns = cfg.get("HISTORY_TURNS", 4)
        self.llm_error = None

    def run(self, question, history=None, context_patient_id=None):
        """Yields events: entities, status, tool_call, tool_result, token, error, done."""
        started = time.perf_counter()
        history = self._clean_history(history or [])
        evidence, results, steps, seen = [], [], [], set()
        graph = GraphBuilder()

        def finish(used_llm):
            return {"type": "done", "graph": graph.to_dict(), "steps": steps, "llm": self._llm_info(used_llm),
                    "elapsed_ms": int((time.perf_counter() - started) * 1000)}

        def run_tool(name, args, source, call_id):
            tool = tools.TOOLS_BY_NAME.get(name)
            key = json.dumps([name, tools.normalise_args(tool, args) if tool else args], sort_keys=True, default=str)
            yield {"type": "tool_call", "id": call_id, "name": name, "args": args, "source": source}
            if key in seen:
                result, clean = ToolResult(False, "Duplicate call", "Already called with these arguments."), args
            else:
                seen.add(key)
                result, clean = tools.execute(self.cg, name, args)
            results.append(result)
            if result.ok:
                evidence.append(result)
                graph.merge(result.graph)
            steps.append({"id": call_id, "name": name, "args": clean, "source": source, "ok": result.ok, "title": result.title})
            yield {"type": "tool_result", "id": call_id, "name": name, "args": clean, "ok": result.ok,
                   "title": result.title, "markdown": result.markdown, "graph": result.graph}

        try:
            mentions = self.cg.resolver.find_mentions(question)
            context_patient = self._context_patient(history, context_patient_id)
            yield {"type": "entities", "entities": [e.as_dict() for e in mentions],
                   "context_patient": context_patient.as_dict() if context_patient else None}

            if self.llm:
                yield {"type": "status", "message": "Planning graph queries"}
                messages = self._planner_messages(question, history, mentions, context_patient)
                for _ in range(self.max_steps):
                    try:
                        reply = self.llm.chat(messages, tools=tools.schemas(), max_tokens=300)
                    except LLMError as exc:
                        # a model without tool support can still write the answer
                        if "does not support tools" not in str(exc):
                            self.llm_error = str(exc)
                        logger.warning("planning call failed: %s", exc)
                        break
                    calls = reply.tool_calls or recover_text_tool_calls(reply.content, tools.TOOLS_BY_NAME)
                    if not calls:
                        break
                    messages.append({"role": "assistant", "content": "", "tool_calls": calls[:3]})
                    for call in calls[:3]:
                        yield from run_tool(call.name, call.arguments, "llm", call.id)
                        messages.append({"role": "tool", "name": call.name, "content": results[-1].markdown[:TOOL_RESULT_CHARS]})

            if not evidence:
                yield {"type": "status", "message": "Routing question to graph queries"}
                for i, (name, args) in enumerate(router.plan(question, mentions, context_patient)):
                    yield from run_tool(name, args, "router", f"route_{i}")
        except GraphError as exc:
            kind = "unavailable" if isinstance(exc, GraphUnavailable) else "query failed"
            yield {"type": "error", "message": f"Knowledge graph {kind}: {exc}"}
            yield finish(False)
            return

        evidence_md = self._evidence(evidence)
        used_llm = False
        if self.llm and not self.llm_error and evidence:
            yield {"type": "status", "message": "Writing answer"}
            try:
                for token in self.llm.stream(self._answer_messages(question, history, evidence_md), settings.LLM["MAX_ANSWER_TOKENS"]):
                    used_llm = True
                    yield {"type": "token", "content": token}
            except LLMError as exc:
                self.llm_error = str(exc)
                if used_llm:
                    yield {"type": "token", "content": "\n\n_(answer interrupted, graph results below)_\n\n" + evidence_md}
        if not used_llm:
            yield {"type": "token", "content": self._graph_only_answer(evidence_md)}
        yield finish(used_llm)

    def answer(self, question, history=None, context_patient_id=None):
        # non-streaming version for the CLI, tests and {"stream": false} requests
        out = {"answer": "", "tool_results": [], "errors": []}
        for event in self.run(question, history, context_patient_id):
            kind = event["type"]
            if kind == "token":
                out["answer"] += event["content"]
            elif kind == "tool_result":
                out["tool_results"].append({k: event[k] for k in ("name", "args", "ok", "title", "markdown")})
            elif kind == "error":
                out["errors"].append(event["message"])
            elif kind == "entities":
                out["entities"] = event["entities"]
            elif kind == "done":
                out.update({k: event[k] for k in ("graph", "steps", "llm", "elapsed_ms")})
        return out

    def _clean_history(self, history):
        cleaned = [{"role": h["role"], "content": str(h["content"])[:HISTORY_CHARS]}
                   for h in history
                   if isinstance(h, dict) and h.get("role") in ("user", "assistant") and h.get("content")]
        return cleaned[-2 * self.history_turns:]

    def _context_patient(self, history, patient_id):
        # who "she" / "he" refers to: the patient picked in the UI, else the last one mentioned
        if patient_id:
            ent = self.cg.resolver.by_id(patient_id)
            if ent and ent.label == "Patient":
                return ent
        for turn in reversed(history):
            for ent in self.cg.resolver.find_mentions(turn["content"]):
                if ent.label == "Patient":
                    return ent
        return None

    def _planner_messages(self, question, history, mentions, context_patient):
        hints = prompts.entity_hints([e.as_dict() for e in mentions], context_patient.as_dict() if context_patient else None)
        return [{"role": "system", "content": prompts.PLANNER_SYSTEM.format(hints=hints)}, *history,
                {"role": "user", "content": question}]

    def _answer_messages(self, question, history, evidence_md):
        return [{"role": "system", "content": prompts.ANSWER_SYSTEM}, *history,
                {"role": "user", "content": prompts.ANSWER_USER.format(question=question, evidence=evidence_md)}]

    @staticmethod
    def _evidence(evidence):
        parts, total = [], 0
        for r in evidence:
            chunk = r.markdown[:TOOL_RESULT_CHARS]
            if total + len(chunk) > EVIDENCE_CHARS:
                parts.append("_(more results truncated)_")
                break
            parts.append(chunk)
            total += len(chunk)
        return "\n\n".join(parts)

    def _graph_only_answer(self, evidence_md):
        if not evidence_md:
            return "Nothing in the knowledge graph matches that. Try naming a patient (e.g. P001), disease, drug or symptom."
        note = " (language model not reachable, showing raw graph results)" if self.llm_error else ""
        return f"**Results from the knowledge graph**{note}\n\n{evidence_md}"

    def _llm_info(self, used):
        info = {"used": used, "error": self.llm_error}
        if self.llm:
            info.update(self.llm.describe())
        return info

