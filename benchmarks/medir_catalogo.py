"""Mede somente fixtures sintéticas em work/. Não recebe uma pasta de documentos reais."""
from __future__ import annotations
import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import mattos_core as c
from odm.indexer import Indexer, UPSERT
from odm.storage import Store


def peak_mb():
    if os.name == "nt":
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        get_process = ctypes.windll.kernel32.GetCurrentProcess
        get_process.restype = wintypes.HANDLE
        get_info = ctypes.windll.psapi.GetProcessMemoryInfo
        get_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not get_info(get_process(), ctypes.byref(counters), counters.cb):
            raise ctypes.WinError()
        return counters.PeakWorkingSetSize / (1024 ** 2)
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def worker(mode, folder, size, state_tag="estado"):
    source, state = folder / "arquivos", folder / state_tag
    catalog = c.Catalog([c.Scope("fixture", "CLIENTE FICTÍCIO", "TESTE", str(source))])
    before_cpu, start = time.process_time(), time.perf_counter()
    extra = {}
    if mode == "anterior":
        report = c.inventory(catalog)
        total = len(report["rows"])
        assert not report["errors"]
        scan_elapsed = time.perf_counter() - start
        scan_cpu = time.process_time() - before_cpu
        scan_ram = peak_mb()
    else:
        store = Store(state / "catalogo.sqlite3")
        if mode != "registros":
            result = Indexer(store).scan(catalog)
            assert result["status"] == "complete", result
            total = len(store.rows())
        else:
            with store.writer_lock():
                store.initialize(catalog)
                for offset in range(0, size, 1000):
                    with store.connect() as db:
                        db.executemany(UPSERT, ({"scope": "fixture", "relative": f"documento_{n:08}.txt",
                            "path": str(source / f"documento_{n:08}.txt"), "name": f"documento_{n:08}.txt", "type": "file",
                            "extension": ".txt", "size": 32, "mtime_ns": 0, "stamp": "sintetico", "seen_job": "benchmark"}
                            for n in range(offset, min(size, offset + 1000))))
            total = len(store.rows())
            assert total == size
        scan_elapsed = time.perf_counter() - start
        scan_cpu = time.process_time() - before_cpu
        scan_ram = peak_mb()
        page_start = time.perf_counter()
        page = store.rows().page(limit=500)
        extra["pagina_500_ms"] = (time.perf_counter() - page_start) * 1000
        last = store.rows().page(after=max(0, total - 500), limit=500)
        assert page and last
        search_start = time.perf_counter()
        found = store.rows(query="00000042", field="name").page(limit=500)
        extra["busca_substring_ms"] = (time.perf_counter() - search_start) * 1000
        assert found or mode != "registros"
        extra["banco_mb"] = store.path.stat().st_size / (1024 ** 2)
        if mode != "registros":
            c.save_json(state / "escopos.json", catalog.data())
            import tkinter as tk
            from organizador_documental import App
            window = tk.Tk()
            window.withdraw()
            try:
                ui_start = time.perf_counter()
                app = App(window, state)
                deadline = time.monotonic() + 30
                while app.busy and time.monotonic() < deadline:
                    window.update()
                    time.sleep(.005)
                window.update()
                assert not app.busy
                extra["interface_abertura_ms"] = (time.perf_counter() - ui_start) * 1000
                extra["interface_itens_exibidos"] = len(app.display_rows)
                assert len(app.display_rows) <= 500
            finally:
                window.destroy()
    return {"modo": mode, "arquivos_fisicos": size if mode != "registros" else 0,
            "registros_sinteticos": size if mode == "registros" else 0, "itens": total,
            "segundos": scan_elapsed, "cpu_segundos": scan_cpu,
            "pico_ram_mb": scan_ram, "itens_por_segundo": total / scan_elapsed,
            "pico_ram_com_interface_mb": peak_mb(), **extra}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tamanhos", nargs="+", type=int, default=[1000, 10000])
    parser.add_argument("--registros", type=int, default=0, help="Ensaio separado, sem arquivos físicos, para paginação em escala.")
    parser.add_argument("--worker", choices=("anterior", "novo", "repetido", "registros"))
    parser.add_argument("--pasta", type=Path)
    parser.add_argument("--quantidade", type=int)
    parser.add_argument("--estado-tag", default="estado", help="Subpasta de estado exclusiva para repetir medições nas mesmas fixtures.")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.worker:
        assert args.pasta.is_relative_to(ROOT / "work"), "Benchmark fora de work/ bloqueado"
        if Path(args.estado_tag).name != args.estado_tag or args.estado_tag in {".", ".."}:
            parser.error("Subpasta de estado inválida.")
        print(json.dumps(worker(args.worker, args.pasta, args.quantidade, args.estado_tag), ensure_ascii=False))
        return
    base = ROOT / "work" / ("benchmark_" + time.strftime("%Y%m%d_%H%M%S"))
    base.mkdir(parents=True, exist_ok=False)
    measurements = []
    for size in args.tamanhos:
        if not 1 <= size <= 1000000:
            parser.error("Tamanho fora do limite sintético de 1 a 1.000.000.")
        folder = base / str(size)
        source = folder / "arquivos"
        source.mkdir(parents=True)
        for n in range(size):
            sub = source / f"lote_{n // 1000:05}"
            if n % 1000 == 0:
                sub.mkdir()
            (sub / f"documento_{n:08}.txt").write_bytes((f"DOCUMENTO FICTICIO {n:010}".encode()).ljust(32, b"."))
        print(json.dumps({"etapa": "fixture pronta", "arquivos": size}), flush=True)
        for mode in ("anterior", "novo", "repetido"):
            completed = subprocess.run([sys.executable, __file__, "--worker", mode, "--pasta", str(folder),
                                       "--quantidade", str(size)], capture_output=True, encoding="utf-8", check=True)
            value = json.loads(completed.stdout)
            measurements.append(value)
            print(json.dumps(value, ensure_ascii=False), flush=True)
            (base / "resultados.json").write_text(json.dumps(measurements, indent=2), encoding="utf-8")
    if args.registros:
        folder = base / "somente_registros"
        (folder / "arquivos").mkdir(parents=True)
        completed = subprocess.run([sys.executable, __file__, "--worker", "registros", "--pasta", str(folder),
                                   "--quantidade", str(args.registros)], capture_output=True, encoding="utf-8", check=True)
        value = json.loads(completed.stdout)
        measurements.append(value)
        print(json.dumps(value), flush=True)
    result = {"ambiente": {"sistema": platform.system(), "python": platform.python_version(),
                           "sqlite": sqlite3.sqlite_version}, "medicoes": measurements}
    (ROOT / "docs/engineering/medicoes.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
