"""Verify AI line classifications and deletion anchors using in-memory sources."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from main.core.ai_review import AIReviewManager, accept_one_change, build_ai_line_diff, flush_review_journals


class AILineDiffChecks(unittest.TestCase):
    def assert_counts(self, diff, *, added=0, removed=0, modified=0):
        self.assertEqual(
            (diff["added"], diff["removed"], diff["modified"]),
            (added, removed, modified),
        )

    def assert_anchor(self, change, line, before_start, before_end):
        self.assertEqual(change, {
            "type": "removed", "startLine": line, "endLine": line,
            "anchorOnly": True, "removedCount": before_end - before_start + 1,
            "beforeStartLine": before_start, "beforeEndLine": before_end,
        })

    def test_unchanged_source_has_no_decorations(self):
        for source in ("", "void setup() {}\nvoid loop() {}\n"):
            with self.subTest(source=source):
                diff = build_ai_line_diff(source, source)
                self.assertEqual(diff["changes"], [])
                self.assert_counts(diff)

    def test_insertion_has_only_added_lines(self):
        diff = build_ai_line_diff("keep\ntail\n", "keep\nnew one\nnew two\ntail\n")
        self.assert_counts(diff, added=2)
        self.assertEqual(diff["changes"], [{"type": "added", "startLine": 2, "endLine": 3}])
        self.assertEqual(diff["firstLine"], 2)

    def test_middle_deletion_marks_the_next_surviving_line_without_tinting_it(self):
        diff = build_ai_line_diff("keep\nold one\nold two\ntail\n", "keep\ntail\n")
        self.assert_counts(diff, removed=2)
        self.assert_anchor(diff["changes"][0], 2, 2, 3)
        self.assertEqual(diff["firstLine"], 2)

    def test_equal_size_replacement_remains_modified(self):
        diff = build_ai_line_diff("keep\nold one\nold two\ntail\n", "keep\nnew one\nnew two\ntail\n")
        self.assert_counts(diff, modified=2)
        self.assertEqual(diff["changes"], [{"type": "modified", "startLine": 2, "endLine": 3,
                                            "beforeStartLine": 2, "beforeEndLine": 3}])

    def test_replacement_carries_original_line_range_for_readonly_removed_preview(self):
        diff = build_ai_line_diff("keep\nold one\nold two\ntail\n", "keep\nnew one\nnew two\ntail\n")
        self.assert_counts(diff, modified=2)
        change = diff["changes"][0]
        self.assertEqual((change.get("beforeStartLine"), change.get("beforeEndLine")), (2, 3))

    def test_replacement_surplus_additions_have_their_own_green_range(self):
        diff = build_ai_line_diff("keep\nold\ntail\n", "keep\nnew one\nnew two\nnew three\ntail\n")
        self.assert_counts(diff, added=2, modified=1)
        self.assertEqual(diff["changes"], [
            {"type": "modified", "startLine": 2, "endLine": 2,
             "beforeStartLine": 2, "beforeEndLine": 2},
            {"type": "added", "startLine": 3, "endLine": 4},
        ])

    def test_replacement_surplus_deletions_have_a_separate_red_anchor(self):
        diff = build_ai_line_diff("keep\nold one\nold two\nold three\ntail\n", "keep\nnew\ntail\n")
        self.assert_counts(diff, removed=2, modified=1)
        self.assertEqual(diff["changes"][0], {"type": "modified", "startLine": 2, "endLine": 2,
                                               "beforeStartLine": 2, "beforeEndLine": 2})
        self.assert_anchor(diff["changes"][1], 3, 3, 4)

    def test_eof_deletion_anchor_can_share_a_modified_line_without_reclassifying_it(self):
        diff = build_ai_line_diff("keep\nold one\nold two\n", "keep\nnew\n")
        self.assert_counts(diff, removed=1, modified=1)
        self.assertEqual(diff["changes"][0], {"type": "modified", "startLine": 2, "endLine": 2,
                                               "beforeStartLine": 2, "beforeEndLine": 2})
        self.assert_anchor(diff["changes"][1], 2, 3, 3)
        self.assertEqual(diff["firstLine"], 2)

    def test_whole_file_deletion_anchors_to_monacos_empty_first_line(self):
        diff = build_ai_line_diff("old one\nold two\n", "")
        self.assert_counts(diff, removed=2)
        self.assert_anchor(diff["changes"][0], 1, 1, 2)
        self.assertEqual(diff["firstLine"], 1)

    def test_multiple_hunks_keep_surviving_lines_out_of_modified_ranges(self):
        diff = build_ai_line_diff(
            "old first\nkeep A\nremove\nkeep B\nold last\n",
            "new first\nkeep A\nkeep B\nnew last\ninsert\n",
        )
        self.assert_counts(diff, added=1, removed=1, modified=2)
        self.assertEqual([item["type"] for item in diff["changes"]],
                         ["modified", "removed", "modified", "added"])
        self.assert_anchor(diff["changes"][1], 3, 3, 3)
        self.assertEqual(diff["changes"][-1], {"type": "added", "startLine": 5, "endLine": 5})

    def test_large_pure_deletions_use_bounded_path_and_never_turn_blue(self):
        lines = [f"unique source line {index}" for index in range(5000)]
        before = "\n".join(lines)
        for index in (0, 3, len(lines) - 1):
            with self.subTest(index=index), patch("main.core.ai_review.difflib.SequenceMatcher",
                                                  side_effect=AssertionError("unbounded matcher")):
                after = "\n".join(lines[:index] + lines[index + 1:])
                diff = build_ai_line_diff(before, after)
                self.assert_counts(diff, removed=1)
                self.assert_anchor(diff["changes"][0], min(index + 1, 4999), index + 1, index + 1)

    def test_large_pure_insertions_use_bounded_path_and_never_turn_blue(self):
        lines = [f"unique source line {index}" for index in range(5000)]
        before = "\n".join(lines)
        for index in (0, 3, len(lines)):
            with self.subTest(index=index), patch("main.core.ai_review.difflib.SequenceMatcher",
                                                  side_effect=AssertionError("unbounded matcher")):
                after = "\n".join(lines[:index] + ["inserted"] + lines[index:])
                diff = build_ai_line_diff(before, after)
                self.assert_counts(diff, added=1)
                self.assertEqual(diff["changes"], [{"type": "added", "startLine": index + 1, "endLine": index + 1}])

    def test_large_replacement_splits_shared_and_surplus_rows(self):
        lines = [f"unique source line {index}" for index in range(5000)]
        before = "\n".join(lines)
        with patch("main.core.ai_review.difflib.SequenceMatcher", side_effect=AssertionError("unbounded matcher")):
            fewer = build_ai_line_diff(before, "\n".join(lines[:3] + ["replacement"] + lines[6:]))
            more = build_ai_line_diff(before, "\n".join(lines[:3] + ["replacement", "addition"] + lines[4:]))
        self.assert_counts(fewer, removed=2, modified=1)
        self.assert_anchor(fewer["changes"][1], 5, 5, 6)
        self.assert_counts(more, added=1, modified=1)
        self.assertEqual(more["changes"], [
            {"type": "modified", "startLine": 4, "endLine": 4,
             "beforeStartLine": 4, "beforeEndLine": 4},
            {"type": "added", "startLine": 5, "endLine": 5},
        ])

    def test_large_line_ending_change_does_not_create_a_zero_count_hunk(self):
        lines = [f"unique source line {index}" for index in range(5000)]
        with patch("main.core.ai_review.difflib.SequenceMatcher", side_effect=AssertionError("unbounded matcher")):
            diff = build_ai_line_diff("\n".join(lines), "\r\n".join(lines))
        self.assert_counts(diff)
        self.assertEqual(diff["changes"], [])


class OneChangeAtATimeChecks(unittest.TestCase):
    """Accept on a review with several changes takes the one on screen: 1/3, then 2/3, then 3/3."""
    BEFORE = "void setup() {\r\n  pinMode(2, OUTPUT);\r\n}\r\n\r\nvoid loop() {\r\n  delay(100);\r\n}"
    AFTER = ("void setup() {\r\n  pinMode(4, OUTPUT);\r\n}\r\n\r\nvoid loop() {\r\n  delay(500);\r\n}\r\n"
             "\r\nvoid blink() {}\r\n")

    def test_each_change_is_taken_alone_with_its_line_endings(self):
        first = accept_one_change(self.BEFORE, self.AFTER, 2)
        self.assertEqual(first, self.BEFORE.replace("pinMode(2", "pinMode(4"))
        self.assertIsNone(accept_one_change(self.BEFORE, self.AFTER, 1), "Line 1 holds no change")
        last = accept_one_change(first, self.AFTER, 8)
        self.assertEqual(last, first + "\r\n\r\nvoid blink() {}\r\n", "The old last line gains its line break")
        self.assertEqual(accept_one_change(last, self.AFTER, 6), self.AFTER)

    def test_large_files_rebuild_around_the_one_change(self):
        before = "".join(f"line {index}\n" for index in range(6000))
        after = before.replace("line 3000\n", "LINE\n")
        with patch("main.core.ai_review.difflib.SequenceMatcher", side_effect=AssertionError("unbounded matcher")):
            self.assertEqual(accept_one_change(before, after, 3001), after)

    def test_the_review_stays_open_until_the_last_change_and_undo_restores_the_original(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(flush_review_journals)
        root = Path(temp.name).resolve() / "Blink"
        root.mkdir()
        manager = AIReviewManager(root)
        self.addCleanup(manager.shutdown)
        path = root / "Blink.ino"
        path.write_text(self.AFTER, encoding="utf-8", newline="")
        manager.queue_ai_edit_snapshot(path, self.BEFORE, self.AFTER, prompt_context={"id": "p", "prompt": "p"})
        for step, line in enumerate((2, 6), 1):
            revision = manager.get_ai_edit_reviews()[0]["revision"]
            result = manager.accept_ai_edit(str(path), revision, line)
            self.assertTrue(result.get("partial"), result)
            snapshot = result["snapshot"]
            self.assertEqual(snapshot["acceptedChanges"], step)
            self.assertEqual(len(snapshot["diff"]["changes"]), 3 - step)
            self.assertEqual(path.read_bytes().decode("utf-8"), self.AFTER, "The file keeps the AI's text")
        reopened = AIReviewManager(root)  # The accepted changes survive a restart.
        self.addCleanup(reopened.shutdown)
        self.assertEqual(reopened.get_ai_edit_reviews()[0]["diff"]["added"], 2)
        result = manager.accept_ai_edit(str(path), manager.get_ai_edit_reviews()[0]["revision"], 9)
        self.assertTrue(result["success"] and not result.get("partial"), result)
        self.assertEqual(manager.get_ai_edit_reviews(), [])
        self.assertTrue(manager.undo_ai_edit_decision()["success"])
        self.assertEqual(path.read_bytes().decode("utf-8"), self.BEFORE, "Undo starts from the file before the AI")

    def test_reject_after_one_accept_keeps_that_change_as_accepted(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(flush_review_journals)
        root = Path(temp.name).resolve() / "Blink"
        root.mkdir()
        manager = AIReviewManager(root)
        self.addCleanup(manager.shutdown)
        path = root / "Blink.ino"
        path.write_text(self.AFTER, encoding="utf-8", newline="")
        manager.queue_ai_edit_snapshot(path, self.BEFORE, self.AFTER, prompt_context={"id": "p", "prompt": "p"})
        self.assertTrue(manager.accept_ai_edit(str(path), manager.get_ai_edit_reviews()[0]["revision"], 2)["partial"])
        self.assertTrue(manager.reject_ai_edit(str(path))["success"])
        kept = self.BEFORE.replace("pinMode(2", "pinMode(4")
        self.assertEqual(path.read_bytes().decode("utf-8"), kept)
        card = manager.get_ai_changes()[-1]
        self.assertEqual((card["status"], card["beforeContent"], card["content"]), ("accepted", self.BEFORE, kept))
        self.assertTrue(manager.undo_ai_edit_decision()["success"])
        self.assertEqual(path.read_bytes().decode("utf-8"), self.AFTER, "Undo of the Reject brings the AI's text back")


if __name__ == "__main__":
    unittest.main(verbosity=2)
