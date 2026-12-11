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
