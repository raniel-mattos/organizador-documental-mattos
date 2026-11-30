"""Aceitação 2.0: somente fixtures descartáveis, nunca o acervo de clientes."""
import csv
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mattos_core as c


class MattosTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="MATTOS_2_FIXTURE_")
        def cleanup():
            target = c.native(self.temp.name)
            expected_parent = c.native(tempfile.gettempdir())
            if target.parent != expected_parent or not target.name.startswith("MATTOS_2_FIXTURE_"):
                raise AssertionError("Limpeza fora da fixture de teste bloqueada")
            if target.exists():
                shutil.rmtree(target)
            self.temp.cleanup()
        self.addCleanup(cleanup)
        self.base = c.native(self.temp.name)
        self.catalog, self.sample = c.make_demo(self.base / "demo")
        self.root = self.catalog.get("alfa").root
        self.journal = c.Journal(self.base / "logs")

    def put(self, rel, content=b"ficticio", sid="alfa"):
        p, _ = self.catalog.path(sid, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        return p

    def move(self, source="00 - A.C.D/CNPJ.txt", destination="Destino/CNPJ.txt", **kwargs):
        return {"kind": "move", "scope": "alfa", "source": source, "destination": destination, **kwargs}

    def execute(self, requests=None, transfers=False):
        plan = c.simulate(self.catalog, self.sample if requests is None else requests)
        ids = [o["id"] for o in plan["operations"] if o["scope"] != o["target_scope"]] if transfers else []
        return c.execute(self.catalog, plan, plan["approval"], self.journal, ids)

    def undo(self, path):
        _, record, _ = c.preview_undo(self.catalog, self.journal, path)
        return c.undo(self.catalog, self.journal, path, c.digest(record))

    def test_inventory_global_full_paths_unicode_hashes_and_diagnostics(self):
        report = c.inventory(self.catalog, hashes=True)
        self.assertEqual(report["errors"], [])
        self.assertEqual(len([r for r in report["rows"] if r["type"] == "file"]), 5)
        self.assertTrue(all(os.path.isabs(r["path"]) and not r["path"].startswith("\\\\?\\") for r in report["rows"]))
        self.assertTrue(any("[01] #ação;" in r["name"] for r in report["rows"]))
        self.assertTrue(any(p["category"] == "Duplicidade SHA-256" for p in c.diagnose(report)))
        rows, errors = c.search(report, "cnpj", field="name", extension="txt")
        self.assertEqual(len(rows), 2)
        self.assertFalse(errors)

    def test_content_search_limit_utf16_and_unsupported_reports(self):
        self.put("texto.txt", "Olá Mattos ação".encode("utf-16"))
        self.put("arquivo.pdf", b"pdf ficticio")
        report = c.inventory(self.catalog)
        matches, errors = c.search(report, "mattos", content=True)
        self.assertEqual(len(matches), 1)
        self.assertEqual(len(errors), 1)
        _, errors = c.search(report, "x", content=True, max_bytes=2)
        self.assertGreater(len(errors), 2)

    def test_simulation_no_writes_and_explicit_approval(self):
        before = c.inventory(self.catalog, hashes=True)
        plan = c.simulate(self.catalog, self.sample)
        self.assertEqual(before["rows"], c.inventory(self.catalog, hashes=True)["rows"])
        self.assertFalse(self.journal.folder.exists())
        with self.assertRaises(c.SafetyError):
            c.execute(self.catalog, plan, "", self.journal)
        plan["operations"][0]["destination"] = "alterado"
        with self.assertRaises(c.SafetyError):
            c.execute(self.catalog, plan, plan["approval"], self.journal)

    def test_whole_process_move_and_restart_undo(self):
        before = c.snapshot(self.root / "00 - A.C.D" / "SEDUR")
        path = self.execute()
        self.assertEqual(before, c.snapshot(self.root / "01 - ALVARÁS" / "SEDUR"))
        self.assertFalse((self.root / "00 - A.C.D" / "SEDUR").exists())
        self.journal = c.Journal(self.journal.folder)
        self.assertEqual(self.undo(path), 4)
        self.assertEqual(before, c.snapshot(self.root / "00 - A.C.D" / "SEDUR"))
        self.assertFalse((self.root / "01 - ALVARÁS").exists())
        self.assertEqual(self.journal.records()[0][1]["status"], "undone")

    def test_special_names_absolute_paths_and_rename_file_folder(self):
        src = self.root / "00 - A.C.D" / "Scan [01] #ação;.txt"
        req = self.move(c.full(src), "00 - A.C.D/Renomeado [ação] #1;.txt")
        path = self.execute([req])
        self.assertTrue((self.root / "00 - A.C.D/Renomeado [ação] #1;.txt").exists())
        self.undo(path)
        reqs = c.rename_requests(self.catalog, [("alfa", "00 - A.C.D/SEDUR")], prefix="01 - ")
        path = self.execute(reqs)
        self.assertTrue((self.root / "00 - A.C.D/01 - SEDUR/Requerimento.txt").exists())
        self.undo(path)

    def test_rename_rule_preserves_extension(self):
        reqs = c.rename_requests(self.catalog, [("alfa", "00 - A.C.D/CNPJ.txt")], find="CNPJ", replace="Cartão", prefix="2026 - ", suffix=" (atual)")
        self.assertEqual(reqs[0]["destination"], "00 - A.C.D/2026 - Cartão (atual).txt")
        path = self.execute(reqs)
        self.undo(path)

    def test_structure_multiple_clients_and_full_undo(self):
        requests = c.structure_requests(["alfa", "beta"])
        path = self.execute(requests)
        self.assertTrue((self.catalog.get("beta").root / "03 - CND/FEDERAL").is_dir())
        self.undo(path)
        self.assertEqual(list(self.catalog.get("beta").root.iterdir()), [])
        self.assertTrue((self.root / c.ACD / "CNPJ.txt").is_file())

    def test_cleanup_only_empty_subfolders_preserves_root(self):
        (self.root / "Outra vazia").mkdir()
        requests = c.cleanup_requests(self.catalog, ["alfa"])
        self.assertEqual(len(requests), 2)
        path = self.execute(requests)
        self.assertFalse((self.root / c.ACD / "Vazias").exists())
        self.assertTrue((self.root / c.ACD).is_dir())
        self.assertTrue((self.root / "Outra vazia").is_dir())
        self.assertTrue((self.root / c.ACD / "SEDUR/Requerimento.txt").exists())
        self.undo(path)
        self.assertTrue((self.root / c.ACD / "Vazias/Interna").is_dir())

    def test_cleanup_root_nonempty_and_other_folder_blocked(self):
        for rel in (c.ACD, "Outra", c.ACD + "/SEDUR"):
            if rel == "Outra":
                (self.root / rel).mkdir()
            with self.subTest(rel=rel), self.assertRaises(c.SafetyError):
                c.simulate(self.catalog, [{"kind": "rmdir", "scope": "alfa", "source": rel}])

    def test_cleanup_stale_new_file_blocks_all(self):
        requests = c.cleanup_requests(self.catalog, ["alfa"])
        plan = c.simulate(self.catalog, requests)
        self.put(c.ACD + "/Vazias/Interna/novo.txt")
        with self.assertRaises(c.SafetyError):
            c.execute(self.catalog, plan, plan["approval"], self.journal)
        self.assertTrue((self.root / c.ACD / "Vazias/Interna/novo.txt").is_file())

    def test_transfer_requires_each_explicit_authorization(self):
        for target in ("beta", "fiscal"):
            req = [self.move(destination="Recebidos/CNPJ.txt", target_scope=target)]
            plan = c.simulate(self.catalog, req)
            with self.assertRaises(c.SafetyError):
                c.execute(self.catalog, plan, plan["approval"], self.journal)
            ids = [o["id"] for o in plan["operations"] if o["scope"] != o["target_scope"]]
            path = c.execute(self.catalog, plan, plan["approval"], self.journal, ids)
            self.assertTrue((self.catalog.get(target).root / "Recebidos/CNPJ.txt").exists())
            self.undo(path)

    def test_transfer_does_not_trust_nonmove_target_scope(self):
        with self.assertRaises(c.SafetyError):
            c.simulate(self.catalog, [{"kind": "mkdir", "scope": "alfa", "target_scope": "beta", "destination": "x"}])

    def test_no_overwrite_preflights_entire_batch(self):
        self.put("Destino/CNPJ.txt", b"preservar")
        with self.assertRaises(c.SafetyError):
            self.execute([self.move(), self.move("00 - A.C.D/SEDUR", "SEDUR")])
        self.assertTrue((self.root / c.ACD / "SEDUR").is_dir())
        self.assertEqual((self.root / "Destino/CNPJ.txt").read_bytes(), b"preservar")
        self.assertFalse(list(self.journal.folder.glob("*.json")))

    def test_changed_file_same_size_same_mtime_hash_blocks(self):
        plan = c.simulate(self.catalog, [self.move()])
        p = self.root / c.ACD / "CNPJ.txt"
        st = p.stat()
        p.write_bytes(b"X" * st.st_size)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        with self.assertRaises(c.SafetyError):
            c.execute(self.catalog, plan, plan["approval"], self.journal)
        self.assertFalse((self.root / "Destino").exists())

    def test_changed_descendant_blocks_whole_folder(self):
        req = [self.move("00 - A.C.D/SEDUR", "SEDUR")]
        plan = c.simulate(self.catalog, req)
        self.put("00 - A.C.D/SEDUR/novo.txt")
        with self.assertRaises(c.SafetyError):
            c.execute(self.catalog, plan, plan["approval"], self.journal)

    def test_changed_parent_directory_blocks_execution(self):
        (self.root / "Destino").mkdir()
        plan = c.simulate(self.catalog, [self.move()])
        (self.root / "Destino").rename(self.root / "Antiga")
        (self.root / "Destino").mkdir()
        with self.assertRaises(c.SafetyError):
            c.execute(self.catalog, plan, plan["approval"], self.journal)

    def test_root_replacement_blocks_approved_structure(self):
        plan = c.simulate(self.catalog, c.structure_requests(["beta"]))
        root = self.catalog.get("beta").root
        root.rename(root.with_name("Antiga"))
        root.mkdir()
        with self.assertRaises(c.SafetyError):
            c.execute(self.catalog, plan, plan["approval"], self.journal)

    def test_path_escape_windows_reserved_and_scope_boundaries(self):
        for rel in ("../fora.txt", "a/../../fora", "a//x", "CON.txt", "x:stream", "a\\..\\x", "x. ", "x/", c.full(self.base / "fora.txt")):
            with self.subTest(rel=rel), self.assertRaises(c.SafetyError):
                c.simulate(self.catalog, [self.move(destination=rel)])
        with self.assertRaises(c.SafetyError):
            self.catalog.add(c.Scope("nested", "cliente", "setor", c.full(self.root / c.ACD)))

    def test_move_overlaps_and_cycles_blocked(self):
        variants = [
            [self.move("00 - A.C.D/SEDUR", "SEDUR"), self.move("00 - A.C.D/SEDUR/Anexo.txt", "Anexo.txt")],
            [self.move(destination="00 - A.C.D/SEDUR/CNPJ.txt"), self.move("00 - A.C.D/SEDUR", "SEDUR")],
            [self.move("00 - A.C.D/SEDUR", "00 - A.C.D/SEDUR/sub")],
            [self.move(destination="Destino/x"), self.move("00 - A.C.D/SEDUR", "Destino")],
            [self.move(destination="x"), {"kind": "mkdir", "scope": "alfa", "destination": "x/y"}],
        ]
        for requests in variants:
            with self.subTest(requests=requests), self.assertRaises(c.SafetyError):
                c.simulate(self.catalog, requests)

    def test_duplicate_sources_destinations_and_case_only_blocked(self):
        for requests in ([self.move(), self.move()],
                         [self.move(destination="d/x.txt"), self.move("00 - A.C.D/Cópia CNPJ.txt", "d/X.TXT")],
                         [self.move(destination="00 - A.C.D/cnpj.TXT")]):
            with self.subTest(requests=requests), self.assertRaises(c.SafetyError):
                c.simulate(self.catalog, requests)

    def test_rollback_automatic_on_second_move_failure(self):
        original = c.inventory(self.catalog, hashes=True)
        actual = c.legacy.rename_no_replace
        count = 0
        def fail_second(src, dst):
            nonlocal count
            count += 1
            if count == 2:
                raise PermissionError("bloqueio fictício")
            return actual(src, dst)
        with patch.object(c.legacy, "rename_no_replace", side_effect=fail_second), self.assertRaises(c.SafetyError):
            self.execute()
        self.assertEqual(self.journal.records()[0][1]["status"], "rolled_back")
        self.assertFalse((self.root / "01 - ALVARÁS").exists())
        self.assertEqual(c.compare(original, c.inventory(self.catalog, hashes=True))["added"], [])
        for row in original["rows"]:
            if row["type"] == "file":
                self.assertEqual(c.file_identity(c.native(row["path"]))[-1], row["sha256"])

    def test_competing_destination_preserved_and_prior_move_rolled_back(self):
        actual = c.legacy.rename_no_replace
        count = 0
        def occupy(src, dst):
            nonlocal count
            count += 1
            if count == 2:
                dst.mkdir()
                (dst / "concorrente.txt").write_bytes(b"preservar")
            return actual(src, dst)
        with patch.object(c.legacy, "rename_no_replace", side_effect=occupy), self.assertRaises(c.SafetyError):
            self.execute()
        self.assertTrue((self.root / c.ACD / "CNPJ.txt").exists())
        self.assertEqual((self.root / "01 - ALVARÁS/SEDUR/concorrente.txt").read_bytes(), b"preservar")
        self.assertEqual(self.journal.records()[0][1]["status"], "recovery_required")

    def test_crash_after_rename_before_log_save_recovers_after_restart(self):
        actual = self.journal.save
        def crash(path, record):
            if any(op["kind"] == "move" and step["state"] == "done"
                   for op, step in zip(record["plan"]["operations"], record["steps"])):
                raise SystemExit("queda fictícia")
            actual(path, record)
        with patch.object(self.journal, "save", side_effect=crash), self.assertRaises(SystemExit):
            self.execute()
        self.journal = c.Journal(self.journal.folder)
        path, record = self.journal.records()[0]
        self.assertEqual(record["status"], "running")
        with self.assertRaises(c.SafetyError):
            self.execute([self.move("00 - A.C.D/SEDUR", "SEDUR")])
        self.undo(path)
        self.assertTrue((self.root / c.ACD / "CNPJ.txt").exists())
        self.assertFalse((self.root / "04 - DOCUMENTOS EMPRESARIAIS").exists())

    def test_undo_conflict_checks_all_before_first_reverse(self):
        path = self.execute()
        self.put("00 - A.C.D/CNPJ.txt", b"concorrente")
        with self.assertRaises(c.SafetyError):
            self.undo(path)
        self.assertTrue((self.root / "01 - ALVARÁS/SEDUR").exists())
        self.assertEqual((self.root / c.ACD / "CNPJ.txt").read_bytes(), b"concorrente")

    def test_undo_changed_process_and_external_content_blocked(self):
        path = self.execute()
        self.put("01 - ALVARÁS/SEDUR/Anexo.txt", b"modificado")
        with self.assertRaises(c.SafetyError):
            self.undo(path)
        self.assertTrue((self.root / "04 - DOCUMENTOS EMPRESARIAIS/CNPJ.txt").exists())

    def test_undo_external_content_in_created_folder_blocks(self):
        path = self.execute()
        self.put("04 - DOCUMENTOS EMPRESARIAIS/externo.txt")
        with self.assertRaises(c.SafetyError):
            self.undo(path)
        self.assertTrue((self.root / "01 - ALVARÁS/SEDUR").exists())

    def test_undo_rejects_stale_record_preview_and_replay(self):
        path = self.execute()
        _, record, _ = c.preview_undo(self.catalog, self.journal, path)
        changed = json.loads(path.read_text(encoding="utf-8"))
        changed["note"] = "conferido"
        self.journal.save(path, changed)
        with self.assertRaises(c.SafetyError):
            c.undo(self.catalog, self.journal, path, c.digest(record))
        self.undo(path)
        with self.assertRaises(c.SafetyError):
            self.undo(path)

    def test_undo_latest_restriction_and_independent_scopes(self):
        first = self.execute([self.move()])
        second = self.execute([self.move("00 - A.C.D/SEDUR", "SEDUR")])
        with self.assertRaises(c.SafetyError):
            self.undo(first)
        other = self.execute([{"kind": "mkdir", "scope": "beta", "destination": "X"}])
        self.undo(second)
        self.undo(first)
        self.undo(other)

    def test_journal_lock(self):
        with self.journal.lock(), self.assertRaises(c.SafetyError):
            with c.Journal(self.journal.folder).lock():
                self.fail("Segundo lock adquirido indevidamente")

    def test_junction_blocked_without_scanning_target(self):
        external = self.base / "EXTERNO FICTICIO"
        external.mkdir()
        (external / "intocado.txt").write_bytes(b"preservar")
        link = self.root / "atalho"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", c.full(link), c.full(external)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = c.inventory(self.catalog)
        self.assertEqual(len(report["errors"]), 1)
        self.assertFalse(any("intocado" in row["path"] for row in report["rows"]))
        with self.assertRaises(c.SafetyError):
            c.simulate(self.catalog, [self.move(destination="atalho/x.txt")])
        self.assertEqual((external / "intocado.txt").read_bytes(), b"preservar")

    def test_long_windows_paths_move_hash_and_undo(self):
        rel = "/".join(["Pasta longa ação [#] " + str(i) + "x" * 30 for i in range(7)]) + "/Documento [ação] #1;.txt"
        p = self.put(rel, b"caminho longo ficticio")
        self.assertGreater(len(c.full(p)), 400)
        path = self.execute([self.move(source=rel, destination="Destino/Documento [ação] #1;.txt")])
        self.assertFalse(p.exists())
        self.undo(path)
        self.assertEqual(p.read_bytes(), b"caminho longo ficticio")

    def test_csv_json_import_export_and_formula_neutralization(self):
        text = 'kind;scope;source;destination\nmove;alfa;"00 - A.C.D/Scan [01] #ação;.txt";"Destino/a;.txt"\n'
        requests = c.load_batch(text)
        plan = c.simulate(self.catalog, requests)
        self.assertTrue(plan["operations"])
        self.assertEqual(c.load_batch(json.dumps({"operations": self.sample})), self.sample)
        p = self.base / "relatorio.csv"
        c.export_rows(p, [{"nome": "=2+2", "path": "C:\\ação;nome.txt"}])
        row = list(csv.DictReader(io.StringIO(p.read_text(encoding="utf-8-sig")), delimiter=";"))[0]
        self.assertEqual(row["nome"], "'=2+2")
        self.assertEqual(row["path"], "C:\\ação;nome.txt")

    def test_cascade_reuses_v11_and_ambiguous_names_block(self):
        tree = "PROCURADORIA\n└── Destino/\n    └── CNPJ.txt"
        requests = c.cascade_requests(self.catalog, "alfa", tree)
        path = self.execute(requests)
        self.undo(path)
        self.put("outra/CNPJ.txt")
        with self.assertRaises(c.SafetyError):
            c.cascade_requests(self.catalog, "alfa", tree)

    def test_audit_reports_changes_and_does_not_mutate(self):
        before = c.inventory(self.catalog, hashes=True)
        self.put("novo.txt", b"novo")
        self.put("00 - A.C.D/CNPJ.txt", b"alterado")
        after = c.inventory(self.catalog, hashes=True)
        result = c.compare(before, after)
        self.assertEqual(len(result["added"]), 1)
        self.assertFalse(result["removed"])
        self.assertTrue(any(x["after"]["name"] == "CNPJ.txt" for x in result["changed"]))

    def test_cloud_tags_only_allow_nonredirecting_cloud_reparse(self):
        class FakePath:
            def __init__(self, tag):
                self.tag = tag
            def lstat(self):
                from types import SimpleNamespace
                return SimpleNamespace(st_mode=0o100644, st_file_attributes=0x400, st_reparse_tag=self.tag)
        self.assertFalse(c.link_blocked(FakePath(0x9000001A)))
        self.assertFalse(c.link_blocked(FakePath(0x9000F01A)))
        self.assertTrue(c.link_blocked(FakePath(0xA0000003)))
        self.assertTrue(c.link_blocked(FakePath(0xA000000C)))

    def test_cleanup_interrupted_between_sibling_removals_recovers(self):
        (self.root / c.ACD / "Vazias/Segunda").mkdir()
        requests = c.cleanup_requests(self.catalog, ["alfa"])
        actual = self.journal.save
        def crash(path, record):
            if sum(step["state"] == "done" for step in record["steps"]) == 1:
                raise SystemExit("queda após uma subpasta removida")
            actual(path, record)
        with patch.object(self.journal, "save", side_effect=crash), self.assertRaises(SystemExit):
            self.execute(requests)
        path, record = self.journal.records()[0]
        self.assertEqual(record["status"], "running")
        self.undo(path)
        self.assertTrue((self.root / c.ACD / "Vazias/Interna").is_dir())
        self.assertTrue((self.root / c.ACD / "Vazias/Segunda").is_dir())

    def test_copy_tree_preserves_names_and_rejects_incomplete_inventory(self):
        report = c.inventory(self.catalog)
        tree = c.tree_text(self.catalog, report, "alfa")
        self.assertTrue(tree.startswith("PROCURADORIA\n"))
        self.assertIn("Scan [01] #ação;.txt", tree)
        report["errors"].append({"scope": "alfa", "path": "x", "error": "negado"})
        with self.assertRaises(c.SafetyError):
            c.tree_text(self.catalog, report, "alfa")


if __name__ == "__main__":
    unittest.main(verbosity=2)
