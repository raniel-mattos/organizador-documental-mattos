"""Linha de comando em português para consultar e atualizar o catálogo, sem mover documentos."""
import argparse
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys

import mattos_core as c
from .indexer import Indexer
from .storage import Store
from .worker import CancelToken, Cancelled


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    default = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OrganizadorDocumentalMattos" / "v2"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cadastro", type=Path, default=default / "escopos.json", help="Cadastro explícito de clientes e setores.")
    parser.add_argument("--catalogo", type=Path, default=default / "catalogo.sqlite3", help="Catálogo em disco local, fora do acervo.")
    parser.add_argument("--escopo", action="append", help="Identificador do escopo; repita para selecionar vários.")
    commands = parser.add_subparsers(dest="command", required=True, title="comandos")
    scan = commands.add_parser("indexar", help="Atualizar metadados; retoma uma leitura interrompida.")
    scan.add_argument("--hash", choices=("nenhum", "seletivo", "completo"), default="nenhum", help="Seletivo lê apenas tamanhos repetidos no mesmo escopo.")
    scan.add_argument("--reiniciar", action="store_true", help="Começar um inventário novo, preservando o catálogo anterior até concluir.")
    scan.add_argument("--leitores", type=int, default=2, help="Paralelismo dos hashes: de 1 a 8 leitores.")
    find = commands.add_parser("buscar", help="Consultar metadados sem percorrer os documentos.")
    find.add_argument("texto", nargs="?", default="")
    find.add_argument("--campo", choices=("caminho", "nome", "relativo", "cliente", "setor"), default="caminho")
    find.add_argument("--extensao", default="")
    find.add_argument("--limite", type=int, default=100)
    find.add_argument("--apos", type=int, default=0, help="Chave do último item da página anterior.")
    commands.add_parser("duplicatas", help="Confirmar candidatos byte a byte; não exclui ou move arquivos.")
    commands.add_parser("resumo", help="Mostrar tamanho do catálogo e situação das leituras.")
    export = commands.add_parser("exportar", help="Exportar inventário JSON em fluxo.")
    export.add_argument("--saida", type=Path, required=True)
    args = parser.parse_args(argv)
    token = CancelToken()
    signal.signal(signal.SIGINT, lambda *_: token.cancel())
    try:
        store = Store(args.catalogo)
        if args.command in {"indexar", "duplicatas"}:
            records = json.loads(args.cadastro.read_text(encoding="utf-8-sig"))
            catalog = c.Catalog((c.Scope(**s) for s in records), validate=False)
            if args.escopo and not set(args.escopo) <= catalog.scopes.keys():
                c.fail("Um dos escopos solicitados não está cadastrado.")
            indexer = Indexer(store, workers=getattr(args, "leitores", 2))
            if args.command == "indexar":
                mode = {"nenhum": "none", "seletivo": "selective", "completo": "all"}[args.hash]
                result = indexer.scan(catalog, args.escopo, mode, cancel=token, resume=not args.reiniciar)
            else:
                result = indexer.verify_duplicates(catalog, args.escopo, cancel=token)
        elif args.command == "buscar":
            field = {"caminho": "path", "nome": "name", "relativo": "relative", "cliente": "client", "setor": "sector"}[args.campo]
            rows = store.rows(args.escopo, args.texto, field, args.extensao)
            page = rows.page(after=args.apos, limit=args.limite)
            result = {"itens": page, "apos": page[-1]["entry_id"] if page else None,
                      "observacao": "Metadados da última leitura; consulte resumo para identificar inventários parciais."}
        elif args.command == "exportar":
            store.export_json(args.saida, args.escopo)
            result = {"mensagem": "Inventário exportado em fluxo.", "saida": str(args.saida)}
        else:
            result = store.summary(args.escopo)
        print(json.dumps(result, ensure_ascii=False))
        return 2 if result.get("status") in {"partial", "paused"} else 0
    except (OSError, ValueError, sqlite3.Error, c.SafetyError, Cancelled) as error:
        print(json.dumps({"erro": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
