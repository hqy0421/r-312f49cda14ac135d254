from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from cutcaption.conform import preview
from cutcaption.cues import load_project, read_json, save_project
from cutcaption.model.project import Loss
from cutcaption.model.recovery import OPEN, RESTORED, loss_history, open_loss_rows, restore_caption


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class LossRecoveryTests(TestCase):
    def setUp(self):
        base = load_project(EXAMPLES / "pilot.json")
        self.decision = read_json(EXAMPLES / "revision-b.json")
        self.cut_b = preview(base, self.decision).project

    def test_conform_records_keep_old_picture_range_and_original_text(self):
        booth = next(loss for loss in self.cut_b.losses if loss.id == "en-booth")
        self.assertEqual(booth.state, OPEN)
        self.assertTrue(booth.key)
        self.assertEqual((booth.old_start, booth.old_end), (7, 9))
        self.assertEqual(booth.text, "Tickets, please.")
        self.assertEqual((booth.language, booth.speaker, booth.lane), ("en", "keeper", "bottom"))
        self.assertEqual(booth.missing, (7, 8))
        # Every record produced by a revision gets its own stable identity.
        keys = [loss.key for loss in self.cut_b.losses]
        self.assertEqual(len(keys), len(set(keys)))

    def test_open_rows_show_only_pending_caption_losses(self):
        rows = open_loss_rows(self.cut_b)
        self.assertEqual({row.loss.id for row in rows},
                         {"en-welcome", "zh-welcome", "en-bridge", "en-booth", "zh-booth"})
        self.assertTrue(all(row.loss.kind == "cue" and row.loss.state == OPEN for row in rows))
        # The marker loss is not offered as a restorable caption.
        self.assertTrue(all(row.loss.id != "booth" for row in rows))

    def test_restore_creates_new_caption_and_marks_only_that_record(self):
        rows = {row.loss.id: row for row in open_loss_rows(self.cut_b)}
        target = rows["en-booth"].loss
        result = restore_caption(self.cut_b, target.key, 6, 8)
        updated = next(loss for loss in result.losses if loss.key == target.key)
        self.assertEqual(updated.state, RESTORED)
        self.assertEqual(updated.restored_version, "cut-b")
        caption = next(cue for cue in result.cues if cue.id == updated.restored_id)
        self.assertEqual((caption.start, caption.end, caption.text), (6, 8, "Tickets, please."))
        self.assertEqual((caption.language, caption.speaker, caption.lane), ("en", "keeper", "bottom"))
        self.assertEqual(caption.parent, "en-booth")
        # Only the chosen record changed; the other to-dos remain independently open.
        others = [loss for loss in result.losses if loss.key != target.key]
        self.assertTrue(all(loss.state == OPEN for loss in others))
        self.assertEqual(len(open_loss_rows(result)), len(open_loss_rows(self.cut_b)) - 1)
        # The restored caption is a normal part of the language track.
        self.assertEqual(result.visible("en", 7)[0].id, caption.id)

    def test_landing_outside_current_cut_leaves_record_open(self):
        target = next(row.loss for row in open_loss_rows(self.cut_b) if row.loss.id == "en-booth")
        cue_count = len(self.cut_b.cues)
        last_boundary = len(self.cut_b.timeline.boundaries) - 1
        for start, end in ((last_boundary, last_boundary + 2), (9, 9), (4, 3)):
            with self.assertRaises(ValueError):
                restore_caption(self.cut_b, target.key, start, end)
        record = next(loss for loss in self.cut_b.losses if loss.key == target.key)
        self.assertEqual(record.state, OPEN)
        self.assertIsNone(record.restored_id)
        self.assertEqual(len(self.cut_b.cues), cue_count)

    def test_restored_record_round_trips_through_save_and_reopen(self):
        target = next(row.loss for row in open_loss_rows(self.cut_b) if row.loss.id == "en-booth")
        restored = restore_caption(self.cut_b, target.key, 6, 8)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "recovered.json"
            save_project(restored, path)
            reopened = load_project(path)
        self.assertEqual(reopened, restored)
        record = next(loss for loss in reopened.losses if loss.key == target.key)
        caption = next(cue for cue in reopened.cues if cue.id == record.restored_id)
        self.assertEqual((caption.start, caption.end), (record.restored_start, record.restored_end))
        self.assertEqual(caption.text, "Tickets, please.")

    def test_same_caption_loss_from_two_revisions_keeps_independent_to_dos(self):
        first = next(loss for loss in self.cut_b.losses if loss.id == "en-booth")
        cut_b_restored = restore_caption(self.cut_b, first.key, 6, 8)
        # A second revision shortens the ticket insert, dropping frame 7 again. The restored
        # caption is lost once more, leaving a fresh, independent to-do for the same line.
        decision_c = {
            "base_version": "cut-b", "version": "cut-c", "shots": [
                {"id": "street-c", "media": "street", "source_start": 0,
                 "durations": [70000, 60000, 100000, 40000, 60000, 30000],
                 "retain": {"shot": "street-b", "offset": 0}},
                {"id": "ticket-c", "media": "ticket", "source_start": 1, "durations": [40000],
                 "retain": {"shot": "ticket-insert", "offset": 0}},
                {"id": "terrace-c", "media": "terrace", "source_start": 1,
                 "durations": [60000, 30000, 70000, 50000, 30000],
                 "retain": {"shot": "terrace-b", "offset": 0}},
            ],
        }
        cut_c = preview(cut_b_restored, decision_c).project
        records = [loss for loss in cut_c.losses
                   if loss.id in ("en-booth", "en-booth-restored") and loss.kind == "cue"]
        self.assertEqual(len(records), 2)
        self.assertEqual({loss.state for loss in records}, {OPEN, RESTORED})
        self.assertEqual(len({loss.key for loss in records}), 2)
        new_todo = next(loss for loss in records if loss.state == OPEN)
        self.assertEqual(new_todo.from_version, "cut-b")
        self.assertEqual(new_todo.id, "en-booth-restored")
        self.assertEqual(new_todo.text, "Tickets, please.")
        # Handling the new to-do does not touch the record resolved in the earlier revision.
        cut_c_restored = restore_caption(cut_c, new_todo.key, 0, 2)
        states = {loss.key: loss.state for loss in cut_c_restored.losses
                  if loss.key in {loss.key for loss in records}}
        self.assertEqual(states[first.key], RESTORED)
        self.assertEqual(states[new_todo.key], RESTORED)
        # Each handled revision produced its own new caption, and both remain on the track.
        children = [cue for cue in cut_c_restored.cues if cue.text == "Tickets, please."]
        self.assertEqual(len({cue.id for cue in children}), 2)
        self.assertTrue(all(cue.parent for cue in children))
        # An unrelated open to-do survives both handling actions.
        self.assertTrue(any(loss.id == "zh-booth" and loss.state == OPEN
                            for loss in cut_c_restored.losses))

    def test_legacy_loss_records_without_snapshot_cannot_be_restored(self):
        legacy = Loss("cue", "en-booth", "cut-a", (7, 8))
        project = replace(self.cut_b, losses=(*self.cut_b.losses, legacy))
        with self.assertRaisesRegex(ValueError, "no original caption"):
            restore_caption(project, legacy.key, 6, 8)

    def test_landing_may_end_at_the_final_program_boundary(self):
        target = next(row.loss for row in open_loss_rows(self.cut_b) if row.loss.id == "en-booth")
        last = len(self.cut_b.timeline.frames)
        result = restore_caption(self.cut_b, target.key, last - 1, last)
        caption = next(cue for cue in result.cues if cue.id == f"{target.id}-restored")
        self.assertEqual((caption.start, caption.end), (last - 1, last))

    def test_restored_caption_conforms_like_any_other_caption(self):
        target = next(row.loss for row in open_loss_rows(self.cut_b) if row.loss.id == "en-booth")
        restored = restore_caption(self.cut_b, target.key, 6, 8)
        # Re-applying the same decision shape on top of cut-b moves the restored caption normally.
        decision_c = {
            "base_version": "cut-b", "version": "cut-c", "shots": [
                {"id": "street-c", "media": "street", "source_start": 0,
                 "durations": [70000, 60000, 100000, 40000, 60000, 30000],
                 "retain": {"shot": "street-b", "offset": 0}},
                {"id": "ticket-c", "media": "ticket", "source_start": 1,
                 "durations": [40000, 40000, 40000],
                 "retain": {"shot": "ticket-insert", "offset": 0}},
                {"id": "terrace-c", "media": "terrace", "source_start": 1,
                 "durations": [60000, 30000, 70000, 50000, 30000],
                 "retain": {"shot": "terrace-b", "offset": 0}},
            ],
        }
        cut_c = preview(restored, decision_c).project
        self.assertTrue(any(cue.id == "en-booth-restored" for cue in cut_c.cues))
        handled = next(loss for loss in cut_c.losses if loss.key == target.key)
        self.assertEqual(handled.state, RESTORED)

    def test_history_lists_restored_and_open_records_with_ranges(self):
        target = next(row.loss for row in open_loss_rows(self.cut_b) if row.loss.id == "zh-booth")
        restored = restore_caption(self.cut_b, target.key, 6, 7)
        history = loss_history(restored)
        zh = next(row for row in history if row.loss.key == target.key)
        self.assertEqual(zh.loss.state, RESTORED)
        self.assertEqual(zh.old_range, (7, 9))
        self.assertTrue(any(row.loss.state == OPEN for row in history))
