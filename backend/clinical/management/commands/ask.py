import json

from django.core.management.base import BaseCommand

from clinical.agent import ClinicalAgent
from clinical.graph import get_clinical_graph
from clinical.views import get_llm


class Command(BaseCommand):
    help = 'Ask the agent from the terminal: manage.py ask "Is ibuprofen safe for P007?"'

    def add_arguments(self, parser):
        parser.add_argument("question", nargs="+")
        parser.add_argument("--no-llm", action="store_true", help="answer straight from the graph")

    def handle(self, *args, **opts):
        agent = ClinicalAgent(get_clinical_graph(), None if opts["no_llm"] else get_llm())
        for event in agent.run(" ".join(opts["question"])):
            if event["type"] == "tool_call":
                self.stderr.write(f"-> {event['name']}({json.dumps(event['args'])}) [{event['source']}]")
            elif event["type"] == "error":
                self.stderr.write(self.style.ERROR(event["message"]))
            elif event["type"] == "token":
                self.stdout.write(event["content"], ending="")
            elif event["type"] == "done":
                llm = event["llm"]
                self.stdout.write("")
                self.stderr.write(f"done in {event['elapsed_ms']} ms, answered by {llm['model'] if llm['used'] else 'graph only'}")
