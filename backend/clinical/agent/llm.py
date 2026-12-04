import json
import re
import uuid
from dataclasses import dataclass, field

import requests
from django.conf import settings


class LLMError(RuntimeError):
    pass


@dataclass
class ToolCall:
    name: str
    arguments: dict
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])


@dataclass
class LLMMessage:
    content: str
    tool_calls: list


def _as_dict(raw):
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def recover_text_tool_calls(content, known_tools):
    # small models sometimes print the call as JSON instead of using the tool_calls field
    match = re.search(r"\{.*\}", content or "", re.S)
    if not match:
        return []
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    name = parsed.get("name")
    if name not in known_tools:
        return []
    return [ToolCall(name, _as_dict(parsed.get("arguments") or parsed.get("parameters")))]


class OllamaLLM:
    """Client for Ollama's native /api/chat (unlike /v1 it lets us set num_ctx per request)."""

    def __init__(self, base_url, model, temperature=0.1, num_ctx=8192, timeout=180):
        self.base_url = re.sub(r"/v1/?$", "", base_url.rstrip("/"))
        self.model = model
        self.temperature = temperature
        self.num_ctx = num_ctx
        self.timeout = timeout

    def describe(self):
        return {"model": self.model, "base_url": self.base_url}

    def _post(self, messages, tools=None, stream=False, max_tokens=None):
        payload = {
            "model": self.model,
            "messages": [self._to_ollama(m) for m in messages],
            "stream": stream,
            "keep_alive": "30m",
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx},
        }
        if max_tokens:
            payload["options"]["num_predict"] = max_tokens
        if tools:
            payload["tools"] = tools
        try:
            resp = requests.post(f"{self.base_url}/api/chat", json=payload, stream=stream, timeout=(5, self.timeout))
        except requests.RequestException as exc:
            raise LLMError(f"cannot reach LLM at {self.base_url}: {exc}") from exc
        if resp.status_code >= 400:
            raise LLMError(f"LLM returned HTTP {resp.status_code}: {resp.text[:300]}")
        return resp

    @staticmethod
    def _to_ollama(m):
        if m.get("tool_calls"):
            calls = [{"function": {"name": c.name, "arguments": c.arguments}} for c in m["tool_calls"]]
            return {"role": "assistant", "content": m.get("content") or "", "tool_calls": calls}
        if m["role"] == "tool":
            return {"role": "tool", "content": m["content"], "tool_name": m.get("name", "")}
        return {"role": m["role"], "content": m["content"]}

    def chat(self, messages, tools=None, max_tokens=None):
        msg = self._post(messages, tools=tools, max_tokens=max_tokens).json().get("message", {})
        calls = [ToolCall(c["function"]["name"], _as_dict(c["function"].get("arguments")))
                 for c in msg.get("tool_calls") or [] if c.get("function", {}).get("name")]
        return LLMMessage(msg.get("content") or "", calls)

    def stream(self, messages, max_tokens=None):
        resp = self._post(messages, stream=True, max_tokens=max_tokens)
        try:
            for line in resp.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise LLMError(chunk["error"])
                text = chunk.get("message", {}).get("content")
                if text:
                    yield text
                if chunk.get("done"):
                    break
        except requests.RequestException as exc:
            raise LLMError(f"stream interrupted: {exc}") from exc
        finally:
            resp.close()

    def health(self):
        try:
            names = [m["name"] for m in requests.get(f"{self.base_url}/api/tags", timeout=5).json().get("models", [])]
        except (requests.RequestException, ValueError) as exc:
            return {"ok": False, "error": f"Ollama not reachable at {self.base_url}: {exc}", **self.describe()}
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        if wanted not in names:
            return {"ok": False, "error": f"model '{self.model}' not pulled yet (ollama pull {self.model})", **self.describe()}
        return {"ok": True, **self.describe()}


def build_llm():
    cfg = settings.LLM
    if not cfg["MODEL"]:
        return None  # graph-only answers
    return OllamaLLM(cfg["BASE_URL"], cfg["MODEL"], cfg["TEMPERATURE"], cfg["NUM_CTX"], cfg["TIMEOUT"])
