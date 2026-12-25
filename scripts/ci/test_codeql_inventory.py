"""Regression tests for complete inventory rather than changed-path scanning."""
import unittest

from codeql_inventory import inventory


def modes(paths):
    entries = inventory(paths)
    return {entry["language"]: entry["build_mode"] for entry in entries}


class InventoryTests(unittest.TestCase):
    def test_frontend_checkout_still_analyzes_js_and_python(self):
        self.assertEqual(modes([
            ".github/workflows/codeql.yml", "frontend/src/app/page.tsx",
            "frontend/build.mjs", "scripts/ci/change_scope.py", "README.md",
        ]), {"actions": "none", "javascript-typescript": "none", "python": "none"})

    def test_main_promotion_tree_retains_all_existing_language_categories(self):
        self.assertEqual(modes([
            ".github/workflows/codeql.yml", "sdk/cpp/client.cpp",
            "dataplane/main.go", "sdk/go/client.go", "sdk/java/Client.java",
            "frontend/src/index.jsx", "apps/views.py", "sdk/ruby/client.rb",
            "sdk/rust/src/lib.rs", "sdk/php/client.php",
        ]), {
            "actions": "none", "c-cpp": "none", "go": "manual",
            "java-kotlin": "none", "javascript-typescript": "none",
            "python": "none", "ruby": "none", "rust": "none",
        })

    def test_header_only_and_new_languages_are_not_silently_skipped(self):
        self.assertEqual(modes([
            "include/client.hpp", "sdk/client.cs", "native/Main.kt", "app.swift",
        ]), {"c-cpp": "none", "csharp": "none", "java-kotlin": "autobuild",
             "swift": "autobuild"})

    def test_documentation_and_unsupported_languages_do_not_invent_configurations(self):
        self.assertEqual(modes(["README.md", "sdk/php/client.php", "settings.yml"]), {})


if __name__ == "__main__":
    unittest.main()
