import time

from django.core.management.base import BaseCommand, CommandError

from clinical.graph import GraphUnavailable, get_graph


class Command(BaseCommand):
    help = "Wait until Neo4j accepts queries."

    def add_arguments(self, parser):
        parser.add_argument("--timeout", type=int, default=180)

    def handle(self, *args, **opts):
        deadline = time.monotonic() + opts["timeout"]
        last_error = ""
        while time.monotonic() < deadline:
            try:
                get_graph().read("RETURN 1 AS ok")
                self.stdout.write(self.style.SUCCESS("Neo4j is ready."))
                return
            except GraphUnavailable as exc:
                last_error = str(exc)
                time.sleep(3)
        raise CommandError(f"Neo4j not ready after {opts['timeout']}s: {last_error}")
