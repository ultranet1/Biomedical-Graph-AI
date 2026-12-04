import logging
from dataclasses import dataclass
from typing import Callable

from ..graph.client import GraphUnavailable
from ..graph.results import ToolResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    params: dict  # name -> description
    required: tuple
    run: Callable

    def schema(self):
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": {k: {"type": "string", "description": v} for k, v in self.params.items()},
                    "required": list(self.required),
                },
            },
        }


PATIENT = "Patient id (e.g. P001) or name"
DISEASE = "Disease name, synonym or abbreviation (e.g. 'type 2 diabetes', 'T2DM', 'AFib')"
DRUG = "Drug generic or brand name (e.g. 'metformin', 'Eliquis')"
SYMPTOM = "Symptom or adverse effect (e.g. 'dizziness', 'hyperkalemia')"

TOOLS: list[Tool] = [
    Tool("get_patient_profile",
         "Full record of one patient: diagnoses, current medications with doses, treatments, symptoms, allergies, "
         "and automatic medication-safety alerts (interactions, contraindications, allergy conflicts).",
         {"patient": PATIENT}, ("patient",),
         lambda cg, patient: cg.patient_profile(patient)),
    Tool("check_medication_safety",
         "Check whether a drug is safe to start for a specific patient: interactions with their current drugs, "
         "contraindications with their diagnoses, and allergies.",
         {"patient": PATIENT, "drug": DRUG}, ("patient", "drug"),
         lambda cg, patient, drug: cg.check_medication_safety(patient, drug)),
    Tool("find_treatment_options",
         "Drugs and non-drug treatments for a disease, ranked by line of therapy. "
         "Give a patient to flag options that conflict with that patient's drugs, diagnoses or allergies.",
         {"disease": DISEASE, "patient": PATIENT + " (optional)"}, ("disease",),
         lambda cg, disease, patient=None: cg.find_treatment_options(disease, patient)),
    Tool("explain_patient_symptoms",
         "For a patient's symptoms, find which of their diagnoses and which of their current drugs (side effects) could explain them.",
         {"patient": PATIENT, "symptom": SYMPTOM + " (optional; omit for all reported symptoms)"}, ("patient",),
         lambda cg, patient, symptom=None: cg.explain_patient_symptoms(patient, symptom)),
    Tool("get_disease_info",
         "Disease overview: symptoms, treating drugs by line of therapy, treatments, contraindicated drugs, related risks.",
         {"disease": DISEASE}, ("disease",),
         lambda cg, disease: cg.disease_overview(disease)),
    Tool("get_drug_info",
         "Drug overview: class, mechanism, indications, side effects, interactions, contraindications.",
         {"drug": DRUG}, ("drug",),
         lambda cg, drug: cg.drug_profile(drug)),
    Tool("check_drug_interaction",
         "Check for a recorded interaction between two drugs.",
         {"drug_a": DRUG, "drug_b": DRUG}, ("drug_a", "drug_b"),
         lambda cg, drug_a, drug_b: cg.check_drug_interaction(drug_a, drug_b)),
    Tool("lookup_symptom",
         "Which diseases present with a symptom, which drugs cause it as a side effect, and which patients report it.",
         {"symptom": SYMPTOM}, ("symptom",),
         lambda cg, symptom: cg.lookup_symptom(symptom)),
    Tool("find_patients",
         "Find patients by diagnosis, current drug and/or reported symptom (at least one filter).",
         {"disease": DISEASE + " (optional)", "drug": DRUG + " (optional)", "symptom": SYMPTOM + " (optional)"}, (),
         lambda cg, disease=None, drug=None, symptom=None: cg.find_patients(disease, drug, symptom)),
    Tool("search_knowledge_graph",
         "Fuzzy search for any patient, disease, drug, treatment or symptom by name when unsure what something is.",
         {"query": "Free text to search for"}, ("query",),
         lambda cg, query: cg.search(query)),
]

TOOLS_BY_NAME = {t.name: t for t in TOOLS}

# names small models tend to use instead of ours
ARG_ALIASES = {
    "patient_id": "patient", "patient_name": "patient", "medication": "drug", "drug_name": "drug",
    "condition": "disease", "disease_name": "disease", "drug1": "drug_a", "drug2": "drug_b",
}


def schemas():
    return [t.schema() for t in TOOLS]


def normalise_args(tool, args):
    clean = {}
    single = next(iter(tool.params)) if len(tool.params) == 1 else None
    for key, value in (args or {}).items():
        if key not in tool.params:
            key = ARG_ALIASES.get(key, key)
        if key not in tool.params and single:
            key = single
        if key not in tool.params or value is None or key in clean:
            continue
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        value = str(value).strip()
        if value and value.lower() not in {"none", "null", "n/a", "unknown", "optional"}:
            clean[key] = value[:200]
    return clean


def execute(cg, name, args):
    """Run a tool by name; returns (result, cleaned args)."""
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        return ToolResult(False, "Unknown tool", f"No tool called '{name}'. Available: {', '.join(TOOLS_BY_NAME)}"), {}
    clean = normalise_args(tool, args)
    missing = [p for p in tool.required if p not in clean]
    if missing:
        return ToolResult(False, "Missing arguments", f"{name} needs: {', '.join(missing)}"), clean
    try:
        return tool.run(cg, **clean), clean
    except GraphUnavailable:
        raise
    except Exception as exc:
        logger.exception("tool %s failed", name)
        return ToolResult(False, "Tool error", f"{name} failed: {exc}"), clean
