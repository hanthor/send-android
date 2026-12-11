"""Unit tests for motion_scan.py (stdlib unittest, no jadx, no network).

    python3 -m unittest discover -s dev/compare -p 'test_*.py'
"""
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).with_name("motion_scan.py")

EASING_CLASS = """\
package p;
public final class Ease {
    public String toString() { return "CubicBezierEasing(a=" + this.a + ")"; }
}
"""

# Tween easings are referenced as Class.FIELD, which the script resolves to the curve.
MOTION_CLASS = """\
package p;
public final class Motion {
    public static final Ease STANDARD = new Ease(0.2f, 0.0f, 0.0f, 1.0f);
    void use() {
        new Spring(0.8f, 380.0f, null);
        new Spring(0.8f, 380.0f, null);
        new Spring(0.5f, 1500.0f);
        new Tween(300, 0, Motion.STANDARD);
        new Tween(300, 0, Motion.STANDARD);
        new Tween(150, 50, other);
        new Ease(0.4f, 0.0f, 0.2f, 1.0f);
        new Ease(0.4f, 0.0f, 0.2f, 1.0f);
    }
}
"""


def run_scan(files):
    """Write `files` (name -> text) to a temp tree, run the script, return (rc, report, stdout)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp, "src")
        root.mkdir()
        for name, text in files.items():
            (root / name).write_text(text)
        out = pathlib.Path(tmp, "out.md")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(root), str(out)],
            capture_output=True, text=True,
        )
        return proc.returncode, out.read_text(), proc.stdout


class MotionScanTest(unittest.TestCase):
    def setUp(self):
        rc, self.report, self.stdout = run_scan({"Ease.java": EASING_CLASS, "Motion.java": MOTION_CLASS})
        self.assertEqual(rc, 0)

    def test_report_is_also_printed(self):
        self.assertEqual(self.stdout, self.report)

    def test_easing_class_found_from_tostring_literal(self):
        self.assertIn("`CubicBezierEasing` = `Ease`", self.report)

    def test_easing_curves_counted_per_call_site(self):
        self.assertIn("| cubic-bezier(0.4, 0.0, 0.2, 1.0) | 2 |", self.report)
        self.assertIn("| cubic-bezier(0.2, 0.0, 0.0, 1.0) | 1 |", self.report)

    def test_spring_specs_tallied_most_used_first(self):
        spring = self.report.split("## Springs")[1].split("## Tweens")[0]
        self.assertIn("`Spring`", spring)
        self.assertLess(spring.index("| 0.8 | 380.0 | 2 |"), spring.index("| 0.5 | 1500.0 | 1 |"))

    def test_tween_easing_resolved_through_field_name(self):
        tweens = self.report.split("## Tweens")[1].split("## Class-identification")[0]
        self.assertIn("`Tween`", tweens)
        self.assertIn("| 300 | 0 | cubic-bezier(0.2, 0.0, 0.0, 1.0) | 2 |", tweens)
        # An easing argument that is not a known field is reported verbatim.
        self.assertIn("| 150 | 50 | `other` | 1 |", tweens)

    def test_votes_listed(self):
        self.assertIn("- spring candidates: [('Spring', 3)", self.report)
        self.assertIn("- tween candidates: [('Tween', 3)", self.report)

    def test_out_of_range_numbers_are_ignored(self):
        rc, report, _ = run_scan({
            "A.java": "class A { void f() {\n"
                      "  new S(1.5f, 380.0f);\n"      # damping above 1.0
                      "  new S(0.8f, 5.0f);\n"        # stiffness below 10
                      "  new T(10, 0, e);\n"          # duration below 16
                      "  new T(4000, 0, e);\n"        # not a 2-4 digit duration within 3000
                      "} }\n",
        })
        self.assertEqual(rc, 0)
        self.assertIn("- spring candidates: []", report)
        self.assertIn("- tween candidates: []", report)

    def test_empty_tree_reports_no_classes(self):
        rc, report, _ = run_scan({})
        self.assertEqual(rc, 0)
        self.assertIn("(`CubicBezierEasing` = `None`)", report)
        self.assertIn("(`SpringSpec` ≈ `None`)", report)
        self.assertIn("(`TweenSpec` ≈ `None`)", report)

    def test_non_java_files_are_skipped(self):
        rc, report, _ = run_scan({"Ease.txt": EASING_CLASS})
        self.assertEqual(rc, 0)
        self.assertIn("`CubicBezierEasing` = `None`", report)


if __name__ == "__main__":
    unittest.main()
