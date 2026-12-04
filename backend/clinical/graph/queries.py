# One method per clinical question. Each runs read-only Cypher and returns a ToolResult with
# markdown for the LLM, JSON for the API and a small graph for the UI.
from .results import GraphBuilder, ToolResult

LINE_ORDER = [
    "first-line", "second-line", "add-on", "maintenance", "reliever", "alternative",
    "third-line", "symptomatic", "bridging", "exacerbation",
]
SEVERITY_ORDER = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
MAX_LIST = 25


def _line_rank(line):
    return LINE_ORDER.index(line) if line in LINE_ORDER else len(LINE_ORDER)


def _join(items, empty="none recorded"):
    return "; ".join(items) if items else empty


def _md(lines):
    # blank lines between blocks, but keep bullet lists tight
    out = []
    for line in lines:
        if not line:
            continue
        if out:
            out.append("\n" if line.startswith("- ") and out[-1].startswith("- ") else "\n\n")
        out.append(line)
    return "".join(out)


def _sev(severity):
    return SEVERITY_ORDER.get(severity or "", 9)



PATIENT_PROFILE = """
MATCH (p:Patient {id: $id})
RETURN p {.id, .name, .age, .sex, .synthetic} AS patient,
  [(p)-[r:DIAGNOSED_WITH]->(d:Disease) | {id: d.id, name: d.name, icd10: d.icd10, since: r.since, status: r.status}] AS diagnoses,
  [(p)-[r:PRESCRIBED]->(m:Drug) | {id: m.id, name: m.name, drug_class: m.drug_class, dose: r.dose, since: r.since}] AS medications,
  [(p)-[r:UNDERGOING]->(t:Treatment) | {id: t.id, name: t.name, type: t.type, since: r.since, status: r.status}] AS treatments,
  [(p)-[:REPORTS]->(s:Symptom) | {id: s.id, name: s.name}] AS symptoms,
  [(p)-[:ALLERGIC_TO]->(a:Drug) | {id: a.id, name: a.name}] AS allergies,
  [(p)-[:PRESCRIBED]->(a:Drug)-[i:INTERACTS_WITH]-(b:Drug)<-[:PRESCRIBED]-(p) WHERE a.id < b.id |
     {drug_a: a.name, drug_a_id: a.id, drug_b: b.name, drug_b_id: b.id, severity: i.severity, effect: i.effect}] AS interactions,
  [(p)-[:PRESCRIBED]->(m:Drug)-[c:CONTRAINDICATED_IN]->(d:Disease)<-[dx:DIAGNOSED_WITH]-(p) |
     {drug: m.name, drug_id: m.id, disease: d.name, disease_id: d.id, level: c.level, reason: c.reason, status: dx.status}] AS contraindications,
  [(p)-[:PRESCRIBED]->(m:Drug)<-[:ALLERGIC_TO]-(p) | {drug: m.name, drug_id: m.id}] AS allergy_conflicts
"""

MEDICATION_SAFETY = """
MATCH (p:Patient {id: $patient_id}), (x:Drug {id: $drug_id})
RETURN p {.id, .name} AS patient, x {.id, .name, .drug_class} AS drug,
  [(p)-[:PRESCRIBED]->(m:Drug)-[i:INTERACTS_WITH]-(x) WHERE m <> x |
     {with_drug: m.name, with_drug_id: m.id, severity: i.severity, effect: i.effect}] AS interactions,
  [(x)-[c:CONTRAINDICATED_IN]->(d:Disease)<-[dx:DIAGNOSED_WITH]-(p) |
     {disease: d.name, disease_id: d.id, level: c.level, reason: c.reason, status: dx.status}] AS contraindications,
  EXISTS { (p)-[:ALLERGIC_TO]->(x) } AS allergic,
  EXISTS { (p)-[:PRESCRIBED]->(x) } AS already_prescribed,
  [(x)-[t:TREATS]->(d:Disease)<-[:DIAGNOSED_WITH]-(p) | {disease: d.name, disease_id: d.id, line: t.line}] AS indications,
  [(x)-[:HAS_SIDE_EFFECT]->(s:Symptom)<-[:REPORTS]-(p) | {id: s.id, name: s.name}] AS overlapping_side_effects,
  [(p)-[:ALLERGIC_TO]->(a:Drug) WHERE a <> x AND a.drug_class = x.drug_class | {id: a.id, name: a.name}] AS class_allergies,
  [(p)-[:PRESCRIBED]->(o:Drug) WHERE o <> x AND o.drug_class = x.drug_class | {id: o.id, name: o.name}] AS same_class_current
"""

