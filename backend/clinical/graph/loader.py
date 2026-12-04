# Validates the seed JSON, then loads it with MERGE so re-running is safe.
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .schema import CONSTRAINTS, INDEXES, LABELS

DEFAULT_SEED_FILE = Path(__file__).resolve().parent.parent / "seed_data" / "clinical_kg.json"

INTERACTION_SEVERITIES = {"minor", "moderate", "major", "contraindicated"}
CONTRAINDICATION_LEVELS = {"relative", "absolute"}


class SeedValidationError(ValueError):
    def __init__(self, problems):
        self.problems = problems
        super().__init__("Invalid seed data:\n  - " + "\n  - ".join(problems))


def symptom_id(name):
    return "SYM_" + re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")


def search_text(name, synonyms=None, *extra):
    parts = [name, *(synonyms or []), *(e for e in extra if e)]
    return " | ".join(dict.fromkeys(p.strip() for p in parts if p and p.strip()))


@dataclass
class SeedPlan:
    nodes: dict = field(default_factory=dict)
    rels: dict = field(default_factory=dict)

    def counts(self):
        out = {label: len(rows) for label, rows in self.nodes.items()}
        out.update({rel: len(rows) for rel, rows in self.rels.items()})
        return out


def load_seed_file(path=DEFAULT_SEED_FILE):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def build_plan(data):
    # every id a relationship points at must exist, or nothing gets written
    problems = []
    plan = SeedPlan(nodes={label: [] for label in LABELS}, rels={})

    def rel(kind, row):
        plan.rels.setdefault(kind, []).append(row)

    diseases = {d["id"]: d for d in data.get("diseases", [])}
    drugs = {d["id"]: d for d in data.get("drugs", [])}
    treatments = {t["id"]: t for t in data.get("treatments", [])}
    patients = {p["id"]: p for p in data.get("patients", [])}

    for kind, items, source in (
        ("disease", diseases, data.get("diseases", [])),
        ("drug", drugs, data.get("drugs", [])),
        ("treatment", treatments, data.get("treatments", [])),
        ("patient", patients, data.get("patients", [])),
    ):
        if len(items) != len(source):
            problems.append(f"duplicate {kind} ids")

    symptoms = {}

    def symptom(name):
        sid = symptom_id(name)
        symptoms.setdefault(sid, name)
        return sid

    def need(collection, ref, where):
        if ref not in collection:
            problems.append(f"{where}: unknown reference '{ref}'")
            return False
        return True

    for d in diseases.values():
        plan.nodes["Disease"].append({
            "id": d["id"], "name": d["name"], "icd10": d.get("icd10"), "category": d.get("category"),
            "description": d.get("description"), "synonyms": d.get("synonyms", []),
            "search_text": search_text(d["name"], d.get("synonyms"), d.get("icd10")),
        })
        for s in d.get("symptoms", []):
            rel("HAS_SYMPTOM", {"src": d["id"], "dst": symptom(s)})
        for other in d.get("increases_risk_of", []):
            if need(diseases, other, f"disease {d['id']}.increases_risk_of"):
                rel("INCREASES_RISK_OF", {"src": d["id"], "dst": other})

    for m in drugs.values():
        plan.nodes["Drug"].append({
            "id": m["id"], "name": m["name"], "drug_class": m.get("drug_class"),
            "mechanism": m.get("mechanism"), "synonyms": m.get("synonyms", []),
            "search_text": search_text(m["name"], m.get("synonyms"), m.get("drug_class")),
        })
        for t in m.get("treats", []):
            if need(diseases, t["disease"], f"drug {m['id']}.treats"):
                rel("DRUG_TREATS", {"src": m["id"], "dst": t["disease"], "line": t.get("line")})
        for c in m.get("contraindicated_in", []):
            if need(diseases, c["disease"], f"drug {m['id']}.contraindicated_in"):
                if c.get("level") not in CONTRAINDICATION_LEVELS:
                    problems.append(f"drug {m['id']}: contraindication level must be one of {sorted(CONTRAINDICATION_LEVELS)}")
                rel("CONTRAINDICATED_IN", {"src": m["id"], "dst": c["disease"], "level": c.get("level"), "reason": c.get("reason")})
        for s in m.get("side_effects", []):
            rel("HAS_SIDE_EFFECT", {"src": m["id"], "dst": symptom(s)})

    seen_pairs = set()
    for i in data.get("interactions", []):
        ok = need(drugs, i["a"], "interaction") & need(drugs, i["b"], "interaction")
        pair = frozenset((i["a"], i["b"]))
        if i["a"] == i["b"]:
            problems.append(f"interaction {i['a']} with itself")
        elif pair in seen_pairs:
            problems.append(f"duplicate interaction {i['a']} / {i['b']}")
        if i.get("severity") not in INTERACTION_SEVERITIES:
            problems.append(f"interaction {i['a']}/{i['b']}: severity must be one of {sorted(INTERACTION_SEVERITIES)}")
        seen_pairs.add(pair)
        if ok:
            a, b = sorted((i["a"], i["b"]))
            rel("INTERACTS_WITH", {"src": a, "dst": b, "severity": i.get("severity"), "effect": i.get("effect")})

    for t in treatments.values():
        plan.nodes["Treatment"].append({
            "id": t["id"], "name": t["name"], "type": t.get("type"), "description": t.get("description"),
            "synonyms": t.get("synonyms", []), "search_text": search_text(t["name"], t.get("synonyms")),
        })
        for d in t.get("treats", []):
            if need(diseases, d, f"treatment {t['id']}.treats"):
                rel("TREATMENT_TREATS", {"src": t["id"], "dst": d})
        for m in t.get("uses_drugs", []):
            if need(drugs, m, f"treatment {t['id']}.uses_drugs"):
                rel("USES", {"src": t["id"], "dst": m})

    for p in patients.values():
        plan.nodes["Patient"].append({
            "id": p["id"], "name": p["name"], "age": p.get("age"), "sex": p.get("sex"),
            "synthetic": True, "synonyms": [], "search_text": search_text(p["name"], [], p["id"]),
        })
        for dx in p.get("diagnoses", []):
            if need(diseases, dx["disease"], f"patient {p['id']}.diagnoses"):
                rel("DIAGNOSED_WITH", {"src": p["id"], "dst": dx["disease"], "since": dx.get("since"), "status": dx.get("status")})
        for rx in p.get("medications", []):
            if need(drugs, rx["drug"], f"patient {p['id']}.medications"):
                rel("PRESCRIBED", {"src": p["id"], "dst": rx["drug"], "dose": rx.get("dose"), "since": rx.get("since")})
        for tr in p.get("treatments", []):
            if need(treatments, tr["treatment"], f"patient {p['id']}.treatments"):
                rel("UNDERGOING", {"src": p["id"], "dst": tr["treatment"], "since": tr.get("since"), "status": tr.get("status")})
        for s in p.get("symptoms", []):
            rel("REPORTS", {"src": p["id"], "dst": symptom(s)})
        for a in p.get("allergies", []):
            if need(drugs, a, f"patient {p['id']}.allergies"):
                rel("ALLERGIC_TO", {"src": p["id"], "dst": a})

    plan.nodes["Symptom"] = [
        {"id": sid, "name": name, "synonyms": [], "search_text": name} for sid, name in sorted(symptoms.items())
    ]

    if problems:
        raise SeedValidationError(problems)
    return plan


