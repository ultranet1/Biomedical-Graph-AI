# Stand-in for Neo4j in tests: loads the seed JSON and answers each query in plain Python.
from collections import defaultdict
from typing import Any

from clinical.graph import queries as Q
from clinical.graph.loader import REL_QUERIES, build_plan, load_seed_file


class FakeStore:
    def __init__(self, data: dict[str, Any] | None = None):
        plan = build_plan(data or load_seed_file())
        self.nodes: dict[str, dict[str, Any]] = {}
        for label, rows in plan.nodes.items():
            for row in rows:
                self.nodes[row["id"]] = {"label": label, **row}
        self.out: dict[tuple[str, str], list[tuple[str, dict]]] = defaultdict(list)
        self.inn: dict[tuple[str, str], list[tuple[str, dict]]] = defaultdict(list)
        self.rel_counts: dict[str, int] = defaultdict(int)
        for kind, rows in plan.rels.items():
            rel_type = REL_QUERIES[kind][2]
            for row in rows:
                props = {k: v for k, v in row.items() if k not in {"src", "dst"}}
                self.out[(row["src"], rel_type)].append((row["dst"], props))
                self.inn[(row["dst"], rel_type)].append((row["src"], props))
                self.rel_counts[rel_type] += 1
        self.writes: list[str] = []
        self.fail = False

    def n(self, node_id: str) -> dict[str, Any]:
        return self.nodes[node_id]

    def o(self, node_id, rel):
        return self.out.get((node_id, rel), [])

    def i(self, node_id, rel):
        return self.inn.get((node_id, rel), [])

    def both(self, node_id, rel):
        return self.o(node_id, rel) + self.i(node_id, rel)

    def label_of(self, node_id, label) -> bool:
        return node_id in self.nodes and self.nodes[node_id]["label"] == label

    def ids(self, label):
        return sorted(k for k, v in self.nodes.items() if v["label"] == label)

    def interaction(self, a, b):
        for other, props in self.both(a, "INTERACTS_WITH"):
            if other == b:
                return props
        return None

    def write(self, query: str, **params: Any):
        self.writes.append(query)
        return []

    def read(self, query: str, **p: Any) -> list[dict[str, Any]]:
        if self.fail:
            from clinical.graph.client import GraphUnavailable

            raise GraphUnavailable("fake outage")
        q = query
        if "coalesce(n.synonyms" in q:
            return [{"id": k, "name": v["name"], "label": v["label"], "synonyms": v.get("synonyms", [])} for k, v in self.nodes.items()]
        if "db.index.fulltext" in q:
            return self._fulltext(p["q"], p.get("label"), p.get("limit", 5))
        if "RETURN count(p) AS" in q:
            key = "patients" if "AS patients" in q else "n"
            return [{key: len(self.ids("Patient"))}]
        if q.strip() == "RETURN 1 AS ok":
            return [{"ok": 1}]
        handler = {
            Q.PATIENT_PROFILE: self._profile, Q.MEDICATION_SAFETY: self._safety, Q.DISEASE_OVERVIEW: self._disease,
            Q.DRUG_PROFILE: self._drug, Q.DRUG_PAIR: self._pair, Q.TREATMENT_DRUGS_GENERIC: self._tx_generic,
            Q.TREATMENT_DRUGS_FOR_PATIENT: self._tx_patient, Q.TREATMENT_PROCEDURES: self._procedures,
            Q.PATIENT_SYMPTOMS: self._symptoms, Q.PATIENT_ONE_SYMPTOM: self._one_symptom,
            Q.SYMPTOM_LOOKUP: self._symptom_lookup, Q.FIND_PATIENTS: self._find_patients,
            Q.LIST_PATIENTS: self._list_patients, Q.NEIGHBOURHOOD: self._neighbourhood,
        }.get(q)
        if handler is None:
            raise AssertionError(f"FakeStore has no handler for query:\n{q}")
        return handler(**p)

    def _fulltext(self, query: str, label, limit):
        import difflib
        import re

        # approximate Lucene: each OR'd term scores if it is (fuzzily) one of the node's words
        terms = [t.rstrip("~").lower() for t in query.split(" OR ")[1:]]
        scored = []
        for k, v in self.nodes.items():
            if label and v["label"] != label:
                continue
            words = re.findall(r"[a-z0-9]+", v.get("search_text", v["name"]).lower())
            score = sum(1 for t in terms if t and (t in words or difflib.get_close_matches(t, words, n=1, cutoff=0.8)))
            if score:
                scored.append({"id": k, "name": v["name"], "label": v["label"], "score": float(score)})
        return sorted(scored, key=lambda r: -r["score"])[:limit]

    def _profile(self, id):
        if not self.label_of(id, "Patient"):
            return []
        p = self.n(id)
        meds = [m for m, _ in self.o(id, "PRESCRIBED")]
        dxs = [d for d, _ in self.o(id, "DIAGNOSED_WITH")]
        allergies = [a for a, _ in self.o(id, "ALLERGIC_TO")]
        interactions = []
        for a in meds:
            for b in meds:
                if a < b and (props := self.interaction(a, b)):
                    interactions.append({"drug_a": self.n(a)["name"], "drug_a_id": a, "drug_b": self.n(b)["name"], "drug_b_id": b, **props})
        contra = [
            {"drug": self.n(m)["name"], "drug_id": m, "disease": self.n(d)["name"], "disease_id": d, **c,
             "status": dict(self.o(id, "DIAGNOSED_WITH"))[d]["status"]}
            for m in meds for d, c in self.o(m, "CONTRAINDICATED_IN") if d in dxs
        ]
        return [{
            "patient": {k: p.get(k) for k in ("id", "name", "age", "sex", "synthetic")},
            "diagnoses": [{"id": d, "name": self.n(d)["name"], "icd10": self.n(d)["icd10"], **r} for d, r in self.o(id, "DIAGNOSED_WITH")],
            "medications": [{"id": m, "name": self.n(m)["name"], "drug_class": self.n(m)["drug_class"], **r} for m, r in self.o(id, "PRESCRIBED")],
            "treatments": [{"id": t, "name": self.n(t)["name"], "type": self.n(t)["type"], **r} for t, r in self.o(id, "UNDERGOING")],
            "symptoms": [{"id": s, "name": self.n(s)["name"]} for s, _ in self.o(id, "REPORTS")],
            "allergies": [{"id": a, "name": self.n(a)["name"]} for a in allergies],
            "interactions": interactions,
            "contraindications": contra,
            "allergy_conflicts": [{"drug": self.n(m)["name"], "drug_id": m} for m in meds if m in allergies],
        }]

    def _safety(self, patient_id, drug_id):
        if not (self.label_of(patient_id, "Patient") and self.label_of(drug_id, "Drug")):
            return []
        meds = [m for m, _ in self.o(patient_id, "PRESCRIBED")]
        dx = dict(self.o(patient_id, "DIAGNOSED_WITH"))
        reported = {s for s, _ in self.o(patient_id, "REPORTS")}
        x = self.n(drug_id)
        return [{
            "patient": {"id": patient_id, "name": self.n(patient_id)["name"]},
            "drug": {"id": drug_id, "name": x["name"], "drug_class": x["drug_class"]},
            "interactions": [{"with_drug": self.n(m)["name"], "with_drug_id": m, **props}
                             for m in meds if m != drug_id and (props := self.interaction(m, drug_id))],
            "contraindications": [{"disease": self.n(d)["name"], "disease_id": d, **c, "status": dx[d]["status"]}
                                  for d, c in self.o(drug_id, "CONTRAINDICATED_IN") if d in dx],
            "allergic": drug_id in {a for a, _ in self.o(patient_id, "ALLERGIC_TO")},
            "already_prescribed": drug_id in meds,
            "indications": [{"disease": self.n(d)["name"], "disease_id": d, "line": t["line"]} for d, t in self.o(drug_id, "TREATS") if d in dx],
            "overlapping_side_effects": [{"id": s, "name": self.n(s)["name"]} for s, _ in self.o(drug_id, "HAS_SIDE_EFFECT") if s in reported],
            "class_allergies": [{"id": a, "name": self.n(a)["name"]} for a, _ in self.o(patient_id, "ALLERGIC_TO")
                                if a != drug_id and self.n(a)["drug_class"] == x["drug_class"]],
            "same_class_current": [{"id": m, "name": self.n(m)["name"]} for m in meds
                                   if m != drug_id and self.n(m)["drug_class"] == x["drug_class"]],
        }]

    def _disease(self, id):
        d = self.n(id)
        return [{
            "disease": {k: d.get(k) for k in ("id", "name", "icd10", "category", "description")},
            "symptoms": [{"id": s, "name": self.n(s)["name"]} for s, _ in self.o(id, "HAS_SYMPTOM")],
            "drugs": [{"id": m, "name": self.n(m)["name"], "drug_class": self.n(m)["drug_class"], "line": t["line"]}
                      for m, t in self.i(id, "TREATS") if self.label_of(m, "Drug")],
            "treatments": [{"id": t, "name": self.n(t)["name"], "type": self.n(t)["type"]}
                           for t, _ in self.i(id, "TREATS") if self.label_of(t, "Treatment")],
            "contraindicated_drugs": [{"id": m, "name": self.n(m)["name"], **c} for m, c in self.i(id, "CONTRAINDICATED_IN")],
            "increases_risk_of": [{"id": o, "name": self.n(o)["name"]} for o, _ in self.o(id, "INCREASES_RISK_OF")],
            "risk_factors": [{"id": o, "name": self.n(o)["name"]} for o, _ in self.i(id, "INCREASES_RISK_OF")],
            "patient_count": len(self.i(id, "DIAGNOSED_WITH")),
        }]

    def _drug(self, id):
        m = self.n(id)
        return [{
            "drug": {k: m.get(k) for k in ("id", "name", "drug_class", "mechanism", "synonyms")},
            "indications": [{"id": d, "name": self.n(d)["name"], "line": t["line"]} for d, t in self.o(id, "TREATS")],
            "side_effects": [{"id": s, "name": self.n(s)["name"]} for s, _ in self.o(id, "HAS_SIDE_EFFECT")],
            "interactions": [{"id": o, "name": self.n(o)["name"], **props} for o, props in self.both(id, "INTERACTS_WITH")],
            "contraindications": [{"id": d, "name": self.n(d)["name"], **c} for d, c in self.o(id, "CONTRAINDICATED_IN")],
            "used_in_treatments": [{"id": t, "name": self.n(t)["name"]} for t, _ in self.i(id, "USES")],
            "patient_count": len(self.i(id, "PRESCRIBED")),
        }]

    def _pair(self, a, b):
        props = self.interaction(a, b) or {}
        on_a = {p for p, _ in self.i(a, "PRESCRIBED")}
        on_b = {p for p, _ in self.i(b, "PRESCRIBED")}
        se_b = {s for s, _ in self.o(b, "HAS_SIDE_EFFECT")}
        return [{
            "a": {"id": a, "name": self.n(a)["name"], "drug_class": self.n(a)["drug_class"]},
            "b": {"id": b, "name": self.n(b)["name"], "drug_class": self.n(b)["drug_class"]},
            "severity": props.get("severity"), "effect": props.get("effect"),
            "shared_side_effects": [self.n(s)["name"] for s, _ in self.o(a, "HAS_SIDE_EFFECT") if s in se_b],
            "patients_on_both": [{"id": p, "name": self.n(p)["name"]} for p in sorted(on_a & on_b)],
        }]

    def _tx_generic(self, disease_id):
        return [{"id": m, "name": self.n(m)["name"], "drug_class": self.n(m)["drug_class"], "line": t["line"],
                 "interactions": [], "contraindications": [], "allergic": False, "already_prescribed": False,
                 "class_allergies": [], "same_class_current": []}
                for m, t in self.i(disease_id, "TREATS") if self.label_of(m, "Drug")]

    def _tx_patient(self, disease_id, patient_id):
        if not self.label_of(patient_id, "Patient"):
            return []
        rows = []
        for m, _ in [(m, t) for m, t in self.i(disease_id, "TREATS") if self.label_of(m, "Drug")]:
            s = self._safety(patient_id, m)[0]
            t = dict(self.i(disease_id, "TREATS"))[m]
            rows.append({"id": m, "name": self.n(m)["name"], "drug_class": self.n(m)["drug_class"], "line": t["line"],
                         "interactions": s["interactions"],
                         "contraindications": [{k: c[k] for k in ("disease", "disease_id", "level", "reason")} for c in s["contraindications"]],
                         "allergic": s["allergic"], "already_prescribed": s["already_prescribed"],
                         "class_allergies": s["class_allergies"], "same_class_current": s["same_class_current"]})
        return rows

    def _procedures(self, disease_id):
        return sorted(
            [{"id": t, "name": self.n(t)["name"], "type": self.n(t)["type"], "description": self.n(t)["description"],
              "uses_drugs": [self.n(m)["name"] for m, _ in self.o(t, "USES")]}
             for t, _ in self.i(disease_id, "TREATS") if self.label_of(t, "Treatment")],
            key=lambda r: r["name"])

    def _explain(self, patient_id, sid, reported):
        dx = {d for d, _ in self.o(patient_id, "DIAGNOSED_WITH")}
        rx = dict(self.o(patient_id, "PRESCRIBED"))
        return {"id": sid, "name": self.n(sid)["name"], "reported": reported,
                "diseases": [{"id": d, "name": self.n(d)["name"]} for d, _ in self.i(sid, "HAS_SYMPTOM") if d in dx],
                "drugs": [{"id": m, "name": self.n(m)["name"], "dose": rx[m]["dose"]} for m, _ in self.i(sid, "HAS_SIDE_EFFECT") if m in rx]}

    def _symptoms(self, patient_id):
        return sorted((self._explain(patient_id, s, True) for s, _ in self.o(patient_id, "REPORTS")), key=lambda r: r["name"])

    def _one_symptom(self, patient_id, symptom_id):
        if not (self.label_of(patient_id, "Patient") and self.label_of(symptom_id, "Symptom")):
            return []
        return [self._explain(patient_id, symptom_id, symptom_id in {s for s, _ in self.o(patient_id, "REPORTS")})]

    def _symptom_lookup(self, id):
        return [{
            "symptom": {"id": id, "name": self.n(id)["name"]},
            "diseases": [{"id": d, "name": self.n(d)["name"]} for d, _ in self.i(id, "HAS_SYMPTOM")],
            "drugs": [{"id": m, "name": self.n(m)["name"], "drug_class": self.n(m)["drug_class"]} for m, _ in self.i(id, "HAS_SIDE_EFFECT")],
            "patients": [{"id": p, "name": self.n(p)["name"]} for p, _ in self.i(id, "REPORTS")],
        }]

    def _find_patients(self, disease_id, drug_id, symptom_id):
        rows = []
        for pid in self.ids("Patient"):
            if disease_id and disease_id not in {d for d, _ in self.o(pid, "DIAGNOSED_WITH")}:
                continue
            if drug_id and drug_id not in {d for d, _ in self.o(pid, "PRESCRIBED")}:
                continue
            if symptom_id and symptom_id not in {d for d, _ in self.o(pid, "REPORTS")}:
                continue
            p = self.n(pid)
            rows.append({"patient": {k: p.get(k) for k in ("id", "name", "age", "sex")},
                         "diagnoses": [self.n(d)["name"] for d, _ in self.o(pid, "DIAGNOSED_WITH")],
                         "medications": [self.n(m)["name"] for m, _ in self.o(pid, "PRESCRIBED")]})
        return rows

    def _list_patients(self):
        rows = []
        for pid in self.ids("Patient"):
            prof = self._profile(pid)[0]
            rows.append({"patient": {k: prof["patient"][k] for k in ("id", "name", "age", "sex")},
                         "diagnoses": [d["name"] for d in prof["diagnoses"]],
                         "medication_count": len(prof["medications"]),
                         "alert_count": len(prof["interactions"]) + len(prof["contraindications"]) + len(prof["allergy_conflicts"])})
        return rows

    def _neighbourhood(self, id, limit):
        if id not in self.nodes:
            return []
        rels = []
        for (src, rel), targets in self.out.items():
            for dst, props in targets:
                if id in (src, dst):
                    other = dst if src == id else src
                    o = self.n(other)
                    rels.append({"type": rel, "source": src, "target": dst, "props": props,
                                 "other": {"id": other, "name": o["name"], "label": o["label"]}})
        center = {k: v for k, v in self.n(id).items()}
        return [{"center": center, "rels": rels[:limit]}]

