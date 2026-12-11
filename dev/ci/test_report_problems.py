"""Unit tests for report-problems.sh (stdlib unittest, no Gradle, no network).

    python3 -m unittest discover -s dev/ci -p 'test_*.py'
"""
import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).with_name("report-problems.sh")

JUNIT_FAILING = """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="dev.send.matrix.CallEventsTest" tests="3" failures="1" errors="1">
  <testcase classname="dev.send.matrix.CallEventsTest" name="passes" time="0.01"/>
  <testcase classname="dev.send.matrix.CallEventsTest" name="labelMismatch" time="0.01">
    <failure message="expected:&lt;a&gt; but was:&lt;b&gt;">java.lang.AssertionError: expected
\tat dev.send.matrix.CallEventsTest.labelMismatch(CallEventsTest.kt:10)
</failure>
  </testcase>
  <testcase classname="dev.send.matrix.CallEventsTest" name="explodes" time="0.01">
    <error>java.lang.IllegalStateException: boom
\tat x.y(Z.kt:1)
</error>
  </testcase>
</testsuite>
"""


class ReportProblemsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = pathlib.Path(tmp.name)

    def write(self, rel, text):
        path = self.cwd / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return str(path)

    def run_script(self, *logs, env=None):
        full_env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_WORKSPACE", "ANNOTATION_LIMIT")}
        full_env.update(env or {})
        result = subprocess.run(
            ["bash", str(SCRIPT), *logs], cwd=self.cwd, env=full_env, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def test_no_logs_reports_nothing(self):
        self.assertEqual(self.run_script(), ["Reported 0 problem(s)."])

    def test_missing_log_is_skipped(self):
        self.assertEqual(self.run_script(str(self.cwd / "absent.log")), ["Reported 0 problem(s)."])

    def test_clean_log_reports_nothing(self):
        log = self.write("build.log", "BUILD SUCCESSFUL in 3s\n")
        self.assertEqual(self.run_script(log), ["Reported 0 problem(s)."])

    def test_kotlin_error_becomes_file_annotation_relative_to_workspace(self):
        log = self.write(
            "build.log",
            "e: file:///work/repo/app/src/main/Foo.kt:12:5 Unresolved reference: bar\n",
        )
        out = self.run_script(log, env={"GITHUB_WORKSPACE": "/work/repo"})
        self.assertEqual(
            out,
            [
                "::error file=app/src/main/Foo.kt,line=12,title=Kotlin compile error::Unresolved reference: bar",
                "Reported 1 problem(s).",
            ],
        )

    def test_kotlin_error_outside_workspace_keeps_absolute_path(self):
        log = self.write("build.log", "e: file:///elsewhere/Foo.kt:3:1 Bad\n")
        out = self.run_script(log, env={"GITHUB_WORKSPACE": "/work/repo"})
        self.assertEqual(out[0], "::error file=/elsewhere/Foo.kt,line=3,title=Kotlin compile error::Bad")

    def test_duplicate_kotlin_errors_are_reported_once(self):
        line = "e: file:///w/A.kt:1:1 Same\n"
        log = self.write("build.log", line * 3)
        out = self.run_script(log, env={"GITHUB_WORKSPACE": "/w"})
        self.assertEqual(out[-1], "Reported 1 problem(s).")
        self.assertEqual(len(out), 2)

    def test_gradle_block_is_joined_with_encoded_newlines_up_to_try(self):
        log = self.write(
            "build.log",
            "noise\n* What went wrong:\nExecution failed for task ':app:compileDebugKotlin'.\n"
            "> Compilation error.\n\n* Try:\n> Run with --stacktrace.\n",
        )
        out = self.run_script(log)
        self.assertEqual(
            out[0],
            "::error title=Gradle::* What went wrong:%0AExecution failed for task ':app:compileDebugKotlin'."
            "%0A> Compilation error.%0A%0A* Try:",
        )
        self.assertEqual(out[-1], "Reported 1 problem(s).")

    def test_gradle_block_is_capped_at_twenty_lines(self):
        body = "".join(f"line{i}\n" for i in range(40))
        log = self.write("build.log", "* What went wrong:\n" + body)
        message = self.run_script(log)[0].split("::", 2)[2]
        self.assertEqual(message.count("%0A"), 19)
        self.assertTrue(message.endswith("line18"))

    def test_failing_unit_tests_become_annotations_and_passing_ones_are_ignored(self):
        self.write("app/build/test-results/testDebugUnitTest/TEST-CallEventsTest.xml", JUNIT_FAILING)
        out = self.run_script()
        self.assertEqual(len(out), 3)
        self.assertTrue(
            out[0].startswith(
                "::error title=Failed test: CallEventsTest.labelMismatch::expected:<a> but was:<b>%0A"
                "java.lang.AssertionError: expected%0A"
            ),
            out[0],
        )
        self.assertNotIn("passes", "\n".join(out))
        self.assertTrue(
            out[1].startswith(
                "::error title=Failed test: CallEventsTest.explodes::java.lang.IllegalStateException: boom%0A"
            ),
            out[1],
        )
        self.assertEqual(out[2], "Reported 2 problem(s).")

    def test_connected_test_results_are_found_in_nested_directories(self):
        self.write(
            "app/build/outputs/androidTest-results/connected/debug/Pixel/TEST-Ui.xml",
            '<testsuite><testcase classname="a.b.UiTest" name="clicks"><failure message="no node"/></testcase></testsuite>',
        )
        out = self.run_script()
        self.assertEqual(out[0], "::error title=Failed test: UiTest.clicks::no node%0A")
        self.assertEqual(out[-1], "Reported 1 problem(s).")

    def test_failure_without_message_uses_first_line_of_its_text(self):
        self.write(
            "app/build/test-results/testDebugUnitTest/TEST-X.xml",
            '<testsuite><testcase classname="p.T" name="t"><failure>first line\nsecond line</failure></testcase></testsuite>',
        )
        out = self.run_script()
        self.assertEqual(out[0], "::error title=Failed test: T.t::first line%0Afirst line%0Asecond line")

    def test_unparseable_xml_is_skipped(self):
        self.write("app/build/test-results/testDebugUnitTest/TEST-bad.xml", "<testsuite><oops")
        self.assertEqual(self.run_script(), ["Reported 0 problem(s)."])

    def test_annotations_are_limited_and_the_rest_counted(self):
        errors = "".join(f"e: file:///w/F{i}.kt:{i}:1 Bad {i}\n" for i in range(1, 6))
        log = self.write("build.log", errors)
        out = self.run_script(log, env={"GITHUB_WORKSPACE": "/w", "ANNOTATION_LIMIT": "2"})
        self.assertEqual(len([l for l in out if l.startswith("::error")]), 2)
        self.assertIn("::warning title=More problems::3 more problem(s) not annotated; see the step log.", out)
        self.assertEqual(out[-1], "Reported 5 problem(s).")

    def test_default_limit_is_ten(self):
        errors = "".join(f"e: file:///w/F{i}.kt:{i}:1 Bad {i}\n" for i in range(1, 13))
        log = self.write("build.log", errors)
        out = self.run_script(log, env={"GITHUB_WORKSPACE": "/w"})
        self.assertEqual(len([l for l in out if l.startswith("::error")]), 10)
        self.assertIn("::warning title=More problems::2 more problem(s) not annotated; see the step log.", out)

    def test_exit_status_is_zero_even_with_problems(self):
        log = self.write("build.log", "e: file:///w/A.kt:1:1 Bad\n* What went wrong:\nx\n")
        self.run_script(log)  # run_script asserts returncode == 0


if __name__ == "__main__":
    unittest.main()
