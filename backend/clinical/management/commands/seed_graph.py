from django.core.management.base import BaseCommand, CommandError

from clinical.graph import GraphUnavailable, get_graph, reset_resolver
from clinical.graph.loader import DEFAULT_SEED_FILE, SeedValidationError, build_plan, load_seed_file, seed


class Command(BaseCommand):
    help = "Create indexes and load the clinical graph from JSON (safe to re-run)."

    def add_arguments(self, parser):
        parser.add_argument("--file", default=str(DEFAULT_SEED_FILE), help="Path to a clinical_kg.json file")
        parser.add_argument("--reset", action="store_true", help="Delete existing clinical nodes before loading")
        parser.add_argument("--if-empty", action="store_true", help="Only load when the graph has no Patient nodes")
        parser.add_argument("--validate-only", action="store_true", help="Validate the JSON file without touching Neo4j")

    def handle(self, *args, **opts):
        try:
            plan = build_plan(load_seed_file(opts["file"]))
        except (OSError, ValueError) as exc:
            if isinstance(exc, SeedValidationError):
                raise CommandError(str(exc)) from exc
            raise CommandError(f"Cannot read {opts['file']}: {exc}") from exc
        if opts["validate_only"]:
            self.stdout.write(self.style.SUCCESS(f"{opts['file']} is valid: {plan.counts()}"))
            return

        graph = get_graph()
        try:
            if opts["if_empty"] and not opts["reset"]:
                count = graph.read("MATCH (p:Patient) RETURN count(p) AS n")[0]["n"]
                if count:
                    self.stdout.write(f"Graph already holds {count} patients; skipping seed (use --reset to reload).")
                    return
            counts = seed(graph, opts["file"], reset=opts["reset"])
        except GraphUnavailable as exc:
            raise CommandError(f"Neo4j unavailable: {exc}") from exc
        reset_resolver()
        width = max(len(k) for k in counts)
        self.stdout.write(self.style.SUCCESS("Clinical knowledge graph loaded:"))
        for key, value in counts.items():
            self.stdout.write(f"  {key.ljust(width)}  {value}")
