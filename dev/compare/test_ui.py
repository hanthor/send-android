"""Unit tests for ui.py label matching and argument helpers (stdlib unittest, no adb).

    python3 -m unittest discover -s dev/compare -p 'test_*.py'
"""
import contextlib
import importlib.util
import io
import pathlib
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

_spec = importlib.util.spec_from_file_location("ui", pathlib.Path(__file__).with_name("ui.py"))
ui = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ui)

HIERARCHY = """\
<hierarchy>
  <node text="Start chat" content-desc="" resource-id="com.app:id/fab" bounds="[900,1800][1060,1960]"/>
  <node text="" content-desc="More options" resource-id="" bounds="[0,0][100,50]"/>
  <node text="Search messages" content-desc="" resource-id="search_box" bounds="[10,10][20,20]"/>
</hierarchy>
"""


def node(**attrs):
    return ET.Element("node", attrs)


class MatchesTest(unittest.TestCase):
    def test_exact_match_on_text_is_case_insensitive_and_stripped(self):
        self.assertTrue(ui.matches(node(text="  Start Chat "), "start chat"))

    def test_exact_match_on_content_desc(self):
        self.assertTrue(ui.matches(node(**{"content-desc": "Back"}), "back"))

    def test_exact_match_rejects_substrings(self):
        self.assertFalse(ui.matches(node(text="Start chat now"), "start chat"))

    def test_id_prefix_matches_bare_or_package_qualified_resource_id(self):
        self.assertTrue(ui.matches(node(**{"resource-id": "fab"}), "id:fab"))
        self.assertTrue(ui.matches(node(**{"resource-id": "com.app:id/fab"}), "id:fab"))

    def test_id_prefix_rejects_other_ids_and_missing_attribute(self):
        self.assertFalse(ui.matches(node(**{"resource-id": "com.app:id/fabulous"}), "id:fab"))
        self.assertFalse(ui.matches(node(), "id:fab"))

    def test_tilde_prefix_matches_a_part_of_text_or_desc(self):
        self.assertTrue(ui.matches(node(text="search messages"), "~search"))
        self.assertTrue(ui.matches(node(**{"content-desc": "open search"}), "~search"))
        self.assertFalse(ui.matches(node(text="settings"), "~search"))

    def test_missing_text_and_desc_do_not_match_empty_label(self):
        self.assertTrue(ui.matches(node(), ""))
        self.assertFalse(ui.matches(node(), "x"))


