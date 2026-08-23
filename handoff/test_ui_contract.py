"""Unit tests verifying static UI contract, file modularity, and CSP compliance."""
from __future__ import annotations

import unittest
from pathlib import Path

STATIC_DIR = Path(__file__).parent / "static"


class StaticAssetsContractTests(unittest.TestCase):
    def test_all_static_files_present(self) -> None:
        expected = [
            "index.html",
            "styles.css",
            "app.js",
            "api.js",
            "state.js",
            "components.js",
            "studio.js",
        ]
        for fname in expected:
            file_path = STATIC_DIR / fname
            self.assertTrue(file_path.is_file(), f"Missing static asset: {fname}")
            self.assertGreater(file_path.stat().st_size, 0, f"Empty static asset: {fname}")

    def test_html_references_module_and_css(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('<link rel="stylesheet" href="/static/styles.css">', html)
        self.assertIn('<script type="module" src="/static/app.js"></script>', html)

    def test_css_liquid_glass_design_tokens(self) -> None:
        css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
        self.assertIn("--glass-bg", css)
        self.assertIn("--glass-border", css)
        self.assertIn("backdrop-filter", css)
        self.assertIn(".glass-panel", css)
        self.assertIn(".fact-badge", css)

    def test_js_modules_export_contracts(self) -> None:
        api_js = (STATIC_DIR / "api.js").read_text(encoding="utf-8")
        self.assertIn("export class ApiClient", api_js)
        self.assertIn("export const api", api_js)

        state_js = (STATIC_DIR / "state.js").read_text(encoding="utf-8")
        self.assertIn("export const store", state_js)

        components_js = (STATIC_DIR / "components.js").read_text(encoding="utf-8")
        self.assertIn("export function showToast", components_js)
        self.assertIn("export function renderFactBadge", components_js)
        self.assertIn("export function renderDiffViewer", components_js)

        studio_js = (STATIC_DIR / "studio.js").read_text(encoding="utf-8")
        self.assertIn("export class CapsuleStudio", studio_js)


if __name__ == "__main__":
    unittest.main()
