"""Testes isolados: apenas TemporaryDirectory, nunca documentos reais."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import legado_v11 as app


class OrganizadorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="organizador_TESTE_")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "CLIENTE FICTÍCIO" / "PROCURADORIA"
        self.root.mkdir(parents=True)
        self.journal = app.Journal(self.base / "logs")
        self.put("00 - A.C.D/CNPJ.pdf", b"cnpj ficticio")
        self.put("00 - A.C.D/RG.pdf", b"rg ficticio")
        self.tree = "PROCURADORIA\n├── 04 - DOCUMENTOS EMPRESARIAIS/\n│   └── CNPJ.pdf\n└── 05 - DOCUMENTOS SÓCIOS/\n    └── RG.pdf"

    def put(self, rel, content=b"ficticio"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        return p

    def plan(self, tree=None):
        return app.analyze(self.root, self.tree if tree is None else tree)

    def run_plan(self, plan=None):
        p = self.plan() if plan is None else plan
        return app.execute(p, p.moves, p.directories, self.journal)

    def test_inventory_roundtrip_and_unicode(self):
        self.put("Pasta com espaços/ação (original).txt")
        files, dirs, text = app.scan(self.root)
        p = self.plan(text)
        self.assertEqual(len(files), 3)
        self.assertEqual(p.moves, [])
        self.assertEqual(p.unchanged, 3)
        self.assertIn("Pasta com espaços/", text)

    def test_move_persistent_log_and_undo(self):
        original = {x: app.fingerprint(self.root / x) for x in app.scan(self.root)[0]}
        log = self.run_plan()
        self.assertFalse((self.root / "00 - A.C.D/CNPJ.pdf").exists())
        self.assertEqual((self.root / "04 - DOCUMENTOS EMPRESARIAIS/CNPJ.pdf").read_bytes(), b"cnpj ficticio")
        restarted = app.Journal(self.journal.folder)
        _, record, todo = app.preview_undo(self.root, restarted)
        self.assertEqual(record["status"], "complete")
        self.assertEqual(len(todo), 2)
        self.assertEqual(app.undo(self.root, restarted, log), 2)
        for rel, identity in original.items():
            self.assertEqual(app.fingerprint(self.root / rel), identity)
        self.assertTrue((self.root / "05 - DOCUMENTOS SÓCIOS").is_dir())
        self.assertEqual(json.loads(log.read_text(encoding="utf-8"))["status"], "undone")

    def test_unique_stem_preserves_extension(self):
        p = self.plan("PROCURADORIA\n└── Destino/\n    └── CNPJ")
        self.assertEqual(p.moves[0].destination, "Destino/CNPJ.pdf")

    def test_ambiguous_stem_and_exact_name(self):
        self.put("outra/CNPJ.jpg")
        with self.assertRaises(app.SafetyError):
            self.plan("PROCURADORIA\n└── Destino/\n    └── CNPJ")
        self.assertEqual(len(self.plan().moves), 2)
        self.put("outra/CNPJ.pdf")
        with self.assertRaises(app.SafetyError):
            self.plan()

    def test_extension_is_not_guessed(self):
        with self.assertRaises(app.SafetyError):
            self.plan("PROCURADORIA\n└── Destino/\n    └── CNPJ.docx")

    def test_truncated_comments_and_bad_paths(self):
        bad = ["CNP...", "CNPJ…", "CNPJ.pdf (se vigente)", "CNPJ.pdf # mover", "IPTU (PDF)",
               "../CNPJ.pdf", "C:\\fora", "NUL", "CNPJ.pdf ", "CNPJ.pdf [revisar]", "~$teste.docx"]
        for name in bad:
            with self.subTest(name=name), self.assertRaises(app.SafetyError):
                self.plan("PROCURADORIA\n└── Destino/\n    └── " + name)

    def test_multiple_roots_sectors_and_filial(self):
        for text in ["OUTRO CLIENTE\n└── PROCURADORIA", self.tree + "\nOUTRO CLIENTE",
                     "PROCURADORIA\n└── ADM-FINANCEIRO/", "PROCURADORIA\n└── FILIAL/",
                     "PROCURADORIA\n└── PESSOAL/", "```text\n" + self.tree + "\n```"]:
            with self.subTest(text=text), self.assertRaises(app.SafetyError):
                self.plan(text)

    def test_bad_indent_and_duplicate(self):
        for text in ["PROCURADORIA\n    └── CNPJ.pdf", "PROCURADORIA\n└── A/\n├── B/",
                     "PROCURADORIA\n├── A/\n    └── CNPJ.pdf", "PROCURADORIA\n├── A/\n└── a/"]:
            with self.subTest(text=text), self.assertRaises(app.SafetyError):
                self.plan(text)

    def test_matrix_still_blocks_filial_file(self):
        self.put("00 - A.C.D/Cartão CNPJ Filial.pdf")
        with self.assertRaises(app.SafetyError):
            self.plan("PROCURADORIA\n└── Destino/\n    └── Cartão CNPJ Filial.pdf")

    def branch_root(self):
        self.root = self.base / "CLIENTE FICTÍCIO - FILIAL" / "PROCURADORIA"
        self.root.mkdir(parents=True)

    def test_branch_accepts_own_filial_files_with_undo(self):
        self.branch_root()
        self.put("04 - DOCUMENTOS EMPRESARIAIS/Alvará de Funcionamento Filial - Validade Definitiva.pdf")
        self.put("04 - DOCUMENTOS EMPRESARIAIS/3ª Alteração Contratual - Dias Locação - Abertura de Filial 20 03 2026.pdf")
        plan = self.plan("PROCURADORIA\n├── 01 - ALVARÁS/\n│   └── Alvará de Funcionamento Filial - Validade Definitiva.pdf\n└── 02 - CONTRATOS E ALTERAÇÕES/\n    └── 3ª Alteração Contratual - Dias Locação - Abertura de Filial 20 03 2026.pdf")
        self.assertEqual(len(plan.moves), 2)
        log = self.run_plan(plan)
        self.assertEqual(app.undo(self.root, self.journal, log), 2)
        self.assertEqual(len(app.scan(self.root)[0]), 2)

    def test_branch_still_blocks_filial_directories(self):
        self.branch_root()
        self.put("Origem/CNPJ.pdf")
        for text in ["PROCURADORIA\n└── FILIAL/", "PROCURADORIA\n└── FILIAL\n    └── CNPJ.pdf"]:
            with self.assertRaises(app.SafetyError):
                self.plan(text)

    def test_branch_still_blocks_other_sectors(self):
        self.branch_root()
        self.put("Origem/Relatório PESSOAL.pdf")
        with self.assertRaises(app.SafetyError):
            self.plan("PROCURADORIA\n└── Destino/\n    └── Relatório PESSOAL.pdf")

    def test_missing_or_duplicate_source(self):
        for text in ["PROCURADORIA\n└── inexistente.pdf", "PROCURADORIA\n├── A/\n│   └── CNPJ.pdf\n└── B/\n    └── CNPJ.pdf"]:
            with self.assertRaises(app.SafetyError):
                self.plan(text)

    def test_no_overwrite_and_changed_preview(self):
        plan = self.plan()
        self.put("04 - DOCUMENTOS EMPRESARIAIS/CNPJ.pdf", b"nao sobrescrever")
        with self.assertRaises(app.SafetyError):
            app.execute(plan, plan.moves, plan.directories, self.journal)
        self.assertEqual((self.root / "04 - DOCUMENTOS EMPRESARIAIS/CNPJ.pdf").read_bytes(), b"nao sobrescrever")
        self.assertTrue((self.root / "00 - A.C.D/RG.pdf").exists())

    def test_changed_source_before_execute(self):
        plan = self.plan()
        self.put("00 - A.C.D/CNPJ.pdf", b"alterado")
        with self.assertRaises(app.SafetyError):
            app.execute(plan, plan.moves, plan.directories, self.journal)
        self.assertTrue((self.root / "00 - A.C.D/RG.pdf").exists())

    def test_selection_is_respected(self):
        plan = self.plan()
        app.execute(plan, plan.moves[:1], [], self.journal)
        self.assertTrue((self.root / "00 - A.C.D/RG.pdf").exists())
        self.assertTrue((self.root / plan.moves[0].destination).exists())
        self.assertFalse((self.root / "05 - DOCUMENTOS SÓCIOS").exists())

    def test_empty_folders(self):
        plan = self.plan("PROCURADORIA\n└── Nova/\n    └── Vazia/")
        log = self.run_plan(plan)
        self.assertTrue((self.root / "Nova/Vazia").is_dir())
        self.assertEqual(app.undo(self.root, self.journal, log), 0)
        self.assertTrue((self.root / "Nova/Vazia").is_dir())

    def test_undo_conflict_preflights_every_file(self):
        log = self.run_plan()
        self.put("00 - A.C.D/CNPJ.pdf", b"outro arquivo")
        with self.assertRaises(app.SafetyError):
            app.undo(self.root, self.journal, log)
        self.assertTrue((self.root / "05 - DOCUMENTOS SÓCIOS/RG.pdf").exists())
        self.assertEqual((self.root / "00 - A.C.D/CNPJ.pdf").read_bytes(), b"outro arquivo")

    def test_modified_or_missing_file_blocks_undo(self):
        log = self.run_plan()
        p = self.root / "05 - DOCUMENTOS SÓCIOS/RG.pdf"
        p.write_bytes(b"alterado")
        with self.assertRaises(app.SafetyError):
            app.undo(self.root, self.journal, log)
        p.unlink()  # Apenas arquivo fictício de teste.
        with self.assertRaises(app.SafetyError):
            app.undo(self.root, self.journal, log)
        self.assertTrue((self.root / "04 - DOCUMENTOS EMPRESARIAIS/CNPJ.pdf").exists())

    def test_partial_execution_is_recoverable(self):
        real = app.rename_no_replace
        count = 0

        def injected(src, dst):
            nonlocal count
            count += 1
            if count == 2:
                raise PermissionError("bloqueio fictício")
            real(src, dst)

        with patch.object(app, "rename_no_replace", side_effect=injected), self.assertRaises(app.SafetyError):
            self.run_plan()
        path, data, todo = app.preview_undo(self.root, self.journal)
        self.assertEqual(data["status"], "partial")
        self.assertEqual(len(todo), 1)
        app.undo(self.root, self.journal, path)
        self.assertTrue((self.root / "00 - A.C.D/CNPJ.pdf").exists())
        self.assertTrue((self.root / "00 - A.C.D/RG.pdf").exists())

    def test_interrupted_log_after_rename_is_recoverable(self):
        plan = self.plan()
        real_save = self.journal.save

        def simulated_crash(path, data):
            if any(m["state"] == "moved" for m in data["moves"]):
                raise SystemExit("simulação de interrupção abrupta")
            real_save(path, data)

        with patch.object(self.journal, "save", side_effect=simulated_crash), self.assertRaises(SystemExit):
            self.run_plan(plan)
        path, data, todo = app.preview_undo(self.root, app.Journal(self.journal.folder))
        self.assertEqual(data["status"], "running")
        self.assertEqual(len(todo), 1)
        app.undo(self.root, self.journal, path)
        self.assertTrue((self.root / "00 - A.C.D/CNPJ.pdf").exists())

    def test_windows_rename_never_replaces(self):
        src, dst = self.put("a.txt", b"A"), self.put("b.txt", b"B")
        with self.assertRaises(OSError):
            app.rename_no_replace(src, dst)
        self.assertEqual(dst.read_bytes(), b"B")
        self.assertTrue(src.exists())

    def test_destination_occupied_at_rename_is_preserved(self):
        real = app.rename_no_replace

        def occupy(src, dst):
            dst.write_bytes(b"arquivo concorrente ficticio")
            real(src, dst)

        with patch.object(app, "rename_no_replace", side_effect=occupy), self.assertRaises(app.SafetyError):
            self.run_plan()
        self.assertTrue((self.root / "00 - A.C.D/CNPJ.pdf").exists())
        self.assertEqual((self.root / "04 - DOCUMENTOS EMPRESARIAIS/CNPJ.pdf").read_bytes(), b"arquivo concorrente ficticio")

    def test_second_instance_is_locked(self):
        with self.journal.lock(), self.assertRaises(app.SafetyError):
            with app.Journal(self.journal.folder).lock():
                self.fail("O segundo bloqueio não deveria ser aceito")

    def test_junction_is_blocked(self):
        import subprocess
        external = self.base / "OUTRO CLIENTE"
        external.mkdir()
        (external / "real_ficticio.txt").write_bytes(b"nao tocar")
        link = self.root / "atalho"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(external)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with self.assertRaises(app.SafetyError):
            app.scan(self.root)
        with self.assertRaises(app.SafetyError):
            app.inside(self.root, "atalho/real_ficticio.txt")
        self.assertEqual((external / "real_ficticio.txt").read_bytes(), b"nao tocar")

    def test_tampered_log_cannot_escape_root(self):
        log = self.run_plan()
        data = json.loads(log.read_text(encoding="utf-8"))
        data["moves"][0]["source"] = "../OUTRO CLIENTE/documento.pdf"
        self.journal.save(log, data)
        with self.assertRaises(app.SafetyError):
            app.undo(self.root, self.journal, log)

    def test_root_requires_procuradoria(self):
        with self.assertRaises(app.SafetyError):
            app.analyze(self.base, self.tree)

    def test_file_folder_collision(self):
        self.put("Bloqueio")
        with self.assertRaises(app.SafetyError):
            self.plan("PROCURADORIA\n└── Bloqueio/\n    └── CNPJ.pdf")

    def test_empty_selection_is_blocked(self):
        with self.assertRaises(app.SafetyError):
            app.execute(self.plan(), [], [], self.journal)

    def test_two_executions_undo_latest_only(self):
        p = self.plan()
        first = app.execute(p, p.moves[:1], [], self.journal)
        p2 = self.plan()
        second = app.execute(p2, p2.moves, [], self.journal)
        self.assertNotEqual(first, second)
        with self.assertRaises(app.SafetyError):
            app.undo(self.root, self.journal, first)
        app.undo(self.root, self.journal, second)
        self.assertTrue((self.root / "04 - DOCUMENTOS EMPRESARIAIS/CNPJ.pdf").exists())
        self.assertTrue((self.root / "00 - A.C.D/RG.pdf").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