NODE_QUERIES = {
    "Disease": "SET n.name = row.name, n.icd10 = row.icd10, n.category = row.category, "
               "n.description = row.description, n.synonyms = row.synonyms, n.search_text = row.search_text",
    "Drug": "SET n.name = row.name, n.drug_class = row.drug_class, n.mechanism = row.mechanism, "
            "n.synonyms = row.synonyms, n.search_text = row.search_text",
    "Treatment": "SET n.name = row.name, n.type = row.type, n.description = row.description, "
                 "n.synonyms = row.synonyms, n.search_text = row.search_text",
    "Patient": "SET n.name = row.name, n.age = row.age, n.sex = row.sex, n.synthetic = row.synthetic, "
               "n.synonyms = row.synonyms, n.search_text = row.search_text",
    "Symptom": "SET n.name = row.name, n.synonyms = row.synonyms, n.search_text = row.search_text",
}

# kind: (from label, to label, relationship type, extra SET)
REL_QUERIES = {
    "HAS_SYMPTOM": ("Disease", "Symptom", "HAS_SYMPTOM", ""),
    "INCREASES_RISK_OF": ("Disease", "Disease", "INCREASES_RISK_OF", ""),
    "DRUG_TREATS": ("Drug", "Disease", "TREATS", "SET r.line = row.line"),
    "CONTRAINDICATED_IN": ("Drug", "Disease", "CONTRAINDICATED_IN", "SET r.level = row.level, r.reason = row.reason"),
    "HAS_SIDE_EFFECT": ("Drug", "Symptom", "HAS_SIDE_EFFECT", ""),
    "INTERACTS_WITH": ("Drug", "Drug", "INTERACTS_WITH", "SET r.severity = row.severity, r.effect = row.effect"),
    "TREATMENT_TREATS": ("Treatment", "Disease", "TREATS", ""),
    "USES": ("Treatment", "Drug", "USES", ""),
    "DIAGNOSED_WITH": ("Patient", "Disease", "DIAGNOSED_WITH", "SET r.since = row.since, r.status = row.status"),
    "PRESCRIBED": ("Patient", "Drug", "PRESCRIBED", "SET r.dose = row.dose, r.since = row.since"),
    "UNDERGOING": ("Patient", "Treatment", "UNDERGOING", "SET r.since = row.since, r.status = row.status"),
    "REPORTS": ("Patient", "Symptom", "REPORTS", ""),
    "ALLERGIC_TO": ("Patient", "Drug", "ALLERGIC_TO", ""),
}


def chunks(rows, size=500):
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def apply_schema(graph):
    for statement in CONSTRAINTS + INDEXES:
        graph.write(statement)


def reset_graph(graph):
    labels = " OR ".join(f"n:{label}" for label in LABELS)
    graph.write(f"MATCH (n) WHERE {labels} DETACH DELETE n")


def load_plan(graph, plan):
    for label, rows in plan.nodes.items():
        for batch in chunks(rows):
            graph.write(f"UNWIND $rows AS row MERGE (n:{label} {{id: row.id}}) {NODE_QUERIES[label]}", rows=batch)
    for kind, rows in plan.rels.items():
        src, dst, rel_type, set_clause = REL_QUERIES[kind]
        for batch in chunks(rows):
            graph.write(
                f"UNWIND $rows AS row "
                f"MATCH (a:{src} {{id: row.src}}) MATCH (b:{dst} {{id: row.dst}}) "
                f"MERGE (a)-[r:{rel_type}]->(b) {set_clause}",
                rows=batch,
            )
    return plan.counts()


def seed(graph, path=DEFAULT_SEED_FILE, reset=False):
    plan = build_plan(load_seed_file(path))
    apply_schema(graph)
    if reset:
        reset_graph(graph)
    return load_plan(graph, plan)
