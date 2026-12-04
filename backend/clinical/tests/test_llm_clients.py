# The Ollama client against a small in-process mock server.
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.test import SimpleTestCase

from clinical.agent import tools
from clinical.agent.llm import LLMError, OllamaLLM
from clinical.agent.runner import ClinicalAgent

from .helpers import fake_clinical_graph

AGENT_CFG = {"MAX_STEPS": 3, "MAX_TOOL_CALLS_PER_STEP": 3, "HISTORY_TURNS": 4}


class MockServer:
    # serves `handler` on a free port; tests steer it through .behaviour
    def __init__(self, handler):
        self.requests = []
        self.behaviour = {}
        outer = self

        class H(handler):
            server_state = outer

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class OllamaHandler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200, {"models": [{"name": m} for m in self.server_state.behaviour.get("models", ["qwen2.5:3b"])]})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state = self.server_state
        state.requests.append(req)
        b = state.behaviour
        if b.get("status"):
            return self._send(b["status"], {"error": b.get("error", "boom")})
        if b.get("reject_tools") and "tools" in req:  # like Ollama with a model that has no tool support
            return self._send(400, {"error": b["reject_tools"]})
        if not req["stream"]:
            if any(m["role"] == "tool" for m in req["messages"]):
                return self._send(200, {"message": {"role": "assistant", "content": "DONE"}})
            return self._send(200, {"message": {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "check_medication_safety", "arguments": {"patient": "Sofie", "drug": "Advil"}}}]}})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        for tok in b.get("tokens", ["Avoid ", "ibuprofen."]):
            self.wfile.write((json.dumps({"message": {"content": tok}, "done": False}) + "\n").encode())
            self.wfile.flush()
        if b.get("stream_error"):
            self.wfile.write((json.dumps({"error": b["stream_error"]}) + "\n").encode())
            return
        self.wfile.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())



class OllamaClientTests(SimpleTestCase):
    def setUp(self):
        self.srv = MockServer(OllamaHandler)
        self.addCleanup(self.srv.close)
        self.llm = OllamaLLM(self.srv.url + "/v1", "qwen2.5:3b", num_ctx=8192, timeout=10)  # /v1 suffix is stripped

    def test_full_agent_round_trip(self):
        out = ClinicalAgent(fake_clinical_graph(), self.llm, AGENT_CFG).answer("Can Sofie take Advil?")
        self.assertEqual([(s["name"], s["source"]) for s in out["steps"]], [("check_medication_safety", "llm")])
        self.assertEqual(out["answer"], "Avoid ibuprofen.")
        self.assertTrue(out["llm"]["used"])
        planning, feedback, answer = self.srv.requests
        self.assertEqual(planning["options"]["num_ctx"], 8192)
        self.assertEqual(len(planning["tools"]), len(tools.TOOLS))
        self.assertEqual(feedback["messages"][-1]["role"], "tool")
        self.assertEqual(feedback["messages"][-1]["tool_name"], "check_medication_safety")
        self.assertIn("AVOID", answer["messages"][-1]["content"])       # evidence reaches the answer prompt
        self.assertNotIn("tools", answer)

    def test_health(self):
        self.assertTrue(self.llm.health()["ok"])
        self.srv.behaviour["models"] = ["llama3.2:3b"]
        h = self.llm.health()
        self.assertFalse(h["ok"])
        self.assertIn("ollama pull qwen2.5:3b", h["error"])

    def test_untagged_model_matches_latest(self):
        self.srv.behaviour["models"] = ["mistral:latest"]
        self.assertTrue(OllamaLLM(self.srv.url, "mistral").health()["ok"])

    def test_http_error_raises_llmerror(self):
        self.srv.behaviour.update(status=500, error="out of memory")
        with self.assertRaisesRegex(LLMError, "HTTP 500.*out of memory"):
            self.llm.chat([{"role": "user", "content": "hi"}])

    def test_model_without_tools_still_answers(self):
        self.srv.behaviour["reject_tools"] = "registry.ollama.ai/library/gemma:2b does not support tools"
        agent = ClinicalAgent(fake_clinical_graph(), self.llm, AGENT_CFG)
        events = list(agent.run("Is ibuprofen safe for P007?"))
        self.assertEqual(next(e for e in events if e["type"] == "tool_call")["source"], "router")
        self.assertIsNone(agent.llm_error)  # not treated as an outage
        self.assertTrue(events[-1]["llm"]["used"])  # the model still writes the answer
        self.assertEqual("".join(e["content"] for e in events if e["type"] == "token"), "Avoid ibuprofen.")

    def test_stream_error_mid_answer_keeps_evidence(self):
        self.srv.behaviour.update(tokens=["Partial "], stream_error="model crashed")
        out = ClinicalAgent(fake_clinical_graph(), self.llm, AGENT_CFG).answer("Can Sofie take Advil?")
        self.assertTrue(out["answer"].startswith("Partial "))
        self.assertIn("answer interrupted", out["answer"])
        self.assertIn("AVOID", out["answer"])
        self.assertIn("model crashed", out["llm"]["error"])

    def test_server_down(self):
        self.srv.close()
        self.assertFalse(self.llm.health()["ok"])
        with self.assertRaisesRegex(LLMError, "cannot reach LLM"):
            self.llm.chat([{"role": "user", "content": "hi"}])
        self.srv = MockServer(OllamaHandler)  # so the cleanup has something to close

