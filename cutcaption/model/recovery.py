"""Restore dropped captions from conform loss records into the current cut.

Each loss record is an independent editorial to-do created by one cut revision.
Restoring one record adds a fresh caption at the chosen new landing point and marks
only that record resolved; to-dos left by other revisions, including records for the
same original caption, keep their own open state.
"""

from dataclasses import dataclass, replace

from .project import Cue, Loss, label


OPEN = "open"
RESTORED = "restored"


@dataclass(frozen=True)
class LossView:
    loss: Loss
    caption_text: str
    language: str
    old_range: tuple[int, int] | None


def open_loss_rows(project):
    """Open caption losses, newest revision first so recent to-dos surface early."""
    rows = []
    for loss in project.losses:
        if loss.kind != "cue" or loss.state != OPEN:
            continue
        rows.append(LossView(loss, loss.text or "", loss.language or "",
                             (loss.old_start, loss.old_end)
                             if loss.old_start is not None and loss.old_end is not None else None))
    return tuple(sorted(rows, key=lambda row: (row.loss.from_version, row.loss.id, row.loss.key),
                        reverse=True))


def loss_history(project):
    """All caption loss records with a display state, ordered for review."""
    rows = []
    for loss in project.losses:
        if loss.kind != "cue":
            continue
        rows.append(LossView(loss, loss.text or "", loss.language or "",
                             (loss.old_start, loss.old_end)
                             if loss.old_start is not None and loss.old_end is not None else None))
    return tuple(sorted(rows, key=lambda row: (row.loss.state != OPEN, row.loss.from_version,
                                               row.loss.language or "", row.loss.id, row.loss.key)))


def unique_cue_id(project, base):
    identifier = f"{base}-restored"
    existing = {cue.id for cue in project.cues}
    while identifier in existing:
        identifier += "~"
    return identifier


def restore_caption(project, key, start, end, cue_id=None):
    """Place the dropped caption from one open loss record at a new landing range.

    Raises ValueError when the target range is outside the current program or
    collapses; the loss record then stays open and untouched.
    """
    record = next((row for row in project.losses if row.key == key), None)
    if record is None:
        raise ValueError("Choose a loss record from the open project.")
    if record.kind != "cue":
        raise ValueError("Only dropped captions can be restored as subtitles.")
    if record.state != OPEN:
        raise ValueError("That loss record has already been handled.")
    if record.language is None or record.speaker is None or record.text is None:
        raise ValueError("The loss record keeps no original caption to restore.")
    project.track(record.language)
    if type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ValueError("Enter an ordered pair of integer frame boundaries.")
    # The last boundary is valid as an end, a rendered frame as a start.
    project.timeline.tick(start)
    project.timeline.tick(end)
    label(record.text, "caption text")
    identifier = cue_id or unique_cue_id(project, record.id)
    if any(cue.id == identifier for cue in project.cues):
        raise ValueError(f"Caption id {identifier} already exists.")
    caption = Cue(identifier, record.language, record.speaker, start, end,
                  record.text, record.lane or "bottom", parent=record.id)
    updated = replace(record, state=RESTORED, restored_id=identifier,
                      restored_start=start, restored_end=end, restored_version=project.version)
    return replace(project, cues=(*project.cues, caption),
                   losses=tuple(updated if row.key == key else row for row in project.losses))
