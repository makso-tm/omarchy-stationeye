#!/usr/bin/env python3
"""Check changelog fragments (changelog.d/<issue>-<short-description>.md).

Usage: tests/check_changelog.py [FRAGMENT...]   (default: changelog.d/*)

Every entry sits under a Keep a Changelog heading and ends with the issue of its
file: "(#28)." or "(#27, #28)". An entry may wrap onto indented lines, but an
indented bullet is not allowed: it would be a separate item in the release notes.
Prints one line per problem and exits 1 if any.
"""
import pathlib
import re
import sys

NAME = re.compile(r"^([0-9]+)-[a-z0-9-]+\.md$")
HEADING = re.compile(r"^### (Added|Changed|Fixed|Removed|Security|Breaking)$")
NESTED = re.compile(r"^\s+(?:[-*+]|[0-9]+[.)])(?:\s|$)")
REFS = re.compile(r"\((#[0-9]+(?:, #[0-9]+)*)\)\.?$")


def refs(line):
    """Issue numbers in the trailing "(#12, #13)" of a line, or None."""
    m = REFS.search(line)
    return {int(r[1:]) for r in m.group(1).split(", ")} if m else None


def check_text(issue, text):
    """Problems in the content of the fragment for `issue`."""
    problems = []
    section = False
    entries = 0
    entry = None  # [first line number, references of its last line]

    def done_entry():
        nonlocal entry
        if entry is not None:
            start, found = entry
            if found is None:
                problems.append(f"line {start}: the entry does not end with its issue, as (#{issue})")
            elif issue not in found:
                problems.append(f"line {start}: the entry does not reference #{issue}, the issue in the file name")
        entry = None

    for n, line in enumerate(text.splitlines(), 1):
        if HEADING.match(line):
            done_entry()
            section = True
        elif re.match(r"^- .", line):
            done_entry()
            if not section:
                problems.append(f"line {n}: entry before the first ### heading")
            entry = [n, refs(line)]
            entries += 1
        elif NESTED.match(line):
            problems.append(f"line {n}: nested bullet; write it as its own - entry")
        elif re.match(r"^  .", line):
            if entry is None:
                problems.append(f"line {n}: indented line outside an entry")
            else:
                entry[1] = refs(line)
        elif line == "":
            continue
        else:
            problems.append(
                f"line {n}: only ### headings (Added, Changed, Fixed, Removed, Security, Breaking) and - entries")
    done_entry()
    if not section:
        problems.append("no ### heading")
    if not entries:
        problems.append("no entry")
    return problems


def check_file(path):
    """Problems in one fragment file, by name and content."""
    path = pathlib.Path(path)
    m = NAME.match(path.name)
    if not m:
        return ["name must be <issue>-<short-description>.md"]
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        return [f"not valid UTF-8 ({e.reason} at byte {e.start})"]
    except OSError as e:
        return [f"cannot be read ({e.strerror or e})"]
    return check_text(int(m.group(1)), text)


def main(argv):
    paths = argv or sorted(str(p) for p in pathlib.Path("changelog.d").iterdir())
    failed = False
    for path in paths:
        if pathlib.Path(path).name == "README.md":
            continue
        for problem in check_file(path):
            print(f"{path}: {problem}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
