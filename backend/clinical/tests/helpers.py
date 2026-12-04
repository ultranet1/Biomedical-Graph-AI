from clinical.agent.llm import LLMError, LLMMessage, ToolCall
from clinical.graph.queries import ClinicalGraph
from clinical.graph.resolver import EntityResolver

from .fake_graph import FakeStore


def fake_clinical_graph(store=None):
    store = store or FakeStore()
    return ClinicalGraph(store, EntityResolver(store))


class ScriptedLLM:
    """Replays planned tool calls (or plain text), then streams a fixed answer."""

    def __init__(self, plans=None, answer="Grounded answer.", fail_chat=False, fail_stream=False):
        self.plans = list(plans or [])
        self.answer_text = answer
        self.fail_chat = fail_chat
        self.fail_stream = fail_stream
        self.chat_calls = []
        self.stream_calls = []

    def describe(self):
        return {"model": "scripted-model", "base_url": "http://scripted"}

    def health(self):
        return {"ok": True, **self.describe()}

    def chat(self, messages, tools=None, max_tokens=None):
        self.chat_calls.append(messages)
        if self.fail_chat:
            raise LLMError("connection refused")
        if not self.plans:
            return LLMMessage("DONE", [])
        plan = self.plans.pop(0)
        if isinstance(plan, str):
            return LLMMessage(plan, [])
        return LLMMessage("", [ToolCall(name, args) for name, args in plan])

    def stream(self, messages, max_tokens=None):
        self.stream_calls.append(messages)
        if self.fail_stream:
            raise LLMError("stream failed")
        for word in self.answer_text.split(" "):
            yield word + " "