DISEASE_OVERVIEW = """
MATCH (d:Disease {id: $id})
RETURN d {.id, .name, .icd10, .category, .description} AS disease,
  [(d)-[:HAS_SYMPTOM]->(s:Symptom) | {id: s.id, name: s.name}] AS symptoms,
  [(m:Drug)-[t:TREATS]->(d) | {id: m.id, name: m.name, drug_class: m.drug_class, line: t.line}] AS drugs,
  [(tr:Treatment)-[:TREATS]->(d) | {id: tr.id, name: tr.name, type: tr.type}] AS treatments,
  [(m:Drug)-[c:CONTRAINDICATED_IN]->(d) | {id: m.id, name: m.name, level: c.level, reason: c.reason}] AS contraindicated_drugs,
  [(d)-[:INCREASES_RISK_OF]->(o:Disease) | {id: o.id, name: o.name}] AS increases_risk_of,
  [(o:Disease)-[:INCREASES_RISK_OF]->(d) | {id: o.id, name: o.name}] AS risk_factors,
  size([(pt:Patient)-[:DIAGNOSED_WITH]->(d) | pt]) AS patient_count
"""

DRUG_PROFILE = """
MATCH (m:Drug {id: $id})
RETURN m {.id, .name, .drug_class, .mechanism, .synonyms} AS drug,
  [(m)-[t:TREATS]->(d:Disease) | {id: d.id, name: d.name, line: t.line}] AS indications,
  [(m)-[:HAS_SIDE_EFFECT]->(s:Symptom) | {id: s.id, name: s.name}] AS side_effects,
  [(m)-[i:INTERACTS_WITH]-(o:Drug) | {id: o.id, name: o.name, severity: i.severity, effect: i.effect}] AS interactions,
  [(m)-[c:CONTRAINDICATED_IN]->(d:Disease) | {id: d.id, name: d.name, level: c.level, reason: c.reason}] AS contraindications,
  [(t:Treatment)-[:USES]->(m) | {id: t.id, name: t.name}] AS used_in_treatments,
  size([(p:Patient)-[:PRESCRIBED]->(m) | p]) AS patient_count
"""

DRUG_PAIR = """
MATCH (a:Drug {id: $a}), (b:Drug {id: $b})
OPTIONAL MATCH (a)-[i:INTERACTS_WITH]-(b)
RETURN a {.id, .name, .drug_class} AS a, b {.id, .name, .drug_class} AS b,
       i.severity AS severity, i.effect AS effect,
       [(a)-[:HAS_SIDE_EFFECT]->(s:Symptom)<-[:HAS_SIDE_EFFECT]-(b) | s.name] AS shared_side_effects,
       [(p:Patient)-[:PRESCRIBED]->(a) WHERE EXISTS { (p)-[:PRESCRIBED]->(b) } | {id: p.id, name: p.name}] AS patients_on_both
"""

TREATMENT_DRUGS_GENERIC = """
MATCH (m:Drug)-[t:TREATS]->(d:Disease {id: $disease_id})
RETURN m.id AS id, m.name AS name, m.drug_class AS drug_class, t.line AS line,
       [] AS interactions, [] AS contraindications, false AS allergic, false AS already_prescribed,
       [] AS class_allergies, [] AS same_class_current
"""

TREATMENT_DRUGS_FOR_PATIENT = """
MATCH (p:Patient {id: $patient_id})
MATCH (m:Drug)-[t:TREATS]->(d:Disease {id: $disease_id})
RETURN m.id AS id, m.name AS name, m.drug_class AS drug_class, t.line AS line,
  [(p)-[:PRESCRIBED]->(o:Drug)-[i:INTERACTS_WITH]-(m) WHERE o <> m | {with_drug: o.name, with_drug_id: o.id, severity: i.severity, effect: i.effect}] AS interactions,
  [(m)-[c:CONTRAINDICATED_IN]->(x:Disease)<-[:DIAGNOSED_WITH]-(p) | {disease: x.name, disease_id: x.id, level: c.level, reason: c.reason}] AS contraindications,
  EXISTS { (p)-[:ALLERGIC_TO]->(m) } AS allergic,
  EXISTS { (p)-[:PRESCRIBED]->(m) } AS already_prescribed,
  [(p)-[:ALLERGIC_TO]->(a:Drug) WHERE a <> m AND a.drug_class = m.drug_class | {id: a.id, name: a.name}] AS class_allergies,
  [(p)-[:PRESCRIBED]->(o:Drug) WHERE o <> m AND o.drug_class = m.drug_class | {id: o.id, name: o.name}] AS same_class_current
"""

TREATMENT_PROCEDURES = """
MATCH (t:Treatment)-[:TREATS]->(d:Disease {id: $disease_id})
RETURN t.id AS id, t.name AS name, t.type AS type, t.description AS description,
       [(t)-[:USES]->(m:Drug) | m.name] AS uses_drugs
ORDER BY t.name
"""

