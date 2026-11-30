"""Inventário retomável, hashes seletivos e confirmação conservadora de duplicatas."""
from __future__ import annotations

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import mattos_core as c
from . import connectors
from .storage import Store
from .worker import CancelToken, Cancelled

UPSERT = """INSERT INTO entries(scope,relative,path,name,type,extension,size,mtime_ns,stamp,seen_job)
 VALUES(:scope,:relative,:path,:name,:type,:extension,:size,:mtime_ns,:stamp,:seen_job)
 ON CONFLICT(scope,relative) DO UPDATE SET path=excluded.path,name=excluded.name,type=excluded.type,
 extension=excluded.extension,size=excluded.size,mtime_ns=excluded.mtime_ns,
 sha256=CASE WHEN entries.stamp=excluded.stamp THEN entries.sha256 ELSE '' END,
 stamp=excluded.stamp,seen_job=excluded.seen_job"""


class Indexer:
    def __init__(self, store: Store, batch_size=1024, workers=2):
        if not 1 <= batch_size <= 2048 or not 1 <= workers <= 8:
            raise ValueError("Use lotes de 1 a 2.048 itens e de 1 a 8 leitores.")
        self.store, self.batch_size, self.workers = store, batch_size, workers

    def _notify(self, progress, stats, stage, total=None):
        if progress:
            elapsed = max(time.monotonic() - stats["start"], .001)
            done = stats["processed"]
            progress({"stage": stage, "processed": done, "total": total,
                      "rate": done / elapsed, "elapsed": elapsed,
                      "eta": max(0, total - done) * elapsed / done if total and done else None})

    def _error(self, job, sid, path, error):
        with self.store.connect() as db:
            db.execute("INSERT INTO problems(job,scope,path,error) VALUES(?,?,?,?)",
                       (job, sid, str(path), str(error)))

    def _state(self, job, state, stage=None):
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET state=?,updated=? WHERE id=?", (state, c.now(), job))
            if stage:
                db.execute("UPDATE jobs SET stage=? WHERE id=?", (stage, job))

    def _job(self, scope, root_stamp, mode, resume):
        with self.store.connect() as db:
            latest = db.execute("SELECT * FROM jobs WHERE scope=? ORDER BY created DESC LIMIT 1", (scope.id,)).fetchone()
            if resume and latest and latest["state"] in {"running", "paused"}:
                if latest["root_stamp"] != root_stamp or latest["mode"] != mode:
                    c.fail("O escopo ou a opção de hash mudou. Retome com a mesma opção ou inicie um inventário novo.")
                db.execute("UPDATE jobs SET state='running',updated=? WHERE id=?", (c.now(), latest["id"]))
                return dict(latest)
            job = {"id": uuid.uuid4().hex, "scope": scope.id, "root_stamp": root_stamp,
                   "mode": mode, "state": "running", "stage": "scan", "created": c.now(), "updated": c.now()}
            db.execute("INSERT INTO jobs(id,scope,root_stamp,mode,state,stage,created,updated) "
                       "VALUES(:id,:scope,:root_stamp,:mode,:state,:stage,:created,:updated)", job)
            db.execute("INSERT INTO directories(job,relative) VALUES(?, '')", (job["id"],))
            # Filas antigas terminadas não precisam ocupar espaço, mas o resumo dos jobs permanece.
            db.execute("DELETE FROM directories WHERE job IN (SELECT id FROM jobs WHERE scope=? "
                       "AND id!=? AND state NOT IN ('running','paused'))", (scope.id, job["id"]))
            return job

    def _batch(self, job, rows):
        if not rows:
            return
        with self.store.connect() as db:
            db.executemany(UPSERT, [{**row, "seen_job": job} for row in rows])
            db.executemany("INSERT OR IGNORE INTO directories(job,relative) VALUES(?,?)",
                           [(job, row["relative"]) for row in rows if row["type"] == "dir"])

    def _walk(self, scope, job, connector, token, stats, progress):
        while True:
            token.check()
            with self.store.connect(readonly=True) as db:
                pending = db.execute("SELECT relative FROM directories WHERE job=? AND done=0 "
                                     "ORDER BY relative LIMIT 1", (job,)).fetchone()
            if pending is None:
                break
            relative, batch = pending["relative"], []
            try:
                for row in connector.entries(relative):
                    token.check()
                    if "error" in row:
                        self._error(job, scope.id, row["path"], row["error"])
                        continue
                    batch.append(row)
                    stats["processed"] += 1
                    if len(batch) >= self.batch_size:
                        self._batch(job, batch)
                        batch.clear()
                        self._notify(progress, stats, "Inventariando")
                        token.check()
                self._batch(job, batch)
                connector.check_root()
            except (OSError, c.SafetyError) as error:
                self._error(job, scope.id, connector.scope.path + "/" + relative, error)
            with self.store.connect() as db:
                db.execute("UPDATE directories SET done=1 WHERE job=? AND relative=?", (job, relative))
            self._notify(progress, stats, "Inventariando")
        connector.check_root()

    def _candidates(self, sid, mode, after):
        sql = "SELECT * FROM entries WHERE scope=? AND type='file' AND entry_id>?"
        if mode == "selective":
            sql += " AND EXISTS (SELECT 1 FROM entries twin WHERE twin.scope=entries.scope AND twin.type='file' "
            sql += "AND twin.size=entries.size AND twin.entry_id!=entries.entry_id LIMIT 1)"
        args = [sid, after, self.batch_size]
        with self.store.connect(readonly=True) as db:
            return [dict(r) for r in db.execute(sql + " ORDER BY entry_id LIMIT ?", args)]

    def _hashes(self, sid, job, mode, token, stats, progress):
        after = 0
        stage_start, stage_done = time.monotonic(), 0
        with self.store.connect(readonly=True) as db:
            clause = " AND EXISTS (SELECT 1 FROM entries twin WHERE twin.scope=entries.scope AND twin.type='file' AND twin.size=entries.size AND twin.entry_id!=entries.entry_id LIMIT 1)" if mode == "selective" else ""
            total = db.execute("SELECT count(*) FROM entries WHERE scope=? AND type='file'" + clause, (sid,)).fetchone()[0]
        # A fila de futures é limitada aos leitores, nunca ao número de arquivos.
        with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="odm-hash") as pool:
            while page := self._candidates(sid, mode, after):
                token.check()
                for offset in range(0, len(page), self.workers):
                    token.check()
                    pending = []
                    for row in page[offset:offset + self.workers]:
                        try:
                            path = c.native(row["path"])
                            c.check_chain(path)
                            if connectors.file_stamp(path) != row["stamp"]:
                                c.fail("Arquivo mudou após a enumeração. Atualize o inventário antes de usar o hash.")
                            if row["sha256"]:
                                stats["cache_hits"] += 1
                                continue
                            pending.append((row, pool.submit(connectors.hash_file, row["path"], token)))
                        except (OSError, c.SafetyError) as error:
                            self._error(job, sid, row["path"], error)
                            with self.store.connect() as db:
                                db.execute("UPDATE entries SET sha256='' WHERE entry_id=?", (row["entry_id"],))
                    updates = []
                    for row, future in pending:
                        try:
                            stamp, sha256, count = future.result()
                            if stamp != row["stamp"]:
                                c.fail("Arquivo mudou durante o cálculo de hash; resultado descartado.")
                            updates.append((sha256, row["entry_id"], stamp))
                            stats["files_hashed"] += 1
                            stats["bytes_hashed"] += count
                        except (OSError, c.SafetyError) as error:
                            self._error(job, sid, row["path"], error)
                    with self.store.connect() as db:
                        db.executemany("UPDATE entries SET sha256=? WHERE entry_id=? AND stamp=?", updates)
                    stage_done += len(page[offset:offset + self.workers])
                    self._notify(progress, {**stats, "processed": stage_done, "start": stage_start}, "Conferindo hashes", total=total)
                after = page[-1]["entry_id"]

    def scan(self, catalog, scope_ids=None, hash_mode="none", cancel=None, progress=None, resume=True):
        if hash_mode not in {"none", "selective", "all"}:
            raise ValueError("Opção de hash inválida.")
        token = cancel or CancelToken()
        ids = list(catalog.scopes if scope_ids is None else scope_ids)
        self.store.validate_location(catalog)  # Antes até do arquivo de bloqueio.
        stats = {"start": time.monotonic(), "processed": 0, "files_hashed": 0, "bytes_hashed": 0, "cache_hits": 0}
        state, current_job = "complete", None
        with self.store.writer_lock():
            self.store.initialize(catalog)
            with self.store.connect() as db:
                db.execute("DELETE FROM duplicate_members")
                db.execute("DELETE FROM duplicate_reps")
            for sid in ids:
                current_job = None
                try:
                    scope = catalog.get(sid)
                    connector = connectors.LocalConnector(scope)
                    root_stamp = json.dumps([scope.path, scope.client, scope.sector, connector.root_identity], ensure_ascii=False)
                    job = self._job(scope, root_stamp, hash_mode, resume)
                    current_job = job["id"]
                    if job["stage"] == "scan":
                        self._walk(scope, current_job, connector, token, stats, progress)
                        self._state(current_job, "running", "hash")
                    if hash_mode != "none":
                        self._hashes(sid, current_job, hash_mode, token, stats, progress)
                    token.check()
                    connector.check_root()
                    with self.store.connect() as db:
                        errors = db.execute("SELECT count(*) FROM problems WHERE job=?", (current_job,)).fetchone()[0]
                        if not errors:
                            # Remoção somente do CACHE e somente após leitura completa, sem erros.
                            db.execute("DELETE FROM entries WHERE scope=? AND seen_job!=?", (sid, current_job))
                    self._state(current_job, "partial" if errors else "complete", "finished")
                    if errors:
                        state = "partial"
                except Cancelled:
                    if current_job:
                        self._state(current_job, "paused")
                    state = "paused"
                    break
                except (OSError, c.SafetyError) as error:
                    if current_job is None:
                        current_job = uuid.uuid4().hex
                        with self.store.connect() as db:
                            db.execute("INSERT INTO jobs(id,scope,root_stamp,mode,state,created,updated) VALUES(?,?,?,?,?,?,?)",
                                       (current_job, sid, "", hash_mode, "partial", c.now(), c.now()))
                    self._error(current_job, sid, catalog.scopes[sid].path if sid in catalog.scopes else sid, error)
                    self._state(current_job, "partial")
                    state = "partial"
        return {"status": state, **{k: v for k, v in stats.items() if k != "start"},
                "elapsed": time.monotonic() - stats["start"], **self.store.summary(ids)}

    def verify_duplicates(self, catalog, scope_ids=None, cancel=None, progress=None):
        """Separa clientes/escopos, trata colisões de hash e nunca apaga ou move documentos."""
        token = cancel or CancelToken()
        ids = list(catalog.scopes if scope_ids is None else scope_ids)
        stats = {"start": time.monotonic(), "processed": 0, "files_hashed": 0, "bytes_hashed": 0, "cache_hits": 0}
        self.store.validate_location(catalog)
        state = "complete"
        with self.store.writer_lock():
            self.store.initialize(catalog)
            with self.store.connect() as db:
                db.execute("DELETE FROM duplicate_members")
                db.execute("DELETE FROM duplicate_reps")
            try:
                for sid in ids:
                    scope = catalog.get(sid)
                    connector = connectors.LocalConnector(scope)
                    with self.store.connect(readonly=True) as db:
                        latest = db.execute("SELECT * FROM jobs WHERE scope=? ORDER BY created DESC LIMIT 1", (sid,)).fetchone()
                    if not latest or latest["state"] != "complete":
                        c.fail("Conclua um inventário sem erros deste escopo antes de confirmar duplicatas.")
                    current_root = json.dumps([scope.path, scope.client, scope.sector, connector.root_identity], ensure_ascii=False)
                    if current_root != latest["root_stamp"]:
                        c.fail("A raiz do escopo mudou. Atualize o inventário antes de confirmar duplicatas.")
                    job = latest["id"]
                    self._hashes(sid, job, "selective", token, stats, progress)
                    with self.store.connect(readonly=True) as db:
                        problems = db.execute("SELECT count(*) FROM problems WHERE job=?", (job,)).fetchone()[0]
                    if problems:
                        self._state(job, "partial")
                        c.fail("Arquivos mudaram ou ficaram inacessíveis. Atualize o inventário e confira as pendências.")
                    after = 0
                    while page := self._candidates(sid, "selective", after):
                        for row in page:
                            token.check()
                            if not row["sha256"]:
                                continue
                            representative_after, group_id = 0, None
                            while True:
                                with self.store.connect(readonly=True) as db:
                                    rep = db.execute("""SELECT r.group_id,e.* FROM duplicate_reps r
                                      JOIN entries e ON e.entry_id=r.representative WHERE r.scope=? AND r.size=?
                                      AND r.sha256=? AND r.group_id>? ORDER BY r.group_id LIMIT 1""",
                                      (sid, row["size"], row["sha256"], representative_after)).fetchone()
                                if rep is None:
                                    break
                                representative_after = rep["group_id"]
                                if connectors.equal_files(row, dict(rep), token):
                                    group_id = rep["group_id"]
                                    break
                            with self.store.connect() as db:
                                if group_id is None:
                                    # Confirmar também candidatos solitários antes de usá-los como referência.
                                    with connectors.stable_reader(row["path"]) as (_, current_stamp):
                                        if current_stamp != row["stamp"]:
                                            c.fail("Candidato alterado; atualize o inventário.")
                                    group_id = db.execute("INSERT INTO duplicate_reps(scope,size,sha256,representative) "
                                        "VALUES(?,?,?,?)", (sid, row["size"], row["sha256"], row["entry_id"])).lastrowid
                                db.execute("INSERT INTO duplicate_members(entry_id,group_id) VALUES(?,?)", (row["entry_id"], group_id))
                            stats["processed"] += 1
                            self._notify(progress, stats, "Comparando duplicatas byte a byte")
                        after = page[-1]["entry_id"]
                    connector.check_root()
            except BaseException:
                # Nunca exibir grupos parcialmente confirmados como uma conclusão final.
                with self.store.connect() as db:
                    db.execute("DELETE FROM duplicate_members")
                    db.execute("DELETE FROM duplicate_reps")
                raise
            with self.store.connect(readonly=True) as db:
                groups = db.execute("SELECT count(*) FROM (SELECT group_id FROM duplicate_members GROUP BY group_id HAVING count(*)>1)").fetchone()[0]
        return {"status": state, "groups": groups, "duplicate_files": len(self.store.rows(duplicates=True)),
                **{k: v for k, v in stats.items() if k != "start"}}
