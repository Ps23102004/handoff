import sys
from pathlib import Path

if sys.path and Path(sys.path[0]).name == "handoff":
    sys.path.pop(0)

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import importlib
import subprocess
import unittest

import handoff
from handoff import cli


class TestPackage(unittest.TestCase):
    def test_version_string(self):
        self.assertEqual(handoff.__version__, "0.1.0")

    def test_cli_entrypoint_parity(self):
        self.assertTrue(callable(cli.main))
        self.assertIs(handoff.main, cli.main)

    def test_static_assets_exist(self):
        pkg_root = Path(handoff.__file__).parent
        static_html = pkg_root / "static" / "index.html"
        self.assertTrue(static_html.is_file(), f"Missing static asset: {static_html}")
        self.assertGreater(static_html.stat().st_size, 0)

    def test_golden_fixtures_exist(self):
        pkg_root = Path(handoff.__file__).parent
        golden_dir = pkg_root / "golden"
        self.assertTrue(golden_dir.is_dir(), f"Missing golden directory: {golden_dir}")
        fixtures = list(golden_dir.glob("*.md"))
        self.assertGreaterEqual(len(fixtures), 1, "At least one golden fixture must be packaged")

    def test_python_module_cli_execution(self):
        result = subprocess.run(
            [sys.executable, "-m", "handoff", "capsule", "--fixture", "--no-llm"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, f"Module run failed: {result.stderr}")
        self.assertIn("# Context capsule", result.stdout)


if __name__ == "__main__":
    unittest.main()
