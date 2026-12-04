"""Review conform loss records and place dropped captions back onto the current cut."""

from tkinter import ttk

from ..model.recovery import OPEN, RESTORED, loss_history, open_loss_rows, restore_caption
from ..release.tables import text_csv
from .reporting import Report, Table, describe, entry, note, select, subsection


class LossRoom(Report):
    def __init__(self, work):
        self.work = work
        self.project = work.project
        super().__init__(work.root, "Conform loss records", "1040x690")
        row = subsection(self.filters)
        self.scope = select(row, "Records", ["All", "Open", "Restored"], self.refresh, 11)
        revisions = sorted({loss.from_version for loss in self.project.losses if loss.kind == "cue"},
                           reverse=True)
        self.revision = select(row, "From cut", ["Any cut", *revisions], self.refresh, 12)
        self.query = entry(row, "Search caption", width=18)
        ttk.Button(row, text="Filter", command=self.refresh).pack(side="left")

        inputs = subsection(self.filters)
        self.start_field = entry(inputs, "New start frame", width=9)
        self.end_field = entry(inputs, "New end (exclusive)", width=9)
        ttk.Button(inputs, text="Use playhead", command=self.use_playhead).pack(side="left")
        self.table = Table(self.data, [
            ("State", 82), ("From cut", 90), ("Language", 82), ("Caption", 120),
            ("Old frames", 105), ("Lost frames", 110), ("New caption", 130),
            ("New frames", 105), ("Original text", 240),
        ], select=self.pick, activate=self.seek_new)
        self.details = note(self.data, 5)
        self.restore_button = self.button("Restore selected caption", self.restore)
        self.seek_button = self.button("Seek to new caption", self.seek_new)
        self.button("Save loss register CSV…", self.export)
        self.refresh()

    @staticmethod
    def values(row):
        loss = row.loss
        old_range = f"[{row.old_range[0]}, {row.old_range[1]})" if row.old_range else "—"
        new_range = (f"[{loss.restored_start}, {loss.restored_end})"
                     if loss.state == RESTORED and loss.restored_start is not None else "—")
        return ("Open" if loss.state == OPEN else "Restored", loss.from_version, row.language,
                loss.id, old_range, ", ".join(map(str, loss.missing)),
                loss.restored_id or "—", new_range, " ".join(row.caption_text.splitlines()))

    def current(self):
        if self.project is not self.work.project:
            self.message("The cut changed. Reopen the loss room first.")
            return False
        return True

    def refresh(self):
        scope = self.scope.get()
        revision = self.revision.get() if self.revision.current() > 0 else None
        words = self.query.get().strip().casefold().split()
        rows = loss_history(self.project)
        if scope != "All":
            wanted = OPEN if scope == "Open" else RESTORED
            rows = tuple(row for row in rows if row.loss.state == wanted)
        if revision:
            rows = tuple(row for row in rows if row.loss.from_version == revision)
        if words:
            rows = tuple(row for row in rows
                         if all(word in f"{row.loss.id} {row.caption_text}".casefold() for word in words))
        self.table.replace(rows, self.values)
        open_count = sum(1 for row in open_loss_rows(self.project))
        self.summary.set(
            f"{self.project.version} · {len(rows)} shown · {open_count} open to-do(s) across "
            f"{len({loss.from_version for loss in self.project.losses if loss.kind == 'cue'})} cut revision(s)")
        self.pick(None)

    def pick(self, row):
        restorable = bool(row and row.loss.state == OPEN and self.project is self.work.project)
        self.restore_button.configure(state="normal" if restorable else "disabled")
        restored_here = bool(row and row.loss.state == RESTORED
                             and row.loss.restored_version == self.project.version)
        self.seek_button.configure(state="normal" if restored_here and self.current() else "disabled")
        if row:
            loss = row.loss
            if row.old_range:
                old = f"[{row.old_range[0]}, {row.old_range[1]}) in cut {loss.from_version}"
            else:
                old = "unknown range"
            lines = [f"Original text: {row.caption_text}", f"Old picture range: {old}",
                     f"Frames dropped in cut {loss.from_version}: {', '.join(map(str, loss.missing))}"]
            if loss.state == RESTORED:
                lines.append(f"Restored as {loss.restored_id} at [{loss.restored_start}, "
                             f"{loss.restored_end}) in cut {loss.restored_version}.")
            else:
                self.start_field.set(str(self.work.frame))
                self.end_field.set(str(self.work.frame + 1))
            describe(self.details, "\n".join(lines))
        else:
            describe(self.details, "")

    def use_playhead(self):
        self.start_field.set(str(self.work.frame))
        self.end_field.set(str(self.work.frame + 1))

    def restore(self):
        row = self.table.selection()
        if not row or not self.current():
            return
        try:
            start = int(self.start_field.get())
            end = int(self.end_field.get())
            project = restore_caption(self.project, row.loss.key, start, end)
        except (ValueError, TypeError) as error:
            # Bad input or a landing point outside the current cut: the to-do stays open.
            self.message(error)
            return
        self.work.language.set(row.loss.language)
        self.work.refresh(project)
        self.project = project
        self.refresh()
        record = next(item for item in project.losses if item.key == row.loss.key)
        self.status.set(f"Restored {record.id} as caption {record.restored_id}")

    def seek_new(self):
        row = self.table.selection()
        if not row or not self.current() or row.loss.state != RESTORED:
            return
        self.work.pause()
        self.work.seek(row.loss.restored_start)

    def export(self):
        columns = ("state", "from_version", "language", "caption", "old_start", "old_end",
                   "missing_frames", "restored_id", "restored_start", "restored_end",
                   "restored_version", "original_text")
        rows = []
        for row in self.table.rows:
            loss = row.loss
            rows.append((loss.state, loss.from_version, row.language, loss.id,
                         row.old_range[0] if row.old_range else "",
                         row.old_range[1] if row.old_range else "",
                         " ".join(map(str, loss.missing)), loss.restored_id or "",
                         loss.restored_start if loss.restored_start is not None else "",
                         loss.restored_end if loss.restored_end is not None else "",
                         loss.restored_version or "", row.caption_text))
        self.save("conform-loss-register.csv", text_csv(columns, rows))