PATIENT_SYMPTOMS = """
MATCH (p:Patient {id: $patient_id})-[:REPORTS]->(s:Symptom)
RETURN s.id AS id, s.name AS name, true AS reported,
  [(p)-[:DIAGNOSED_WITH]->(d:Disease)-[:HAS_SYMPTOM]->(s) | {id: d.id, name: d.name}] AS diseases,
  [(p)-[r:PRESCRIBED]->(m:Drug)-[:HAS_SIDE_EFFECT]->(s) | {id: m.id, name: m.name, dose: r.dose}] AS drugs
ORDER BY s.name
"""

PATIENT_ONE_SYMPTOM = """
MATCH (p:Patient {id: $patient_id}), (s:Symptom {id: $symptom_id})
RETURN s.id AS id, s.name AS name, EXISTS { (p)-[:REPORTS]->(s) } AS reported,
  [(p)-[:DIAGNOSED_WITH]->(d:Disease)-[:HAS_SYMPTOM]->(s) | {id: d.id, name: d.name}] AS diseases,
  [(p)-[r:PRESCRIBED]->(m:Drug)-[:HAS_SIDE_EFFECT]->(s) | {id: m.id, name: m.name, dose: r.dose}] AS drugs
"""

SYMPTOM_LOOKUP = """
MATCH (s:Symptom {id: $id})
RETURN s {.id, .name} AS symptom,
  [(d:Disease)-[:HAS_SYMPTOM]->(s) | {id: d.id, name: d.name}] AS diseases,
  [(m:Drug)-[:HAS_SIDE_EFFECT]->(s) | {id: m.id, name: m.name, drug_class: m.drug_class}] AS drugs,
  [(p:Patient)-[:REPORTS]->(s) | {id: p.id, name: p.name}] AS patients
"""

FIND_PATIENTS = """
MATCH (p:Patient)
WHERE ($disease_id IS NULL OR EXISTS { (p)-[:DIAGNOSED_WITH]->(:Disease {id: $disease_id}) })
  AND ($drug_id IS NULL OR EXISTS { (p)-[:PRESCRIBED]->(:Drug {id: $drug_id}) })
  AND ($symptom_id IS NULL OR EXISTS { (p)-[:REPORTS]->(:Symptom {id: $symptom_id}) })
RETURN p {.id, .name, .age, .sex} AS patient,
       [(p)-[:DIAGNOSED_WITH]->(d:Disease) | d.name] AS diagnoses,
       [(p)-[:PRESCRIBED]->(m:Drug) | m.name] AS medications
ORDER BY p.id
LIMIT 50
"""

LIST_PATIENTS = """
MATCH (p:Patient)
RETURN p {.id, .name, .age, .sex} AS patient,
       [(p)-[:DIAGNOSED_WITH]->(d:Disease) | d.name] AS diagnoses,
       size([(p)-[:PRESCRIBED]->(m) | m]) AS medication_count,
       size([(p)-[:PRESCRIBED]->(a:Drug)-[:INTERACTS_WITH]-(b:Drug)<-[:PRESCRIBED]-(p) WHERE a.id < b.id | a])
       + size([(p)-[:PRESCRIBED]->(m:Drug)-[:CONTRAINDICATED_IN]->(:Disease)<-[:DIAGNOSED_WITH]-(p) | m])
       + size([(p)-[:PRESCRIBED]->(m:Drug)<-[:ALLERGIC_TO]-(p) | m]) AS alert_count
ORDER BY p.id
"""

NEIGHBOURHOOD = """
MATCH (n {id: $id})
WHERE n:Patient OR n:Disease OR n:Drug OR n:Treatment OR n:Symptom
OPTIONAL MATCH (n)-[r]-(m)
WITH n, r, m LIMIT $limit
RETURN n {.*, label: labels(n)[0]} AS center,
       collect(CASE WHEN r IS NULL THEN NULL ELSE {
         type: type(r), source: startNode(r).id, target: endNode(r).id, props: properties(r),
         other: m {.id, .name, label: labels(m)[0]}
       } END) AS rels
"""



