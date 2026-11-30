"""Catálogo SQLite local e descartável; documentos e históricos v2 não são migrados."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager, closing
from itertools import islice
from pathlib import Path

import mattos_core as c
from .worker import file_lock

SCHEMA_VERSION = 1
PAGE_SIZE = 500
FIELDS = {"path", "name", "relative", "client", "sector"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS scopes(
 id TEXT PRIMARY KEY, client TEXT NOT NULL, sector TEXT NOT NULL, path TEXT NOT NULL,
 registered INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, scope TEXT NOT NULL, root_stamp TEXT NOT NULL, mode TEXT NOT NULL,
 state TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'scan', created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS jobs_scope ON jobs(scope,created);
CREATE TABLE IF NOT EXISTS directories(
 job TEXT NOT NULL, relative TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(job,relative));
CREATE TABLE IF NOT EXISTS entries(
 entry_id INTEGER PRIMARY KEY, scope TEXT NOT NULL REFERENCES scopes(id), relative TEXT NOT NULL,
 path TEXT NOT NULL, name TEXT NOT NULL, type TEXT NOT NULL, extension TEXT NOT NULL,
 size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, stamp TEXT NOT NULL,
 sha256 TEXT NOT NULL DEFAULT '', seen_job TEXT NOT NULL,
 UNIQUE(scope,relative));
CREATE INDEX IF NOT EXISTS entries_size ON entries(scope,type,size);
CREATE INDEX IF NOT EXISTS entries_hash ON entries(scope,sha256,size);
CREATE INDEX IF NOT EXISTS entries_seen ON entries(scope,seen_job);
CREATE TABLE IF NOT EXISTS problems(
 problem_id INTEGER PRIMARY KEY, job TEXT NOT NULL, scope TEXT NOT NULL, path TEXT NOT NULL, error TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS problems_job ON problems(job);
CREATE TABLE IF NOT EXISTS duplicate_reps(
 group_id INTEGER PRIMARY KEY, scope TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
 representative INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS reps_hash ON duplicate_reps(scope,size,sha256);
CREATE TABLE IF NOT EXISTS duplicate_members(
 entry_id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS members_group ON duplicate_members(group_id);
"""


