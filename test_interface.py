"""Integração dos callbacks da interface e do processamento em segundo plano."""
import json
import tempfile
import time
import gc
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from organizador_documental import App
import mattos_core as c


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="MATTOS_GUI_FIXTURE_")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.window = tk.Tk()
        self.window.withdraw()
        self.addCleanup(self.window.destroy)
        self.errors = []
        self.error_patch = patch("organizador_documental.messagebox.showerror", side_effect=lambda title, text, **kw: self.errors.append(text))
        self.error_patch.start()
        self.addCleanup(self.error_patch.stop)

    def wait(self, app):
        deadline = time.monotonic() + 15
        while app.busy and time.monotonic() < deadline:
            self.window.update()
            time.sleep(.01)
        self.window.update()
        self.assertFalse(app.busy, "Interface não concluiu o processamento")
        self.assertEqual(self.errors, [])

    def make_app(self):
        return App(self.window, self.base / "estado", self.base / "demo")

    def test_empty_startup_no_catalog_no_acervo_access(self):
        app = App(self.window, self.base / "estado")
        self.assertFalse(app.catalog.scopes)
        self.assertFalse((self.base / "estado").exists())
        self.assertFalse(app.plan)

    def test_end_to_end_callbacks_simulate_approve_execute_scan_history(self):
        app = self.make_app()
        self.window.update()
        app.simulate()
        self.wait(app)
        self.assertIsNotNone(app.plan)
        self.assertFalse(app.approved.get())
        self.assertIn("CNPJ.txt", app.preview.get("1.0", "end"))
        app.approved.set(True)
        with patch("organizador_documental.messagebox.askyesno", return_value=True), patch("organizador_documental.messagebox.showinfo"):
            app.execute()
            self.wait(app)
        self.assertIsNone(app.plan)
        self.assertTrue(app.history_tree.get_children())
        self.assertTrue((app.catalog.get("alfa").root / "01 - ALVARÁS/SEDUR/Anexo.txt").exists())
        app.scan()
        self.wait(app)
        self.assertEqual(len(app.inventory_tree.get_children()), len(app.report["rows"]))
        path, record = app.journal.records()[0]
        self.assertEqual(record["status"], "complete")
        _, record, todo = c.preview_undo(app.catalog, app.journal, path)
        text = c.describe_undo(app.catalog, record, todo)
        self.assertIn("DE: " + c.full(app.catalog.get("alfa").root / "04 - DOCUMENTOS EMPRESARIAIS/CNPJ.txt"), text)
        self.assertIn("PARA: " + c.full(app.catalog.get("alfa").root / "00 - A.C.D/CNPJ.txt"), text)
        app.after_undo(c.undo(app.catalog, app.journal, path, c.digest(record)))
        self.assertTrue((app.catalog.get("alfa").root / "00 - A.C.D/CNPJ.txt").exists())

    def test_edit_invalidates_approval_and_pending_persists(self):
        app = self.make_app()
        self.window.update()
        app.simulate()
        self.wait(app)
        app.approved.set(True)
        app.request_text.insert("end", " ")
        self.window.update()
        self.assertIsNone(app.plan)
        self.assertFalse(app.approved.get())
        app.merge_pending([{"category": "Manual", "scope": "alfa", "path": "ficticio", "error": "Conferir"}])
        identifier = next(iter(app.pending))
        app.pending_tree.selection_set(identifier)
        app.set_pending_state("adiada")
        self.assertEqual(json.loads(app.pending_path.read_text(encoding="utf-8"))[identifier]["state"], "adiada")

    def test_startup_with_disconnected_scope_and_recoverable_inventory_error(self):
        state = self.base / "estado"
        scope = c.Scope("offline", "FICTÍCIO", "PROCURADORIA", str(self.base / "disco_indisponivel"))
        c.save_json(state / "escopos.json", [scope.__dict__])
        app = App(self.window, state)
        self.assertIn("offline", app.catalog.scopes)
        app.scan()
        self.wait(app)
        self.assertEqual(len(app.report["errors"]), 1)
        self.assertTrue(app.pending)

    @unittest.skipUnless(__import__('mattos_extract').find_tesseract(), "OCR real requer Tesseract instalado.")
    def test_ocr_search_callback_returns_content_excerpt(self):
        app = self.make_app()
        source = Path(__file__).resolve().parent / "fixtures_conteudo/digitalizado_ficticio.pdf"
        target = app.catalog.get("alfa").root / c.ACD / "digitalizado.pdf"
        target.write_bytes(source.read_bytes())
        before = c.file_identity(target)
        app.scan()
        self.wait(app)
        app.content.set(True)
        app.use_ocr.set(True)
        app.query.set("12345678000100")
        app.find()
        self.wait(app)
        row = next(r for r in app.results if r["name"] == "digitalizado.pdf")
        self.assertIn("OCR", row["content_method"])
        self.assertIn("12345678000100", row["content_excerpt"])
        self.assertEqual(c.file_identity(target), before)

    def test_paginated_inventory_selection_and_search(self):
        app = self.make_app()
        root = app.catalog.get("alfa").root
        for n in range(620):
            (root / f"Paginado_{n:04}.txt").write_bytes(b"ficticio")
        app.scan()
        self.wait(app)
        self.assertEqual(len(app.inventory_tree.get_children()), 500)
        app.next_page()
        self.wait(app)
        self.assertGreater(len(app.display_rows), 100)
        app.inventory_tree.selection_set("0")
        self.assertEqual(app.selections()[0], app.display_rows[0])
        app.previous_page()
        self.wait(app)
        self.assertEqual(len(app.inventory_tree.get_children()), 500)
        app.query.set("Paginado_0619")
        app.field.set("Nome")
        app.find()
        self.wait(app)
        self.assertEqual(len(app.display_rows), 1)

    def test_catalog_reopens_without_scanning_documents(self):
        app = self.make_app()
        app.scan()
        self.wait(app)
        self.window.after_cancel(app.poll_id)
        for child in self.window.winfo_children():
            child.destroy()
        import os
        original = os.scandir
        def forbid_documents(path):
            if c.beneath(path, self.base / "demo"):
                raise AssertionError("Não deve acessar acervo ao reabrir")
            return original(path)
        with patch("odm.connectors.os.scandir", side_effect=forbid_documents):
            reopened = App(self.window, self.base / "estado")
            self.wait(reopened)
        self.assertEqual(len(reopened.display_rows), len(app.report["rows"]))

    def test_worker_collection_and_finalization_stay_on_ui_thread(self):
        app = self.make_app()
        main_thread = threading.get_ident()
        collections, observations = [], []
        def gc_callback(phase, info):
            if phase == "stop":
                collections.append(threading.get_ident())
        gc.callbacks.append(gc_callback)
        self.addCleanup(lambda: gc.callbacks.remove(gc_callback))
        initially_enabled = gc.isenabled()
        def work():
            observations.append(gc.isenabled())
            for _ in range(3000):
                cycle = []
                cycle.append(cycle)
            return "concluído"
        def done(value):
            observations.append(not app.worker_thread.is_alive())
            observations.append(threading.get_ident() == main_thread)
        app.run(work, done)
        self.wait(app)
        self.assertEqual(observations, [False, True, True])
        self.assertTrue(collections)
        self.assertEqual(set(collections), {main_thread})
        self.assertEqual(gc.isenabled(), initially_enabled)


if __name__ == "__main__":
    unittest.main(verbosity=2)
