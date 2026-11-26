"""Doctor must survive non-UTF-8 .md files (2026-11-10 project feedback).

A single bad-byte .md anywhere under .agents/ or docs/ used to raise
UnicodeDecodeError out of doctor() and kill the entire report (rc=1,
no warnings at all) because both audits caught only OSError.
Fix: except (UnicodeDecodeError, OSError) + a warning naming the file —
never silent. These tests double as the proposal's regression probe:
before the fix each case reproduced the traceback at
doctor_project.py:527.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import doctor_project  # noqa: E402

BAD_BYTES = b"# draft\n" + b"\x85" * 8 + b"\xe4\xb8"  # bare 0x85 + truncated multibyte
GOOD_MD = "---\ntitle: ok\n---\n\nbody text\n"

WARN_MARKERS = {
    "frontmatter": "frontmatter-trap check skipped",
    "rules_tbd": "rules TBD scan skipped",
    "rules_bloat": "rules bloat check skipped",
    "docs_stale": "docs stale audit skipped",
    "db_env": "DB env audit skipped",
    "ghost_test": "ghost test audit skipped",
}


class DoctorUtf8Tests(unittest.TestCase):
    def _doctor_with_bad_file(self, relpath: str) -> dict:
        import tempfile
        import shutil

        root = tempfile.mkdtemp(prefix="doctor-utf8-")
        try:
            target = os.path.join(root, relpath)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(BAD_BYTES)
            # must not raise; the bad file must be named in warnings
            result = doctor_project.doctor(root)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertTrue(
            any("not valid UTF-8" in w and relpath in w for w in result["warnings"]),
            f"expected a UTF-8 warning naming {relpath}, got: {result['warnings']}",
        )
        return result

    def test_bad_md_in_agents_tmp_no_longer_kills_doctor(self) -> None:
        result = self._doctor_with_bad_file(os.path.join(".agents", "tmp", "sp13.md"))
        self.assertTrue(any(WARN_MARKERS["frontmatter"] in w for w in result["warnings"]))

    def test_bad_md_in_agents_rules_no_longer_kills_doctor(self) -> None:
        result = self._doctor_with_bad_file(os.path.join(".agents", "rules", "bad.md"))
        # both rules audits (bloat + TBD) walk the same dir: two warnings
        self.assertTrue(any(WARN_MARKERS["rules_bloat"] in w for w in result["warnings"]))
        self.assertTrue(any(WARN_MARKERS["rules_tbd"] in w for w in result["warnings"]))

    def test_bad_md_in_docs_no_longer_kills_doctor(self) -> None:
        result = self._doctor_with_bad_file(os.path.join("docs", "bad.md"))
        self.assertTrue(any(WARN_MARKERS["docs_stale"] in w for w in result["warnings"]))

    def test_bad_py_in_tests_no_longer_kills_doctor(self) -> None:
        # discovered by this test suite: R-D-70a and Skill-R-D-71 glob tests/**/*.py
        import tempfile
        import shutil

        root = tempfile.mkdtemp(prefix="doctor-utf8-py-")
        try:
            target = os.path.join(root, "tests", "bad_test.py")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(BAD_BYTES)
            result = doctor_project.doctor(root)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertTrue(
            any("not valid UTF-8" in w and "tests/bad_test.py" in w
                for w in result["warnings"]),
            f"expected UTF-8 warning naming tests/bad_test.py: {result['warnings']}",
        )
        self.assertTrue(any(WARN_MARKERS["db_env"] in w for w in result["warnings"]))
        self.assertTrue(any(WARN_MARKERS["ghost_test"] in w for w in result["warnings"]))

    def test_warning_names_the_file_never_silent(self) -> None:
        # the proposal's D1 requirement: skip must not be silent
        import tempfile
        import shutil

        root = tempfile.mkdtemp(prefix="doctor-utf8-loud-")
        try:
            target = os.path.join(root, ".agents", "tmp", "loud.md")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(BAD_BYTES)
            warnings: list[str] = []
            doctor_project._audit_markdown_frontmatter_trap(root, warnings)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(len(warnings), 1)
        self.assertIn("loud.md", warnings[0])

    def test_good_md_still_audited_no_false_positive(self) -> None:
        import tempfile
        import shutil

        root = tempfile.mkdtemp(prefix="doctor-utf8-good-")
        try:
            trap = os.path.join(root, ".agents", "tmp", "trap.md")
            os.makedirs(os.path.dirname(trap), exist_ok=True)
            with open(trap, "w", encoding="utf-8") as f:
                f.write(GOOD_MD)
            # valid file must still be audited (no UTF-8 warning), and the
            # --- audit must still see its lines: 3 bare --- lines -> trap
            with open(trap, "w", encoding="utf-8") as f:
                f.write("---\n\nx\n---\n\ny\n---\n")
            warnings: list[str] = []
            doctor_project._audit_markdown_frontmatter_trap(root, warnings)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertFalse(any("not valid UTF-8" in w for w in warnings))
        self.assertTrue(any("trap.md" in w for w in warnings))

    def test_oserror_still_swallowed(self) -> None:
        # a dangling symlink raises OSError on open; behavior must not regress
        import tempfile
        import shutil

        root = tempfile.mkdtemp(prefix="doctor-utf8-oserr-")
        try:
            tmp_dir = os.path.join(root, ".agents", "tmp")
            os.makedirs(tmp_dir)
            os.symlink(os.path.join(root, "nope.md"), os.path.join(tmp_dir, "dangling.md"))
            warnings: list[str] = []
            doctor_project._audit_markdown_frontmatter_trap(root, warnings)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(warnings, [])


if __name__ == "__main__":
    unittest.main()
