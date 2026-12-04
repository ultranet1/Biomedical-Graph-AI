import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from clinical.graph import client, resolver

from .fake_graph import FakeStore
from .helpers import ScriptedLLM


@override_settings(ALLOWED_HOSTS=["testserver"])
class ApiTests(SimpleTestCase):
    def setUp(self):
        self.store = FakeStore()
        client.set_graph(self.store)
        resolver.reset_resolver()
        self.llm = ScriptedLLM(plans=[[("get_patient_profile", {"patient": "P002"})]], answer="Two major interactions.")
        patcher = mock.patch("clinical.views.get_llm", return_value=self.llm)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(client.set_graph, None)
        self.addCleanup(resolver.reset_resolver)

    def test_health(self):
        body = self.client.get("/api/health").json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["neo4j"]["seeded"])
        self.assertTrue(body["llm"]["ok"])

    def test_health_reports_graph_outage(self):
        self.store.fail = True
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 503)
        self.assertFalse(resp.json()["neo4j"]["ok"])

    def test_read_endpoints(self):
        self.assertEqual(len(self.client.get("/api/patients").json()["patients"]), 12)
        profile = self.client.get("/api/patients/P003").json()
        self.assertTrue(profile["ok"])
        self.assertIn("nodes", profile["graph"])
        self.assertEqual(self.client.get("/api/patients/P999").status_code, 404)
        self.assertEqual(self.client.get("/api/search", {"q": "Eliquis"}).json()["results"][0]["id"], "DRG_APIXABAN")
        self.assertEqual(self.client.get("/api/search", {"q": "x", "label": "Bogus"}).status_code, 400)
        self.assertEqual(self.client.get("/api/graph/DIS_HF").json()["node"]["name"], "Heart failure")
        self.assertEqual(self.client.get("/api/graph/NOPE").status_code, 404)
        self.assertGreater(len(self.client.get("/api/examples").json()["examples"]), 3)

    def test_chat_stream_is_ndjson(self):
        resp = self.client.post("/api/chat", json.dumps({"message": "Review P002", "history": []}), content_type="application/json")
        self.assertEqual(resp["Content-Type"], "application/x-ndjson")
        self.assertEqual(resp["X-Accel-Buffering"], "no")
        events = [json.loads(line) for line in b"".join(resp.streaming_content).decode().splitlines() if line]
        types = [e["type"] for e in events]
        self.assertEqual(types[0], "entities")
        self.assertIn("tool_result", types)
        self.assertEqual(types[-1], "done")
        answer = "".join(e["content"] for e in events if e["type"] == "token")
        self.assertIn("Two major interactions.", answer)

    def test_chat_json_mode_and_patient_context(self):
        llm = ScriptedLLM(plans=["DONE"])
        with mock.patch("clinical.views.get_llm", return_value=llm):
            resp = self.client.post("/api/chat", json.dumps({"message": "Can she take aspirin?", "patient_id": "P012", "stream": False}),
                                    content_type="application/json")
        body = resp.json()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(body["tool_results"][0]["args"], {"patient": "P012", "drug": "Aspirin"})
        self.assertIn("AVOID", body["tool_results"][0]["markdown"])  # aspirin vs active peptic ulcer

    def test_chat_validation(self):
        post = lambda body: self.client.post("/api/chat", body, content_type="application/json")
        self.assertEqual(post("not json").status_code, 400)
        self.assertEqual(post(json.dumps({"message": ""})).status_code, 400)
        self.assertEqual(post(json.dumps({"message": "x" * 5000})).status_code, 400)
        self.assertEqual(post(json.dumps({"message": "hi", "history": "nope"})).status_code, 400)
        self.assertEqual(self.client.get("/api/chat").status_code, 405)
