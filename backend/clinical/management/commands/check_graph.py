from django.core.management.base import BaseCommand, CommandError

from clinical.graph import GraphUnavailable, get_clinical_graph

# one call per query, run against the real database at the end of setup.sh
CHECKS = [
    ("patient_profile", "P001"),
    ("check_medication_safety", "P007", "ibuprofen"),
    ("explain_patient_symptoms", "P009"),
    ("explain_patient_symptoms", "P009", "bradycardia"),
    ("disease_overview", "heart failure"),
    ("drug_profile", "Glucophage"),
    ("check_drug_interaction", "warfarin", "amiodarone"),
    ("find_treatment_options", "pneumonia", "P006"),
    ("find_treatment_options", "T2DM"),
    ("lookup_symptom", "hyperkalemia"),
    ("find_patients", "diabetes"),
    ("search", "metfromin"),  # typo on purpose, exercises the full-text index
    ("list_patients",),
    ("neighbourhood", "DRG_WARFARIN"),
]


class Command(BaseCommand):
    help = "Run every graph query against Neo4j and report failures."

    def handle(self, *args, **opts):
        cg = get_clinical_graph()
        failed = 0
        for method, *call_args in CHECKS:
            try:
                result = getattr(cg, method)(*call_args)
                ok = bool(result.ok if hasattr(result, "ok") else result)
                detail = getattr(result, "title", "ok")
            except GraphUnavailable as exc:
                raise CommandError(f"Neo4j unavailable: {exc}") from exc
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            failed += not ok
            self.stdout.write(f"  {'PASS' if ok else 'FAIL'} {method}{tuple(call_args)}: {detail}")
        if failed:
            raise CommandError(f"{failed} graph check(s) failed")
        self.stdout.write(self.style.SUCCESS("All graph checks passed."))
