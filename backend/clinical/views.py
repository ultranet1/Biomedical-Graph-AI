import json
import logging
from functools import wraps

from django.conf import settings
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .agent import ClinicalAgent, build_llm
from .graph import GraphError, GraphUnavailable, get_clinical_graph, get_graph
from .graph.schema import LABELS

logger = logging.getLogger(__name__)

EXAMPLES = [
    {"group": "Patient", "question": "Give me a medication review for patient P001."},
    {"group": "Patient", "question": "Is it safe to start ibuprofen for Sofie Marangoni?"},
    {"group": "Patient", "question": "Which antibiotic should we use for P006's pneumonia?"},
    {"group": "Patient", "question": "Could any of P009's medications explain her bradycardia?"},
    {"group": "Drug", "question": "Does warfarin interact with amiodarone?"},
    {"group": "Drug", "question": "What are the contraindications of metformin?"},
    {"group": "Disease", "question": "What are the first-line treatments for heart failure?"},
    {"group": "Cohort", "question": "Which patients are taking sertraline?"},
    {"group": "Symptom", "question": "Which drugs can cause hyperkalemia?"},
]

_llm = None


def get_llm():
    global _llm
    if _llm is None:
        _llm = build_llm()
    return _llm


def error(message, status=400, **extra):
    return JsonResponse({"error": message, **extra}, status=status)


def graph_view(view):
    # Neo4j problems come back as JSON instead of an HTML 500
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except GraphUnavailable as exc:
            logger.warning("Neo4j unavailable: %s", exc)
            return error("knowledge graph unavailable", 503, detail=str(exc))
        except GraphError as exc:
            logger.error("Neo4j query failed: %s", exc)
            return error("knowledge graph query failed", 500, detail=str(exc))
    return wrapper


@require_GET
def live(request):
    return JsonResponse({"ok": True})


@require_GET
def health(request):
    try:
        count = get_graph().read("MATCH (p:Patient) RETURN count(p) AS n")[0]["n"]
        neo4j = {"ok": True, "patients": count, "seeded": count > 0}
    except GraphError as exc:
        neo4j = {"ok": False, "error": str(exc)}
    llm = get_llm()
    llm_status = llm.health() if llm else {"ok": False, "error": "no LLM_MODEL set, graph-only answers"}
    return JsonResponse({"ok": neo4j["ok"], "neo4j": neo4j, "llm": llm_status}, status=200 if neo4j["ok"] else 503)


@require_GET
def examples(request):
    return JsonResponse({"examples": EXAMPLES})


@require_GET
@graph_view
def patients(request):
    return JsonResponse({"patients": get_clinical_graph().list_patients()})


@require_GET
@graph_view
def patient_detail(request, patient_id):
    result = get_clinical_graph().patient_profile(patient_id)
    return JsonResponse(result.as_dict(), status=200 if result.ok else 404)


@require_GET
@graph_view
def search(request):
    q = request.GET.get("q", "").strip()[:200]
    label = request.GET.get("label") or None
    if not q:
        return error("q is required")
    if label and label not in LABELS:
        return error(f"label must be one of {', '.join(LABELS)}")
    return JsonResponse({"results": [e.as_dict() for e in get_clinical_graph().resolver.resolve(q, label, limit=10)]})


@require_GET
@graph_view
def node_graph(request, node_id):
    try:
        limit = int(request.GET.get("limit", 80))
    except ValueError:
        return error("limit must be an integer")
    data = get_clinical_graph().neighbourhood(node_id, limit)
    return JsonResponse(data) if data else error(f"node {node_id} not found", 404)


@csrf_exempt  # JSON API without cookie auth
@require_POST
def chat(request):
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return error("body must be JSON")
    if not isinstance(body, dict):
        return error("body must be a JSON object")
    message = body.get("message")
    if not isinstance(message, str) or not message.strip():
        return error("message is required")
    if len(message) > settings.AGENT["MAX_MESSAGE_CHARS"]:
        return error(f"message longer than {settings.AGENT['MAX_MESSAGE_CHARS']} characters")
    history = body.get("history") or []
    if not isinstance(history, list):
        return error("history must be a list of {role, content}")
    patient_id = body.get("patient_id") if isinstance(body.get("patient_id"), str) else None

    agent = ClinicalAgent(get_clinical_graph(), get_llm())
    args = (message.strip(), history[-20:], patient_id)

    if body.get("stream") is False:
        result = agent.answer(*args)
        return JsonResponse(result, status=503 if result["errors"] and not result["tool_results"] else 200)

    def events():
        try:
            for event in agent.run(*args):
                yield json.dumps(event, default=str) + "\n"
        except Exception as exc:  # don't leave the client waiting on a dead stream
            logger.exception("chat stream failed")
            yield json.dumps({"type": "error", "message": f"internal error: {type(exc).__name__}"}) + "\n"
            yield json.dumps({"type": "done", "graph": {"nodes": [], "links": []}, "steps": [], "llm": {"used": False}}) + "\n"

    response = StreamingHttpResponse(events(), content_type="application/x-ndjson")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"  # stop nginx buffering the stream
    return response
