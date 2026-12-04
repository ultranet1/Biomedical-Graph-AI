from django.test import SimpleTestCase

from clinical.agent import tools
from clinical.agent.llm import recover_text_tool_calls
from clinical.agent.router import plan
from clinical.agent.runner import ClinicalAgent

from .fake_graph import FakeStore
from .helpers import ScriptedLLM, fake_clinical_graph

AGENT_CFG = {"MAX_STEPS": 3, "MAX_TOOL_CALLS_PER_STEP": 3, "HISTORY_TURNS": 4}


def events_of(agent, *args, **kwargs):
    return list(agent.run(*args, **kwargs))


class LLMParsingTests(SimpleTestCase):
    def test_recover_tool_call_from_text(self):
        known = set(tools.TOOLS_BY_NAME)
        calls = recover_text_tool_calls('<tool_call>{"name": "get_drug_info", "arguments": {"drug": "warfarin"}}</tool_call>', known)
        self.assertEqual((calls[0].name, calls[0].arguments), ("get_drug_info", {"drug": "warfarin"}))
        calls = recover_text_tool_calls('```json\n{"name": "get_disease_info", "arguments": "{\\"disease\\": \\"CKD\\"}"}\n```', known)
        self.assertEqual(calls[0].arguments, {"disease": "CKD"})
        self.assertEqual(recover_text_tool_calls('{"name": "rm_rf", "arguments": {}}', known), [])
        self.assertEqual(recover_text_tool_calls("Plain prose answer.", known), [])

    def test_argument_aliases(self):
        tool = tools.TOOLS_BY_NAME["check_medication_safety"]
        self.assertEqual(tools.normalise_args(tool, {"patient_id": "P001", "medication": ["Advil"], "junk": 1}),
                         {"patient": "P001", "drug": "Advil"})
        single = tools.TOOLS_BY_NAME["get_drug_info"]
        self.assertEqual(tools.normalise_args(single, {"drug_name": "aspirin"}), {"drug": "aspirin"})
        self.assertEqual(tools.normalise_args(single, {"whatever": "aspirin"}), {"drug": "aspirin"})

    def test_schemas_are_openai_shaped(self):
        for schema in tools.schemas():
            self.assertEqual(schema["type"], "function")
            params = schema["function"]["parameters"]
            self.assertTrue(set(params["required"]) <= set(params["properties"]))


class RouterTests(SimpleTestCase):
    def setUp(self):
        self.r = fake_clinical_graph().resolver

    def route(self, question, context=None):
        return plan(question, self.r.find_mentions(question), context)

    def test_routes(self):
        self.assertEqual(self.route("Is ibuprofen safe for P007?")[0][0], "check_medication_safety")
        self.assertEqual(self.route("Treatment options for Ahmad's pneumonia")[0], ("find_treatment_options", {"disease": "Community-acquired pneumonia", "patient": "P006"}))
        self.assertEqual(self.route("Which antibiotic should we use for P006's pneumonia?")[0][0], "find_treatment_options")
        self.assertEqual(self.route("Why does P009 have bradycardia?")[0][0], "explain_patient_symptoms")
        self.assertEqual(self.route("Tell me about P004")[0][0], "get_patient_profile")
        self.assertEqual(self.route("Which patients are on warfarin?")[0], ("find_patients", {"drug": "Warfarin"}))
        self.assertEqual(self.route("Does warfarin interact with aspirin?")[0][0], "check_drug_interaction")
        self.assertEqual(self.route("What is the first-line therapy for AFib?")[0][0], "find_treatment_options")
        self.assertEqual(self.route("What is COPD?")[0][0], "get_disease_info")
        self.assertEqual(self.route("hyperkalemia")[0][0], "lookup_symptom")
        self.assertEqual(self.route("something about zebras")[0][0], "search_knowledge_graph")

    def test_pronoun_uses_context_patient(self):
        ctx = self.r.by_id("P001")
        self.assertEqual(self.route("Can she take naproxen?", ctx)[0], ("check_medication_safety", {"patient": "P001", "drug": "Naproxen"}))