class FindTest(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring(HIERARCHY)

    def test_label_order_wins_over_document_order(self):
        found = ui.find(self.root, ["more options", "start chat"])
        self.assertEqual(found.get("content-desc"), "More options")

    def test_first_matching_node_in_document_order_within_a_label(self):
        found = ui.find(self.root, ["~search", "id:fab"])
        self.assertEqual(found.get("text"), "Search messages")

    def test_id_labels_keep_their_case(self):
        self.assertIsNotNone(ui.find(self.root, ["id:search_box"]))
        self.assertIsNone(ui.find(self.root, ["id:SEARCH_BOX"]))

    def test_returns_none_when_nothing_matches(self):
        self.assertIsNone(ui.find(self.root, ["nope"]))


class CenterTest(unittest.TestCase):
    def test_midpoint_of_bounds(self):
        self.assertEqual(ui.center(node(bounds="[900,1800][1060,1960]")), (980, 1880))

    def test_integer_division_floors(self):
        self.assertEqual(ui.center(node(bounds="[0,0][5,7]")), (2, 3))


class SplitTimeoutTest(unittest.TestCase):
    def test_default_timeout_is_30_seconds(self):
        self.assertEqual(ui.split_timeout(["a", "b"]), (["a", "b"], 30))

    def test_timeout_flag_is_removed_from_labels(self):
        self.assertEqual(ui.split_timeout(["a", "--timeout", "2.5", "b"]), (["a", "b"], 2.5))

    def test_timeout_flag_at_the_end(self):
        self.assertEqual(ui.split_timeout(["a", "--timeout", "7"]), (["a"], 7.0))


class MainTest(unittest.TestCase):
    def run_main(self, argv, root=None, adb=None):
        out, err = io.StringIO(), io.StringIO()
        patches = [mock.patch.object(ui.sys, "argv", ["ui.py", *argv])]
        if root is not None:
            patches.append(mock.patch.object(ui, "hierarchy", return_value=ET.fromstring(root)))
        if adb is not None:
            patches.append(mock.patch.object(ui, "adb", adb))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            rc = ui.main()
        return rc, out.getvalue(), err.getvalue()

    def test_center_prints_coordinates(self):
        rc, out, _ = self.run_main(["center", "start chat"], HIERARCHY)
        self.assertEqual((rc, out), (0, "980 1880\n"))

    def test_center_exits_1_without_a_match(self):
        rc, out, _ = self.run_main(["center", "nope"], HIERARCHY)
        self.assertEqual((rc, out), (1, ""))

    def test_tap_any_sends_a_tap_to_the_centre(self):
        adb = mock.Mock(return_value="")
        rc, out, _ = self.run_main(["tap-any", "nope", "more options"], HIERARCHY, adb)
        self.assertEqual(rc, 0)
        adb.assert_called_once_with("shell", "input", "tap", "50", "25")
        self.assertIn("tapped 'More options' at 50,25", out)

    def test_tap_any_does_not_tap_without_a_match(self):
        adb = mock.Mock()
        rc, _, _ = self.run_main(["tap-any", "nope"], HIERARCHY, adb)
        self.assertEqual(rc, 1)
        adb.assert_not_called()

    def test_wait_returns_0_once_visible(self):
        rc, _, _ = self.run_main(["wait", "start chat", "--timeout", "1"], HIERARCHY)
        self.assertEqual(rc, 0)

    def test_wait_times_out_with_a_message(self):
        with mock.patch.object(ui.time, "sleep"), mock.patch.object(
            ui.time, "time", side_effect=[0, 0.5, 5]
        ):
            rc, _, err = self.run_main(["wait", "nope", "--timeout", "1"], HIERARCHY)
        self.assertEqual(rc, 1)
        self.assertIn("timed out waiting for ['nope']", err)

    def test_labels_lists_only_labelled_nodes(self):
        root = '<hierarchy><node text="" content-desc="" resource-id="" bounds="[0,0][1,1]"/>' \
               '<node text="Hi" content-desc="" resource-id="a:id/greet" bounds="[0,0][2,2]"/></hierarchy>'
        rc, out, _ = self.run_main(["labels"], root)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "  'Hi' desc='' id=greet [0,0][2,2]\n")

    def test_dump_pulls_the_hierarchy_file(self):
        adb = mock.Mock(return_value="")
        rc, _, _ = self.run_main(["dump", "out.xml"], HIERARCHY, adb)
        self.assertEqual(rc, 0)
        adb.assert_called_once_with("pull", "/sdcard/ui.xml", "out.xml")

    def test_unknown_command_prints_usage_and_exits_2(self):
        rc, _, err = self.run_main(["bogus"])
        self.assertEqual(rc, 2)
        self.assertIn("tap-any LABEL", err)


class HierarchyRetryTest(unittest.TestCase):
    def test_retries_a_failed_dump_then_succeeds(self):
        import subprocess
        calls = [subprocess.CalledProcessError(1, "adb"), "", "<hierarchy/>"]
        with mock.patch.object(ui, "adb", side_effect=calls), mock.patch.object(ui.time, "sleep") as sleep:
            root = ui.hierarchy()
        self.assertEqual(root.tag, "hierarchy")
        sleep.assert_called_once_with(1)

    def test_gives_up_after_four_attempts(self):
        import subprocess
        err = subprocess.CalledProcessError(1, "adb")
        with mock.patch.object(ui, "adb", side_effect=err) as adb, mock.patch.object(ui.time, "sleep"):
            with self.assertRaises(subprocess.CalledProcessError):
                ui.hierarchy()
        self.assertEqual(adb.call_count, 4)


if __name__ == "__main__":
    unittest.main()
