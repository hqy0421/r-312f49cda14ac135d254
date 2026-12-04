import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock


class DesktopTests(TestCase):
    def setUp(self):
        if importlib.util.find_spec("tkinter") is None:
            self.skipTest("Tkinter not installed")
        try:
            import tkinter as tk
        except ImportError as error:
            self.skipTest(f"Tkinter unavailable: {error}")
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        self.addCleanup(root.destroy)
        root.withdraw()
        self.root = root

    def test_desktop_edit_check_conform_and_export_controls(self):
        import tkinter as tk
        from tkinter import ttk

        from cutcaption.cues import load_project
        from cutcaption.desktop import EXAMPLES, Workbench

        def button(container, name):
            children = list(container.winfo_children())
            while children:
                child = children.pop()
                if isinstance(child, ttk.Button) and child.cget("text") == name:
                    return child
                children.extend(child.winfo_children())
            self.fail(f"no button {name}")

        workbench = Workbench(self.root, load_project(EXAMPLES / "pilot.json"))
        self.root.update()
        workbench.rows.selection_set("en-street")
        self.root.update()
        workbench.text_field.delete("1.0", "end")
        workbench.text_field.insert("1.0", "Follow the amber lights.")
        button(self.root, "Apply caption").invoke()
        self.root.update()
        self.assertEqual(workbench.project.visible("en", 11)[0].text, "Follow the amber lights.")
        bridge = next(key for key, row in workbench.finding_rows.items() if row.rule == "shot-crossing")
        workbench.findings.selection_set(bridge)
        self.root.update()
        self.assertEqual(workbench.frame, 6)

        with mock.patch("cutcaption.desktop.filedialog.askopenfilename",
                        return_value=str(EXAMPLES / "revision-b.json")):
            button(self.root, "Load cut decision").invoke()
        self.assertEqual(workbench.project.version, "cut-a")
        popup = next(child for child in self.root.winfo_children() if isinstance(child, tk.Toplevel))
        button(popup, "Accept conform").invoke()
        self.root.update()
        self.assertEqual(workbench.project.version, "cut-b")
        self.assertEqual(workbench.project.visible("en", 1)[0].text, "Follow the amber lights.")
        self.assertEqual(workbench.project.visible("en", 7), [])

        with TemporaryDirectory() as directory:
            with mock.patch("cutcaption.desktop.filedialog.askdirectory", return_value=directory), \
                    mock.patch("cutcaption.desktop.simpledialog.askstring", return_value="release"):
                button(self.root, "Export all tracks").invoke()
            self.assertEqual({path.name for path in (Path(directory) / "release").iterdir()},
                             {"en.vtt", "zh.vtt", "review.json"})


    def test_loss_room_restores_dropped_caption_and_keeps_other_to_dos_open(self):
        import tkinter as tk
        from unittest import mock

        from cutcaption.desktop import EXAMPLES, Workbench
        from cutcaption.model.project import load_project
        from cutcaption.timing.conform import preview

        work = Workbench(self.root, load_project(EXAMPLES / "pilot.json"))
        self.root.update()
        with mock.patch("cutcaption.desktop.filedialog.askopenfilename",
                        return_value=str(EXAMPLES / "revision-b.json")):
            work.load_decision()
        popup = next(child for child in self.root.winfo_children() if isinstance(child, tk.Toplevel))
        accept = next(child for frame in popup.winfo_children() for child in frame.winfo_children()
                      if getattr(child, "winfo_class", lambda: "")() == "TButton"
                      and child.cget("text") == "Accept conform")
        accept.invoke()
        self.root.update()
        self.assertEqual(work.project.version, "cut-b")

        menu = self.root.nametowidget(self.root["menu"])
        review = self.root.nametowidget(menu.entrycget("Review", "menu"))
        before = set(self.root.winfo_children())
        review.invoke("Conform loss records…")
        self.root.update()
        room_window = next(child for child in self.root.winfo_children()
                           if child not in before and isinstance(child, tk.Toplevel))
        room = room_window.report

        def row_for(caption_id):
            return next(index for index, row in enumerate(room.table.rows) if row.loss.id == caption_id)

        open_before = len(room.table.rows)
        room.table.tree.selection_set(str(row_for("en-booth")))
        self.root.update()
        self.assertEqual(room.start_field.get(), str(work.frame))
        room.start_field.set("6")
        room.end_field.set("8")
        room.restore_button.invoke()
        self.root.update()

        self.assertTrue(any(cue.id == "en-booth-restored" and (cue.start, cue.end) == (6, 8)
                            for cue in work.project.cues))
        handled = next(loss for loss in work.project.losses
                       if loss.id == "en-booth" and loss.restored_id == "en-booth-restored")
        self.assertEqual(handled.state, "restored")
        # The same original line in the other language is still an independent open to-do.
        self.assertTrue(any(loss.id == "zh-booth" and loss.state == "open"
                            for loss in work.project.losses))
        room.scope.set("Open")
        room.refresh()
        self.assertEqual(len(room.table.rows), open_before - 1)

        # A landing point beyond the current cut must not close or alter the record.
        room.scope.set("All")
        room.refresh()
        bridge_index = row_for("en-bridge")
        room.table.tree.selection_set(str(bridge_index))
        self.root.update()
        last = len(work.project.timeline.boundaries) - 1
        room.start_field.set(str(last))
        room.end_field.set(str(last + 2))
        room.restore_button.invoke()
        self.root.update()
        bridge = next(loss for loss in work.project.losses if loss.id == "en-bridge")
        self.assertEqual(bridge.state, "open")
        self.assertIsNone(bridge.restored_id)
        self.assertTrue(room.status.get())
        room_window.destroy()

    def test_review_menu_catalog_markers_notes_import_and_snapshot_comparison(self):
        import tkinter as tk

        from cutcaption.desktop import EXAMPLES, Workbench
        from cutcaption.model.project import load_project

        work = Workbench(self.root, load_project(EXAMPLES / "pilot.json"))
        self.root.update()
        menu = self.root.nametowidget(self.root["menu"])
        review = self.root.nametowidget(menu.entrycget("Review", "menu"))

        def open_window(label):
            before = set(self.root.winfo_children())
            review.invoke(label)
            self.root.update()
            return next(child for child in self.root.winfo_children()
                        if child not in before and isinstance(child, tk.Toplevel))

        for title in ("Find captions…", "Timeline source register…", "Review track coverage…",
                      "Compare languages…", "Speaker workload…", "Edit timeline markers…",
                      "Project settings…"):
            open_window(title).destroy()

        with TemporaryDirectory() as directory:
            target = Path(directory)
            notes = target / "review.json"
            with mock.patch("cutcaption.workspace.notes_window.filedialog.asksaveasfilename",
                            return_value=str(notes)):
                open_window("Caption review notes…").destroy()
            with mock.patch("cutcaption.workspace.comparison_window.filedialog.askopenfilename",
                            return_value=str(EXAMPLES / "pilot.json")):
                open_window("Compare project snapshots…").destroy()
            with mock.patch("cutcaption.workspace.release_reports.filedialog.askopenfilename",
                            return_value=str(EXAMPLES / "revision-b.json")):
                open_window("Preview conform impact…").destroy()
            source = target / "translation.srt"
            source.write_text("1\n00:00:00,000 --> 00:00:00,100\nFirst draft.\n", encoding="utf-8")
            with mock.patch("cutcaption.workspace.subrip_window.filedialog.askopenfilename", return_value=str(source)):
                dialog = open_window("Import SubRip subtitles…")
            toolbar = next(frame for frame in dialog.winfo_children()
                           if any(getattr(child, "cget", None) and child.winfo_class() == "TButton"
                                  and child.cget("text") == "Import ready subtitles"
                                  for child in frame.winfo_children()))
            next(child for child in toolbar.winfo_children()
                 if child.winfo_class() == "TButton" and child.cget("text") == "Import ready subtitles").invoke()
            self.root.update()
            self.assertIn("First draft.", [cue.text for cue in work.project.cues])
