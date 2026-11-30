"""Organizador Documental Mattos 2.2 — catálogo local, leitura retomável e operações seguras."""
from __future__ import annotations

import argparse
import gc
import json
import os
import queue
import threading
import uuid
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

import mattos_core as core
import mattos_extract as extractor
from odm.storage import Store, Rows, PAGE_SIZE
from odm.indexer import Indexer
from odm.worker import CancelToken, Cancelled

_gc_workers, _gc_restore = 0, False


def hold_gui_gc():
    """Objetos Tcl de janelas anteriores só podem ser finalizados na thread da UI."""
    global _gc_workers, _gc_restore
    if _gc_workers == 0:
        _gc_restore = gc.isenabled()
        gc.collect()
        gc.disable()
    _gc_workers += 1


def release_gui_gc():
    global _gc_workers
    _gc_workers -= 1
    if _gc_workers == 0 and _gc_restore:
        gc.enable()
    gc.collect()


class App:
    def __init__(self, window, data_dir=None, demo=None):
        self.window = window
        self.data_dir = Path(data_dir or Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) /
                             "OrganizadorDocumentalMattos" / "v2")
        self.journal = core.Journal(self.data_dir / "historico")
        self.catalog = core.Catalog()
        self.report = {"rows": [], "errors": [], "hashes": False}
        self.index_store = Store(self.data_dir / "catalogo.sqlite3")
        self.indexer = Indexer(self.index_store)
        self.report_scope_ids = []
        self.page_after, self.page_history, self.display_rows = 0, [], []
        self.progress_messages = queue.Queue(maxsize=1)
        self.cancel_token = None
        self.results, self.pending, self.plan, self.history_map = [], {}, None, {}
        self.busy, self.messages, self.buttons = False, queue.Queue(), []
        self.config_path = self.data_dir / "escopos.json"
        self.pending_path = self.data_dir / "pendencias.json"
        self.content_options_path = self.data_dir / "conteudo.json"
        self.content_options = extractor.options_with_defaults(json.loads(self.content_options_path.read_text(encoding="utf-8")) if self.content_options_path.exists() else None)
        self.demo_sample = None
        if demo:
            if self.config_path.exists():
                core.fail("Use uma pasta de estado nova para a demonstração; o cadastro existente será preservado.")
            self.catalog, self.demo_sample = core.make_demo(demo)
            core.save_json(self.config_path, self.catalog.data())
        elif self.config_path.exists():
            self.catalog = core.Catalog((core.Scope(**s) for s in json.loads(self.config_path.read_text(encoding="utf-8"))), validate=False)
        if self.pending_path.exists():
            self.pending = json.loads(self.pending_path.read_text(encoding="utf-8"))
        window.title("Organizador Documental Mattos 2.2" + (" — DEMONSTRAÇÃO FICTÍCIA" if demo else ""))
        window.geometry("1240x850")
        window.minsize(980, 700)
        window.protocol("WM_DELETE_WINDOW", self.close)
        outer = ttk.Frame(window, padding=12)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="ASSESSORIA MATTOS  /  Organizador Documental 2.2",
                  font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(outer, text="Inventário • busca • operações em lote • auditoria • desfazer  |  Funcionamento local").pack(anchor="w", pady=(4, 10))
        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill="both", expand=True)
        self.scope_tab, self.inventory_tab, self.batch_tab, self.pending_tab, self.history_tab = [ttk.Frame(self.notebook, padding=10) for _ in range(5)]
        for frame, title in zip((self.scope_tab, self.inventory_tab, self.batch_tab, self.pending_tab, self.history_tab),
                                ("1  Clientes e setores", "2  Inventário e busca", "3  Simulação e execução", "4  Central de pendências", "5  Histórico e desfazer")):
            self.notebook.add(frame, text=title)
        self.build_scopes()
        self.build_inventory()
        self.build_batch()
        self.build_pending()
        self.build_history()
        self.status = tk.StringVar(value="Cadastre uma pasta de setor ou crie uma demonstração fictícia para começar.")
        ttk.Label(outer, textvariable=self.status, wraplength=1170, padding=(0, 8)).pack(fill="x")
        self.progress = ttk.Progressbar(outer, mode="indeterminate")
        self.progress.pack(fill="x")
        self.cancel_button = ttk.Button(outer, text="Pausar leitura", command=self.pause_reading, state="disabled")
        self.cancel_button.pack(anchor="e")
        self.render_scopes()
        self.render_pending()
        self.refresh_history()
        if self.demo_sample:
            self.set_requests(self.demo_sample)
            self.status.set("DEMONSTRAÇÃO: somente os clientes fictícios criados nesta sessão. Nenhuma pasta real foi cadastrada.")
        self.poll_id = self.window.after(100, self.poll)
        self.window.bind("<Destroy>", self.on_destroy, add="+")
        if self.index_store.path.exists() and self.catalog.scopes:
            self.show_index({"status": "saved"}, list(self.catalog.scopes))

    def button(self, parent, label, action, **pack):
        button = ttk.Button(parent, text=label, command=lambda: self.safe(action))
        button.pack(side="left", padx=(0, 6), pady=4, **pack)
        self.buttons.append(button)
        return button

    def table(self, parent, columns, height=14):
        box = ttk.Frame(parent)
        box.pack(fill="both", expand=True)
        tree = ttk.Treeview(box, columns=[c[0] for c in columns], show="headings", height=height, selectmode="extended")
        for key, label, width in columns:
            tree.heading(key, text=label)
            tree.column(key, width=width, minwidth=70, stretch=key in {"path", "destination", "detail"})
        sy, sx = ttk.Scrollbar(box, command=tree.yview), ttk.Scrollbar(box, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        tree.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        return tree

    def safe(self, fn):
        if self.busy:
            return
        try:
            fn()
        except Exception as e:
            self.error(e)

    def error(self, e):
        self.status.set("Operação bloqueada ou interrompida. Confira os detalhes.")
        messagebox.showerror("Organizador Documental Mattos", str(e), parent=self.window)

    def run(self, fn, done, cancel_token=None):
        self.busy = True
        self.cancel_token = cancel_token
        self.cancel_button.configure(state="normal" if cancel_token else "disabled")
        for button in self.buttons:
            button.configure(state="disabled")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.status.set("Processando… Aguarde a conclusão. O tempo depende dos arquivos e da sincronização.")
        hold_gui_gc()
        messages = self.messages
        def worker():
            try:
                messages.put((done, fn(), None))
            except Exception as e:
                messages.put((done, None, e))
        self.worker_thread = threading.Thread(target=worker, daemon=False)
        try:
            self.worker_thread.start()
        except BaseException:
            release_gui_gc()
            self.busy = False
            raise

    def poll(self):
        # A coleta explícita é feita aqui, na thread dona do Tcl. Objetos sem
        # ciclos continuam sendo liberados por contagem de referências no worker.
        if self.busy:
            self.gc_ticks = getattr(self, "gc_ticks", 0) + 1
            if self.gc_ticks % 10 == 0:
                gc.collect()
        try:
            info = self.progress_messages.get_nowait()
        except queue.Empty:
            pass
        else:
            if info.get("total") is not None:
                self.progress.stop()
                self.progress.configure(mode="determinate", maximum=max(1, info["total"]), value=info["processed"])
                eta = f" Estimativa: {info['eta']:.0f} s." if info.get("eta") is not None else ""
                self.status.set(f"{info['stage']}: {info['processed']:,} de {info['total']:,}; {info['rate']:.0f} itens/s." + eta)
            else:
                self.status.set(f"{info['stage']}: {info['processed']:,} itens; {info['rate']:.0f} itens/s. "
                                "O total será conhecido ao concluir a enumeração. Você pode pausar a leitura.")
        try:
            done, value, error = self.messages.get_nowait()
        except queue.Empty:
            pass
        else:
            # A mensagem é a última ação do worker. Esperar seu retorno impede
            # destruir uma janela enquanto callbacks ainda estão sendo liberados.
            self.worker_thread.join()
            release_gui_gc()
            self.busy = False
            self.progress.stop()
            self.cancel_button.configure(state="disabled")
            self.cancel_token = None
            for button in self.buttons:
                button.configure(state="normal")
            if isinstance(error, Cancelled):
                self.status.set("Leitura pausada. Resultados incompletos de duplicidade foram descartados; os documentos permanecem intactos.")
            elif error:
                self.invalidate()
                self.refresh_history()
                self.error(error)
            else:
                self.safe(lambda: done(value))
        self.poll_id = self.window.after(100, self.poll)

    def pause_reading(self):
        if self.cancel_token:
            self.cancel_token.cancel()
            self.cancel_button.configure(state="disabled")
            self.status.set("Pausa solicitada. Aguardando a leitura atual; o progresso confirmado será preservado.")

    def reading_progress(self, info):
        try:
            self.progress_messages.get_nowait()
        except queue.Empty:
            pass
        try:
            self.progress_messages.put_nowait(info)
        except queue.Full:
            pass

    def on_destroy(self, event):
        if event.widget == self.window and getattr(self, "poll_id", None):
            try:
                self.window.after_cancel(self.poll_id)
            except tk.TclError:
                pass
            self.poll_id = None

    def close(self):
        if self.busy:
            messagebox.showinfo("Processando", "Aguarde o término da operação antes de fechar.", parent=self.window)
        else:
            self.window.destroy()

    def build_scopes(self):
        ttk.Label(self.scope_tab, text="Cadastre a pasta de um setor de cada cliente. A busca global abrange somente os escopos cadastrados.").pack(anchor="w")
        ttk.Label(self.scope_tab, text="Selecione um ou mais escopos abaixo para inventariar, criar a estrutura ou limpar A.C.D. Sem seleção = todos.").pack(anchor="w", pady=(0, 8))
        self.scope_tree = self.table(self.scope_tab, [("id", "ID", 110), ("client", "Cliente", 210),
                                    ("sector", "Setor", 170), ("path", "Caminho completo", 640)])
        bar = ttk.Frame(self.scope_tab)
        bar.pack(fill="x")
        self.button(bar, "Cadastrar pasta de setor…", self.add_scope)
        self.button(bar, "Retirar do cadastro", self.remove_scope)
        self.button(bar, "Criar demonstração fictícia", self.new_demo)
        self.button(bar, "Inventariar selecionados/todos", self.scan)
        ttk.Label(self.scope_tab, text="Nenhuma pasta é acessada ao iniciar com cadastro vazio. Retirar do cadastro não apaga arquivos.\n"
                  "Caminhos Windows e unidades do Google Drive são locais; arquivos sob demanda precisam estar disponíveis.", wraplength=1080).pack(anchor="w", pady=10)

    def render_scopes(self):
        self.scope_tree.delete(*self.scope_tree.get_children())
        for scope in self.catalog.scopes.values():
            self.scope_tree.insert("", "end", iid=scope.id, values=(scope.id, scope.client, scope.sector, scope.path))

    def selected_scopes(self):
        ids = list(self.scope_tree.selection()) or list(self.catalog.scopes)
        if not ids:
            core.fail("Cadastre ao menos uma pasta de setor.")
        return ids

    def persist_scopes(self):
        core.save_json(self.config_path, self.catalog.data())
        self.invalidate()
        self.report = {"rows": [], "errors": [], "hashes": False}
        self.results = []
        self.render_results()
        self.render_scopes()

    def add_scope(self):
        path = filedialog.askdirectory(title="Escolha a pasta do SETOR de um cliente", parent=self.window)
        if not path:
            return
        client = simpledialog.askstring("Cliente", "Nome do cliente proprietário desta pasta:", parent=self.window)
        if not client:
            return
        sector = simpledialog.askstring("Setor", "Nome do setor (ex.: PROCURADORIA, FISCAL):", initialvalue=Path(path).name, parent=self.window)
        if not sector:
            return
        sid = "s_" + uuid.uuid4().hex[:8]
        self.catalog.add(core.Scope(sid, client, sector, path))
        self.persist_scopes()
        self.status.set("Escopo cadastrado. Inventarie para consultar os documentos.")

    def remove_scope(self):
        ids = list(self.scope_tree.selection())
        if not ids:
            core.fail("Selecione os escopos que deseja retirar do cadastro.")
        if messagebox.askyesno("Retirar do cadastro", "Retirar os escopos selecionados? O desfazer exige manter/restaurar o mesmo cadastro.\nNenhum documento será apagado.", parent=self.window):
            for sid in ids:
                del self.catalog.scopes[sid]
            self.persist_scopes()

    def new_demo(self):
        if self.catalog.scopes:
            core.fail("Para uma demonstração separada, abra iniciar_demonstracao.bat. O cadastro atual será preservado.")
        path = self.data_dir / "demonstracoes" / uuid.uuid4().hex[:8]
        self.catalog, sample = core.make_demo(path)
        self.persist_scopes()
        self.set_requests(sample)
        self.status.set("Demonstração criada com documentos fictícios. Clique em Inventariar.")

    def build_inventory(self):
        bar = ttk.Frame(self.inventory_tab)
        bar.pack(fill="x")
        self.button(bar, "Inventariar selecionados/todos", self.scan)
        self.hashes = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Calcular SHA-256", variable=self.hashes).pack(side="left", padx=8)
        self.hash_mode = tk.StringVar(value="Seletivo")
        ttk.Combobox(bar, textvariable=self.hash_mode, values=("Seletivo", "Completo"), state="readonly", width=10).pack(side="left")
        self.button(bar, "Exportar inventário…", self.export_inventory)
        searchbar = ttk.Frame(self.inventory_tab)
        searchbar.pack(fill="x", pady=6)
        self.query, self.extension, self.field = tk.StringVar(), tk.StringVar(), tk.StringVar(value="Caminho")
        ttk.Label(searchbar, text="Buscar:").pack(side="left")
        ttk.Entry(searchbar, textvariable=self.query, width=32).pack(side="left", padx=6)
        ttk.Combobox(searchbar, textvariable=self.field, values=("Caminho", "Nome", "Caminho relativo", "Cliente", "Setor"), width=15, state="readonly").pack(side="left")
        ttk.Label(searchbar, text="Extensão:").pack(side="left", padx=(10, 2))
        ttk.Entry(searchbar, textvariable=self.extension, width=8).pack(side="left")
        self.content = tk.BooleanVar(value=False)
        ttk.Checkbutton(searchbar, text="Conteúdo", variable=self.content).pack(side="left", padx=8)
        self.button(searchbar, "Buscar", self.find)
        self.button(searchbar, "Mostrar todos", lambda: self.show_report(self.report))
        contentbar = ttk.Frame(self.inventory_tab)
        contentbar.pack(fill="x")
        self.use_ocr = tk.BooleanVar(value=False)
        ttk.Checkbutton(contentbar, text="Usar OCR em português para imagens e PDFs (mais lento)", variable=self.use_ocr).pack(side="left", padx=(0, 8))
        self.button(contentbar, "Opções de conteúdo / OCR…", self.configure_content)
        self.inventory_tree = self.table(self.inventory_tab, [("client", "Cliente / setor", 250), ("name", "Nome completo", 260), ("type", "Tipo", 80),
                            ("size", "Bytes", 90), ("path", "Caminho completo", 760)])
        bar = ttk.Frame(self.inventory_tab)
        bar.pack(fill="x")
        self.button(bar, "Copiar caminhos", self.copy_paths)
        self.button(bar, "Copiar árvore", self.copy_tree)
        self.button(bar, "Detalhes / hash", self.details)
        self.button(bar, "Mover selecionados…", self.move_selected)
        self.button(bar, "Renomear por regra…", self.rename_selected)
        self.button(bar, "Exportar resultados…", lambda: self.export_rows(self.results))
        pager = ttk.Frame(self.inventory_tab)
        pager.pack(fill="x")
        self.button(pager, "Confirmar duplicatas", self.find_duplicates)
        self.button(pager, "Página anterior", self.previous_page)
        self.button(pager, "Próxima página", self.next_page)
        self.page_label = tk.StringVar(value="Até 500 itens por página.")
        ttk.Label(pager, textvariable=self.page_label).pack(side="left", padx=8)
        ttk.Label(self.inventory_tab, text="Conteúdo: PDF, DOCX, ODT e texto. Para digitalizações/imagens, marque Usar OCR. Limites e falhas geram avisos; OCR exige conferir o original.", wraplength=1110).pack(anchor="w", pady=6)
        ttk.Label(self.inventory_tab, text="Avisos de nomes e A.C.D usam uma amostra de até 500 itens. Confirmar duplicatas verifica todos os candidatos do escopo. Consulte a cobertura antes de concluir uma revisão.", wraplength=1110).pack(anchor="w")

    def scan(self):
        ids = self.selected_scopes()
        mode = ("all" if self.hash_mode.get() == "Completo" else "selective") if self.hashes.get() else "none"
        self.invalidate()
        token = CancelToken()
        self.run(lambda: self.indexer.scan(self.catalog, ids, mode, cancel=token, progress=self.reading_progress),
                 lambda result: self.show_index(result, ids), cancel_token=token)

    def show_index(self, result, ids):
        self.report_scope_ids = list(ids)
        errors = self.index_store.errors(ids)
        self.show_report({"version": core.VERSION, "created": core.now(), "rows": self.index_store.rows(ids),
                          "errors": errors, "hashes": False, "index_status": result["status"]})
        states = {"complete": "Inventário concluído", "paused": "Leitura pausada; Inventariar retoma o trabalho",
                  "partial": "Inventário parcial; dados anteriores foram preservados", "saved": "Catálogo salvo reaberto"}
        self.status.set(states.get(result["status"], result["status"]) +
                        ". O catálogo reflete a última leitura. Atualize-o após mudanças externas.")

    def show_report(self, report):
        self.report, self.results = report, report["rows"]
        self.render_results()
        if isinstance(report["rows"], Rows):
            sample = report["rows"][:PAGE_SIZE]
            self.merge_pending(core.diagnose({"rows": sample, "errors": report["errors"]}))
        else:
            self.merge_pending(core.diagnose(report))
        self.notebook.select(self.inventory_tab)
        self.status.set(f"{len(report['rows'])} itens inventariados; {len(report['errors'])} falhas de acesso. "
                        f"Hashes {'calculados' if report.get('hashes') else 'não solicitados'}. Consulte a central de pendências.")

    def render_results(self, reset=True):
        if reset:
            self.page_after, self.page_history = 0, []
        results, after = self.results, self.page_after
        if isinstance(results, Rows):
            self.run(lambda: (results.page(after=after, limit=PAGE_SIZE + 1), len(results)), self.render_page)
        else:
            self.render_page((results[after:after + PAGE_SIZE + 1], len(results)))

    def render_page(self, value):
        page, count = value
        self.display_rows, self.has_next = page[:PAGE_SIZE], len(page) > PAGE_SIZE
        self.inventory_tree.delete(*self.inventory_tree.get_children())
        for i, row in enumerate(self.display_rows):
            self.inventory_tree.insert("", "end", iid=str(i), values=(row["client"] + " / " + row["sector"], row["name"], "Pasta" if row["type"] == "dir" else "Arquivo", row["size"], row["path"]))
        self.page_label.set(f"Página {len(self.page_history) + 1} • {len(self.display_rows)} exibidos • {count:,} resultados")

    def next_page(self):
        if getattr(self, "has_next", False) and self.display_rows:
            self.page_history.append(self.page_after)
            self.page_after = self.display_rows[-1]["entry_id"] if isinstance(self.results, Rows) else self.page_after + PAGE_SIZE
            self.render_results(reset=False)

    def previous_page(self):
        if self.page_history:
            self.page_after = self.page_history.pop()
            self.render_results(reset=False)

    def selections(self):
        rows = [self.display_rows[int(i)] for i in self.inventory_tree.selection()]
        if not rows:
            core.fail("Selecione um ou mais itens no inventário.")
        return rows

    def find(self):
        field = {"Caminho": "path", "Nome": "name", "Caminho relativo": "relative", "Cliente": "client", "Setor": "sector"}[self.field.get()]
        if not self.content.get() and isinstance(self.report["rows"], Rows):
            self.results = self.index_store.rows(self.report_scope_ids, self.query.get(), field, self.extension.get())
            self.render_results()
            return
        args = (self.report, self.query.get(), field, self.extension.get(), self.content.get())
        def done(result):
            self.results, errors = result
            self.render_results()
            self.merge_pending([{"category": "Busca de conteúdo", "scope": "", **e} for e in errors])
            self.status.set(f"Busca: {len(self.results)} resultados; {len(errors)} avisos de leitura/OCR. Detalhes mostra trechos e páginas; veja pendências.")
        use_ocr, options = self.use_ocr.get(), dict(self.content_options)
        token = CancelToken()
        self.run(lambda: core.search(*args, ocr=use_ocr, extraction_options=options, limit=1000, cancel=token), done,
                 cancel_token=token)

    def find_duplicates(self):
        ids = self.report_scope_ids or self.selected_scopes()
        token = CancelToken()
        def done(result):
            self.results = self.index_store.rows(ids, duplicates=True)
            self.render_results()
            self.status.set(f"{result['groups']} grupos confirmados byte a byte no mesmo escopo. "
                            "Nenhum documento foi alterado. A confirmação vale para o momento da leitura.")
        self.run(lambda: self.indexer.verify_duplicates(self.catalog, ids, cancel=token, progress=self.reading_progress),
                 done, cancel_token=token)

    def configure_content(self):
        dialog = tk.Toplevel(self.window)
        dialog.title("Conteúdo e OCR — processamento somente local")
        values = {}
        labels = (("max_file_mb", "Tamanho máximo por documento (MiB)"), ("max_pages", "Páginas por PDF"),
                  ("timeout_seconds", "Tempo máximo por documento (segundos)"), ("ocr_dpi", "Resolução OCR (100 a 300 DPI)"),
                  ("tesseract", "Tesseract.exe (vazio = localizar automaticamente)"))
        for i, (key, label) in enumerate(labels):
            ttk.Label(dialog, text=label).grid(row=i, column=0, sticky="w", padx=10, pady=6)
            values[key] = tk.StringVar(value=str(self.content_options[key]))
            ttk.Entry(dialog, textvariable=values[key], width=55).grid(row=i, column=1, padx=10, pady=6)
        def choose():
            path = filedialog.askopenfilename(parent=dialog, title="Selecione tesseract.exe", filetypes=[("Executável", "*.exe")])
            if path:
                values["tesseract"].set(path)
        ttk.Button(dialog, text="Localizar Tesseract…", command=choose).grid(row=5, column=1, sticky="w", padx=10, pady=6)
        def diagnostics():
            config = {**self.content_options, "tesseract": values["tesseract"].get()}
            self.run(lambda: extractor.diagnostics(config), lambda result: self.text_dialog("Diagnóstico de conteúdo/OCR", json.dumps(result, ensure_ascii=False, indent=2)))
        ttk.Button(dialog, text="Verificar componentes", command=lambda: self.safe(diagnostics)).grid(row=5, column=0, padx=10, pady=6)
        def save():
            config = {**self.content_options, **{k: (v.get() if k == "tesseract" else int(v.get())) for k, v in values.items()}}
            self.content_options = extractor.options_with_defaults(config)
            core.save_json(self.content_options_path, self.content_options)
            dialog.destroy()
            self.status.set("Opções de conteúdo salvas. Os documentos originais são somente lidos; não há envio para a internet.")
        ttk.Button(dialog, text="Salvar opções", command=lambda: self.safe(save)).grid(row=6, columnspan=2, pady=10)

    def copy_paths(self):
        rows = self.selections()
        self.window.clipboard_clear()
        self.window.clipboard_append("\n".join(row["path"] for row in rows))
        self.status.set(f"{len(rows)} caminhos completos copiados.")

    def text_dialog(self, title, text):
        dialog = tk.Toplevel(self.window)
        dialog.title(title)
        dialog.geometry("1050x650")
        widget = ScrolledText(dialog, wrap="none", font=("Consolas", 10))
        widget.pack(fill="both", expand=True, padx=10, pady=10)
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        sx = ttk.Scrollbar(dialog, orient="horizontal", command=widget.xview)
        sx.pack(fill="x", padx=10)
        widget.configure(xscrollcommand=sx.set)
        ttk.Button(dialog, text="Fechar", command=dialog.destroy).pack(pady=8)
        return dialog

    def copy_tree(self):
        if len(self.report["rows"]) > 10000:
            core.fail("Para acervos acima de 10.000 itens, exporte o inventário em fluxo. A árvore textual não é carregada inteira na interface.")
        sid = self.choose_scope("Copiar árvore de um escopo inventariado")
        if not sid:
            return
        if not any(row["scope"] == sid for row in self.report["rows"]):
            core.fail("Inventarie esse escopo antes de copiar sua árvore.")
        text = core.tree_text(self.catalog, self.report, sid)
        self.window.clipboard_clear()
        self.window.clipboard_append(text)
        self.status.set("Árvore copiada com nomes completos. O inventário reflete a última atualização.")

    def details(self):
        row = self.selections()[0]
        self.text_dialog("Detalhes — caminho completo", json.dumps(row, ensure_ascii=False, indent=2))

    def choose_scope(self, title):
        scopes = list(self.catalog.scopes.values())
        if not scopes:
            core.fail("Cadastre uma pasta de setor primeiro.")
        class Choose(simpledialog.Dialog):
            def body(dialog, master):
                ttk.Label(master, text="Selecione o cliente e o setor:").pack(anchor="w", pady=6)
                dialog.choice = ttk.Combobox(master, state="readonly", width=100,
                    values=[f"{s.client} / {s.sector} — {s.path}" for s in scopes])
                dialog.choice.pack(fill="x", pady=6)
                dialog.choice.current(0)
                return dialog.choice
            def apply(dialog):
                dialog.result = scopes[dialog.choice.current()].id
        dialog = Choose(self.window, title)
        if dialog.result:
            self.catalog.get(dialog.result)
        return dialog.result

    def move_selected(self):
        rows = self.selections()
        sid = self.choose_scope("Escopo de destino")
        if not sid:
            return
        rel = simpledialog.askstring("Pasta de destino", "Pasta relativa ao escopo de destino (será criada se necessário):", parent=self.window)
        if not rel:
            return
        rel = core.relative(rel)
        self.set_requests([{"kind": "move", "scope": row["scope"], "source": row["relative"],
                            "target_scope": sid, "destination": rel + "/" + row["name"]} for row in rows])

    def rename_selected(self):
        rows = self.selections()
        dialog = tk.Toplevel(self.window)
        dialog.title("Regra de renomeação")
        values = {}
        for i, (key, label) in enumerate((("find", "Substituir texto (literal)"), ("replace", "Por"),
                                          ("prefix", "Prefixo"), ("suffix", "Sufixo antes da extensão"))):
            ttk.Label(dialog, text=label).grid(row=i, column=0, sticky="w", padx=10, pady=6)
            values[key] = tk.StringVar()
            ttk.Entry(dialog, textvariable=values[key], width=45).grid(row=i, column=1, padx=10, pady=6)
        def apply():
            requests = core.rename_requests(self.catalog, [(r["scope"], r["relative"]) for r in rows],
                                            **{k: v.get() for k, v in values.items()})
            self.set_requests(requests)
            dialog.destroy()
        ttk.Button(dialog, text="Gerar lote para simular", command=lambda: self.safe(apply)).grid(row=4, columnspan=2, pady=10)

    def build_batch(self):
        bar = ttk.Frame(self.batch_tab)
        bar.pack(fill="x")
        self.button(bar, "Importar lote JSON/CSV…", self.import_batch)
        self.button(bar, "Estrutura padrão", lambda: self.set_requests(core.structure_requests(self.selected_scopes())))
        self.button(bar, "Limpar subpastas vazias A.C.D", self.clean_batch)
        self.button(bar, "Usar cascata v1.1…", self.cascade)
        self.button(bar, "Exportar simulação…", self.export_plan)
        ttk.Label(self.batch_tab, text="1. Prepare o lote  →  2. Simule e confira caminhos completos  →  3. Aprove e execute. A simulação não altera o acervo.").pack(anchor="w", pady=6)
        panes = ttk.Panedwindow(self.batch_tab, orient="horizontal")
        panes.pack(fill="both", expand=True)
        left, right = ttk.Frame(panes), ttk.Frame(panes)
        panes.add(left, weight=1)
        panes.add(right, weight=1)
        ttk.Label(left, text="Lote de operações — JSON ou CSV").pack(anchor="w")
        self.request_text = ScrolledText(left, wrap="none", font=("Consolas", 10), undo=True)
        self.request_text.pack(fill="both", expand=True, padx=(0, 5))
        sx_left = ttk.Scrollbar(left, orient="horizontal", command=self.request_text.xview)
        sx_left.pack(fill="x", padx=(0, 5))
        self.request_text.configure(xscrollcommand=sx_left.set)
        self.request_text.bind("<<Modified>>", self.modified)
        ttk.Label(right, text="Prévia — nenhuma operação aprovada automaticamente").pack(anchor="w")
        self.preview = ScrolledText(right, wrap="none", font=("Consolas", 10), state="disabled")
        self.preview.pack(fill="both", expand=True)
        sx_right = ttk.Scrollbar(right, orient="horizontal", command=self.preview.xview)
        sx_right.pack(fill="x")
        self.preview.configure(xscrollcommand=sx_right.set)
        self.approved = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.batch_tab, variable=self.approved, text="Conferi todas as operações e o pertencimento dos documentos aos clientes/setores exibidos.").pack(anchor="w", pady=6)
        bar = ttk.Frame(self.batch_tab)
        bar.pack(fill="x")
        self.button(bar, "2. Simular lote", self.simulate)
        self.button(bar, "3. Executar lote aprovado…", self.execute)
        ttk.Label(self.batch_tab, text="Sem sobrescrita ou exclusão de documentos. Pastas inteiras preservam seus processos. Transferências exigem autorização específica.\n"
                  "Limpeza remove somente subpastas vazias de A.C.D; a raiz permanece. Operações entre volumes são bloqueadas.", wraplength=1100).pack(anchor="w", pady=6)

    def modified(self, event=None):
        if self.request_text.edit_modified():
            self.invalidate()
            self.request_text.edit_modified(False)

    def invalidate(self):
        self.plan = None
        if hasattr(self, "approved"):
            self.approved.set(False)
        if hasattr(self, "preview"):
            self.preview.configure(state="normal")
            self.preview.delete("1.0", "end")
            self.preview.configure(state="disabled")

    def set_requests(self, requests):
        self.invalidate()
        self.request_text.delete("1.0", "end")
        self.request_text.insert("1.0", json.dumps(requests, ensure_ascii=False, indent=2))
        self.request_text.edit_modified(False)
        self.notebook.select(self.batch_tab)
        self.status.set(f"Lote preparado com {len(requests)} solicitações. Simule antes de aprovar.")

    def clean_batch(self):
        ids = self.selected_scopes()
        self.run(lambda: core.cleanup_requests(self.catalog, ids), self.set_requests)

    def import_batch(self):
        path = filedialog.askopenfilename(parent=self.window, filetypes=[("Lotes", "*.json *.csv"), ("Todos", "*.*")])
        if path:
            self.set_requests(core.load_batch(Path(path).read_text(encoding="utf-8-sig")))

    def cascade(self):
        sid = self.choose_scope("Cascata v1.1 — escopo PROCURADORIA")
        if not sid:
            return
        dialog = tk.Toplevel(self.window)
        dialog.title("Cascata v1.1 — nomes exatos, sem comentários")
        dialog.geometry("850x600")
        editor = ScrolledText(dialog, wrap="none", font=("Consolas", 10))
        editor.pack(fill="both", expand=True, padx=10, pady=10)
        sx = ttk.Scrollbar(dialog, orient="horizontal", command=editor.xview)
        sx.pack(fill="x", padx=10)
        editor.configure(xscrollcommand=sx.set)
        editor.insert("1.0", "PROCURADORIA\n")
        def convert():
            text = editor.get("1.0", "end-1c")
            dialog.destroy()
            self.run(lambda: core.cascade_requests(self.catalog, sid, text), self.set_requests)
        ttk.Button(dialog, text="Converter para lote 2.0", command=lambda: self.safe(convert)).pack(pady=10)

    def simulate(self):
        text = self.request_text.get("1.0", "end-1c")
        requests = core.load_batch(text)
        self.invalidate()
        def done(plan):
            if self.request_text.get("1.0", "end-1c") != text:
                core.fail("O lote foi editado durante a simulação. Simule novamente.")
            self.plan, self.simulated_text = plan, text
            self.preview.configure(state="normal")
            self.preview.insert("1.0", core.describe(self.catalog, plan))
            self.preview.configure(state="disabled")
            self.status.set(f"Simulação pronta: {len(plan['operations'])} operações. Confira a prévia completa antes de aprovar.")
        self.run(lambda: core.simulate(self.catalog, requests), done)

    def execute(self):
        if not self.plan or self.request_text.get("1.0", "end-1c") != self.simulated_text or not self.approved.get():
            core.fail("Simule o lote atual, confira a prévia e marque a aprovação.")
        transfers = [op for op in self.plan["operations"] if op["scope"] != op["target_scope"]]
        if transfers:
            text = "\n\n".join(f"Operação {op['id']}: {self.catalog.get(op['scope']).label}\n→ {self.catalog.get(op['target_scope']).label}" for op in transfers)
            confirmation = simpledialog.askstring("Autorização explícita de transferências", text + "\n\nDigite AUTORIZO TRANSFERENCIAS para autorizar exatamente estas operações:", parent=self.window)
            if confirmation != "AUTORIZO TRANSFERENCIAS":
                return
        if not messagebox.askyesno("Executar lote aprovado", f"Executar as {len(self.plan['operations'])} operações da prévia?\n\nMantenha outros programas e sincronizadores sem alterar esses caminhos durante a execução.", parent=self.window):
            return
        plan = self.plan
        def done(path):
            self.invalidate()
            self.refresh_history()
            self.notebook.select(self.history_tab)
            self.status.set("Lote concluído. Atualize o inventário para auditar o resultado.")
            messagebox.showinfo("Lote concluído", "Registro persistente:\n" + core.full(path), parent=self.window)
        self.run(lambda: core.execute(self.catalog, plan, plan["approval"], self.journal, [op["id"] for op in transfers]), done)

    def export_plan(self):
        if not self.plan:
            core.fail("Simule um lote primeiro.")
        path = self.save_path("simulacao.json", ".json")
        if path:
            core.save_json(path, self.plan)
            self.status.set("Simulação exportada. Para reabrir, importe o campo requests e simule novamente.")

    def build_pending(self):
        ttk.Label(self.pending_tab, text="Diagnóstico assistido e anotações persistentes. Sugestões não executam alterações. Resolvida/adiada são decisões manuais.").pack(anchor="w", pady=(0, 8))
        self.pending_tree = self.table(self.pending_tab, [("state", "Situação", 100), ("category", "Categoria", 230), ("path", "Caminho / referência", 570), ("detail", "Observação", 440)])
        bar = ttk.Frame(self.pending_tab)
        bar.pack(fill="x")
        self.button(bar, "Adicionar pendência…", self.add_pending)
        self.button(bar, "Reabrir", lambda: self.set_pending_state("aberta"))
        self.button(bar, "Adiar", lambda: self.set_pending_state("adiada"))
        self.button(bar, "Marcar resolvida", lambda: self.set_pending_state("resolvida"))
        self.button(bar, "Detalhes", self.pending_details)
        self.button(bar, "Exportar…", lambda: self.export_rows(self.pending.values()))

    def merge_pending(self, items):
        for item in items:
            identifier = core.digest([item.get("category"), item.get("scope"), item.get("path"), item.get("error")])[:24]
            existing = self.pending.get(identifier, {})
            self.pending[identifier] = {**item, "state": existing.get("state", "aberta"),
                                        "first_seen": existing.get("first_seen", core.now()), "last_seen": core.now()}
        if items:
            core.save_json(self.pending_path, self.pending)
        self.render_pending()

    def render_pending(self):
        self.pending_tree.delete(*self.pending_tree.get_children())
        for identifier, item in self.pending.items():
            self.pending_tree.insert("", "end", iid=identifier, values=(item["state"], item["category"], item.get("path", ""), item.get("error", "")))

    def add_pending(self):
        note = simpledialog.askstring("Pendência manual", "Descreva a pendência e identifique o cliente/caminho:", parent=self.window)
        if note:
            self.merge_pending([{"category": "Anotação manual", "scope": "", "path": "", "error": note}])

    def set_pending_state(self, state):
        if not self.pending_tree.selection():
            core.fail("Selecione as pendências a atualizar.")
        for identifier in self.pending_tree.selection():
            self.pending[identifier]["state"] = state
            self.pending[identifier]["updated"] = core.now()
        core.save_json(self.pending_path, self.pending)
        self.render_pending()

    def pending_details(self):
        selected = self.pending_tree.selection()
        if not selected:
            core.fail("Selecione uma pendência.")
        self.text_dialog("Pendência — detalhes completos", json.dumps(self.pending[selected[0]], ensure_ascii=False, indent=2))

    def build_history(self):
        ttk.Label(self.history_tab, text="Histórico persistente. Selecione um lote para conferir o plano ou desfazer. Lotes posteriores do mesmo escopo devem ser desfeitos primeiro.", wraplength=1100).pack(anchor="w", pady=(0, 8))
        self.history_tree = self.table(self.history_tab, [("created", "Data (UTC)", 215), ("status", "Estado", 165), ("count", "Operações", 90), ("path", "Registro completo", 690)])
        bar = ttk.Frame(self.history_tab)
        bar.pack(fill="x")
        self.button(bar, "Atualizar histórico", self.refresh_history)
        self.button(bar, "Ver registro", self.history_details)
        self.button(bar, "Prévia de desfazer…", self.preview_undo)
        self.button(bar, "Comparar inventários JSON…", self.compare_inventory)
        self.button(bar, "Abrir pasta do histórico", self.open_history)
        ttk.Label(self.history_tab, text="Falhas acionam reversão automática quando possível. recovery_required/running exigem recuperação antes de novos lotes.\n"
                  "O histórico não guarda cópias dos documentos; arquivos alterados ou conflitos bloqueiam a reversão.", wraplength=1100).pack(anchor="w", pady=8)

    def refresh_history(self):
        self.history_map.clear()
        self.history_tree.delete(*self.history_tree.get_children())
        for i, (path, record) in enumerate(self.journal.records()):
            identifier = str(i)
            self.history_map[identifier] = (path, record)
            self.history_tree.insert("", "end", iid=identifier, values=(record["created"], record["status"], len(record["steps"]), core.full(path)))

    def selected_history(self):
        selection = self.history_tree.selection()
        if not selection:
            core.fail("Selecione um registro no histórico.")
        return self.history_map[selection[0]]

    def history_details(self):
        _, record = self.selected_history()
        self.text_dialog("Histórico — plano e resultado", json.dumps(record, ensure_ascii=False, indent=2))

    def preview_undo(self):
        path, _ = self.selected_history()
        def done(result):
            path, record, todo = result
            dialog = self.text_dialog("Prévia de desfazer", core.describe_undo(self.catalog, record, todo))
            def confirm():
                if self.busy:
                    return
                if messagebox.askyesno("Confirmar desfazer", f"Reverter {len(todo)} operações, devolvendo arquivos/pastas e recriando subpastas vazias removidas?", parent=dialog):
                    dialog.destroy()
                    self.run(lambda: core.undo(self.catalog, self.journal, path, core.digest(record)),
                             lambda count: self.after_undo(count))
            ttk.Button(dialog, text="Confirmar desfazer este lote", command=lambda: self.safe(confirm)).pack(pady=8)
        self.run(lambda: core.preview_undo(self.catalog, self.journal, path), done)

    def after_undo(self, count):
        self.invalidate()
        self.refresh_history()
        self.status.set(f"Desfazer concluído: {count} operações revertidas. Atualize o inventário.")

    def open_history(self):
        self.journal.folder.mkdir(parents=True, exist_ok=True)
        os.startfile(core.full(self.journal.folder))

    def save_path(self, name, extension):
        folder = self.data_dir / "relatorios"
        folder.mkdir(parents=True, exist_ok=True)
        path = filedialog.asksaveasfilename(parent=self.window, initialdir=str(folder), initialfile=name,
                                          defaultextension=extension, filetypes=[(extension, "*" + extension)])
        if path and any(core.beneath(path, s.root) for s in self.catalog.scopes.values()):
            core.fail("Salve o relatório fora das pastas de documentos cadastradas.")
        if path and (any(core.pathkey(path) == core.pathkey(p) for p in
                         (self.config_path, self.pending_path, self.content_options_path, self.index_store.path)) or
                     core.beneath(path, self.journal.folder)):
            core.fail("O relatório não pode substituir cadastro, configurações ou histórico.")
        return path

    def export_rows(self, rows):
        path = self.save_path("relatorio.csv", ".csv")
        if path:
            self.run(lambda: core.export_rows(path, rows),
                     lambda _: self.status.set("Relatório CSV exportado em fluxo com caminhos completos."))

    def export_inventory(self):
        path = self.save_path("inventario.json", ".json")
        if path:
            if isinstance(self.report["rows"], Rows):
                self.run(lambda: self.index_store.export_json(path, self.report_scope_ids),
                         lambda _: self.status.set("Inventário JSON exportado em fluxo para comparação posterior."))
            else:
                core.save_json(path, self.report)

    def compare_inventory(self):
        paths = []
        for title in ("Inventário ANTES", "Inventário DEPOIS"):
            path = filedialog.askopenfilename(title=title, parent=self.window, filetypes=[("JSON", "*.json")])
            if not path:
                return
            paths.append(path)
        before, after = [json.loads(Path(p).read_text(encoding="utf-8-sig")) for p in paths]
        result = core.compare(before, after)
        self.text_dialog("Auditoria antes / depois", json.dumps(result, ensure_ascii=False, indent=2))
        path = self.save_path("auditoria.json", ".json")
        if path:
            core.save_json(path, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", help="Pasta separada para cadastro, pendências e histórico.")
    parser.add_argument("--demo", help="Cria demonstração em pasta NOVA e cadastra somente seus clientes fictícios.")
    parser.add_argument("--demo-auto", action="store_true", help="Cria uma demonstração nova com estado isolado automaticamente.")
    args = parser.parse_args()
    if args.demo_auto:
        if args.demo or args.data_dir:
            parser.error("--demo-auto deve ser usado sozinho.")
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OrganizadorDocumentalMattos" / "v2" / "demonstracoes" / uuid.uuid4().hex[:12]
        args.demo, args.data_dir = str(base / "arquivos"), str(base / "estado")
    window = tk.Tk()
    try:
        App(window, args.data_dir, args.demo)
    except Exception as e:
        messagebox.showerror("Falha na inicialização", str(e), parent=window)
        window.destroy()
        raise SystemExit(1)
    window.mainloop()


if __name__ == "__main__":
    main()
