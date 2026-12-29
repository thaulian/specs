"""Run all tests or a single test file, independent of the current directory."""
from pathlib import Path
import sys
import unittest

tests = Path(__file__).resolve().parent
sys.path.insert(0, str(tests.parent / "tools"))
if __name__ == "__main__":
    pattern = sys.argv[1] if len(sys.argv) > 1 else "test_*.py"
    suite = unittest.defaultTestLoader.discover(str(tests), pattern=pattern)
    if not suite.countTestCases():
        raise SystemExit("No specification tests found")
    raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())
