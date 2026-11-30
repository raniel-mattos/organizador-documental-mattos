"""Aceitação da base 2.2, exclusivamente em diretórios temporários sintéticos."""
import hashlib
import json
import os
import tempfile
import subprocess
import sys
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

import mattos_core as c
from odm.indexer import Indexer
from odm.storage import Store
from odm.worker import CancelToken


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ODM_INDICE_FIXTURE_")
        def cleanup():
            target = c.native(self.temp.name)
            if target.parent != c.native(tempfile.gettempdir()) or not target.name.startswith("ODM_INDICE_FIXTURE_"):
                raise AssertionError("Limpeza fora da fixture bloqueada.")
            if target.exists():
                shutil.rmtree(target)
            self.temp.cleanup()
        self.addCleanup(cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "cliente_ficticio"
        self.root.mkdir()
        self.catalog = c.Catalog([c.Scope("teste", "CLIENTE FICTÍCIO", "SETOR", str(self.root))])
        self.store = Store(self.base / "estado" / "catalogo.sqlite3")
        self.indexer = Indexer(self.store, batch_size=17, workers=2)

    def put(self, name, content=b"documento ficticio"):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        return p

    def test_scan_reopen_pagination_unicode_literal_search_and_streaming_export(self):
        for n in range(73):
            self.put(f"Pasta ação/Documento_{n:03}.txt", str(n).encode())
        self.put("100%_ação.txt")
        result = self.indexer.scan(self.catalog)
        self.assertEqual(result["status"], "complete")
        store = Store(self.store.path)
        rows = store.rows()
        self.assertEqual(len(rows), 75)
        ids, after = [], 0
        while True:
            page = rows.page(after=after, limit=13)
            if not page:
                break
            ids.extend(r["entry_id"] for r in page)
            after = page[-1]["entry_id"]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), len(rows))
        self.assertEqual(len(store.rows(query="AÇÃO", field="name")), 2)
        self.assertEqual(len(store.rows(query="100%_", field="name")), 1)
        self.assertEqual(len(store.rows(query="' OR 1=1 --")), 0)
        target = self.base / "inventario.json"
        store.export_json(target)
        report = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(len(report["rows"]), len(rows))
        self.assertEqual(report["errors"], [])

    def test_incremental_hash_cache_and_same_size_timestamp_change(self):
        p = self.put("um.txt", b"aaaa")
        self.put("dois.txt", b"aaaa")
        self.put("unico.txt", b"conteudo com tamanho unico")
        first = self.indexer.scan(self.catalog, hash_mode="selective")
        self.assertEqual(first["files_hashed"], 2)
        self.assertEqual(sum(bool(r["sha256"]) for r in self.store.rows()), 2)
        second = self.indexer.scan(self.catalog, hash_mode="selective")
        self.assertEqual(second["files_hashed"], 0)
        self.assertEqual(second["cache_hits"], 2)
        before = p.stat()
        p.write_bytes(b"bbbb")
        os.utime(p, ns=(before.st_atime_ns, before.st_mtime_ns))
        third = self.indexer.scan(self.catalog, hash_mode="selective")
        self.assertEqual(third["files_hashed"], 1)
        row = next(r for r in self.store.rows() if r["name"] == "um.txt")
        self.assertEqual(row["sha256"], hashlib.sha256(b"bbbb").hexdigest())

    def test_cancel_checkpoint_resume_and_prune_only_after_complete(self):
        for n in range(100):
            self.put(f"pasta/{n}.txt")
        self.indexer.scan(self.catalog)
        self.put("adicionado.txt")
        (self.root / "pasta/0.txt").unlink()
        token = CancelToken()
        def progress(info):
            if info["processed"] >= 17:
                token.cancel()
        paused = self.indexer.scan(self.catalog, cancel=token, progress=progress)
        self.assertEqual(paused["status"], "paused")
        self.assertTrue(any(r["relative"] == "pasta/0.txt" for r in self.store.rows()))
        resumed = Indexer(Store(self.store.path), batch_size=17).scan(self.catalog)
        self.assertEqual(resumed["status"], "complete")
        names = [r["relative"] for r in self.store.rows()]
        self.assertNotIn("pasta/0.txt", names)
        self.assertIn("adicionado.txt", names)
        self.assertEqual(len(names), len(set(names)))

    def test_crash_checkpoint_resume(self):
        for n in range(60):
            self.put(f"{n}.txt")
        def crash(info):
            if info["processed"] >= 17:
                raise KeyboardInterrupt("queda sintética")
        with self.assertRaises(KeyboardInterrupt):
            self.indexer.scan(self.catalog, progress=crash)
        result = Indexer(Store(self.store.path)).scan(self.catalog)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(len(self.store.rows()), 60)

    def test_offline_or_inaccessible_folder_never_removes_old_entries(self):
        self.put("subpasta/preservado.txt")
        self.indexer.scan(self.catalog)
        original = os.scandir
        def denied(path):
            if Path(path).name == "subpasta":
                raise PermissionError("permissão negada sintética")
            return original(path)
        with patch("odm.connectors.os.scandir", side_effect=denied):
            result = self.indexer.scan(self.catalog)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(self.store.rows()), 2)
        self.assertTrue(self.store.errors())
        self.root.rename(self.base / "temporariamente_offline")
        result = self.indexer.scan(self.catalog)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(self.store.rows()), 2)

    def test_reusing_identifier_for_another_client_is_blocked(self):
        self.put("cliente_original.txt")
        self.indexer.scan(self.catalog)
        other = c.Catalog([c.Scope("teste", "OUTRO CLIENTE FICTÍCIO", "SETOR", str(self.root))])
        with self.assertRaises(c.SafetyError):
            self.indexer.scan(other)
        self.assertEqual(next(iter(self.store.rows()))["client"], "CLIENTE FICTÍCIO")

    def test_change_after_inventory_blocks_duplicate_confirmation(self):
        self.put("um.txt", b"aaaa")
        p = self.put("copia.txt", b"aaaa")
        self.indexer.scan(self.catalog, hash_mode="all")
        p.write_bytes(b"bbbb")
        with self.assertRaises(c.SafetyError):
            self.indexer.verify_duplicates(self.catalog)
        self.assertEqual(len(self.store.rows(duplicates=True)), 0)

    def test_exact_duplicates_compare_bytes_even_if_hash_collides(self):
        self.put("um.txt", b"aaaa")
        self.put("copia.txt", b"aaaa")
        self.put("colisao.txt", b"bbbb")
        self.indexer.scan(self.catalog, hash_mode="all")
        with self.store.connect() as db:
            db.execute("UPDATE entries SET sha256=? WHERE type='file'", ("0" * 64,))
        result = self.indexer.verify_duplicates(self.catalog)
        self.assertEqual(result["groups"], 1)
        rows = list(self.store.rows(duplicates=True))
        self.assertEqual({r["name"] for r in rows}, {"um.txt", "copia.txt"})
        self.assertEqual((self.root / "colisao.txt").read_bytes(), b"bbbb")

    def test_changed_file_invalidates_duplicate_confirmation(self):
        self.put("um.txt", b"aaaa")
        p = self.put("copia.txt", b"aaaa")
        self.indexer.scan(self.catalog, hash_mode="all")
        self.assertEqual(self.indexer.verify_duplicates(self.catalog)["groups"], 1)
        p.write_bytes(b"bbbb")
        self.indexer.scan(self.catalog)
        self.assertEqual(len(self.store.rows(duplicates=True)), 0)

    def test_explicit_scope_boundaries_and_no_cross_client_duplicate_group(self):
        other = self.base / "outro_cliente"
        other.mkdir()
        (other / "igual.txt").write_bytes(b"aaaa")
        self.put("igual.txt", b"aaaa")
        self.catalog.add(c.Scope("outro", "OUTRO CLIENTE FICTÍCIO", "SETOR", str(other)))
        self.indexer.scan(self.catalog, hash_mode="all")
        self.assertEqual(len(self.store.rows(scope_ids=["teste"])), 1)
        self.assertEqual(self.indexer.verify_duplicates(self.catalog)["groups"], 0)
        self.assertEqual(len(self.store.rows(scope_ids=[])), 0)

    def test_database_inside_scope_is_blocked_without_writing(self):
        store = Store(self.root / "estado" / "indice.sqlite3")
        with self.assertRaises(c.SafetyError):
            Indexer(store).scan(self.catalog)
        self.assertFalse(store.path.parent.exists())

    def test_backup_and_schema_migration_guard(self):
        self.put("preservado.txt")
        self.indexer.scan(self.catalog)
        backup = self.base / "backup.sqlite3"
        self.store.backup(backup)
        self.assertEqual(len(Store(backup).rows()), 1)
        with self.store.connect() as db:
            db.execute("PRAGMA user_version=999")
        with self.assertRaises(c.SafetyError):
            self.indexer.scan(self.catalog)

    def test_writer_lock_and_bounded_page(self):
        self.put("ficticio.txt")
        self.indexer.scan(self.catalog)
        with self.store.writer_lock(), self.assertRaises(c.SafetyError):
            self.indexer.scan(self.catalog)
        with self.assertRaises(ValueError):
            self.store.rows().page(limit=10001)

    def test_protected_paths_reject_mutation_before_journal(self):
        self.put("sistema.txt")
        with patch.dict(os.environ, {"SystemRoot": str(self.root)}), self.assertRaises(c.SafetyError):
            c.simulate(self.catalog, [{"kind": "move", "scope": "teste", "source": "sistema.txt", "destination": "outro.txt"}])
        self.assertTrue((self.root / "sistema.txt").exists())

    def test_streaming_csv_keeps_extra_columns_and_neutralizes_formulas(self):
        import csv
        def data():
            for n in range(1200):
                yield {"nome": " =1+1", **({"coluna_tardia": "preservada"} if n == 1100 else {})}
        target = self.base / "relatorio.csv"
        c.export_rows(target, data())
        with target.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle, delimiter=";"))
        self.assertEqual(len(rows), 1200)
        self.assertEqual(rows[0]["nome"], "' =1+1")
        self.assertIn("preservada", rows[1100]["outros_campos"])

    def test_abrupt_process_exit_releases_lock_and_resumes_committed_batches(self):
        for n in range(70):
            self.put(f"{n:03}.txt", str(n).encode())
        program = """
import json,os,sys
import mattos_core as c
from odm.storage import Store
from odm.indexer import Indexer
catalog=c.Catalog([c.Scope(**json.loads(sys.argv[1]))])
def crash(info):
    if info['processed']>=17: os._exit(73)
Indexer(Store(sys.argv[2]),batch_size=17).scan(catalog,progress=crash)
"""
        result = subprocess.run([sys.executable, "-c", program,
            json.dumps(self.catalog.data()[0]), str(self.store.path)],
            cwd=Path(c.__file__).parent, capture_output=True)
        self.assertEqual(result.returncode, 73, result.stderr)
        self.assertEqual(self.indexer.scan(self.catalog)["status"], "complete")
        self.assertEqual(len(self.store.rows()), 70)
        self.assertTrue(all((self.root / f"{n:03}.txt").read_bytes() == str(n).encode() for n in range(70)))

    @unittest.skipUnless(os.name == "nt", "Junções exercitadas no Windows.")
    def test_junction_is_reported_and_never_traversed(self):
        external = self.base / "externo_ficticio"
        external.mkdir()
        (external / "fora.txt").write_bytes(b"nao percorrer")
        link = self.root / "atalho"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(external)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = self.indexer.scan(self.catalog)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(len(self.store.rows()), 0)
        self.assertTrue(any("atalho" in error["path"] for error in self.store.errors()))

    def test_long_path_unicode_is_indexed_and_hashed(self):
        path = c.native(self.root).joinpath(*(["Pasta ação " + "x" * 45] * 6), "Documento [#];.txt")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"caminho ficticio longo")
        self.assertGreater(len(c.full(path)), 400)
        result = self.indexer.scan(self.catalog, hash_mode="all")
        self.assertEqual(result["status"], "complete")
        row = next(r for r in self.store.rows() if r["type"] == "file")
        self.assertEqual(row["sha256"], hashlib.sha256(b"caminho ficticio longo").hexdigest())


if __name__ == "__main__":
    unittest.main(verbosity=2)
