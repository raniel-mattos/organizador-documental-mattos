"""Aceitação de conteúdo com PDF/Office/imagens inteiramente fictícios."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mattos_core as c
import mattos_extract as e

FIXTURES = Path(__file__).resolve().parent / "fixtures_conteudo"


class ContentTests(unittest.TestCase):
    def test_native_pdf_text_page_numbers_and_no_original_change(self):
        path = FIXTURES / "texto_ficticio.pdf"
        before = c.file_identity(path)
        result = e.extract_document(path)
        self.assertIn("MATTOS", result["units"][0]["text"])
        self.assertEqual([u["page"] for u in result["units"]], [1, 2])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(c.file_identity(path), before)

    def test_docx_and_odt_without_office(self):
        for name, expected in (("documento_ficticio.docx", "CONTRATO FICTÍCIO"), ("documento_ficticio.odt", "PROCURAÇÃO FICTÍCIA")):
            with self.subTest(name=name):
                result = e.extract_document(FIXTURES / name)
                self.assertIn(expected, result["units"][0]["text"])

    def test_scanned_pdf_without_ocr_reports_missing_text(self):
        result = e.extract_document(FIXTURES / "digitalizado_ficticio.pdf")
        self.assertTrue(result["warnings"])
        self.assertFalse(result["units"][0]["text"].strip())

    @unittest.skipUnless(e.find_tesseract(), "OCR real requer Tesseract instalado; demais testes continuam ativos.")
    def test_real_portuguese_ocr_image(self):
        self.assertTrue(e.find_tesseract(), "Tesseract necessário para validar OCR real")
        path = FIXTURES / "imagem_ficticia.png"
        before = c.file_identity(path)
        result = e.extract_document(path, enable_ocr=True)
        self.assertIn("MATTOS", result["units"][0]["text"])
        self.assertIn("12345678000100", result["units"][0]["text"])
        self.assertGreater(result["units"][0]["confidence"], 70)
        self.assertEqual(c.file_identity(path), before)

    @unittest.skipUnless(e.find_tesseract(), "OCR real requer Tesseract instalado; demais testes continuam ativos.")
    def test_real_ocr_scanned_pdf_and_mixed_pdf(self):
        for name in ("digitalizado_ficticio.pdf", "misto_ficticio.pdf"):
            with self.subTest(name=name):
                result = e.extract_document(FIXTURES / name, enable_ocr=True)
                self.assertIn("12345678000100", result["units"][0]["text"])
                self.assertIn("OCR", result["units"][0]["method"])

    def test_encrypted_and_corrupt_documents_report_errors(self):
        with self.assertRaises(e.ExtractionError):
            e.extract_document(FIXTURES / "protegido_ficticio.pdf")
        with tempfile.TemporaryDirectory(prefix="MATTOS_CORRUPT_") as folder:
            path = Path(folder) / "invalido.pdf"
            path.write_bytes(b"PDF ficticio corrompido")
            with self.assertRaises(e.ExtractionError):
                e.extract_document(path)

    def test_page_limit_is_explicit_and_partial_result_retained(self):
        result = e.extract_document(FIXTURES / "texto_ficticio.pdf", options={"max_pages": 1})
        self.assertEqual(len(result["units"]), 1)
        self.assertTrue(any("somente 1" in warning for warning in result["warnings"]))

    def test_image_requires_ocr_and_missing_executable_is_explicit(self):
        with self.assertRaises(e.ExtractionError):
            e.extract_document(FIXTURES / "imagem_ficticia.png")
        with patch.object(e, "find_tesseract", return_value=None), self.assertRaises(e.ExtractionError):
            e._ocr(FIXTURES / "imagem_ficticia.png", e.options_with_defaults(), 10**12)

    def test_invalid_limits_rejected(self):
        for options in ({"max_pages": 0}, {"timeout_seconds": 999999}, {"ocr_dpi": 0}, {"max_file_mb": True}):
            with self.subTest(options=options), self.assertRaises(e.ExtractionError):
                e.options_with_defaults(options)

    def test_global_content_search_returns_pages_excerpt_and_partial_warnings(self):
        catalog = c.Catalog([c.Scope("fixtures", "CLIENTE FICTÍCIO", "TESTE", str(FIXTURES))])
        report = c.inventory(catalog)
        rows, warnings = c.search(report, "PROCURADORIA", extension="pdf", content=True)
        row = next(r for r in rows if r["name"] == "texto_ficticio.pdf")
        self.assertEqual(row["content_pages_found"], "2")
        self.assertIn("PROCURADORIA", row["content_excerpt"])
        self.assertTrue(warnings)  # Inclui digitalizados sem OCR e PDF protegido.
        rows, warnings = c.search(report, "MATTOS", extension="pdf", content=True, extraction_options={"max_pages": 1})
        row = next(r for r in rows if r["name"] == "texto_ficticio.pdf")
        self.assertIn("parcial", row["content_status"])

    def test_original_change_during_extraction_discards_results(self):
        with tempfile.TemporaryDirectory(prefix="MATTOS_STALE_") as folder:
            p = Path(folder) / "doc.docx"
            shutil.copyfile(FIXTURES / "documento_ficticio.docx", p)
            real = e.subprocess.Popen
            class Modified:
                def __init__(self, *args, **kwargs):
                    self.process = real(*args, **kwargs)
                def communicate(self, *args, **kwargs):
                    result = self.process.communicate(*args, **kwargs)
                    with p.open("ab") as f:
                        f.write(b"alterado")
                    self.returncode = self.process.returncode
                    return result
            with patch.object(e.subprocess, "Popen", Modified), self.assertRaises(e.ExtractionError):
                e.extract_document(p)

    def test_cross_history_scope_lock(self):
        with tempfile.TemporaryDirectory(prefix="MATTOS_LOCK_FIXTURE_") as folder:
            catalog, sample = c.make_demo(Path(folder) / "demo")
            plan = c.simulate(catalog, sample)
            with c.scope_locks(catalog, plan), self.assertRaises(c.SafetyError):
                c.execute(catalog, plan, plan["approval"], c.Journal(Path(folder) / "outro_historico"))

    def test_worker_timeout_terminates_process_and_reports_unsearched_file(self):
        class Hung:
            pid = 987654
            killed = False
            calls = 0
            def communicate(self, *args, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise subprocess.TimeoutExpired("fixture", 20)
                return b"", b""
            def poll(self):
                return None
            def kill(self):
                self.killed = True
        fake = Hung()
        with patch.object(e.subprocess, "Popen", return_value=fake), patch.object(e.subprocess, "run"), self.assertRaises(e.ExtractionError):
            e.extract_document(FIXTURES / "texto_ficticio.pdf", options={"timeout_seconds": 5})
        self.assertTrue(fake.killed)

    def test_long_path_pdf_reads_through_private_staging(self):
        with tempfile.TemporaryDirectory(prefix="MATTOS_LONGPDF_") as folder:
            root = c.native(folder)
            path = root.joinpath(*(["Nome ação [#] " + "x" * 45] * 6), "Documento #1;.pdf")
            try:
                path.parent.mkdir(parents=True)
                path.write_bytes((FIXTURES / "texto_ficticio.pdf").read_bytes())
                self.assertGreater(len(c.full(path)), 400)
                self.assertIn("MATTOS", e.extract_document(path)["units"][0]["text"])
            finally:
                assert root.parent == c.native(tempfile.gettempdir()) and root.name.startswith("MATTOS_LONGPDF_")
                shutil.rmtree(root)

    def test_windowed_parent_can_extract_with_redirected_worker_streams(self):
        windowed = Path(sys.executable).with_name("pythonw.exe")
        self.assertTrue(windowed.is_file())
        with patch.object(e.sys, "executable", str(windowed)):
            result = e.extract_document(FIXTURES / "texto_ficticio.pdf")
        self.assertIn("MATTOS", result["units"][0]["text"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
