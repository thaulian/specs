"""Run the portable examples against the full document validators."""
from pathlib import Path
import unittest

from jsonschema import ValidationError

from check_practice import check
from validate import load, validate

HERE = Path(__file__).resolve().parents[1]
BASES = {"examples/" + name for name in (
    "round.json", "endings.json", "branches.json", "first-song.json",
    "two-parts.json", "route-options.json",
)}


def index(part):
    number = int(part)
    if number < 0 or str(number) != part:
        raise ValueError(part)
    return number


def apply(document, change):
    """Only simple paths, object add/remove and existing-value replace."""
    op = change["op"]
    if op not in ("add", "remove", "replace"):
        raise ValueError(op)
    keys = {"op", "path"} if op == "remove" else {"op", "path", "value"}
    path = change["path"]
    if change.keys() != keys or not path.startswith("/") or "~" in path:
        raise ValueError(change)
    parent = document
    *parts, key = path[1:].split("/")
    for part in parts:
        parent = parent[index(part) if isinstance(parent, list) else part]
    if isinstance(parent, list):
        if op != "replace":
            raise ValueError(change)
        key = index(key)
    elif (key in parent) == (op == "add"):
        raise ValueError(change)
    if op == "remove":
        del parent[key]
    else:
        parent[key] = change["value"]


class Conformance(unittest.TestCase):
    def test_cases(self):
        cases = load(HERE / "tests" / "conformance.json")
        self.assertEqual(len(cases), len({case["id"] for case in cases}))
        self.assertEqual({case["base"] for case in cases}, BASES)
        validators = {"thaulian.vocal-lines/v0.1": validate, "thaulian.practice/v0.2": check}
        for case in cases:
            with self.subTest(case=case["id"]):
                document = load(HERE / case["base"])
                kind = case["format"]
                self.assertEqual(document.get("format") or document["practice"]["format"], kind)
                for change in case["patch"]:
                    apply(document, change)
                self.assertIsInstance(case["accept"], bool)
                try:
                    validators[kind](document)
                except (ValueError, ValidationError) as exc:
                    if case["accept"]:
                        raise
                    if kind == "thaulian.practice/v0.2":
                        self.assertEqual(str(exc).split()[0], case["rule"])
                    else:
                        self.assertEqual(isinstance(exc, ValidationError), case["rule"] == "L1")
                else:
                    self.assertTrue(case["accept"], "unexpected acceptance")