class AgentTests(SimpleTestCase):
    def test_llm_tool_loop_then_grounded_stream(self):
        llm = ScriptedLLM(plans=[[("check_medication_safety", {"patient": "Sofie", "drug": "Advil"})]], answer="Avoid ibuprofen: allergy.")
        agent = ClinicalAgent(fake_clinical_graph(), llm, AGENT_CFG)
        events = events_of(agent, "Can Sofie take Advil?")
        types = [e["type"] for e in events]
        self.assertEqual(types[0], "entities")
        self.assertIn("tool_call", types)
        result = next(e for e in events if e["type"] == "tool_result")
        self.assertTrue(result["ok"])
        self.assertIn("AVOID", result["markdown"])
        answer = "".join(e["content"] for e in events if e["type"] == "token")
        self.assertEqual(answer.strip(), "Avoid ibuprofen: allergy.")
        done = events[-1]
        self.assertTrue(done["llm"]["used"])
        self.assertTrue(any(n["id"] == "DRG_IBUPROFEN" for n in done["graph"]["nodes"]))
        # the answer prompt carries the evidence, and only the evidence
        self.assertIn("AVOID", llm.stream_calls[0][-1]["content"])
        # tool result was fed back to the planner
        self.assertEqual(llm.chat_calls[-1][-1]["role"], "tool")

    def test_falls_back_to_router_when_model_calls_no_tool(self):
        llm = ScriptedLLM(plans=["I think metformin is fine."])
        agent = ClinicalAgent(fake_clinical_graph(), llm, AGENT_CFG)
        events = events_of(agent, "Is metformin OK for P001?")
        call = next(e for e in events if e["type"] == "tool_call")
        self.assertEqual((call["name"], call["source"]), ("check_medication_safety", "router"))
        self.assertTrue(events[-1]["llm"]["used"])

    def test_text_tool_call_is_recovered(self):
        llm = ScriptedLLM(plans=['{"name": "get_disease_info", "arguments": {"disease": "CKD"}}'])
        agent = ClinicalAgent(fake_clinical_graph(), llm, AGENT_CFG)
        call = next(e for e in events_of(agent, "Tell me about CKD") if e["type"] == "tool_call")
        self.assertEqual((call["name"], call["source"]), ("get_disease_info", "llm"))

    def test_llm_down_gives_graph_only_answer(self):
        agent = ClinicalAgent(fake_clinical_graph(), ScriptedLLM(fail_chat=True), AGENT_CFG)
        events = events_of(agent, "Give me a medication review for patient P001.")
        answer = "".join(e["content"] for e in events if e["type"] == "token")
        self.assertIn("Results from the knowledge graph", answer)
        self.assertIn("CONTRAINDICATION", answer)
        self.assertFalse(events[-1]["llm"]["used"])
        self.assertIn("connection refused", events[-1]["llm"]["error"])

    def test_no_llm_configured(self):
        out = ClinicalAgent(fake_clinical_graph(), None, AGENT_CFG).answer("Which drugs can cause hyperkalemia?")
        self.assertIn("Lisinopril", out["answer"])
        self.assertEqual(out["tool_results"][0]["name"], "lookup_symptom")

    def test_failed_llm_calls_trigger_router(self):
        llm = ScriptedLLM(plans=[[("get_drug_info", {"drug": "unobtainium"})]])
        agent = ClinicalAgent(fake_clinical_graph(), llm, AGENT_CFG)
        results = [e for e in events_of(agent, "Does warfarin interact with amiodarone?") if e["type"] == "tool_result"]
        self.assertFalse(results[0]["ok"])
        self.assertEqual(results[-1]["name"], "check_drug_interaction")
        self.assertTrue(results[-1]["ok"])

    def test_duplicate_calls_are_not_rerun(self):
        same = [("get_drug_info", {"drug": "aspirin"})]
        agent = ClinicalAgent(fake_clinical_graph(), ScriptedLLM(plans=[same, same]), AGENT_CFG)
        results = [e for e in events_of(agent, "aspirin?") if e["type"] == "tool_result"]
        self.assertEqual([r["ok"] for r in results], [True, False])

    def test_follow_up_resolves_patient_from_history(self):
        history = [{"role": "user", "content": "Tell me about P010"}, {"role": "assistant", "content": "Daniel has asthma."}]
        out = ClinicalAgent(fake_clinical_graph(), None, AGENT_CFG).answer("Is his propranolol a problem?", history)
        self.assertEqual(out["tool_results"][0]["args"], {"patient": "P010", "drug": "Propranolol"})
        self.assertIn("AVOID", out["answer"])

    def test_graph_outage_is_reported(self):
        store = FakeStore()
        store.fail = True
        events = events_of(ClinicalAgent(fake_clinical_graph(store), None, AGENT_CFG), "P001")
        self.assertEqual(events[0]["type"], "error")
        self.assertEqual(events[-1]["type"], "done")
