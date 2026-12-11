"""Unit tests for compare.py helpers (stdlib unittest, no emulator, no ffmpeg).

Pillow is only needed for image work; when it is not installed a stub lets the
module import so the pure helpers are still tested.

    python3 -m unittest discover -s dev/compare -p 'test_*.py'
"""
import contextlib
import importlib.util
import io
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

try:
    import PIL  # noqa: F401
except ImportError:
    pil = types.ModuleType("PIL")
    pil.Image = pil.ImageDraw = types.ModuleType("stub")
    sys.modules.update({"PIL": pil, "PIL.Image": pil.Image, "PIL.ImageDraw": pil.ImageDraw})

_spec = importlib.util.spec_from_file_location("compare", pathlib.Path(__file__).with_name("compare.py"))
compare = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(compare)

DUMP = """\
<hierarchy>
  <node text="  Start Chat " content-desc="" class="android.widget.Button" bounds="[900,1800][1060,1960]"/>
  <node text="" content-desc="Send" class="android.widget.ImageButton" bounds="[800,2000][900,2100]"/>
  <node text="" content-desc="" class="android.widget.EditText" bounds="[10,2000][790,2100]"/>
  <node text="bad" content-desc="" class="x" bounds="[1,2][3]"/>
  <node text="nobounds" content-desc="" class="x"/>
</hierarchy>
"""


class NodesTest(unittest.TestCase):
    def parse(self, xml):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp, "dump.xml")
            path.write_text(xml)
            return compare.nodes(path)

    def test_missing_file_gives_no_nodes(self):
        self.assertEqual(compare.nodes(pathlib.Path("/nonexistent/dump.xml")), [])

    def test_text_and_desc_are_lowercased_and_stripped(self):
        first = self.parse(DUMP)[0]
        self.assertEqual(first["text"], "start chat")
        self.assertEqual(first["bounds"], [900, 1800, 1060, 1960])

    def test_nodes_without_four_bounds_numbers_are_dropped(self):
        self.assertEqual(len(self.parse(DUMP)), 3)

    def test_negative_bounds_are_kept(self):
        got = self.parse('<h><node bounds="[-10,0][50,40]"/></h>')
        self.assertEqual(got[0]["bounds"], [-10, 0, 50, 40])
        self.assertEqual(got[0]["cls"], "")


class LocateTest(unittest.TestCase):
    def setUp(self):
        self.all = [
            {"text": "start chat", "desc": "", "cls": "Button", "bounds": [0, 0, 1, 1]},
            {"text": "", "desc": "send", "cls": "ImageButton", "bounds": [0, 0, 2, 2]},
            {"text": "", "desc": "", "cls": "android.widget.EditText", "bounds": [0, 0, 3, 3]},
        ]

    def test_matches_text(self):
        self.assertIs(compare.locate(self.all, ["start chat"]), self.all[0])

    def test_matches_content_desc(self):
        self.assertIs(compare.locate(self.all, ["send"]), self.all[1])

    def test_label_order_wins_over_node_order(self):
        self.assertIs(compare.locate(self.all, ["send", "start chat"]), self.all[1])

    def test_edittext_marker_matches_by_class_suffix(self):
        self.assertIs(compare.locate(self.all, ["@edittext"]), self.all[2])

    def test_no_match_gives_none(self):
        self.assertIsNone(compare.locate(self.all, ["missing"]))

    def test_elements_table_has_only_non_empty_label_lists(self):
        for name, labels in compare.ELEMENTS.items():
            self.assertTrue(labels, name)
            self.assertTrue(all(label == label.lower() for label in labels), name)


class DpTest(unittest.TestCase):
    def test_160_dpi_is_identity(self):
        self.assertEqual(compare.dp(100, 160), "100")

    def test_scales_by_density(self):
        self.assertEqual(compare.dp(420, 420), "160")
        self.assertEqual(compare.dp(1080, 420), "411")

    def test_rounds_to_nearest(self):
        self.assertEqual(compare.dp(1, 320), "0")
        self.assertEqual(compare.dp(3, 320), "2")


class PairsTest(unittest.TestCase):
    def test_every_pair_names_both_captures(self):
        for screen, (ref, ours) in compare.PAIRS.items():
            self.assertTrue(ref.startswith("gm-"), screen)
            self.assertTrue(ours.startswith("send-") and ours.endswith("-device"), screen)


def ffmpeg(stderr):
    return mock.patch("subprocess.run", return_value=mock.Mock(stderr=stderr))


def frames(*times):
    return "\n".join(f"[Parsed_showinfo_1] n: 0 pts: 0 pts_time:{t} pos: 1" for t in times)


