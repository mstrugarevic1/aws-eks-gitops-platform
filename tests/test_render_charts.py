"""Tests for the checks in scripts/render-charts.py. No helm, no network."""

import importlib.util
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

spec = importlib.util.spec_from_file_location("render_charts", SCRIPTS / "render-charts.py")
render_charts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(render_charts)


def resource(kind, name, description=""):
    return {"kind": kind, "metadata": {"name": name}, "description": description}


class ProblemsTest(unittest.TestCase):
    def test_names_over_63_characters_fail(self):
        self.assertEqual(render_charts.problems([resource("Service", "a" * 63)], False), [])
        self.assertEqual(len(render_charts.problems([resource("Service", "a" * 64)], False)), 1)

    def test_large_crds_need_server_side_apply(self):
        crd = resource("CustomResourceDefinition", "big.example.com", "x" * 262144)
        self.assertEqual(len(render_charts.problems([crd], False)), 1)
        self.assertEqual(render_charts.problems([crd], True), [])


if __name__ == "__main__":
    unittest.main()
