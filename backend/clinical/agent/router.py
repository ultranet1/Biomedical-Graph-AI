# Keyword fallback for when the LLM is down or doesn't call a tool: maps the entities
# found in the question to the same tools the LLM would use.
import re

SAFETY_WORDS = ("safe", "can she", "can he", "can they", "can i", "could", "start", "prescribe", "give",
                "add", "take", "ok to", "okay", "interact", "combine", "together", "switch", "allerg")
TREAT_WORDS = ("treat", "therap", "option", "manage", "medication for", "drug for", "drugs for",
               "first-line", "first line", "alternative", "what should", "recommend", "should we use",
               "should i use", "use for", "which drug", "which medication", "which antibiotic", "antibiotic",
               "best", "choose", "prescribe for")
SYMPTOM_WORDS = ("why", "cause", "causing", "explain", "symptom", "side effect", "because", "due to", "complain")
COHORT_WORDS = ("which patients", "what patients", "who has", "who have", "who is on", "who takes", "patients with",
                "patients on", "patients taking", "patients who", "list patients", "how many patients", "any patients", "cohort")
INTERACTION_WORDS = ("interact", "together", "combine", "with", "and")
PRONOUNS = re.compile(r"\b(she|he|her|his|him|they|them|their|this patient|the patient)\b", re.I)


def has(text, words):
    return any(w in text for w in words)


def plan(question, mentions, context_patient=None):
    """Return a list of (tool name, args) to run."""
    q = question.lower()
    by_label = {}
    for e in mentions:
        by_label.setdefault(e.label, []).append(e)
    patients = by_label.get("Patient", [])
    diseases = by_label.get("Disease", [])
    drugs = by_label.get("Drug", [])
    symptoms = by_label.get("Symptom", [])

    if not patients and context_patient and PRONOUNS.search(question):
        patients = [context_patient]

    steps = []

    if has(q, COHORT_WORDS) and (diseases or drugs or symptoms):
        args = {}
        if diseases:
            args["disease"] = diseases[0].name
        if drugs:
            args["drug"] = drugs[0].name
        if symptoms:
            args["symptom"] = symptoms[0].name
        return [("find_patients", args)]

    if patients:
        p = patients[0].id
        if drugs and (has(q, SAFETY_WORDS) or not diseases):
            steps += [("check_medication_safety", {"patient": p, "drug": d.name}) for d in drugs[:2]]
        elif diseases and has(q, TREAT_WORDS):
            steps.append(("find_treatment_options", {"disease": diseases[0].name, "patient": p}))
        elif symptoms or has(q, SYMPTOM_WORDS):
            steps.append(("explain_patient_symptoms", {"patient": p, **({"symptom": symptoms[0].name} if symptoms else {})}))
        else:
            steps.append(("get_patient_profile", {"patient": p}))
        return steps

    if len(drugs) >= 2 and has(q, INTERACTION_WORDS):
        return [("check_drug_interaction", {"drug_a": drugs[0].name, "drug_b": drugs[1].name})]
    if diseases and has(q, TREAT_WORDS):
        return [("find_treatment_options", {"disease": diseases[0].name})]
    if drugs:
        return [("get_drug_info", {"drug": d.name}) for d in drugs[:2]]
    if diseases:
        return [("get_disease_info", {"disease": d.name}) for d in diseases[:2]]
    if symptoms:
        return [("lookup_symptom", {"symptom": symptoms[0].name})]

    terms = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", question) if w.lower() not in STOPWORDS]
    return [("search_knowledge_graph", {"query": " ".join(terms[:6]) or question[:100]})]


STOPWORDS = {
    "what", "which", "when", "where", "does", "have", "with", "from", "about", "that", "this", "there", "their",
    "should", "would", "could", "patient", "patients", "tell", "show", "list", "give", "information", "please",
    "know", "they", "them", "these", "those", "into", "drug", "drugs", "disease", "diseases",
}
