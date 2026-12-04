# Management commands used by setup.sh, run against the in-memory graph.

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from clinical.graph import client, resolver
from clinical.graph.loader import load_seed_file

from .fake_graph import FakeStore


class CommandTests(SimpleTestCase):
    def setUp(self):
        self.store = FakeStore()
        client.set_graph(self.store)
        resolver.reset_resolver()
        self.addCleanup(client.set_graph, None)
        self.addCleanup(resolver.reset_resolver)

    def run_cmd(self, *args, **kwargs):
        out, err = StringIO(), StringIO()
        call_command(*args, stdout=out, stderr=err, **kwargs)
        return out.getvalue(), err.getvalue()

    def test_seed_validate_only_touches_nothing(self):
        out, _ = self.run_cmd("seed_graph", "--validate-only")
        self.assertIn("is valid", out)
        self.assertEqual(self.store.writes, [])

    def test_seed_if_empty_skips_populated_graph(self):
        out, _ = self.run_cmd("seed_graph", "--if-empty")
        self.assertIn("skipping seed", out)
        self.assertEqual(self.store.writes, [])

    def test_seed_reset_writes_schema_then_data(self):
        out, _ = self.run_cmd("seed_graph", "--reset")
        self.assertIn("Clinical knowledge graph loaded", out)
        writes = self.store.writes
        self.assertTrue(writes[0].startswith("CREATE CONSTRAINT"))
        self.assertTrue(any("DETACH DELETE" in w for w in writes))
        first_merge = next(i for i, w in enumerate(writes) if "MERGE" in w)
        self.assertLess(next(i for i, w in enumerate(writes) if "DETACH DELETE" in w), first_merge)

    def test_seed_rejects_invalid_file(self):
        data = load_seed_file()
        data["patients"][0]["allergies"] = ["DRG_NOPE"]
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp, "bad.json")
            bad.write_text(json.dumps(data))
            with self.assertRaisesRegex(CommandError, "DRG_NOPE"):
                self.run_cmd("seed_graph", "--file", str(bad), "--validate-only")
            with self.assertRaisesRegex(CommandError, "Cannot read"):
                self.run_cmd("seed_graph", "--file", str(Path(tmp, "missing.json")))

    def test_check_graph_passes_on_seeded_graph(self):
        out, _ = self.run_cmd("check_graph")
        self.assertIn("All graph checks passed", out)
        self.assertNotIn("FAIL", out)

    def test_check_graph_fails_loudly(self):
        self.store.fail = True
        with self.assertRaisesRegex(CommandError, "Neo4j unavailable"):
            self.run_cmd("check_graph")

    def test_wait_for_services(self):
        out, _ = self.run_cmd("wait_for_services", "--timeout", "1")
        self.assertIn("ready", out)
        self.store.fail = True
        with self.assertRaisesRegex(CommandError, "not ready"):
            self.run_cmd("wait_for_services", "--timeout", "0")

    def test_ask_graph_only(self):
        out, err = self.run_cmd("ask", "--no-llm", "Is", "ibuprofen", "safe", "for", "P007?")
        self.assertIn("AVOID", out)
        self.assertIn("check_medication_safety", err)
        self.assertIn("graph only", err)
