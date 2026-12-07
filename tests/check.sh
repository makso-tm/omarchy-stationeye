#!/usr/bin/env bash
# Every check that needs no Omarchy desktop: run locally before a PR, and by CI.
# QML is checked separately with `omarchy plugin validate` and
# `omarchy agent look plugin`, which need the shell.
set -euo pipefail
cd "$(dirname "$0")/.."

failed=0
step() { printf '\n== %s\n' "$1"; }
fail() { printf 'FAIL: %s\n' "$1" >&2; failed=1; }

step "unit tests"
python3 -m unittest discover -s tests -t . || fail "unit tests"

step "QML logic"
if command -v node >/dev/null; then
  for t in tests/*.test.js; do
    node "$t" || fail "$t"
  done
else
  echo "node not installed, skipped (CI runs it)"
fi

step "python syntax"
python3 -m compileall -q stationeye bin/stationeye tests >/dev/null || fail "compileall"

step "shell syntax"
bash -n tests/check.sh || fail "bash -n tests/check.sh"
if command -v shellcheck >/dev/null; then
  shellcheck tests/check.sh || fail "shellcheck"
else
  echo "shellcheck not installed, skipped (CI runs it)"
fi

step "JSON"
for f in manifest.json i18n/*.json; do
  python3 -m json.tool "$f" >/dev/null || fail "invalid JSON: $f"
done

step "translations have the same keys"
python3 - <<'PY' || fail "translation keys differ"
import json, pathlib, sys

def keys(path):
    data = json.loads(path.read_text())
    return {k for k, v in data.items()} , {k for k, v in data.items() if isinstance(v, dict)}

files = sorted(pathlib.Path("i18n").glob("*.json"))
base, base_plural = keys(pathlib.Path("i18n/en.json"))
ok = True
for f in files:
    k, plural = keys(f)
    missing, extra = base - k, k - base
    if missing or extra or plural != base_plural:
        ok = False
        print(f"{f}: missing {sorted(missing) or '-'}; extra {sorted(extra) or '-'}; plural {sorted(plural ^ base_plural) or '-'}")
    else:
        print(f"{f}: {len(k)} keys")
sys.exit(0 if ok else 1)
PY

step "every Text shows plain text"
# Camera names and NAS messages are untrusted; AutoText would render markup.
for f in ./*.qml; do
  python3 - "$f" <<'PY' || fail "Text without textFormat: Text.PlainText in $f"
import re, sys
src = open(sys.argv[1]).read()
bad = 0
for m in re.finditer(r"\bText \{", src):
    depth, i = 0, m.end() - 1
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        if depth == 0:
            break
        i += 1
    if "Text.PlainText" not in src[m.end():i]:
        bad += 1
        print(f"{sys.argv[1]}:{src[:m.start()].count(chr(10)) + 1}: Text without PlainText")
sys.exit(1 if bad else 0)
PY
done

step "changelog fragments"
for f in changelog.d/*; do
  name=${f#changelog.d/}
  [ "$name" = README.md ] && continue
  [[ "$name" =~ ^[0-9]+-[a-z0-9-]+\.md$ ]] || { fail "$f: name must be <issue>-<short-description>.md"; continue; }
  # Entries sit under a Keep a Changelog heading and end with their issue: "(#12)." or "(#12, #13)".
  problems=$(awk '
    function done_entry() { if (open && !ref) print "line " start ": the entry does not end with its issue, as (#12)"; open = 0 }
    /^### (Added|Changed|Fixed|Removed|Security|Breaking)$/ { done_entry(); section = 1; next }
    /^- ./ { done_entry(); if (!section) print "line " NR ": entry before the first ### heading"
             open = 1; start = NR; entries++; ref = ($0 ~ /\(#[0-9]+(, #[0-9]+)*\)\.?$/); next }
    /^  ./ { if (!open) print "line " NR ": indented line outside an entry"
             ref = ($0 ~ /\(#[0-9]+(, #[0-9]+)*\)\.?$/); next }
    /^$/   { next }
    { print "line " NR ": only ### headings (Added, Changed, Fixed, Removed, Security, Breaking) and - entries" }
    END { done_entry(); if (!section) print "no ### heading"; if (!entries) print "no entry" }
  ' "$f")
  [ -z "$problems" ] || fail "$f: ${problems//$'\n'/; }"
done
echo "ok"

step "manifest version matches the package and the CHANGELOG"
version=$(python3 -c 'import json; print(json.load(open("manifest.json"))["version"])')
package=$(python3 -c 'import stationeye; print(stationeye.VERSION)')
[ "$version" = "$package" ] || fail "manifest $version != stationeye.VERSION $package"
grep -q "^## \[$version\]" CHANGELOG.md || fail "CHANGELOG.md has no entry for $version"

step "no private data"
if git grep --untracked -n -I -E '\b(192\.168\.[0-9]+\.[0-9]+|10\.[0-9]+\.[0-9]+\.[0-9]+|172\.(1[6-9]|2[0-9]|3[01])\.[0-9]+\.[0-9]+)\b' -- ':!tests/*' ':!README.md' ':!env.example' ':!i18n/*' 2>/dev/null; then
  fail "a private IP address is in the repository"
fi

if [ "$failed" -ne 0 ]; then
  printf '\nSome checks failed.\n' >&2
  exit 1
fi
printf '\nAll checks passed.\n'
