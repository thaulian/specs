"""Observe diagnostics during a single unittest run of a full module."""
from functools import wraps
from pathlib import Path
import re
import unittest


def codes(filename):
    path = Path(__file__).resolve().parents[1] / "tools" / filename
    return set(re.findall(r"\bP\d+[a-z]?\b", path.read_text()))


def monitor(check, filename):
    observed = set()

    @wraps(check)
    def run(*args, **kwargs):
        try:
            return check(*args, **kwargs)
        except ValueError as exc:
            observed.add(str(exc).split()[0])
            raise

    def coverage():
        """Each diagnostic in this checker was raised by a fictional example."""
        missing = codes(filename) - observed
        if missing:
            raise AssertionError(f"Missing diagnostics: {sorted(missing)}")

    def load_tests(loader, suite, pattern):
        # A filtered invocation (unittest -k) is not a coverage run.
        if not loader.testNamePatterns:
            observed.clear()
            suite.addTest(unittest.FunctionTestCase(coverage))
        return suite

    return run, load_tests
