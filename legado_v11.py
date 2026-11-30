"""Organizador Documental Mattos 1.1 — Python 3.10+, somente biblioteca padrão.
Execute este arquivo para abrir a interface. Nenhuma pasta é acessada ao importar.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


class SafetyError(Exception):
    pass


def fail(message):
    raise SafetyError(message)


def key(name):
    return name.casefold()


def validate_name(name):
    if not name or name != name.strip() or name.endswith((".", " ")):
        fail(f"Nome vazio, com espaços nas pontas ou ponto final: {name!r}")
    if any(c in name for c in '<>:"/\\|?*') or any(ord(c) < 32 for c in name):
        fail(f"Nome inválido no Windows: {name!r}")
    if name in (".", "..") or "..." in name or "…" in name:
        fail(f"Nome truncado ou caminho relativo: {name!r}")
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name, re.I):
        fail(f"Nome reservado no Windows: {name}")
    if re.search(r"[#\[\]{};]|\s(?:--|//)|\b(?:se vigente|se vencid[oa]|verificar|conferir|mover para|caso seja)\b", name, re.I):
        fail(f"Possível comentário em vez de nome: {name}")
    if re.search(r"\((?:\d+\s*(?:KB|MB|GB)|PDF|JPEG|JPG|se\b[^)]*)\)", name, re.I):
        fail(f"Anotação ou extensão descritiva: use o nome real: {name}")
    if name.startswith(("~$", "```")):
        fail(f"Arquivo temporário ou marcação não permitida: {name}")


def reparse(path):
    s = path.lstat()
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, "st_file_attributes", 0) & 0x400)


def root_path(path):
    p = Path(os.path.abspath(path))
    if key(p.name) != "procuradoria" or not p.is_dir():
        fail("Selecione uma pasta existente chamada PROCURADORIA.")
    for ancestor in (p, *p.parents):
        if reparse(ancestor):
            fail(f"Links, junções e pontos de redirecionamento não são aceitos: {ancestor}")
    return p


def inside(root, relative):
    # Os caminhos persistidos também passam por esta validação.
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")):
        fail("Caminho relativo inválido.")
    parts = relative.split("/")
    for part in parts:
        validate_name(part)
    p = root.joinpath(*parts)
    if not p.is_relative_to(root):
        fail("Destino fora da PROCURADORIA.")
    for ancestor in (p, *p.parents):
        if ancestor == root.parent:
            break
        if os.path.lexists(ancestor) and reparse(ancestor):
            fail(f"Link ou junção bloqueado: {ancestor}")
    return p


def fingerprint(path):
    if reparse(path) or not path.is_file():
        fail(f"Não é um arquivo comum: {path}")
    before = path.stat()
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    after = path.stat()
    fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns")
    if any(getattr(before, x) != getattr(after, x) for x in fields):
        fail(f"Arquivo mudou durante a leitura: {path.name}")
    return [*[getattr(after, x) for x in fields], h.hexdigest()]


def scan(root):
    root = root_path(root)
    files, directories, lines = [], [], ["PROCURADORIA"]

    def visit(folder, prefix):
        entries = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), key(p.name)))
        for i, p in enumerate(entries):
            if reparse(p):
                fail(f"Inventário interrompido: link/junção em {p}. Nada foi movido.")
            last = i == len(entries) - 1
            rel = p.relative_to(root).as_posix()
            lines.append(prefix + ("└── " if last else "├── ") + p.name + ("/" if p.is_dir() else ""))
            if p.is_dir():
                directories.append(rel)
                visit(p, prefix + ("    " if last else "│   "))
            elif p.is_file():
                files.append(rel)
            else:
                fail(f"Entrada especial não aceita: {p}")

    visit(root, "")
    return files, directories, "\n".join(lines)


def parse_tree(text, *, allow_filial=False):
    lines = text.strip("\r\n").splitlines()
    if not lines or lines[0] not in ("PROCURADORIA", "PROCURADORIA/"):
        fail("A primeira linha deve ser exatamente PROCURADORIA.")
    nodes, stack, seen, closed = [], [], set(), set()
    for line_no, line in enumerate(lines[1:], 2):
        # Aceita as linhas verticais de espaçamento presentes nas cascatas anteriores.
        if not line.strip() or re.fullmatch(r"[ │]+", line):
            continue
        m = re.fullmatch(r"((?:(?:│   |    ))*)(├── |└── )(.+)", line)
        if not m:
            fail(f"Linha {line_no}: use somente a árvore com ├──, └── e recuos de 4 posições.")
        depth = len(m[1]) // 4
        if depth > len(stack):
            fail(f"Linha {line_no}: nível de pasta sem pai.")
        for d in range(depth):
            expected = "    " if stack[d][2] else "│   "
            if m[1][d * 4:(d + 1) * 4] != expected:
                fail(f"Linha {line_no}: continuação vertical inconsistente.")
        stack = stack[:depth]
        parent = tuple(x[0] for x in stack)
        if parent in closed:
            fail(f"Linha {line_no}: item após └── no mesmo nível.")
        raw = m[3]
        directory = raw.endswith("/")
        name = raw[:-1] if directory else raw
        validate_name(name)
        if key(name) == "procuradoria" or re.search(r"\b(?:ADM[- ]FINANCEIRO|PESSOAL|DEPARTAMENTO PESSOAL|FISCAL|CONTÁBIL|CONTABIL|OUTRO CLIENTE)\b", name, re.I):
            fail(f"Linha {line_no}: referência a outro cliente/setor ou filial exige tratamento manual: {name}")
        if re.search(r"\bFILIAL\b", name, re.I) and (not allow_filial or directory):
            fail(f"Linha {line_no}: arquivos com FILIAL só são aceitos na PROCURADORIA de um cliente cuja pasta contenha FILIAL; pastas FILIAL exigem tratamento manual: {name}")
        parts = (*parent, name)
        rel = "/".join(parts)
        if key(rel) in seen:
            fail(f"Linha {line_no}: destino repetido: {rel}")
        seen.add(key(rel))
        node = {"rel": rel, "name": name, "directory": directory, "children": False}
        if stack:
            stack[-1][1]["children"] = True
        nodes.append(node)
        last = m[2].startswith("└")
        if last:
            closed.add(parent)
        stack.append((name, node, last))
    if not nodes:
        fail("A cascata está vazia.")
    if any(node["children"] and re.search(r"\bFILIAL\b", node["name"], re.I) for node in nodes):
        fail("Pastas com FILIAL exigem tratamento manual.")
    return nodes


@dataclass(eq=True)
class Move:
    source: str
    destination: str
    identity: list


@dataclass
class Plan:
    root: Path
    text: str
    moves: list[Move]
    directories: list[str]
    unchanged: int


def analyze(root, text):
    root = root_path(root)
    files, folders, _ = scan(root)
    # A permissão depende da pasta selecionada, nunca de uma declaração na cascata.
    nodes = parse_tree(text, allow_filial=bool(re.search(r"\bFILIAL\b", root.parent.name, re.I)))
    by_name, by_stem = {}, {}
    for rel in files:
        by_name.setdefault(key(Path(rel).name), []).append(rel)
        by_stem.setdefault(key(Path(rel).stem), []).append(rel)
    folder_set = {key(x) for x in folders}
    move_list, new_dirs, used, destinations, unchanged = [], set(), set(), set(), 0
    for node in nodes:
        rel, name = node["rel"], node["name"]
        is_dir = node["directory"] or node["children"] or key(rel) in folder_set
        dest = inside(root, rel)
        if is_dir:
            if dest.exists() and not dest.is_dir():
                fail(f"Uma pasta do destino colide com arquivo: {rel}")
            if not dest.exists():
                new_dirs.add(rel)
            continue
        candidates = by_name.get(key(name), [])
        if not candidates and not Path(name).suffix:
            candidates = by_stem.get(key(name), [])
        if len(candidates) != 1:
            reason = "ambíguo (mais de um arquivo)" if candidates else "não encontrado"
            fail(f"Arquivo {reason}: {name}. Pastas novas ou vazias devem terminar com /.")
        source = candidates[0]
        validate_name(Path(source).name)
        if key(source) in used:
            fail(f"O mesmo arquivo aparece duas vezes: {source}")
        used.add(key(source))
        # Mantém o nome e a extensão originais, inclusive ao resolver por nome sem extensão.
        destination = str(Path(rel).parent / Path(source).name).replace("\\", "/")
        inside(root, destination)
        if key(destination) in destinations:
            fail(f"Dois arquivos teriam o mesmo destino: {destination}")
        destinations.add(key(destination))
        if key(destination) == key(source):
            unchanged += 1
            continue
        if inside(root, destination).exists():
            fail(f"Destino já existe; sobrescrita bloqueada: {destination}")
        move_list.append(Move(source, destination, fingerprint(inside(root, source))))
    # Detecta também pastas novas que colidiriam com destinos de arquivos.
    all_file_dest = destinations
    for directory in new_dirs:
        if key(directory) in all_file_dest:
            fail(f"Conflito entre arquivo e pasta: {directory}")
    for move in move_list:
        for parent in Path(move.destination).parents:
            if str(parent) == ".":
                break
            rel = parent.as_posix()
            p = inside(root, rel)
            if p.exists() and not p.is_dir():
                fail(f"O caminho contém um arquivo no lugar de pasta: {rel}")
            if not p.exists():
                new_dirs.add(rel)
    return Plan(root, text, move_list, sorted(new_dirs, key=lambda x: (x.count("/"), key(x))), unchanged)


def default_logs():
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return base / "OrganizadorDocumentalMattos" / "historico"


class Journal:
    def __init__(self, folder=None):
        self.folder = Path(folder) if folder else default_logs()

    @contextmanager
    def lock(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / "execucao.lock").open("a+b") as handle:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name != "nt":
                fail("Movimentações disponíveis somente no Windows.")
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                fail("Outra execução ou desfazer está em andamento.")
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

    def save(self, path, record):
        temporary = path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as f:
            json.dump(record, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)

    def latest(self, root):
        records = []
        for path in self.folder.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data.get("root", "").casefold() == str(root).casefold() and data.get("status") != "undone":
                    records.append((data["created"], path, data))
            except (ValueError, KeyError, OSError) as e:
                fail(f"Histórico ilegível: {path.name}: {e}")
        if not records:
            fail("Não há execução pendente para desfazer nesta PROCURADORIA.")
        _, path, data = max(records, key=lambda item: item[0])
        return path, data


def ensure_dirs(root, directories):
    for rel in sorted(set(directories), key=lambda x: x.count("/")):
        p = inside(root, rel)
        p.mkdir(parents=True, exist_ok=True)
        if not p.is_dir() or reparse(p):
            fail(f"Destino deixou de ser uma pasta comum: {p}")


def rename_no_replace(source, destination):
    if os.name != "nt":
        fail("Este programa só movimenta arquivos no Windows.")
    # No Windows, os.rename falha se o destino existe. Não usar replace ou shutil.move.
    os.rename(source, destination)


def execute(plan, selected_moves, selected_dirs, journal):
    with journal.lock():
        fresh = analyze(plan.root, plan.text)
        if fresh.moves != plan.moves or fresh.directories != plan.directories:
            fail("A pasta mudou desde a prévia. Analise novamente.")
        if any(m not in plan.moves for m in selected_moves) or any(d not in plan.directories for d in selected_dirs):
            fail("Seleção não pertence à prévia.")
        if not selected_moves and not selected_dirs:
            fail("Marque ao menos uma operação na prévia.")
        # Não inicia uma segunda execução enquanto a anterior exige recuperação.
        for path in journal.folder.glob("*.json"):
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("root") == str(plan.root) and data.get("status") in ("running", "partial", "undoing"):
                fail("Existe execução incompleta. Use Desfazer antes de iniciar outra.")
        directories = set(selected_dirs)
        for move in selected_moves:
            directories.update(p.as_posix() for p in Path(move.destination).parents if str(p) != ".")
        now = datetime.now(timezone.utc).isoformat()
        record = {"version": 1, "created": now, "root": str(plan.root), "status": "running",
                  "directories": sorted(directories), "moves": [dict(source=m.source, destination=m.destination,
                  identity=m.identity, state="pending") for m in selected_moves]}
        path = journal.folder / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") + "-" + uuid.uuid4().hex[:8] + ".json")
        journal.save(path, record)  # O plano durável é gravado ANTES de qualquer movimentação.
        try:
            ensure_dirs(plan.root, directories)
            for move in record["moves"]:
                src, dst = inside(plan.root, move["source"]), inside(plan.root, move["destination"])
                if fingerprint(src) != move["identity"] or os.path.lexists(dst):
                    fail(f"Arquivo alterado ou destino ocupado: {move['source']}")
                rename_no_replace(src, dst)
                move["state"] = "moved"
                journal.save(path, record)
            record["status"] = "complete"
            journal.save(path, record)
        except Exception as e:
            record["status"], record["error"] = "partial", str(e)
            journal.save(path, record)
            raise SafetyError(f"Execução interrompida: {e}\nUse Desfazer para recuperar. Registro: {path}") from e
        return path


def undo_candidates(root, record):
    if record.get("version") != 1 or record.get("root") != str(root):
        fail("Histórico incompatível com a pasta selecionada.")
    todo, seen = [], set()
    for move in reversed(record["moves"]):
        src, dst = inside(root, move["source"]), inside(root, move["destination"])
        if src == dst or key(move["source"]) in seen or key(move["destination"]) in seen:
            fail("Histórico contém caminhos repetidos ou conflitantes.")
        seen.update((key(move["source"]), key(move["destination"])))
        source_exists, dest_exists = os.path.lexists(src), os.path.lexists(dst)
        if source_exists and not dest_exists and fingerprint(src) == move["identity"]:
            continue  # Já desfeito ou movimentação nunca iniciada.
        if source_exists or not dest_exists:
            fail(f"Conflito ao desfazer: origem ocupada ou arquivo ausente: {move['source']}")
        if fingerprint(dst) != move["identity"]:
            fail(f"Arquivo alterado/substituído após a execução: {move['destination']}")
        for parent in src.parents:
            if parent == root:
                break
            if parent.exists() and not parent.is_dir():
                fail(f"Origem bloqueada por arquivo: {parent}")
        todo.append(move)
    return todo


def preview_undo(root, journal):
    root = root_path(root)
    with journal.lock():
        path, record = journal.latest(root)
        todo = undo_candidates(root, record)
        return path, record, todo


def undo(root, journal, expected_path):
    root = root_path(root)
    with journal.lock():
        path, record = journal.latest(root)
        if path != expected_path:
            fail("A última execução mudou. Reabra a prévia de desfazer.")
        todo = undo_candidates(root, record)  # Verifica TODOS os conflitos antes de mover.
        record["status"] = "undoing"
        journal.save(path, record)
        try:
            for move in todo:
                src, dst = inside(root, move["source"]), inside(root, move["destination"])
                if os.path.lexists(src) or fingerprint(dst) != move["identity"]:
                    fail(f"Conflito durante desfazer: {move['source']}")
                parent = src.parent.relative_to(root).as_posix()
                if parent != ".":
                    ensure_dirs(root, [parent])
                rename_no_replace(dst, src)
                move["state"] = "undone"
                journal.save(path, record)
            record["status"] = "undone"
            record["undone_at"] = datetime.now(timezone.utc).isoformat()
            journal.save(path, record)
        except Exception as e:
            record["status"], record["error"] = "undoing", str(e)
            journal.save(path, record)
            raise SafetyError(f"Desfazer interrompido: {e}. Resolva o conflito e tente novamente.") from e
        return len(todo)


def main():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter.scrolledtext import ScrolledText

    class App:
        def __init__(self, window):
            self.window, self.root, self.plan = window, None, None
            self.journal, self.rows, self.checked = Journal(), {}, set()
            window.title("Organizador Documental Mattos 1.1")
            window.geometry("1120x820")
            window.minsize(850, 650)
            frame = ttk.Frame(window, padding=12)
            frame.pack(fill="both", expand=True)
            ttk.Label(frame, text="ASSESSORIA MATTOS | Organizador Documental Windows", font=("Segoe UI", 15, "bold")).pack(anchor="w")
            ttk.Label(frame, text="Somente a PROCURADORIA selecionada. Sem inteligência artificial; funcionamento local.").pack(anchor="w")
            top = ttk.Frame(frame)
            top.pack(fill="x", pady=8)
            ttk.Button(top, text="1. Selecionar PROCURADORIA", command=lambda: self.safe(self.select)).pack(side="left")
            self.path = tk.StringVar(value="Nenhuma pasta selecionada")
            ttk.Label(top, textvariable=self.path, wraplength=800).pack(side="left", padx=10)
            panes = ttk.Panedwindow(frame, orient="horizontal")
            panes.pack(fill="both", expand=True)
            left, right = ttk.Frame(panes), ttk.Frame(panes)
            panes.add(left, weight=1)
            panes.add(right, weight=1)
            ttk.Label(left, text="Inventário atual — nomes completos").pack(anchor="w")
            self.inventory = ScrolledText(left, wrap="none", height=15, font=("Consolas", 10))
            self.inventory.pack(fill="both", expand=True)
            self.inventory.configure(state="disabled")
            leftbar = ttk.Frame(left)
            leftbar.pack(fill="x", pady=4)
            ttk.Button(leftbar, text="Copiar inventário", command=lambda: self.safe(self.copy)).pack(side="left")
            ttk.Button(leftbar, text="Atualizar", command=lambda: self.safe(self.refresh)).pack(side="left", padx=4)
            ttk.Label(right, text="2. Cole a cascata de destino (pastas vazias/novas com /)").pack(anchor="w")
            self.target = ScrolledText(right, wrap="none", height=15, font=("Consolas", 10))
            self.target.pack(fill="both", expand=True)
            ttk.Button(right, text="3. Analisar e gerar prévia", command=lambda: self.safe(self.analyze)).pack(anchor="w", pady=4)
            ttk.Label(frame, text="4. Marque as operações conferidas (clique na linha). Nenhuma vem autorizada.").pack(anchor="w", pady=(8, 2))
            tablebox = ttk.Frame(frame)
            tablebox.pack(fill="both", expand=True)
            self.table = ttk.Treeview(tablebox, columns=("check", "operation", "source", "dest"), show="headings", height=8)
            for col, title, width in (("check", "✓", 40), ("operation", "Ação", 95), ("source", "Origem", 380), ("dest", "Destino", 420)):
                self.table.heading(col, text=title)
                self.table.column(col, width=width, minwidth=35, stretch=col in ("source", "dest"))
            self.table.grid(row=0, column=0, sticky="nsew")
            sy, sx = ttk.Scrollbar(tablebox, orient="vertical", command=self.table.yview), ttk.Scrollbar(tablebox, orient="horizontal", command=self.table.xview)
            sy.grid(row=0, column=1, sticky="ns")
            sx.grid(row=1, column=0, sticky="ew")
            self.table.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
            tablebox.rowconfigure(0, weight=1)
            tablebox.columnconfigure(0, weight=1)
            self.table.bind("<ButtonRelease-1>", self.toggle)
            self.table.bind("<space>", self.toggle_keyboard)
            self.belongs = tk.BooleanVar()
            ttk.Checkbutton(frame, variable=self.belongs, text="Conferi: todos os arquivos marcados pertencem a este cliente e à PROCURADORIA. Outros clientes/setores ficarão para organização manual.").pack(anchor="w", pady=6)
            buttons = ttk.Frame(frame)
            buttons.pack(fill="x")
            ttk.Button(buttons, text="Marcar todas após conferir", command=self.check_all).pack(side="left")
            ttk.Button(buttons, text="Desmarcar todas", command=self.clear_checks).pack(side="left", padx=4)
            ttk.Button(buttons, text="5. Executar marcadas…", command=lambda: self.safe(self.execute)).pack(side="left", padx=10)
            ttk.Button(buttons, text="Desfazer última execução…", command=lambda: self.safe(self.undo)).pack(side="left")
            ttk.Button(buttons, text="Abrir histórico", command=lambda: self.safe(self.open_logs)).pack(side="right")
            self.status = tk.StringVar(value="Selecione uma PROCURADORIA para começar.")
            ttk.Label(frame, textvariable=self.status, wraplength=1050).pack(anchor="w", pady=(8, 0))

        def safe(self, action):
            self.window.configure(cursor="watch")
            self.window.update_idletasks()
            try:
                action()
            except Exception as e:
                self.status.set("Operação bloqueada ou interrompida. Consulte a mensagem.")
                messagebox.showerror("Organizador Documental", str(e), parent=self.window)
            finally:
                self.window.configure(cursor="")

        def invalidate(self):
            self.plan = None
            self.rows.clear()
            self.checked.clear()
            self.belongs.set(False)
            self.table.delete(*self.table.get_children())

        def select(self):
            path = filedialog.askdirectory(title="Selecione a PROCURADORIA do cliente")
            if path:
                selected = root_path(path)
                self.root = selected
                self.path.set(str(selected))
                self.refresh()

        def refresh(self):
            self.invalidate()
            if self.root is None:
                fail("Selecione a PROCURADORIA primeiro.")
            files, dirs, text = scan(self.root)
            self.inventory.configure(state="normal")
            self.inventory.delete("1.0", "end")
            self.inventory.insert("1.0", text)
            self.inventory.configure(state="disabled")
            self.status.set(f"{len(files)} arquivos e {len(dirs)} subpastas. Inventário atualizado.")

        def copy(self):
            if self.root is None:
                fail("Selecione uma pasta primeiro.")
            self.refresh()
            self.window.clipboard_clear()
            self.window.clipboard_append(self.inventory.get("1.0", "end-1c"))
            self.status.set("Inventário atualizado e copiado. Envie para análise e peça uma única cascata de PROCURADORIA, sem comentários.")

        def analyze(self):
            self.invalidate()
            if self.root is None:
                fail("Selecione uma pasta primeiro.")
            plan = analyze(self.root, self.target.get("1.0", "end-1c"))
            self.plan = plan
            for directory in plan.directories:
                row = self.table.insert("", "end", values=("☐", "Criar pasta", "", directory))
                self.rows[row] = ("dir", directory)
            for move in plan.moves:
                row = self.table.insert("", "end", values=("☐", "Mover", move.source, move.destination))
                self.rows[row] = ("move", move)
            self.status.set(f"Prévia: {len(plan.moves)} movimentos; {len(plan.directories)} pastas novas; {plan.unchanged} arquivos já no destino. Arquivos omitidos não serão movidos.")

        def mark(self, row):
            if row not in self.rows:
                return
            if row in self.checked:
                self.checked.remove(row)
            else:
                self.checked.add(row)
            self.table.set(row, "check", "☑" if row in self.checked else "☐")

        def toggle(self, event):
            if self.table.identify_region(event.x, event.y) in ("cell", "tree"):
                self.mark(self.table.identify_row(event.y))

        def toggle_keyboard(self, event):
            self.mark(self.table.focus())
            return "break"

        def check_all(self):
            self.checked = set(self.rows)
            for row in self.rows:
                self.table.set(row, "check", "☑")

        def clear_checks(self):
            self.checked.clear()
            for row in self.rows:
                self.table.set(row, "check", "☐")

        def execute(self):
            if not self.plan or self.target.get("1.0", "end-1c") != self.plan.text:
                fail("Analise a cascata novamente antes de executar.")
            if not self.checked or not self.belongs.get():
                fail("Marque operações e confirme que os documentos pertencem a este cliente/setor.")
            moves = [value for row, (kind, value) in self.rows.items() if row in self.checked and kind == "move"]
            dirs = [value for row, (kind, value) in self.rows.items() if row in self.checked and kind == "dir"]
            if not messagebox.askyesno("Confirmar execução", f"Pasta: {self.root}\n\nMover {len(moves)} arquivo(s) e criar as pastas marcadas/necessárias?\n\nNenhum arquivo será sobrescrito ou excluído. As pastas de origem permanecerão.", parent=self.window):
                return
            try:
                path = execute(self.plan, moves, dirs, self.journal)
            finally:
                self.invalidate()
            self.refresh()
            messagebox.showinfo("Execução concluída", f"Movimentações concluídas.\nRegistro persistente: {path}", parent=self.window)

        def undo(self):
            if self.root is None:
                fail("Selecione a mesma PROCURADORIA usada na execução.")
            path, record, todo = preview_undo(self.root, self.journal)
            dialog = tk.Toplevel(self.window)
            dialog.title("Prévia de desfazer — última execução")
            dialog.geometry("900x480")
            ttk.Label(dialog, text=f"Execução (UTC): {record['created']} — {len(todo)} arquivo(s) para devolver", padding=8).pack(anchor="w")
            text = ScrolledText(dialog, wrap="none", font=("Consolas", 10))
            text.pack(fill="both", expand=True, padx=8)
            text.insert("1.0", "\n\n".join(f"DE:   {m['destination']}\nPARA: {m['source']}" for m in todo) or "Não há arquivos para devolver; somente encerrar registro pendente.")
            text.configure(state="disabled")
            ttk.Label(dialog, text="Pastas criadas permanecerão. Arquivos alterados, ausentes ou com destino ocupado bloqueiam o desfazer.", padding=8).pack(anchor="w")

            def confirm():
                if messagebox.askyesno("Confirmar desfazer", "Devolver os arquivos exibidos aos locais originais?", parent=dialog):
                    count = undo(self.root, self.journal, path)
                    dialog.destroy()
                    self.refresh()
                    self.status.set(f"Desfazer concluído: {count} arquivo(s) devolvido(s). Pastas preservadas.")

            ttk.Button(dialog, text="Confirmar desfazer", command=lambda: self.safe(confirm)).pack(side="left", padx=8, pady=8)
            ttk.Button(dialog, text="Cancelar", command=dialog.destroy).pack(side="right", padx=8, pady=8)
            dialog.transient(self.window)
            dialog.grab_set()

        def open_logs(self):
            self.journal.folder.mkdir(parents=True, exist_ok=True)
            os.startfile(self.journal.folder)

    window = tk.Tk()
    App(window)
    window.mainloop()


if __name__ == "__main__":
    main()
