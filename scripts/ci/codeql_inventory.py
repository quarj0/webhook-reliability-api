#!/usr/bin/env python3
"""Select CodeQL's stable language categories from the tracked checkout.

Do not use changed-file lists: every language present in the checkout is scanned,
including production-only files retained by a pull request's merge checkout.
"""
import json
import os
import pathlib
import subprocess


def inventory(files):
    paths = [pathlib.PurePosixPath(path) for path in files if path]
    suffixes = {path.suffix.lower() for path in paths}
    matrix = []

    def add(language, mode, enabled):
        if enabled:
            matrix.append({"language": language, "build_mode": mode})

    add("actions", "none", any(
        p.parts[:2] == (".github", "workflows") and p.suffix in {".yml", ".yaml"}
        for p in paths
    ))
    add("c-cpp", "none", bool(suffixes & {
        ".c", ".cc", ".cpp", ".cxx", ".c++", ".h", ".hh", ".hpp", ".hxx",
    }))
    add("csharp", "none", ".cs" in suffixes)
    add("go", "manual", ".go" in suffixes)
    add("java-kotlin", "autobuild" if ".kt" in suffixes else "none",
        bool(suffixes & {".java", ".kt"}))
    add("javascript-typescript", "none", bool(suffixes & {
        ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
    }))
    add("python", "none", bool(suffixes & {".py", ".pyw"}))
    add("ruby", "none", ".rb" in suffixes)
    add("rust", "none", ".rs" in suffixes)
    add("swift", "autobuild", ".swift" in suffixes)
    return matrix


def main():
    tracked = subprocess.check_output(["git", "ls-files", "-z"]).decode(
        "utf-8", errors="surrogateescape"
    ).split("\0")
    matrix = inventory(tracked)
    print(json.dumps(matrix, indent=2))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write("matrix=" + json.dumps({"include": matrix}) + "\n")
        output.write("has_languages=" + str(bool(matrix)).lower() + "\n")


if __name__ == "__main__":
    main()
