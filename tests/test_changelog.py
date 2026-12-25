import contextlib
import io
import pathlib
import tempfile
import unittest

from tests import check_changelog


def check(text, issue=28):
    return check_changelog.check_text(issue, text)


class FragmentTest(unittest.TestCase):
    def test_valid_entries_pass(self):
        self.assertEqual(check("### Fixed\n- A recording is not played (#28).\n"), [])
        self.assertEqual(check("### Fixed\n- Shared fix (#27, #28)\n"), [])
        self.assertEqual(check("### Added\n- A long entry that\n  continues here (#27, #28).\n"), [])

    def test_wrong_issue_is_rejected(self):
        for ref in ("(#27).", "(#280).", "(#2).", "(#27, #29)."):
            with self.subTest(ref=ref):
                problems = check(f"### Fixed\n- Something {ref}\n")
                self.assertEqual(len(problems), 1)
                self.assertIn("#28", problems[0])

    def test_reference_must_be_on_the_last_line(self):
        self.assertEqual(len(check("### Fixed\n- Something (#28)\n  more text\n")), 1)
        self.assertEqual(len(check("### Fixed\n- Something (#27)\n  more (#28).\n")), 0)

    def test_malformed_entries_are_rejected(self):
        self.assertIn("line 2: the entry does not end with its issue, as (#28)",
                      check("### Fixed\n- No reference\n"))
        self.assertIn("line 1: entry before the first ### heading",
                      check("- Early (#28)\n### Fixed\n- Fine (#28)\n"))
        self.assertIn("line 1: indented line outside an entry", check("  stray\n### Fixed\n- x (#28)\n"))
        self.assertTrue(check("### Misc\n- x (#28)\n"))
        self.assertEqual(check(""), ["no ### heading", "no entry"])

    def test_nested_bullet_cannot_supply_the_reference(self):
        problems = check("### Fixed\n- No reference\n  - Nested item (#28).\n")
        self.assertIn("line 2: the entry does not end with its issue, as (#28)", problems)
        self.assertIn("line 3: nested bullet; write it as its own - entry", problems)
        for marker in ("-", "*", "+", "1.", "1)", "01."):
            with self.subTest(marker=marker):
                self.assertIn("line 3: nested bullet; write it as its own - entry",
                              check(f"### Fixed\n- Top (#28).\n    {marker} nested (#28).\n"))
        # After a blank line any number starts a list.
        for marker in ("2.", "2)", "2026."):
            with self.subTest(marker=marker):
                self.assertIn("line 4: nested bullet; write it as its own - entry",
                              check(f"### Fixed\n- Top (#28).\n\n  {marker} nested (#28).\n"))
        # Wrapped text that merely starts with a hyphenated word or number still works.
        self.assertEqual(check("### Fixed\n- A long entry about\n  -rf flags and\n  2.5 seconds (#28).\n"), [])

    def test_whitespace_only_line_is_blank(self):
        # #52: a line of spaces or tabs separates like an empty one, so "2." after it is a
        # nested list and cannot supply the parent's reference.
        for blank in ("", "   ", "\t", " \t "):
            with self.subTest(blank=repr(blank)):
                problems = check(f"### Fixed\n- No reference\n{blank}\n  2. Nested (#28).\n")
                self.assertIn("line 2: the entry does not end with its issue, as (#28)", problems)
                self.assertIn("line 4: nested bullet; write it as its own - entry", problems)
        # Wrapped text starting with 2 inside the paragraph stays valid.
        self.assertEqual(check("### Fixed\n- Waits\n  2. times longer (#28).\n"), [])
        # A no-break space is text, not a blank: the paragraph goes on (CommonMark).
        self.assertEqual(check("### Fixed\n- Waits\n  \u00a0\n  2. times longer (#28).\n"), [])
        # A spaces-only line between entries is fine too.
        self.assertEqual(check("### Fixed\n- One (#28).\n   \n- Two (#28).\n"), [])

    def test_wrapped_text_starting_with_a_number_is_no_list(self):
        # #42: only 1 starts a list inside wrapped text, as in CommonMark.
        self.assertEqual(check("### Fixed\n- Corrected dates after December\n"
                               "  2026. Older entries remain available (#28).\n"), [])
        self.assertEqual(check("### Fixed\n- Waits up to\n  30) seconds, then\n  retries (#28).\n"), [])
        self.assertIn("line 3: nested bullet; write it as its own - entry",
                      check("### Fixed\n- Steps\n  1. First (#28).\n"))

    def test_unreadable_fragment_is_reported_and_checking_goes_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp, "28-binary.md")
            binary.write_bytes(b"### Fixed\n- Caf\xe9 (#28).\n")
            bad = pathlib.Path(tmp, "28-bad.md")
            bad.write_text("### Fixed\n- Wrong issue (#27).\n")
            missing = pathlib.Path(tmp, "28-missing.md")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(check_changelog.main([str(binary), str(missing), str(bad)]), 1)
            self.assertIn("28-binary.md: not valid UTF-8", err.getvalue())
            self.assertIn("28-missing.md: cannot be read", err.getvalue())
            self.assertIn("28-bad.md: line 2: the entry does not reference #28", err.getvalue())

    def test_main_exits_non_zero_and_names_the_fragment(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = pathlib.Path(tmp, "28-good.md")
            good.write_text("### Fixed\n- Fine (#28).\n")
            bad = pathlib.Path(tmp, "28-bad.md")
            bad.write_text("### Fixed\n- Wrong issue (#27).\n")
            badname = pathlib.Path(tmp, "Bad_Name.md")
            badname.write_text("### Fixed\n- x (#1)\n")
            self.assertEqual(check_changelog.main([str(good)]), 0)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(check_changelog.main([str(good), str(bad)]), 1)
                self.assertEqual(check_changelog.main([str(badname)]), 1)
            self.assertIn("28-bad.md: line 2: the entry does not reference #28", err.getvalue())
            self.assertIn("Bad_Name.md: name must be", err.getvalue())



if __name__ == "__main__":
    unittest.main()
