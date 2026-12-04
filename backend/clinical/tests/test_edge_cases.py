import json
import random
import string
from unittest import mock

from django.test import SimpleTestCase, override_settings

from clinical.agent import tools
from clinical.agent.router import plan
from clinical.agent.runner import ClinicalAgent
from clinical.graph import client, resolver
from clinical.graph.resolver import lucene_query

from .fake_graph import FakeStore
from .helpers import ScriptedLLM, fake_clinical_graph

AGENT_CFG = {"MAX_STEPS": 3, "MAX_TOOL_CALLS_PER_STEP": 3, "HISTORY_TURNS": 4}


class LuceneOperatorTests(SimpleTestCase):
    def test_operators_are_neutralised(self):
        for text in ("aspirin AND warfarin", "NOT metformin", "kidney OR liver", "from A TO B"):
            q = lucene_query(text)
            body = q.split(" OR ", 1)[1]  # the term list after the boosted phrase
            for op in ("AND", "OR", "NOT", "TO"):
                self.assertNotIn(f" {op} ", f" {body.replace(' OR ', ' | ')} ", f"{text!r} -> {q!r}")

    def test_unicode_names_are_tokenised_whole(self):
        # ASCII-only tokenising split "José" into "jos" and dropped accented letters
        self.assertEqual(resolver.normalise("José Müller"), "josé müller")


class GraphErrorHandlingTests(SimpleTestCase):
    def test_client_error_becomes_graph_query_error(self):
        from neo4j.exceptions import ClientError

        from clinical.graph.client import GraphQueryError, Neo4jStore

        store = Neo4jStore.__new__(Neo4jStore)
        store.database = "neo4j"
        session = mock.MagicMock()
        session.__enter__.return_value.execute_read.side_effect = ClientError("no such fulltext schema index")
        store._driver = mock.MagicMock(session=mock.MagicMock(return_value=session))
        with self.assertRaises(GraphQueryError):
            store.read("CALL db.index.fulltext.queryNodes('x', 'y')")

    def test_missing_fulltext_index_degrades_to_no_match(self):
        from clinical.graph.client import GraphQueryError

        class NoIndex(FakeStore):
            def read(self, query, **p):
                if "db.index.fulltext" in query:
                    raise GraphQueryError("There is no such fulltext schema index: entity_search")
                return super().read(query, **p)

        cg = fake_clinical_graph(NoIndex())
        self.assertEqual(cg.resolver.resolve("metfromin"), [])          # fuzzy path fails soft
        self.assertEqual(cg.resolver.resolve("Glucophage")[0].id, "DRG_METFORMIN")  # lexicon still works


@override_settings(ALLOWED_HOSTS=["testserver"])
class ApiErrorTests(SimpleTestCase):
    def setUp(self):
        from clinical.graph.client import GraphQueryError

        class Broken(FakeStore):
            def read(self, query, **p):
                raise GraphQueryError("syntax error near 'XYZ'")

        client.set_graph(Broken())
        resolver.reset_resolver()
        self.addCleanup(client.set_graph, None)
        self.addCleanup(resolver.reset_resolver)

    def test_read_endpoints_return_json_errors(self):
        for path in ("/api/patients", "/api/patients/P001", "/api/search?q=x", "/api/graph/P001"):
            resp = self.client.get(path)
            self.assertIn(resp.status_code, (500, 503), path)
            self.assertEqual(resp["Content-Type"], "application/json", path)
            self.assertIn("error", resp.json())

    def test_chat_reports_error_event(self):
        with mock.patch("clinical.views.get_llm", return_value=None):
            resp = self.client.post("/api/chat", json.dumps({"message": "P001", "stream": False}), content_type="application/json")
        self.assertEqual(resp["Content-Type"], "application/json")
        self.assertTrue(resp.json()["errors"])


class ClassLevelSafetyTests(SimpleTestCase):
    def setUp(self):
        self.cg = fake_clinical_graph()

    def test_allergy_to_same_class_is_flagged(self):
        # P007 is allergic to ibuprofen (NSAID); naproxen is also an NSAID
        r = self.cg.check_medication_safety("P007", "naproxen")
        self.assertNotEqual(r.data["verdict"], "NO CONFLICTS RECORDED")
        self.assertIn("Ibuprofen", r.markdown)

    def test_duplicate_class_is_flagged(self):
        # P006 already takes simvastatin; atorvastatin is the same class
        r = self.cg.check_medication_safety("P006", "atorvastatin")
        self.assertIn("Simvastatin", r.markdown)
        self.assertNotEqual(r.data["verdict"], "NO CONFLICTS RECORDED")

    def test_treatment_options_carry_class_flags(self):
        opts = {d["name"]: d for d in self.cg.find_treatment_options("osteoarthritis", "P007").data["drugs"]}
        self.assertEqual([a["name"] for a in opts["Naproxen"]["class_allergies"]], ["Ibuprofen"])
        self.assertNotEqual(opts["Naproxen"]["flag"], "ok")
        self.assertEqual(opts["Ibuprofen"]["flag"], "avoid")


class MentionOrderTests(SimpleTestCase):
    def test_mentions_in_reading_order(self):
        r = fake_clinical_graph().resolver
        ids = [e.id for e in r.find_mentions("Compare P003 with Kenta Albuquerque and P001")]
        self.assertEqual(ids, ["P003", "P008", "P001"])

    def test_context_prefers_latest_user_turn(self):
        agent = ClinicalAgent(fake_clinical_graph(), None, AGENT_CFG)
        history = [
            {"role": "user", "content": "Tell me about P010"},
            {"role": "assistant", "content": "Daniel (P010) has asthma, unlike P003 who is well controlled."},
        ]
        self.assertEqual(agent._context_patient(history, None).id, "P010")


class FuzzTests(SimpleTestCase):
    # random and hostile input must never raise out of tools, router or agent

    def test_tools_never_raise(self):
        cg = fake_clinical_graph()
        rng = random.Random(7)
        alphabet = string.printable + "éüßΩ漢字💊"
        samples = ["", " ", "P", "P0000000001", "'; MATCH (n) DETACH DELETE n //", '"', "\\", "~*?", "AND OR NOT",
                   "x" * 5000, "null", "None"] + ["".join(rng.choice(alphabet) for _ in range(rng.randint(1, 40))) for _ in range(150)]
        for name, tool in tools.TOOLS_BY_NAME.items():
            for s in samples:
                args = {p: s for p in tool.params}
                result, _ = tools.execute(cg, name, args)
                self.assertIsInstance(result.markdown, str)
                self.assertNotEqual(result.title, "Tool error", f"{name}({s!r}): {result.markdown}")

    def test_agent_never_raises(self):
        rng = random.Random(11)
        cg = fake_clinical_graph()
        for _ in range(60):
            q = "".join(rng.choice(string.ascii_letters + " ?'\"P0123456789") for _ in range(rng.randint(1, 80)))
            events = list(ClinicalAgent(cg, ScriptedLLM(plans=["DONE"]), AGENT_CFG).run(q))
            self.assertEqual(events[-1]["type"], "done")
            self.assertFalse(any(e["type"] == "error" for e in events), q)

    def test_router_on_hostile_text(self):
        r = fake_clinical_graph().resolver
        for q in ["", "????", "P001 P002 P003 aspirin warfarin CKD HF fever", "which patients"]:
            steps = plan(q, r.find_mentions(q))
            self.assertTrue(steps)