class ClinicalGraph:
    def __init__(self, graph, resolver):
        self.graph = graph
        self.resolver = resolver

    def _resolve(self, text, label, what):
        if not text or not str(text).strip():
            return ToolResult(False, f"{what} missing", f"A {what.lower()} name or id is required.")
        best = self.resolver.resolve_one(str(text), label)
        if best is None:
            near = self.resolver.resolve(str(text), None, limit=3)
            return ToolResult.not_found(what, str(text), [f"{e.name} ({e.label})" for e in near])
        return best

    def patient_profile(self, patient):
        ent = self._resolve(patient, "Patient", "Patient")
        if isinstance(ent, ToolResult):
            return ent
        rows = self.graph.read(PATIENT_PROFILE, id=ent.id)
        if not rows:
            return ToolResult.not_found("Patient", patient)
        r = rows[0]
        p = r["patient"]
        g = GraphBuilder()
        g.node(p["id"], "Patient", p["name"], age=p.get("age"), sex=p.get("sex"))
        for d in r["diagnoses"]:
            g.node(d["id"], "Disease", d["name"])
            g.link(p["id"], d["id"], "DIAGNOSED_WITH", status=d.get("status"))
        for m in r["medications"]:
            g.node(m["id"], "Drug", m["name"])
            g.link(p["id"], m["id"], "PRESCRIBED", dose=m.get("dose"))
        for t in r["treatments"]:
            g.node(t["id"], "Treatment", t["name"])
            g.link(p["id"], t["id"], "UNDERGOING", status=t.get("status"))
        for s in r["symptoms"]:
            g.node(s["id"], "Symptom", s["name"])
            g.link(p["id"], s["id"], "REPORTS")
        for a in r["allergies"]:
            g.node(a["id"], "Drug", a["name"])
            g.link(p["id"], a["id"], "ALLERGIC_TO", alert=True)
        for i in r["interactions"]:
            g.link(i["drug_a_id"], i["drug_b_id"], "INTERACTS_WITH", severity=i["severity"], alert=True)
        for c in r["contraindications"]:
            g.link(c["drug_id"], c["disease_id"], "CONTRAINDICATED_IN", level=c["level"], alert=True)

        alerts = self._alerts(r)
        md = [
            f"### Patient {p['id']}: {p['name']} ({p.get('age')} y, {p.get('sex')}, synthetic record)",
            "**Diagnoses:** " + _join([f"{d['name']} ({d.get('icd10')}; since {d.get('since')}; {d.get('status')})" for d in r["diagnoses"]]),
            "**Current medications:** " + _join([f"{m['name']} {m.get('dose') or ''}".strip() for m in r["medications"]]),
            "**Treatments:** " + _join([f"{t['name']} ({t.get('status')})" for t in r["treatments"]]),
            "**Reported symptoms:** " + _join([s["name"] for s in r["symptoms"]]),
            "**Drug allergies:** " + _join([a["name"] for a in r["allergies"]]),
            f"**Medication safety alerts ({len(alerts)}):**" + ("" if alerts else " none found in the graph"),
            *[f"- {a['text']}" for a in alerts],
        ]
        data = {k: r[k] for k in ("patient", "diagnoses", "medications", "treatments", "symptoms", "allergies")}
        data["alerts"] = alerts
        return ToolResult(True, f"Patient profile: {p['name']}", _md(md), data, g.to_dict())

    @staticmethod
    def _alerts(r):
        alerts = []
        for a in r.get("allergy_conflicts", []):
            alerts.append({"kind": "allergy", "severity": "contraindicated",
                           "text": f"ALLERGY: patient is prescribed {a['drug']} but has a recorded allergy to it."})
        for c in r.get("contraindications", []):
            sev = "contraindicated" if c["level"] == "absolute" else "moderate"
            alerts.append({"kind": "contraindication", "severity": sev,
                           "text": f"CONTRAINDICATION ({c['level']}): {c['drug']} in {c['disease']} [{c.get('status')}]. {c['reason']}"})
        for i in r.get("interactions", []):
            alerts.append({"kind": "interaction", "severity": i["severity"],
                           "text": f"INTERACTION ({i['severity']}): {i['drug_a']} + {i['drug_b']}. {i['effect']}"})
        alerts.sort(key=lambda a: _sev(a["severity"]))
        return alerts

    def check_medication_safety(self, patient, drug):
        p = self._resolve(patient, "Patient", "Patient")
        if isinstance(p, ToolResult):
            return p
        x = self._resolve(drug, "Drug", "Drug")
        if isinstance(x, ToolResult):
            return x
        rows = self.graph.read(MEDICATION_SAFETY, patient_id=p.id, drug_id=x.id)
        if not rows:
            return ToolResult.not_found("Patient or drug", f"{patient} / {drug}")
        r = rows[0]
        interactions = sorted(r["interactions"], key=lambda i: _sev(i["severity"]))
        contraindications = r["contraindications"]

        if r["allergic"] or any(i["severity"] == "contraindicated" for i in interactions) or any(
            c["level"] == "absolute" for c in contraindications
        ):
            verdict = "AVOID"
        elif interactions or contraindications or r["class_allergies"] or r["same_class_current"]:
            verdict = "USE WITH CAUTION"
        else:
            verdict = "NO CONFLICTS RECORDED"

        g = GraphBuilder()
        g.node(p.id, "Patient", p.name)
        g.node(x.id, "Drug", x.name, highlight=True)
        for a in r["class_allergies"]:
            g.node(a["id"], "Drug", a["name"])
            g.link(p.id, a["id"], "ALLERGIC_TO", alert=True)
        for o in r["same_class_current"]:
            g.node(o["id"], "Drug", o["name"])
            g.link(p.id, o["id"], "PRESCRIBED")
        for i in interactions:
            g.node(i["with_drug_id"], "Drug", i["with_drug"])
            g.link(p.id, i["with_drug_id"], "PRESCRIBED")
            g.link(i["with_drug_id"], x.id, "INTERACTS_WITH", severity=i["severity"], alert=True)
        for c in contraindications:
            g.node(c["disease_id"], "Disease", c["disease"])
            g.link(p.id, c["disease_id"], "DIAGNOSED_WITH")
            g.link(x.id, c["disease_id"], "CONTRAINDICATED_IN", level=c["level"], alert=True)
        if r["allergic"]:
            g.link(p.id, x.id, "ALLERGIC_TO", alert=True)
        for ind in r["indications"]:
            g.node(ind["disease_id"], "Disease", ind["disease"])
            g.link(x.id, ind["disease_id"], "TREATS", line=ind.get("line"))
        for s in r["overlapping_side_effects"]:
            g.node(s["id"], "Symptom", s["name"])
            g.link(x.id, s["id"], "HAS_SIDE_EFFECT")
            g.link(p.id, s["id"], "REPORTS")

        x_class = r["drug"].get("drug_class") or "drug of the same class"
        md = [
            f"### Medication safety check: {x.name} for {p.name} ({p.id})",
            f"**Verdict from graph:** {verdict}",
            f"- Recorded allergy to {x.name}: {'YES' if r['allergic'] else 'no'}",
            f"- Allergy to another {x_class}: "
            + _join([a["name"] for a in r["class_allergies"]], "none recorded")
            + (" (possible cross-sensitivity; the graph does not record the reaction type)" if r["class_allergies"] else ""),
            f"- Already prescribed: {'yes' if r['already_prescribed'] else 'no'}",
            f"- Already taking another {x_class} (duplicate therapy): "
            + _join([o["name"] for o in r["same_class_current"]], "no"),
            "- Interactions with current medications: "
            + _join([f"{i['with_drug']} ({i['severity']}): {i['effect']}" for i in interactions], "none recorded"),
            "- Contraindications with the patient's diagnoses: "
            + _join([f"{c['disease']} ({c['level']}): {c['reason']}" for c in contraindications], "none recorded"),
            "- Indicated for the patient's diagnoses: "
            + _join([f"{i['disease']} ({i.get('line')})" for i in r["indications"]], "none"),
            "- Known side effects the patient already reports: "
            + _join([s["name"] for s in r["overlapping_side_effects"]], "none"),
        ]
        data = {"verdict": verdict, **{k: r[k] for k in r}}
        return ToolResult(True, f"Safety check: {x.name} for {p.name}", _md(md), data, g.to_dict())

    def explain_patient_symptoms(self, patient, symptom=None):
        p = self._resolve(patient, "Patient", "Patient")
        if isinstance(p, ToolResult):
            return p
        if symptom:
            s = self._resolve(symptom, "Symptom", "Symptom")
            if isinstance(s, ToolResult):
                return s
            rows = self.graph.read(PATIENT_ONE_SYMPTOM, patient_id=p.id, symptom_id=s.id)
        else:
            rows = self.graph.read(PATIENT_SYMPTOMS, patient_id=p.id)
        g = GraphBuilder()
        g.node(p.id, "Patient", p.name)
        lines = [f"### Possible explanations for symptoms of {p.name} ({p.id})"]
        for r in rows:
            g.node(r["id"], "Symptom", r["name"])
            if r["reported"]:
                g.link(p.id, r["id"], "REPORTS")
            for d in r["diseases"]:
                g.node(d["id"], "Disease", d["name"])
                g.link(p.id, d["id"], "DIAGNOSED_WITH")
                g.link(d["id"], r["id"], "HAS_SYMPTOM")
            for m in r["drugs"]:
                g.node(m["id"], "Drug", m["name"])
                g.link(p.id, m["id"], "PRESCRIBED")
                g.link(m["id"], r["id"], "HAS_SIDE_EFFECT", alert=True)
            reported = "" if r["reported"] else " (not currently reported by the patient)"
            lines.append(
                f"- **{r['name']}**{reported}: consistent with diagnoses -> "
                f"{_join([d['name'] for d in r['diseases']], 'none of the recorded diagnoses')}; "
                f"known side effect of current drugs -> {_join([m['name'] for m in r['drugs']], 'none of the current drugs')}"
            )
        if not rows:
            lines.append("No reported symptoms recorded for this patient.")
        return ToolResult(True, f"Symptom analysis: {p.name}", _md(lines), {"patient": p.as_dict(), "symptoms": rows}, g.to_dict())

    def disease_overview(self, disease):
        d = self._resolve(disease, "Disease", "Disease")
        if isinstance(d, ToolResult):
            return d
        r = self.graph.read(DISEASE_OVERVIEW, id=d.id)[0]
        info = r["disease"]
        drugs = sorted(r["drugs"], key=lambda m: (_line_rank(m.get("line")), m["name"]))
        g = GraphBuilder()
        g.node(info["id"], "Disease", info["name"], highlight=True)
        for s in r["symptoms"]:
            g.node(s["id"], "Symptom", s["name"])
            g.link(info["id"], s["id"], "HAS_SYMPTOM")
        for m in drugs:
            g.node(m["id"], "Drug", m["name"])
            g.link(m["id"], info["id"], "TREATS", line=m.get("line"))
        for t in r["treatments"]:
            g.node(t["id"], "Treatment", t["name"])
            g.link(t["id"], info["id"], "TREATS")
        for c in r["contraindicated_drugs"]:
            g.node(c["id"], "Drug", c["name"])
            g.link(c["id"], info["id"], "CONTRAINDICATED_IN", level=c["level"], alert=True)
        for o in r["increases_risk_of"]:
            g.node(o["id"], "Disease", o["name"])
            g.link(info["id"], o["id"], "INCREASES_RISK_OF")
        for o in r["risk_factors"]:
            g.node(o["id"], "Disease", o["name"])
            g.link(o["id"], info["id"], "INCREASES_RISK_OF")
        md = [
            f"### {info['name']} (ICD-10 {info.get('icd10')}, {info.get('category')})",
            info.get("description") or "",
            "**Symptoms:** " + _join([s["name"] for s in r["symptoms"]], "often asymptomatic"),
            "**Drugs that treat it:** " + _join([f"{m['name']} [{m.get('line')}] ({m.get('drug_class')})" for m in drugs]),
            "**Non-drug / regimen treatments:** " + _join([f"{t['name']} ({t.get('type')})" for t in r["treatments"]]),
            "**Drugs contraindicated in this disease:** " + _join([f"{c['name']} ({c['level']}): {c['reason']}" for c in r["contraindicated_drugs"]], "none recorded"),
            "**Increases risk of:** " + _join([o["name"] for o in r["increases_risk_of"]], "none recorded"),
            "**Risk factors (diseases):** " + _join([o["name"] for o in r["risk_factors"]], "none recorded"),
            f"**Patients in graph with this diagnosis:** {r['patient_count']}",
        ]
        return ToolResult(True, f"Disease: {info['name']}", _md(md), {**r, "drugs": drugs}, g.to_dict())

    def drug_profile(self, drug):
        m = self._resolve(drug, "Drug", "Drug")
        if isinstance(m, ToolResult):
            return m
        r = self.graph.read(DRUG_PROFILE, id=m.id)[0]
        info = r["drug"]
        interactions = sorted(r["interactions"], key=lambda i: (_sev(i["severity"]), i["name"]))
        g = GraphBuilder()
        g.node(info["id"], "Drug", info["name"], highlight=True)
        for d in r["indications"]:
            g.node(d["id"], "Disease", d["name"])
            g.link(info["id"], d["id"], "TREATS", line=d.get("line"))
        for s in r["side_effects"]:
            g.node(s["id"], "Symptom", s["name"])
            g.link(info["id"], s["id"], "HAS_SIDE_EFFECT")
        for i in interactions:
            g.node(i["id"], "Drug", i["name"])
            g.link(info["id"], i["id"], "INTERACTS_WITH", severity=i["severity"], alert=True)
        for c in r["contraindications"]:
            g.node(c["id"], "Disease", c["name"])
            g.link(info["id"], c["id"], "CONTRAINDICATED_IN", level=c["level"], alert=True)
        md = [
            f"### {info['name']} ({info.get('drug_class')})",
            f"**Also known as:** {', '.join(info.get('synonyms') or []) or 'n/a'}",
            f"**Mechanism:** {info.get('mechanism')}",
            "**Indications:** " + _join([f"{d['name']} [{d.get('line')}]" for d in sorted(r['indications'], key=lambda d: _line_rank(d.get('line')))]),
            "**Side effects:** " + _join([s["name"] for s in r["side_effects"]]),
            "**Interactions:** " + _join([f"{i['name']} ({i['severity']}): {i['effect']}" for i in interactions[:MAX_LIST]]),
            "**Contraindicated in:** " + _join([f"{c['name']} ({c['level']}): {c['reason']}" for c in r["contraindications"]]),
            "**Part of treatments:** " + _join([t["name"] for t in r["used_in_treatments"]], "none"),
            f"**Patients in graph currently prescribed it:** {r['patient_count']}",
        ]
        return ToolResult(True, f"Drug: {info['name']}", _md(md), {**r, "interactions": interactions}, g.to_dict())

    def check_drug_interaction(self, drug_a, drug_b):
        a = self._resolve(drug_a, "Drug", "Drug")
        if isinstance(a, ToolResult):
            return a
        b = self._resolve(drug_b, "Drug", "Drug")
        if isinstance(b, ToolResult):
            return b
        r = self.graph.read(DRUG_PAIR, a=a.id, b=b.id)[0]
        g = GraphBuilder()
        g.node(a.id, "Drug", a.name, highlight=True)
        g.node(b.id, "Drug", b.name, highlight=True)
        if r["severity"]:
            g.link(a.id, b.id, "INTERACTS_WITH", severity=r["severity"], alert=True)
        for p in r["patients_on_both"]:
            g.node(p["id"], "Patient", p["name"])
            g.link(p["id"], a.id, "PRESCRIBED")
            g.link(p["id"], b.id, "PRESCRIBED")
        md = [
            f"### Interaction check: {a.name} + {b.name}",
            f"**Recorded interaction:** {r['severity'].upper()}: {r['effect']}" if r["severity"]
            else "**Recorded interaction:** none recorded in the knowledge graph (absence of a record is not proof of safety)",
            "**Shared side effects:** " + _join(r["shared_side_effects"], "none"),
            "**Patients currently on both:** " + _join([f"{p['name']} ({p['id']})" for p in r["patients_on_both"]], "none"),
        ]
        return ToolResult(True, f"Interaction: {a.name} + {b.name}", _md(md), r, g.to_dict())

    def find_treatment_options(self, disease, patient=None):
        d = self._resolve(disease, "Disease", "Disease")
        if isinstance(d, ToolResult):
            return d
        p = None
        if patient:
            resolved = self._resolve(patient, "Patient", "Patient")
            if isinstance(resolved, ToolResult):
                return resolved
            p = resolved
            drugs = self.graph.read(TREATMENT_DRUGS_FOR_PATIENT, disease_id=d.id, patient_id=p.id)
        else:
            drugs = self.graph.read(TREATMENT_DRUGS_GENERIC, disease_id=d.id)
        procedures = self.graph.read(TREATMENT_PROCEDURES, disease_id=d.id)

        for m in drugs:
            if m["allergic"] or any(c["level"] == "absolute" for c in m["contraindications"]) or any(
                i["severity"] == "contraindicated" for i in m["interactions"]
            ):
                m["flag"] = "avoid"
            elif m["interactions"] or m["contraindications"] or m["class_allergies"] or m["same_class_current"]:
                m["flag"] = "caution"
            else:
                m["flag"] = "ok"
        drugs.sort(key=lambda m: ({"ok": 0, "caution": 1, "avoid": 2}[m["flag"]] if p else 0, _line_rank(m.get("line")), m["name"]))

        g = GraphBuilder()
        g.node(d.id, "Disease", d.name, highlight=True)
        if p:
            g.node(p.id, "Patient", p.name)
            g.link(p.id, d.id, "DIAGNOSED_WITH")
        for m in drugs:
            g.node(m["id"], "Drug", m["name"], flag=m["flag"] if p else None)
            g.link(m["id"], d.id, "TREATS", line=m.get("line"))
            if p and m["already_prescribed"]:
                g.link(p.id, m["id"], "PRESCRIBED")
            if p and m["allergic"]:
                g.link(p.id, m["id"], "ALLERGIC_TO", alert=True)
            for i in m["interactions"]:
                g.node(i["with_drug_id"], "Drug", i["with_drug"])
                g.link(i["with_drug_id"], m["id"], "INTERACTS_WITH", severity=i["severity"], alert=True)
                g.link(p.id if p else None, i["with_drug_id"], "PRESCRIBED")
            for c in m["contraindications"]:
                g.node(c["disease_id"], "Disease", c["disease"])
                g.link(m["id"], c["disease_id"], "CONTRAINDICATED_IN", level=c["level"], alert=True)
        for t in procedures:
            g.node(t["id"], "Treatment", t["name"])
            g.link(t["id"], d.id, "TREATS")

        def drug_line(m):
            text = f"{m['name']} [{m.get('line')}] ({m.get('drug_class')})"
            if not p:
                return text
            notes = []
            if m["already_prescribed"]:
                notes.append("already prescribed")
            if m["allergic"]:
                notes.append("PATIENT ALLERGIC")
            notes += [f"allergic to same-class {a['name']}" for a in m["class_allergies"]]
            notes += [f"already on same-class {o['name']}" for o in m["same_class_current"]]
            notes += [f"{c['level']} contraindication: {c['disease']}" for c in m["contraindications"]]
            notes += [f"{i['severity']} interaction with {i['with_drug']}" for i in m["interactions"]]
            return f"{m['flag'].upper()}: {text}" + (f" - {'; '.join(notes)}" if notes else "")

        who = f" for {p.name} ({p.id})" if p else ""
        md = [
            f"### Treatment options for {d.name}{who}",
            "**Drug options:**",
            *[f"- {drug_line(m)}" for m in drugs],
            "**Other treatments:** " + _join([f"{t['name']} ({t['type']})" for t in procedures], "none recorded"),
        ]
        if p:
            md.append("Flags are computed from the patient's current medications, diagnoses and allergies in the graph.")
        return ToolResult(True, f"Treatment options: {d.name}{who}", _md(md),
                          {"disease": d.as_dict(), "patient": p.as_dict() if p else None, "drugs": drugs, "treatments": procedures}, g.to_dict())

    def lookup_symptom(self, symptom):
        s = self._resolve(symptom, "Symptom", "Symptom")
        if isinstance(s, ToolResult):
            return s
        r = self.graph.read(SYMPTOM_LOOKUP, id=s.id)[0]
        g = GraphBuilder()
        g.node(s.id, "Symptom", s.name, highlight=True)
        for d in r["diseases"]:
            g.node(d["id"], "Disease", d["name"])
            g.link(d["id"], s.id, "HAS_SYMPTOM")
        for m in r["drugs"]:
            g.node(m["id"], "Drug", m["name"])
            g.link(m["id"], s.id, "HAS_SIDE_EFFECT")
        for p in r["patients"]:
            g.node(p["id"], "Patient", p["name"])
            g.link(p["id"], s.id, "REPORTS")
        md = [
            f"### Symptom / adverse effect: {s.name}",
            "**Diseases presenting with it:** " + _join([d["name"] for d in r["diseases"]], "none recorded"),
            "**Drugs listing it as a side effect:** " + _join([m["name"] for m in r["drugs"]], "none recorded"),
            "**Patients reporting it:** " + _join([f"{p['name']} ({p['id']})" for p in r["patients"]], "none"),
        ]
        return ToolResult(True, f"Symptom: {s.name}", _md(md), r, g.to_dict())

    def find_patients(self, disease=None, drug=None, symptom=None):
        filters = {"disease": None, "drug": None, "symptom": None}
        for key, text, label in (("disease", disease, "Disease"), ("drug", drug, "Drug"), ("symptom", symptom, "Symptom")):
            if text:
                ent = self._resolve(text, label, label)
                if isinstance(ent, ToolResult):
                    return ent
                filters[key] = ent
        if not any(filters.values()):
            return ToolResult(False, "No filter", "Give at least one of disease, drug or symptom to search for patients.")
        rows = self.graph.read(
            FIND_PATIENTS,
            disease_id=filters["disease"].id if filters["disease"] else None,
            drug_id=filters["drug"].id if filters["drug"] else None,
            symptom_id=filters["symptom"].id if filters["symptom"] else None,
        )
        g = GraphBuilder()
        rel_for = {"disease": "DIAGNOSED_WITH", "drug": "PRESCRIBED", "symptom": "REPORTS"}
        for key, ent in filters.items():
            if ent:
                g.node(ent.id, ent.label, ent.name, highlight=True)
        for row in rows:
            pt = row["patient"]
            g.node(pt["id"], "Patient", pt["name"])
            for key, ent in filters.items():
                if ent:
                    g.link(pt["id"], ent.id, rel_for[key])
        desc = ", ".join(f"{k} = {e.name}" for k, e in filters.items() if e)
        md = [f"### Patients matching {desc}: {len(rows)}"] + [
            f"- {row['patient']['name']} ({row['patient']['id']}, {row['patient'].get('age')} {row['patient'].get('sex')}): "
            f"diagnoses {', '.join(row['diagnoses'])}; medications {', '.join(row['medications']) or 'none'}"
            for row in rows
        ]
        return ToolResult(True, f"Cohort: {desc}", _md(md),
                          {"filters": {k: e.as_dict() if e else None for k, e in filters.items()}, "patients": rows}, g.to_dict())

    def search(self, query, label=None):
        matches = self.resolver.resolve(query, label, limit=8)
        g = GraphBuilder()
        for e in matches:
            g.node(e.id, e.label, e.name)
        md = [f"### Knowledge graph matches for '{query}'"] + [f"- {e.name} ({e.label}, id {e.id})" for e in matches]
        if not matches:
            md.append("No matching entities.")
        return ToolResult(bool(matches), f"Search: {query}", _md(md), {"matches": [e.as_dict() for e in matches]}, g.to_dict())

    def list_patients(self):
        return [
            {**r["patient"], "diagnoses": r["diagnoses"], "medication_count": r["medication_count"], "alert_count": r["alert_count"]}
            for r in self.graph.read(LIST_PATIENTS)
        ]

    def neighbourhood(self, node_id, limit=80):
        rows = self.graph.read(NEIGHBOURHOOD, id=node_id, limit=max(1, min(limit, 300)))
        if not rows:
            return None
        center = rows[0]["center"]
        g = GraphBuilder()
        g.node(center["id"], center["label"], center.get("name"), highlight=True)
        for rel in rows[0]["rels"]:
            other = rel["other"]
            g.node(other["id"], other["label"], other.get("name"))
            g.link(rel["source"], rel["target"], rel["type"], **(rel.get("props") or {}))
        props = {k: v for k, v in center.items() if k not in {"search_text"}}
        return {"node": props, "graph": g.to_dict()}