class MotionSpanTest(unittest.TestCase):
    def test_fewer_than_two_changed_frames_means_no_motion(self):
        with ffmpeg(frames(1.0)):
            self.assertEqual(compare.motion_span(pathlib.Path("c.mp4")), "no motion detected")
        with ffmpeg(""):
            self.assertEqual(compare.motion_span(pathlib.Path("c.mp4")), "no motion detected")

    def test_single_cluster_reports_span_and_frame_count(self):
        with ffmpeg(frames(1.0, 1.1, 1.2, 1.3)):
            got = compare.motion_span(pathlib.Path("c.mp4"))
        self.assertEqual(got, "300 ms of motion across 4 changed frames (starts at 1.00s)")

    def test_gap_of_120ms_or_more_splits_clusters_and_longest_wins(self):
        # 0.0-0.1 (100 ms), a 0.5 s pause, then 0.6-0.9 (300 ms).
        with ffmpeg(frames(0.0, 0.05, 0.1, 0.6, 0.7, 0.8, 0.9)):
            got = compare.motion_span(pathlib.Path("c.mp4"))
        self.assertEqual(got, "300 ms of motion across 4 changed frames (starts at 0.60s)")

    def test_ffmpeg_is_run_on_the_given_clip(self):
        with ffmpeg(frames(0, 1)) as run:
            compare.motion_span(pathlib.Path("clip.mp4"))
        args = run.call_args.args[0]
        self.assertEqual(args[0], "ffmpeg")
        self.assertIn("clip.mp4", args)


class MainTest(unittest.TestCase):
    def run_main(self, ref, send, out, dpi="420"):
        buf = io.StringIO()
        argv = ["compare.py", str(ref), str(send), str(out), dpi]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(buf):
            rc = compare.main()
        return rc, buf.getvalue()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.ref, self.send, self.out = root / "ref", root / "send", root / "out" / "report"
        self.ref.mkdir()
        self.send.mkdir()

    def test_missing_captures_are_reported_and_report_written(self):
        (self.ref / "gm-home.png").write_bytes(b"")
        rc, text = self.run_main(self.ref, self.send, self.out)
        self.assertEqual(rc, 0)
        self.assertEqual((self.out / "report.md").read_text(), text[:-1])
        self.assertIn("Same emulator, 420 dpi.", text)
        self.assertIn("## home\n\n_Missing capture: send-home-screen-device.png_", text)
        self.assertIn("## conversation\n\n_Missing capture: gm-conversation.png_", text)
        self.assertNotIn("Messages build", text)

    def test_skip_reason_is_shown_when_the_reference_is_missing(self):
        (self.ref / "gm-home.skipped.txt").write_text("not installed\n")
        _, text = self.run_main(self.ref, self.send, self.out)
        self.assertIn("_Messages: not installed_", text)

    def test_messages_build_is_reported_when_recorded(self):
        (self.ref / "gm-version.txt").write_text("2024.1\n")
        _, text = self.run_main(self.ref, self.send, self.out)
        self.assertIn("Messages build: `2024.1`", text)

    def test_element_table_reports_bounds_in_dp_and_height_delta(self):
        ref_xml = '<h><node text="" content-desc="send" class="b" bounds="[0,0][420,168]"/></h>'
        our_xml = '<h><node text="" content-desc="send" class="b" bounds="[10,20][430,252]"/></h>'
        (self.ref / "gm-home.png").write_bytes(b"")
        (self.send / "send-home-screen-device.png").write_bytes(b"")
        (self.ref / "gm-home.xml").write_text(ref_xml)
        (self.send / "send-home-screen-device.xml").write_text(our_xml)
        with mock.patch.object(compare, "composite") as composite, mock.patch.object(
            compare, "palette", return_value="`#000000` 100%"
        ):
            _, text = self.run_main(self.ref, self.send, self.out)
        composite.assert_called_once()
        self.assertIn("![home](home.png)", text)
        # 420 px at 420 dpi is 160 dp; 168 px -> 64 dp, 232 px -> 88 dp, delta +24 dp.
        self.assertIn("| send / mic button | 160×64 @ 0,0 | 160×88 @ 4,8 | +24 |", text)
        self.assertNotIn("| search bar |", text)
        self.assertIn("Palette — Messages: `#000000` 100%", text)

    def test_motion_section_lists_each_reference_clip(self):
        (self.ref / "gm-b.mp4").write_bytes(b"")
        (self.ref / "gm-a.mp4").write_bytes(b"")
        with mock.patch.object(compare, "motion_span", return_value="no motion detected"):
            _, text = self.run_main(self.ref, self.send, self.out)
        self.assertIn("## Motion\n\n- `gm-a.mp4`: no motion detected\n- `gm-b.mp4`: no motion detected", text)


if __name__ == "__main__":
    unittest.main()
