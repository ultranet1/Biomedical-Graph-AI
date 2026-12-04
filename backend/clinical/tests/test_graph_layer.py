import copy

from django.test import SimpleTestCase

from clinical.graph.loader import SeedValidationError, build_plan, load_seed_file, symptom_id
from clinical.graph.resolver import lucene_query

from .helpers import fake_clinical_graph


class SeedDataTests(SimpleTestCase):
    def test_bundled_seed_is_valid(self):
        counts = build_plan(load_seed_file()).counts()
        self.assertEqual(counts["Patient"], 12)
        self.assertGreater(counts["INTERACTS_WITH"], 20)
        self.assertGreater(counts["Symptom"], 40)

    def test_unknown_reference_is_rejected(self):
        data = copy.deepcopy(load_seed_file())
        data["patients"][0]["medications"].append({"drug": "DRG_DOES_NOT_EXIST"})
        with self.assertRaises(SeedValidationError) as ctx:
            build_plan(data)
        self.assertIn("DRG_DOES_NOT_EXIST", str(ctx.exception))

    def test_duplicate_interaction_and_bad_severity_rejected(self):
        data = copy.deepcopy(load_seed_file())
        first = data["interactions"][0]
        data["interactions"].append({"a": first["b"], "b": first["a"], "severity": "terrible", "effect": "x"})
        with self.assertRaises(SeedValidationError) as ctx:
            build_plan(data)
        self.assertIn("duplicate interaction", str(ctx.exception))
        self.assertIn("severity", str(ctx.exception))

    def test_symptom_ids_are_stable(self):
        self.assertEqual(symptom_id("Peripheral edema"), "SYM_PERIPHERAL_EDEMA")
        self.assertEqual(symptom_id("GI bleeding"), "SYM_GI_BLEEDING")


class ResolverTests(SimpleTestCase):
    def setUp(self):
        self.cg = fake_clinical_graph()
        self.r = self.cg.resolver

    def test_synonyms_brand_names_and_ids(self):
        self.assertEqual(self.r.resolve_one("Glucophage", "Drug").id, "DRG_METFORMIN")
        self.assertEqual(self.r.resolve_one("T2DM", "Disease").id, "DIS_T2DM")
        self.assertEqual(self.r.resolve_one("p001").id, "P001")
        self.assertEqual(self.r.resolve_one("Sofie", "Patient").id, "P007")

    def test_fuzzy_fallback_handles_typos(self):
        self.assertIsNotNone(self.r.resolve_one("metfromin tablets", "Drug"))

    def test_find_mentions_longest_match_and_acronyms(self):
        ids = {e.id for e in self.r.find_mentions("Can P002 with AF and heart failure take ibuprofen?")}
        self.assertTrue({"P002", "DIS_AF", "DIS_HF", "DRG_IBUPROFEN"} <= ids)
        # lower-case two-letter words must not be read as acronyms
        self.assertNotIn("DIS_AF", {e.id for e in self.r.find_mentions("is it af all relevant")})

    def test_lucene_query_escapes_and_fuzzes(self):
        q = lucene_query('type 2 "diabetes"')
        self.assertTrue(q.startswith('"type 2 diabetes"^4 OR '))
        self.assertIn("diabetes~", q)
        self.assertEqual(lucene_query("!!!"), "")


class SemanticLayerTests(SimpleTestCase):
    def setUp(self):
        self.cg = fake_clinical_graph()

    def test_patient_profile_raises_safety_alerts(self):
        r = self.cg.patient_profile("P001")
        self.assertTrue(r.ok)
        kinds = {(a["kind"], a["severity"]) for a in r.data["alerts"]}
        self.assertIn(("contraindication", "contraindicated"), kinds)  # metformin in CKD stage 4
        self.assertIn("Metformin", r.markdown)
        node_ids = {n["id"] for n in r.graph["nodes"]}
        self.assertTrue({"P001", "DIS_CKD", "DRG_METFORMIN"} <= node_ids)

    def test_profile_detects_interaction_pairs_once(self):
        alerts = self.cg.patient_profile("P002").data["alerts"]
        texts = [a["text"] for a in alerts if a["kind"] == "interaction"]
        self.assertEqual(sum("Spironolactone" in t and "Lisinopril" in t for t in texts), 1)

    def test_medication_safety_allergy_is_avoid(self):
        r = self.cg.check_medication_safety("Sofie Marangoni", "Advil")
        self.assertEqual(r.data["verdict"], "AVOID")
        self.assertTrue(r.data["allergic"])

    def test_medication_safety_interaction_is_caution(self):
        r = self.cg.check_medication_safety("P008", "aspirin")
        self.assertEqual(r.data["verdict"], "USE WITH CAUTION")

    def test_medication_safety_clean(self):
        r = self.cg.check_medication_safety("P003", "omeprazole")
        self.assertEqual(r.data["verdict"], "NO CONFLICTS RECORDED")

    def test_treatment_options_flag_patient_conflicts(self):
        r = self.cg.find_treatment_options("pneumonia", "P006")
        flags = {d["name"]: d["flag"] for d in r.data["drugs"]}
        self.assertEqual(flags["Clarithromycin"], "avoid")  # contraindicated with simvastatin
        self.assertEqual(flags["Amoxicillin"], "ok")
        self.assertEqual(r.data["drugs"][0]["flag"], "ok")  # safe options sorted first

    def test_treatment_options_without_patient_rank_by_line(self):
        r = self.cg.find_treatment_options("type 2 diabetes")
        self.assertEqual(r.data["drugs"][0]["name"], "Metformin")
        self.assertIn("Lifestyle modification", r.markdown)

    def test_symptom_explanation_links_drug_side_effects(self):
        r = self.cg.explain_patient_symptoms("P009", "bradycardia")
        row = r.data["symptoms"][0]
        self.assertIn("Amiodarone", [d["name"] for d in row["drugs"]])

    def test_disease_drug_interaction_symptom_and_cohort(self):
        self.assertIn("Empagliflozin", self.cg.disease_overview("CHF").markdown)
        self.assertIn("lactic", self.cg.drug_profile("metformin").markdown.lower())
        self.assertIn("MAJOR", self.cg.check_drug_interaction("warfarin", "Cordarone").markdown)
        self.assertIn("Lisinopril", self.cg.lookup_symptom("hyperkalemia").markdown)
        cohort = self.cg.find_patients(drug="Zoloft")
        self.assertEqual({p["patient"]["id"] for p in cohort.data["patients"]}, {"P003", "P007", "P008"})

    def test_not_found_suggests(self):
        r = self.cg.drug_profile("unobtainium")
        self.assertFalse(r.ok)
        self.assertIn("not found", r.title)

    def test_explorer_helpers(self):
        patients = self.cg.list_patients()
        self.assertEqual(len(patients), 12)
        self.assertGreater(next(p for p in patients if p["id"] == "P005")["alert_count"], 0)
        hood = self.cg.neighbourhood("DRG_WARFARIN")
        self.assertEqual(hood["node"]["name"], "Warfarin")
        self.assertGreater(len(hood["graph"]["links"]), 3)
