"""Núcleo 2.1. Nenhuma leitura de acervo ou alteração ocorre na importação.

Reutiliza da v1.1: SafetyError, fingerprint, Journal (fsync + lock Windows),
rename_no_replace e o analisador de cascatas. PDF/OCR roda em módulo isolado.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import stat
import uuid
from copy import deepcopy
from contextlib import contextmanager, ExitStack
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from itertools import chain, islice

import legado_v11 as legacy

SafetyError = legacy.SafetyError
fail = legacy.fail
VERSION = "2.2.0a1"
ACD = "00 - A.C.D"
STRUCTURE = [ACD, "01 - ALVARÁS", "02 - CONTRATOS E ALTERAÇÕES",
             "03 - CND/ESTADUAL", "03 - CND/FEDERAL", "03 - CND/FGTS",
             "03 - CND/MUNICIPAL", "04 - DOCUMENTOS EMPRESARIAIS",
             "05 - DOCUMENTOS SÓCIOS", "99 - DOCUMENTOS ANTERIORES"]


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def full(path):
    """Caminho completo legível, sem o prefixo de API Windows."""
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return os.path.abspath(text)


def native(path):
    text = full(path)
    if os.name == "nt":
        text = "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text
    return Path(text)


def pathkey(path):
    return os.path.normpath(full(path)).casefold()


def beneath(child, parent, inclusive=True):
    a, b = pathkey(child), pathkey(parent)
    return (inclusive and a == b) or a.startswith(b.rstrip(os.sep) + os.sep)


def name_ok(name):
    # Nomes reais podem conter #, [], {}, ;, reticências e acentos.
    if not isinstance(name, str) or not name or name in (".", "..") or name != name.strip() or name.endswith("."):
        fail(f"Componente de caminho inválido: {name!r}")
    if any(c in name for c in '<>:"/\\|?*') or any(ord(c) < 32 for c in name):
        fail(f"Nome inválido no Windows: {name!r}")
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", name, re.I):
        fail(f"Nome reservado: {name}")


def link_blocked(path):
    s = path.lstat()
    if stat.S_ISLNK(s.st_mode):
        return True
    if getattr(s, "st_file_attributes", 0) & 0x400:
        tag = getattr(s, "st_reparse_tag", 0)
        # Cloud/Cloud_1..F não redirecionam nomes; links/junções continuam vedados.
        return (tag & 0xFFFF0FFF) != 0x9000001A
    return False


def check_chain(path):
    for p in (path, *path.parents):
        if os.path.lexists(p) and link_blocked(p):
            fail(f"Link, junção ou redirecionamento bloqueado: {full(p)}")


def check_protected(path):
    """Bloqueia escrita em pastas de sistema e na própria instalação do aplicativo."""
    roots = [Path(__file__).resolve().parent]
    roots.extend(native(os.environ[key]) for key in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)")
                 if os.environ.get(key))
    if any(beneath(path, root) for root in roots):
        fail("Operação bloqueada em uma pasta protegida de sistema ou da instalação do ODM.")


def relative(value):
    if not isinstance(value, str) or not value or value.startswith(("/", "\\")):
        fail("Informe um caminho relativo completo ou um caminho absoluto dentro do escopo.")
    value = value.replace("\\", "/")
    for part in value.split("/"):
        name_ok(part)
    return value


@dataclass(frozen=True)
class Scope:
    id: str
    client: str
    sector: str
    path: str

    @property
    def root(self):
        return native(self.path)

    @property
    def label(self):
        return f"{self.id} | {self.client} | {self.sector}"


class Catalog:
    def __init__(self, scopes=(), validate=True):
        self.scopes = {}
        for scope in scopes:
            self.add(scope, validate=validate)

    def add(self, scope, validate=True):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", scope.id) or scope.id in self.scopes:
            fail("Identificador de escopo repetido ou inválido; use letras, números, _ ou -.")
        if not scope.client.strip() or not scope.sector.strip():
            fail("Cliente e setor são obrigatórios.")
        if not isinstance(scope.path, str) or not os.path.isabs(scope.path):
            fail("Cadastre o caminho absoluto da pasta de setor.")
        p = scope.root
        if validate:
            check_chain(p)
        if (validate and not p.is_dir()) or p == p.parent:
            fail("Selecione uma pasta de setor existente, não a raiz do disco.")
        for other in self.scopes.values():
            if beneath(p, other.root) or beneath(other.root, p):
                fail("Escopos não podem ser iguais ou conter uns aos outros.")
        self.scopes[scope.id] = Scope(scope.id, scope.client.strip(), scope.sector.strip(), full(p))

    def get(self, identifier):
        if identifier not in self.scopes:
            fail(f"Escopo não cadastrado: {identifier}")
        scope = self.scopes[identifier]
        check_chain(scope.root)
        if not scope.root.is_dir():
            fail(f"Escopo indisponível: {scope.path}")
        return scope

    def path(self, identifier, rel):
        scope = self.get(identifier)
        if os.path.isabs(str(rel)):
            p = native(rel)
            if not beneath(p, scope.root, inclusive=False):
                fail("Caminho absoluto fora do escopo ou apontando para sua raiz.")
            rel = p.relative_to(scope.root).as_posix()
        rel = relative(rel)
        p = scope.root.joinpath(*rel.split("/"))
        check_chain(p)
        return p, rel

    def data(self):
        return [asdict(s) for s in self.scopes.values()]


def file_identity(path):
    # Reutiliza o hash estável da v1.1; placeholders cloud são lidos/hidratados
    # sem permitir links. O fingerprint original rejeita qualquer reparse.
    if link_blocked(path) or not path.is_file():
        fail(f"Arquivo indisponível ou especial: {full(path)}")
    if not getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
        return legacy.fingerprint(path)
    before = path.stat()
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    after = path.stat()
    attrs = ("st_dev", "st_ino", "st_size", "st_mtime_ns")
    if any(getattr(before, a) != getattr(after, a) for a in attrs):
        fail("Arquivo cloud mudou durante leitura; sincronize e simule novamente.")
    return [*[getattr(after, a) for a in attrs], h.hexdigest()]


def dir_id(path):
    s = path.stat()
    return [s.st_dev, s.st_ino]


def snapshot(path):
    check_chain(path)
    if not os.path.lexists(path):
        return None
    if path.is_file():
        return {"type": "file", "identity": file_identity(path)}
    if not path.is_dir():
        fail(f"Entrada especial: {full(path)}")
    entries, stack = [], [path]
    while stack:
        parent = stack.pop()
        for item in sorted(parent.iterdir(), key=lambda p: p.name.casefold()):
            if link_blocked(item):
                fail(f"Link ou junção em processo: {full(item)}")
            rel = item.relative_to(path).as_posix()
            if item.is_dir():
                entries.append([rel, "dir", dir_id(item)])
                stack.append(item)
            elif item.is_file():
                entries.append([rel, "file", file_identity(item)])
            else:
                fail(f"Entrada especial: {full(item)}")
    return {"type": "dir", "identity": dir_id(path), "entries": sorted(entries)}


def inventory(catalog, scope_ids=None, hashes=False):
    """Inventário global tolerante a erros; nunca segue links."""
    rows, errors = [], []
    for sid in scope_ids if scope_ids is not None else catalog.scopes:
        try:
            scope = catalog.get(sid)
            stack = [scope.root]
            while stack:
                folder = stack.pop()
                try:
                    items = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
                except OSError as e:
                    errors.append({"scope": sid, "path": full(folder), "error": str(e)})
                    continue
                for p in items:
                    try:
                        if link_blocked(p):
                            fail("Link/junção: não percorrido.")
                        st = p.stat()
                        is_dir = p.is_dir()
                        if not is_dir and not p.is_file():
                            fail("Entrada especial.")
                        row = {"scope": sid, "client": scope.client, "sector": scope.sector,
                               "relative": p.relative_to(scope.root).as_posix(), "path": full(p),
                               "name": p.name, "type": "dir" if is_dir else "file",
                               "extension": p.suffix.lower() if not is_dir else "",
                               "size": st.st_size if not is_dir else 0, "mtime_ns": st.st_mtime_ns,
                               "sha256": file_identity(p)[-1] if hashes and not is_dir else ""}
                        rows.append(row)
                        if is_dir:
                            stack.append(p)
                    except (OSError, SafetyError) as e:
                        errors.append({"scope": sid, "path": full(p), "error": str(e)})
        except (OSError, SafetyError) as e:
            errors.append({"scope": sid, "path": catalog.scopes[sid].path if sid in catalog.scopes else sid, "error": str(e)})
    return {"version": VERSION, "created": now(), "rows": rows, "errors": errors, "hashes": hashes}


def search(report, query="", field="path", extension="", content=False, max_bytes=4 * 1024 * 1024,
           ocr=False, extraction_options=None, limit=None, cancel=None):
    import mattos_extract as extractor
    result, errors = [], []
    for row in report["rows"]:
        if cancel and cancel.event.is_set():
            errors.append({"path": "", "error": "Busca pausada pelo usuário; cobertura parcial."})
            break
        if limit is not None and len(result) >= limit:
            errors.append({"path": "", "error": f"Prévia limitada a {limit} resultados; refine a busca para continuar. Cobertura parcial."})
            break
        if limit is not None and len(errors) >= limit:
            errors.append({"path": "", "error": "Busca interrompida por excesso de avisos; refine os escopos. Cobertura parcial."})
            break
        if extension and row["extension"] != ("." + extension.lstrip(".")).lower():
            continue
        if not content:
            if query.casefold() in str(row.get(field, "")).casefold():
                result.append(row)
            continue
        if row["type"] != "file":
            continue
        if row["extension"] in extractor.SUPPORTED:
            try:
                p = native(row["path"])
                check_chain(p)
                extracted = extractor.extract_document(p, enable_ocr=ocr, options=extraction_options)
                matches = [unit for unit in extracted["units"] if query.casefold() in unit["text"].casefold()]
                if matches:
                    text = matches[0]["text"]
                    start = max(0, text.casefold().find(query.casefold()) - 80)
                    result.append({**row, "content_method": ", ".join(dict.fromkeys(u["method"] for u in matches)),
                                   "content_pages_found": ", ".join(str(u["page"]) for u in matches if u["page"] is not None),
                                   "content_excerpt": text[start:start + 320],
                                   "content_status": "parcial: consulte avisos" if extracted["warnings"] else
                                       ("OCR: confira o original" if any("OCR" in u["method"] for u in matches) else "texto extraído")})
                errors.extend({"scope": row["scope"], "path": row["path"], "error": warning} for warning in extracted["warnings"])
            except (OSError, SafetyError, extractor.ExtractionError) as e:
                errors.append({"scope": row["scope"], "path": row["path"], "error": str(e)})
            continue
        if row["extension"] not in {".txt", ".csv", ".tsv", ".json", ".xml", ".md", ".log", ".html"}:
            errors.append({"path": row["path"], "error": "Conteúdo não indexado: formato sem extrator de texto/OCR."})
            continue
        try:
            p = native(row["path"])
            check_chain(p)
            with p.open("rb") as f:
                data = f.read(max_bytes + 1)
            if len(data) > max_bytes:
                fail("Conteúdo excede o limite de leitura de 4 MiB.")
            if data.startswith((b"\xff\xfe", b"\xfe\xff")):
                text = data.decode("utf-16")
            else:
                try:
                    text = data.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = data.decode("cp1252")
            if query.casefold() in text.casefold():
                result.append(row)
        except (OSError, SafetyError, UnicodeError) as e:
            errors.append({"path": row["path"], "error": str(e)})
    return result, errors


def diagnose(report):
    pending, by_hash, by_name_size = [], {}, {}
    for error in report["errors"]:
        pending.append({"category": "Acesso/compatibilidade", **error})
    for row in report["rows"]:
        if row["type"] != "file":
            continue
        parts, name = row["relative"].split("/"), row["name"]
        categories = []
        if parts[0].casefold() == ACD.casefold():
            categories.append("Remanescente A.C.D")
        if re.match(r"^(documento|arquivo|scan|digitaliza|img_|nova pasta)", name, re.I):
            categories.append("Nome genérico")
        if name.startswith(("~$", ".~")) or row["extension"] in {".tmp", ".bak"}:
            categories.append("Temporário — revisar")
        if re.search(r"honor[aá]rio|folha|pessoal|fiscal|financeiro", name, re.I):
            categories.append("Possível outro setor — exige autorização")
        for category in categories:
            pending.append({"category": category, "scope": row["scope"], "path": row["path"],
                            "error": "Conferência humana; nenhuma alteração automática."})
        by_name_size.setdefault((name.casefold(), row["size"]), []).append(row["path"])
        if row["sha256"]:
            by_hash.setdefault(row["sha256"], []).append(row["path"])
    for category, groups in (("Duplicidade SHA-256", by_hash), ("Mesmo nome/tamanho — indício", by_name_size)):
        for paths in groups.values():
            if len(paths) > 1:
                pending.append({"category": category, "scope": "", "path": "\n".join(paths),
                                "error": "Revisar; nenhum arquivo será excluído."})
    return pending


def compare(before, after):
    a = {pathkey(r["path"]): r for r in before["rows"]}
    b = {pathkey(r["path"]): r for r in after["rows"]}
    return {"added": [b[k] for k in b.keys() - a.keys()],
            "removed": [a[k] for k in a.keys() - b.keys()],
            "changed": [{"before": a[k], "after": b[k]} for k in a.keys() & b.keys()
                        if any(a[k].get(f) != b[k].get(f) for f in ("type", "size", "mtime_ns", "sha256"))]}


def load_batch(text):
    """JSON (lista ou {operations: []}) ou CSV com cabeçalho e ; ou ,."""
    if text.lstrip().startswith(("[", "{")):
        value = json.loads(text)
        value = value.get("operations") if isinstance(value, dict) else value
    else:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=";,")
        value = list(csv.DictReader(io.StringIO(text), dialect=dialect))
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        fail("O lote deve ser uma lista de operações.")
    return value


def structure_requests(scope_ids):
    return [{"kind": "mkdir", "scope": sid, "destination": rel} for sid in scope_ids for rel in STRUCTURE]


def rename_requests(catalog, selections, find="", replace="", prefix="", suffix=""):
    if not any((find, prefix, suffix)):
        fail("Informe texto para substituir, prefixo ou sufixo.")
    requests = []
    for sid, rel in selections:
        p, rel = catalog.path(sid, rel)
        name = p.name.replace(find, replace) if find else p.name
        if p.is_file():
            name = prefix + Path(name).stem + suffix + Path(name).suffix
        else:
            name = prefix + name + suffix
        name_ok(name)
        dest = str(Path(rel).parent / name).replace("\\", "/")
        if dest != rel:
            requests.append({"kind": "move", "scope": sid, "source": rel, "destination": dest})
    return requests


def cleanup_requests(catalog, scope_ids):
    requests = []
    for sid in scope_ids:
        scope = catalog.get(sid)
        acd = scope.root / ACD
        if not acd.exists():
            continue
        check_chain(acd)
        if not acd.is_dir():
            fail(f"A.C.D não é pasta: {full(acd)}")
        empty, folders = set(), [acd]
        for folder in folders:
            for item in folder.iterdir():
                if link_blocked(item):
                    fail(f"Link/junção na A.C.D: {full(item)}")
                if item.is_dir():
                    folders.append(item)
        for folder in sorted(folders, key=lambda p: len(p.parts), reverse=True):
            if folder == acd:
                continue
            if all(item in empty for item in folder.iterdir()):
                empty.add(folder)
                requests.append({"kind": "rmdir", "scope": sid,
                                 "source": folder.relative_to(scope.root).as_posix()})
    return requests


def cascade_requests(catalog, sid, text):
    # Mantém a gramática conservadora e correspondência sem ambiguidades da v1.1.
    scope = catalog.get(sid)
    plan = legacy.analyze(scope.root, text)
    return ([{"kind": "mkdir", "scope": sid, "destination": d} for d in plan.directories] +
            [{"kind": "move", "scope": sid, "source": m.source, "destination": m.destination} for m in plan.moves])


def simulate(catalog, requests):
    """Pré-valida o lote inteiro. Não cria pastas, logs ou arquivos no acervo."""
    if not requests:
        fail("Nenhuma operação nova a simular.")
    moves, removes, creations, used_sources, used_dest = [], [], {}, set(), set()
    for request in requests:
        kind, sid = request.get("kind"), request.get("scope")
        catalog.get(sid)
        tid = request.get("target_scope") or sid
        if kind not in {"move", "mkdir", "rmdir"}:
            fail(f"Ação não suportada: {kind}. Use move, mkdir ou rmdir.")
        if kind != "move" and tid != sid:
            fail("Somente movimentos podem definir outro escopo de destino.")
        op = {"kind": kind, "scope": sid, "target_scope": tid}
        if kind in {"move", "rmdir"}:
            src, rel = catalog.path(sid, request.get("source"))
            check_protected(src)
            if pathkey(src) in used_sources:
                fail(f"Origem repetida: {full(src)}")
            used_sources.add(pathkey(src))
            identity = snapshot(src)
            if identity is None:
                fail(f"Origem não encontrada: {full(src)}")
            op.update(source=rel, before=identity)
        if kind in {"move", "mkdir"}:
            dst, rel = catalog.path(tid, request.get("destination"))
            check_protected(dst)
            op["destination"] = rel
            if kind == "move":
                if pathkey(src) == pathkey(dst):
                    fail("Renomeação apenas de maiúsculas/minúsculas exige nome intermediário em outro lote.")
                if pathkey(dst) in used_dest or os.path.lexists(dst):
                    fail(f"Destino ocupado/repetido; sobrescrita bloqueada: {full(dst)}")
                if beneath(dst, src):
                    fail("Destino dentro da própria origem.")
                used_dest.add(pathkey(dst))
                probe = dst.parent
                while not probe.exists():
                    probe = probe.parent
                if src.stat().st_dev != probe.stat().st_dev:
                    fail("Transferência entre volumes bloqueada: não permite renomeação atômica.")
                moves.append(op)
            else:
                if dst.exists() and not dst.is_dir():
                    fail(f"Pasta colide com arquivo: {full(dst)}")
                if not dst.exists():
                    creations[pathkey(dst)] = op
            for parent in (dst.parent, *dst.parent.parents):
                if parent == catalog.get(tid).root:
                    break
                check_chain(parent)
                if parent.exists() and not parent.is_dir():
                    fail(f"Pai não é pasta: {full(parent)}")
                if not parent.exists():
                    creations[pathkey(parent)] = {"kind": "mkdir", "scope": tid, "target_scope": tid,
                        "destination": parent.relative_to(catalog.get(tid).root).as_posix()}
        if kind == "rmdir":
            parts = op["source"].split("/")
            if len(parts) < 2 or parts[0].casefold() != ACD.casefold() or identity["type"] != "dir":
                fail("Limpeza restrita às subpastas vazias de 00 - A.C.D. A raiz é preservada.")
            if any(e[1] == "file" for e in identity["entries"]):
                fail("Limpeza bloqueada: pasta contém arquivos.")
            removes.append(op)
    source_paths = [catalog.path(m["scope"], m["source"])[0] for m in moves]
    for i, a in enumerate(source_paths):
        for b in source_paths[i + 1:]:
            if beneath(a, b) or beneath(b, a):
                fail("Origens sobrepostas: mova o processo inteiro ou seus itens em lotes separados.")
    for op in moves:
        dst = catalog.path(op["target_scope"], op["destination"])[0]
        for src in source_paths:
            if beneath(dst, src) or beneath(src, dst):
                fail("Origem e destino de operações diferentes se sobrepõem; separe os lotes.")
    move_destinations = [catalog.path(m["target_scope"], m["destination"])[0] for m in moves]
    for i, a in enumerate(move_destinations):
        for b in move_destinations[i + 1:]:
            if beneath(a, b) or beneath(b, a):
                fail("Destinos de movimentos sobrepostos.")
    for creation in creations.values():
        p = catalog.path(creation["target_scope"], creation["destination"])[0]
        if any(beneath(p, src) for src in source_paths) or any(beneath(p, dst) for dst in move_destinations):
            fail("Criação de pasta se sobrepõe a um movimento.")
    remove_paths = {pathkey(catalog.path(op["scope"], op["source"])[0]) for op in removes}
    for op in removes:
        p = catalog.path(op["scope"], op["source"])[0]
        for entry in op["before"]["entries"]:
            if pathkey(p.joinpath(*entry[0].split("/"))) not in remove_paths:
                fail("A limpeza de uma pasta pai exige incluir todas as subpastas vazias.")
        for other in [*source_paths, *move_destinations,
                      *[catalog.path(c["target_scope"], c["destination"])[0] for c in creations.values()]]:
            if beneath(p, other) or beneath(other, p):
                fail("Limpeza e movimentos/criações sobrepostos: use lotes separados.")
    ops = sorted(creations.values(), key=lambda x: (x["destination"].count("/"), x["destination"].casefold()))
    ops += moves + sorted(removes, key=lambda x: -x["source"].count("/"))
    if not ops:
        fail("A estrutura já existe; não há alterações a executar.")
    for i, op in enumerate(ops):
        op["id"] = str(i + 1)
    used = {op[k] for op in ops for k in ("scope", "target_scope")}
    parents = {}
    for op in ops:
        for sid, rel in ((op["scope"], op.get("source")), (op["target_scope"], op.get("destination"))):
            if not rel:
                continue
            p = catalog.path(sid, rel)[0].parent
            root = catalog.get(sid).root
            while beneath(p, root):
                if p.exists():
                    parents[pathkey(p)] = {"scope": sid, "relative": p.relative_to(root).as_posix(), "identity": dir_id(p)}
                if p == root:
                    break
                p = p.parent
    plan = {"version": 2, "created": now(), "scopes": [asdict(catalog.get(sid)) for sid in sorted(used)],
            "scope_identities": {sid: dir_id(catalog.get(sid).root) for sid in sorted(used)},
            "parents": sorted(parents.values(), key=lambda x: (x["scope"], x["relative"])),
            "operations": ops, "requests": deepcopy(requests)}
    plan["approval"] = digest(plan)
    return plan


def verify_plan(plan):
    copy = deepcopy(plan)
    approval = copy.pop("approval", None)
    if not approval or digest(copy) != approval:
        fail("Prévia alterada ou inválida. Simule novamente.")


def describe(catalog, plan):
    lines = [f"SIMULAÇÃO — {len(plan['operations'])} operações", f"Aprovação: {plan['approval']}"]
    for op in plan["operations"]:
        label = {"mkdir": "CRIAR PASTA", "move": "MOVER/RENOMEAR", "rmdir": "REMOVER PASTA VAZIA"}[op["kind"]]
        lines.append(f"\n{op['id']}. {label}")
        if "source" in op:
            lines.append("DE: " + full(catalog.path(op["scope"], op["source"])[0]))
        if "destination" in op:
            lines.append("PARA: " + full(catalog.path(op["target_scope"], op["destination"])[0]))
        if op["scope"] != op["target_scope"]:
            lines.append("TRANSFERÊNCIA: " + catalog.get(op["scope"]).label + " → " + catalog.get(op["target_scope"]).label)
    return "\n".join(lines)


def describe_undo(catalog, record, todo):
    lines = [f"DESFAZER — {len(todo)} operações; ordem de retorno abaixo."]
    for index in todo:
        op = record["plan"]["operations"][index]
        src, dst = op_paths(catalog, op)
        if op["kind"] == "move":
            lines += ["\nDEVOLVER arquivo/pasta", "DE: " + full(dst), "PARA: " + full(src)]
        elif op["kind"] == "mkdir":
            lines += ["\nREMOVER somente a pasta criada, após esvaziá-la pelo desfazer", full(dst)]
        else:
            lines += ["\nRECRIAR a subpasta vazia removida", full(src)]
    return "\n".join(lines)


def tree_text(catalog, report, sid):
    scope = catalog.get(sid)
    children = {}
    for row in report["rows"]:
        if row["scope"] == sid:
            parent = row["relative"].rsplit("/", 1)[0] if "/" in row["relative"] else ""
            children.setdefault(parent, []).append(row)
    lines = [scope.root.name]
    def visit(parent, prefix):
        entries = sorted(children.get(parent, []), key=lambda r: (r["type"] != "dir", r["name"].casefold()))
        for i, row in enumerate(entries):
            last, directory = i == len(entries) - 1, row["type"] == "dir"
            lines.append(prefix + ("└── " if last else "├── ") + row["name"] + ("/" if directory else ""))
            if directory:
                visit(row["relative"], prefix + ("    " if last else "│   "))
    visit("", "")
    errors = [e for e in report["errors"] if e.get("scope") == sid]
    if errors:
        fail("Inventário incompleto deste escopo. Confira os erros antes de copiar uma árvore para reorganização.")
    return "\n".join(lines)


class Journal(legacy.Journal):
    def __init__(self, folder=None):
        super().__init__(folder or Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) /
                         "OrganizadorDocumentalMattos" / "v2" / "historico")
        self.folder = native(self.folder)

    def records(self):
        records = []
        for p in sorted(self.folder.glob("*.json"), reverse=True):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                verify_plan(data["plan"])
                if data.get("version") != 2:
                    fail("Versão de histórico incompatível.")
                records.append((p, data))
            except (KeyError, ValueError, OSError, SafetyError) as e:
                fail(f"Histórico ilegível: {full(p)}: {e}")
        return records


@contextmanager
def scope_locks(catalog, plan):
    """Coordena instâncias 2.1 mesmo com pastas de histórico diferentes, fora do acervo."""
    lock_root = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OrganizadorDocumentalMattos" / "v2" / "bloqueios"
    keys = sorted({hashlib.sha256(pathkey(catalog.get(s["id"]).root).encode("utf-8")).hexdigest() for s in plan["scopes"]})
    with ExitStack() as stack:
        for key in keys:
            stack.enter_context(Journal(lock_root / key).lock())
        yield


def validate_catalog(catalog, plan):
    for data in plan["scopes"]:
        if asdict(catalog.get(data["id"])) != data:
            fail("O cadastro de escopos mudou. Simule novamente ou restaure o cadastro do histórico.")
        if dir_id(catalog.get(data["id"]).root) != plan["scope_identities"][data["id"]]:
            fail("A pasta raiz de um escopo foi substituída. Execução/reversão bloqueada.")


def op_paths(catalog, op):
    src = catalog.path(op["scope"], op["source"])[0] if "source" in op else None
    dst = catalog.path(op["target_scope"], op["destination"])[0] if "destination" in op else None
    return src, dst


def undo_preflight(catalog, record):
    """Valida TODOS os movimentos antes da primeira reversão, inclusive pós-crash."""
    verify_plan(record["plan"])
    validate_catalog(catalog, record["plan"])
    if len(record["steps"]) != len(record["plan"]["operations"]):
        fail("Histórico inconsistente.")
    planned_mkdirs = set()
    removed_paths, started_removals = set(), set()
    for op, step in zip(record["plan"]["operations"], record["steps"]):
        src, dst = op_paths(catalog, op)
        if op["kind"] == "mkdir" and step.get("after"):
            planned_mkdirs.add(pathkey(dst))
        if op["kind"] == "rmdir":
            removed_paths.add(pathkey(src))
            if step.get("started"):
                started_removals.add(pathkey(src))
    todo = []
    for index in reversed(range(len(record["steps"]))):
        op, step = record["plan"]["operations"][index], record["steps"][index]
        src, dst = op_paths(catalog, op)
        if step["state"] in {"undone", "skipped"}:
            continue
        if op["kind"] == "move":
            s, d = snapshot(src), snapshot(dst)
            if s == op["before"] and d is None:
                continue
            if s is not None or d != op["before"]:
                fail(f"Conflito ao desfazer; origem ocupada ou destino alterado: {full(src)}")
            # Pais podem ter sido removidos apenas por esta mesma transação.
            for parent in src.parents:
                if parent == catalog.get(op["scope"]).root:
                    break
                if not parent.is_dir() and pathkey(parent) not in removed_paths:
                    fail(f"Pasta de origem indisponível: {full(parent)}")
            todo.append(index)
        elif op["kind"] == "mkdir":
            if not os.path.lexists(dst):
                continue
            if not step.get("after"):
                fail(f"Criação interrompida sem identidade confirmada. Preserve e confira manualmente: {full(dst)}")
            if not dst.is_dir() or dir_id(dst) != step["after"]["identity"]:
                fail(f"Pasta criada foi substituída: {full(dst)}")
            # Só apagar se todos os descendentes pertencem ao lote e serão revertidos.
            expected = set(planned_mkdirs)
            for m in record["plan"]["operations"]:
                if m["kind"] == "move":
                    expected.add(pathkey(catalog.path(m["target_scope"], m["destination"])[0]))
            current = snapshot(dst)
            for entry in current["entries"]:
                p = dst.joinpath(*entry[0].split("/"))
                if pathkey(p) not in expected:
                    # Um processo movido é conferido integralmente na etapa move.
                    if not any(m["kind"] == "move" and beneath(p, catalog.path(m["target_scope"], m["destination"])[0])
                               for m in record["plan"]["operations"]):
                        fail(f"Conteúdo externo em pasta criada; desfazer bloqueado: {full(p)}")
            todo.append(index)
        else:
            if os.path.lexists(src):
                current = snapshot(src)
                if current["type"] != "dir":
                    fail(f"Conflito em pasta removida: {full(src)}")
                if step["state"] == "done" and not step.get("undo_identity"):
                    fail(f"Pasta removida foi recriada externamente: {full(src)}")
                if step.get("undo_identity") and dir_id(src) != step["undo_identity"]:
                    fail(f"Pasta de retorno foi substituída: {full(src)}")
                if not step.get("undo_identity"):
                    if current["identity"] != op["before"]["identity"]:
                        fail(f"Pasta de limpeza foi substituída: {full(src)}")
                    previous = {e[0]: e for e in op["before"]["entries"]}
                    present = {e[0]: e for e in current["entries"]}
                    if any(previous.get(rel) != entry for rel, entry in present.items()):
                        fail(f"Conteúdo externo na pasta de limpeza: {full(src)}")
                    if any(pathkey(src.joinpath(*rel.split("/"))) not in started_removals
                           for rel in previous.keys() - present.keys()):
                        fail(f"Subpasta desapareceu fora da execução: {full(src)}")
                continue
            if step["state"] != "pending" or step.get("started"):
                todo.append(index)
    return todo


def reverse_record(catalog, journal, path, record):
    todo = undo_preflight(catalog, record)
    record["status"] = "undoing"
    journal.save(path, record)
    for index in todo:
        op, step = record["plan"]["operations"][index], record["steps"][index]
        src, dst = op_paths(catalog, op)
        if op["kind"] == "move":
            if os.path.lexists(src) or snapshot(dst) != op["before"]:
                fail(f"Conflito durante reversão: {full(src)}")
            legacy.rename_no_replace(dst, src)
        elif op["kind"] == "mkdir":
            if dir_id(dst) != step["after"]["identity"]:
                fail("Pasta criada foi substituída durante reversão.")
            dst.rmdir()  # rmdir nunca remove conteúdo.
        else:
            src.mkdir()  # Sem exist_ok; nunca toma posse de pasta concorrente.
            step["undo_identity"] = dir_id(src)
        step["state"] = "undone"
        journal.save(path, record)
    record["status"], record["undone_at"] = "undone", now()
    journal.save(path, record)
    return len(todo)


def execute(catalog, plan, approval, journal, transfer_ids=()):
    verify_plan(plan)
    if approval != plan["approval"]:
        fail("É necessária a aprovação explícita da simulação atual.")
    validate_catalog(catalog, plan)
    required = {op["id"] for op in plan["operations"] if op["scope"] != op["target_scope"]}
    if set(transfer_ids) != required:
        fail("Autorize explicitamente cada transferência entre clientes/setores exibida na prévia.")
    with scope_locks(catalog, plan), journal.lock():
        for _, data in journal.records():
            if data["status"] in {"running", "undoing", "recovery_required"}:
                fail("Há execução incompleta no histórico. Recupere-a antes de novos lotes.")
        fresh = simulate(catalog, plan["requests"])
        if any(fresh[k] != plan[k] for k in ("operations", "scopes", "scope_identities", "parents")):
            fail("Arquivos/pastas mudaram desde a simulação. Simule novamente.")
        record = {"version": 2, "created": now(), "status": "running", "plan": deepcopy(plan),
                  "transfers_authorized": sorted(required),
                  "steps": [{"state": "pending"} for _ in plan["operations"]]}
        path = journal.folder / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") + "-" + uuid.uuid4().hex[:8] + ".json")
        journal.save(path, record)
        try:
            for op, step in zip(plan["operations"], record["steps"]):
                src, dst = op_paths(catalog, op)
                step["started"] = True
                journal.save(path, record)
                if op["kind"] == "move":
                    if snapshot(src) != op["before"] or os.path.lexists(dst):
                        step["state"] = "skipped"
                        fail(f"Origem mudou ou destino ocupado: {full(src)}")
                    try:
                        legacy.rename_no_replace(src, dst)
                    except OSError:
                        if snapshot(src) == op["before"]:
                            step["state"] = "skipped"
                        raise
                elif op["kind"] == "mkdir":
                    try:
                        dst.mkdir()
                    except OSError:
                        step["state"] = "skipped"
                        raise
                    step["after"] = {"identity": dir_id(dst)}
                else:
                    if not src.is_dir() or dir_id(src) != op["before"]["identity"]:
                        step["state"] = "skipped"
                        fail(f"Pasta de limpeza foi substituída: {full(src)}")
                    try:
                        src.rmdir()
                    except OSError:
                        step["state"] = "skipped"
                        raise
                step["state"] = "done"
                journal.save(path, record)
                if op["kind"] == "move" and snapshot(dst) != op["before"]:
                    fail(f"Conferência pós-movimento não coincide com a origem: {full(dst)}")
            record["status"] = "complete"
            journal.save(path, record)
        except Exception as e:
            record["error"] = str(e)
            record["status"] = "recovery_required"
            journal.save(path, record)
            try:
                reverse_record(catalog, journal, path, record)
                record["status"] = "rolled_back"
                journal.save(path, record)
                message = "Lote cancelado e alterações revertidas."
            except Exception as recovery_error:
                record["status"], record["recovery_error"] = "recovery_required", str(recovery_error)
                journal.save(path, record)
                message = "Recuperação pendente; confira o histórico e use Desfazer."
            raise SafetyError(f"{e}\n{message}\nRegistro: {full(path)}") from e
        return path


def select_undo_locked(catalog, journal, record_path):
    path = native(record_path)
    records = journal.records()
    selected = next(((p, r) for p, r in records if pathkey(p) == pathkey(path)), None)
    if not selected:
        fail("Registro não encontrado no histórico selecionado.")
    _, record = selected
    if record["status"] in {"undone", "rolled_back"}:
        fail("Esse lote já foi desfeito/revertido.")
    ids = {s["id"] for s in record["plan"]["scopes"]}
    for p, newer in records:
        if p == selected[0]:
            break
        if newer["status"] not in {"undone", "rolled_back"} and ids & {s["id"] for s in newer["plan"]["scopes"]}:
            fail("Desfaça primeiro os lotes posteriores que usam os mesmos escopos.")
    todo = undo_preflight(catalog, record)
    return selected[0], record, todo


def preview_undo(catalog, journal, record_path):
    with journal.lock():
        return select_undo_locked(catalog, journal, record_path)


def undo(catalog, journal, record_path, expected_digest):
    _, initial, _ = preview_undo(catalog, journal, record_path)
    with scope_locks(catalog, initial["plan"]), journal.lock():
        path, record, _ = select_undo_locked(catalog, journal, record_path)
        if digest(record) != expected_digest:
            fail("Histórico mudou desde a prévia de desfazer.")
        try:
            return reverse_record(catalog, journal, path, record)
        except Exception as e:
            record["status"], record["recovery_error"] = "recovery_required", str(e)
            journal.save(path, record)
            raise SafetyError(f"Desfazer interrompido: {e}. Registro preservado para recuperação.") from e


def export_rows(path, rows):
    iterator = iter(rows)
    sample = list(islice(iterator, 500))
    fields = list(dict.fromkeys(k for r in sample for k in r)) or ["resultado"]
    fields.append("outros_campos")
    path = native(path)
    check_chain(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fields, delimiter=";")
            writer.writeheader()
            for row in chain(sample, iterator):
                extras = {k: v for k, v in row.items() if k not in fields}
                value = {k: v for k, v in row.items() if k in fields}
                if extras:
                    value["outros_campos"] = json.dumps(extras, ensure_ascii=False)
                # Impede fórmulas, inclusive após espaços, ao abrir no Excel.
                writer.writerow({k: ("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v)
                                 for k, v in value.items()})
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def save_json(path, value):
    path = native(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Journal(path.parent).save(path, value)


def make_demo(folder):
    """Somente pasta nova; falha se existir, para não alterar testes anteriores."""
    base = native(folder)
    base.mkdir(parents=True, exist_ok=False)
    scopes = []
    for sid, client, sector in (("alfa", "CLIENTE FICTÍCIO ÁLFA", "PROCURADORIA"),
                                ("beta", "CLIENTE FICTÍCIO BETA", "PROCURADORIA"),
                                ("fiscal", "CLIENTE FICTÍCIO ÁLFA", "FISCAL")):
        root = base / client / sector
        root.mkdir(parents=True)
        scopes.append(Scope(sid, client, sector, full(root)))
    root = scopes[0].root
    for rel, content in {"00 - A.C.D/CNPJ.txt": "CNPJ fictício para demonstração.",
                         "00 - A.C.D/Scan [01] #ação;.txt": "Documento fictício pendente.",
                         "00 - A.C.D/SEDUR/Requerimento.txt": "Processo fictício integral.",
                         "00 - A.C.D/SEDUR/Anexo.txt": "Anexo fictício.",
                         "00 - A.C.D/Cópia CNPJ.txt": "CNPJ fictício para demonstração."}.items():
        p = root.joinpath(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    (root / ACD / "Vazias" / "Interna").mkdir(parents=True)
    catalog = Catalog(scopes)
    sample = [{"kind": "move", "scope": "alfa", "source": "00 - A.C.D/CNPJ.txt", "destination": "04 - DOCUMENTOS EMPRESARIAIS/CNPJ.txt"},
              {"kind": "move", "scope": "alfa", "source": "00 - A.C.D/SEDUR", "destination": "01 - ALVARÁS/SEDUR"}]
    save_json(base / "lote_exemplo.json", sample)
    return catalog, sample