class Store:
    def __init__(self, path):
        self.path = c.native(path)

    def validate_location(self, catalog):
        c.check_chain(self.path)
        if any(c.beneath(self.path, s.root) for s in catalog.scopes.values()):
            c.fail("Guarde o catálogo fora das pastas de documentos cadastradas.")
        if os.name == "nt":
            import ctypes
            if ctypes.windll.kernel32.GetDriveTypeW(str(self.path.anchor)) == 4:
                c.fail("O catálogo SQLite precisa ficar em disco local, fora de compartilhamentos de rede.")

    @contextmanager
    def writer_lock(self):
        with file_lock(self.path.with_suffix(self.path.suffix + ".lock")):
            yield

    @contextmanager
    def connect(self, readonly=False):
        # O prefixo Win32 \\?\ não é uma autoridade URI. Algumas versões de
        # SQLite recusam file://%3F/...; a URI usa o caminho legível absoluto.
        uri = Path(c.full(self.path)).as_uri() + ("?mode=ro" if readonly else "?mode=rw")
        db = sqlite3.connect(uri, uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        db.create_function("odm_casefold", 1, lambda s: str(s or "").casefold(), deterministic=True)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA cache_size=-8192")
        db.execute("PRAGMA temp_store=FILE")
        try:
            yield db
            if not readonly:
                db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def initialize(self, catalog):
        self.validate_location(catalog)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Criar somente o cache. Nunca abrir histórico legado como SQLite.
        with closing(sqlite3.connect(self.path)) as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            tables = db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
            if version not in (0, SCHEMA_VERSION) or (version == 0 and tables):
                c.fail("Versão de catálogo desconhecida. Preserve o arquivo e use um catálogo novo.")
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA synchronous=FULL")
            db.executescript(SCHEMA)
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            for scope in catalog.scopes.values():
                previous = db.execute("SELECT client,sector,path FROM scopes WHERE id=?", (scope.id,)).fetchone()
                if previous and tuple(previous) != (scope.client, scope.sector, scope.path):
                    c.fail("Um identificador do catálogo foi atribuído a outro cliente, setor ou caminho. "
                           "Cadastre o novo escopo com um identificador diferente; o catálogo anterior foi preservado.")
            db.execute("UPDATE scopes SET registered=0")
            db.executemany("""INSERT INTO scopes(id,client,sector,path,registered) VALUES(?,?,?,?,1)
                ON CONFLICT(id) DO UPDATE SET client=excluded.client,sector=excluded.sector,
                path=excluded.path,registered=1""", [(s.id, s.client, s.sector, s.path) for s in catalog.scopes.values()])

    def rows(self, scope_ids=None, query="", field="path", extension="", duplicates=False):
        return Rows(self, scope_ids, query, field, extension, duplicates)

    def errors(self, scope_ids=None, limit=500):
        if not self.path.exists():
            return []
        ids = None if scope_ids is None else list(scope_ids)
        clause, args = ("", []) if ids is None else (" AND p.scope IN (" + ",".join("?" for _ in ids) + ")", ids)
        with self.connect(readonly=True) as db:
            return [dict(r) for r in db.execute("""SELECT p.scope,p.path,p.error FROM problems p
                JOIN scopes s ON s.id=p.scope AND s.registered=1
                WHERE p.job=(SELECT id FROM jobs WHERE scope=p.scope ORDER BY created DESC LIMIT 1)""" + clause +
                " ORDER BY p.problem_id LIMIT ?", [*args, limit])]

    def summary(self, scope_ids=None):
        if not self.path.exists():
            return {"rows": 0, "files": 0, "directories": 0, "bytes": 0, "jobs": []}
        rows = self.rows(scope_ids)
        with self.connect(readonly=True) as db:
            info = dict(db.execute("SELECT count(*) AS rows,coalesce(sum(e.type='file'),0) AS files,"
                "coalesce(sum(e.type='dir'),0) AS directories,coalesce(sum(e.size),0) AS bytes " + rows.from_where,
                rows.args).fetchone())
            info["jobs"] = [dict(r) for r in db.execute("""SELECT j.* FROM jobs j JOIN scopes s ON s.id=j.scope
                WHERE s.registered=1 AND j.id=(SELECT id FROM jobs WHERE scope=j.scope ORDER BY created DESC LIMIT 1)""")
                if scope_ids is None or r["scope"] in scope_ids]
            info["errors"] = sum(db.execute("SELECT count(*) FROM problems WHERE job=?", (job["id"],)).fetchone()[0]
                                 for job in info["jobs"])
            return info

    def iter_errors(self, scope_ids=None):
        ids = None if scope_ids is None else list(scope_ids)
        after = 0
        while True:
            clause, args = ("", []) if ids is None else (" AND p.scope IN (" + ",".join("?" for _ in ids) + ")", ids)
            with self.connect(readonly=True) as db:
                page = list(db.execute("""SELECT p.problem_id,p.scope,p.path,p.error FROM problems p
                    JOIN scopes s ON s.id=p.scope AND s.registered=1
                    WHERE p.job=(SELECT id FROM jobs WHERE scope=p.scope ORDER BY created DESC LIMIT 1)""" + clause +
                    " AND p.problem_id>? ORDER BY p.problem_id LIMIT 500", [*args, after]))
            if not page:
                break
            for row in page:
                value = dict(row)
                value.pop("problem_id")
                yield value
            after = page[-1]["problem_id"]

    def backup(self, target):
        target = c.native(target)
        c.check_chain(target)
        # x impede sobrescrever até um backup preexistente.
        with target.open("xb"):
            pass
        with self.connect(readonly=True) as source, closing(sqlite3.connect(target)) as destination:
            source.backup(destination)

    def export_json(self, target, scope_ids=None):
        with self.writer_lock():
            self._export_json_locked(target, scope_ids)

    def _export_json_locked(self, target, scope_ids=None):
        """Exportação em fluxo; publica o arquivo só após o JSON completo e fsync."""
        target = c.native(target)
        c.check_chain(target)
        if c.pathkey(target) == c.pathkey(self.path):
            c.fail("O relatório não pode substituir o catálogo.")
        if target.parent == self.path.parent and target.name.casefold() in {
                "escopos.json", "pendencias.json", "conteudo.json", self.path.name.casefold() + ".lock"}:
            c.fail("O relatório não pode substituir um arquivo de configuração ou bloqueio.")
        with self.connect(readonly=True) as db:
            if any(c.beneath(target, row["path"]) for row in db.execute("SELECT path FROM scopes")):
                c.fail("Salve o relatório fora das pastas de documentos cadastradas.")
        temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as f:
                f.write('{"version":"' + c.VERSION + '","created":' + json.dumps(c.now()) + ',"rows":[')
                first = True
                for row in self.rows(scope_ids):
                    if not first:
                        f.write(",")
                    json.dump(row, f, ensure_ascii=False)
                    first = False
                f.write('],"errors":')
                f.write('[')
                for i, error in enumerate(self.iter_errors(scope_ids)):
                    if i:
                        f.write(',')
                    json.dump(error, f, ensure_ascii=False)
                f.write(']')
                f.write(',"summary":')
                json.dump(self.summary(scope_ids), f, ensure_ascii=False)
                f.write('}')
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()  # Apenas nosso arquivo temporário, nunca documentos.


class Rows:
    """Coleção em disco: paginação por chave e iteração em blocos, sem lista global."""
    def __init__(self, store, scope_ids, query, field, extension, duplicates):
        if field not in FIELDS:
            raise ValueError("Campo de busca inválido.")
        self.store, self.args = store, []
        self.from_where = "FROM entries e JOIN scopes s ON s.id=e.scope WHERE s.registered=1"
        if scope_ids is not None:
            ids = list(scope_ids)
            self.from_where += " AND e.scope IN (" + ",".join("?" for _ in ids) + ")"
            self.args.extend(ids)
        if query:
            column = "s." + field if field in {"client", "sector"} else "e." + field
            self.from_where += f" AND instr(odm_casefold({column}),?)>0"
            self.args.append(query.casefold())
        if extension:
            self.from_where += " AND e.extension=?"
            self.args.append("." + extension.lstrip(".").lower())
        if duplicates:
            self.from_where += " AND e.entry_id IN (SELECT entry_id FROM duplicate_members WHERE group_id IN "
            self.from_where += "(SELECT group_id FROM duplicate_members GROUP BY group_id HAVING count(*)>1))"
        self.select = "SELECT e.*,s.client,s.sector "
        if duplicates:
            self.select = "SELECT e.*,s.client,s.sector,(SELECT group_id FROM duplicate_members m WHERE m.entry_id=e.entry_id) AS duplicate_group "

    def __len__(self):
        if not self.store.path.exists():
            return 0
        with self.store.connect(readonly=True) as db:
            return db.execute("SELECT count(*) " + self.from_where, self.args).fetchone()[0]

    def page(self, after=0, limit=PAGE_SIZE):
        if not 1 <= limit <= 10000 or after < 0:
            raise ValueError("Página inválida: use de 1 a 10.000 itens.")
        if not self.store.path.exists():
            return []
        with self.store.connect(readonly=True) as db:
            return [dict(r) for r in db.execute(self.select + self.from_where +
                " AND e.entry_id>? ORDER BY e.entry_id LIMIT ?", [*self.args, after, limit])]

    def __iter__(self):
        if not self.store.path.exists():
            return
        after = 0
        while page := self.page(after=after):
            yield from page
            after = page[-1]["entry_id"]

    def __getitem__(self, item):
        if isinstance(item, slice):
            return list(islice(iter(self), item.start or 0, item.stop, item.step or 1))
        if item < 0:
            item += len(self)
        try:
            return next(islice(iter(self), item, item + 1))
        except StopIteration:
            raise IndexError(item) from None
