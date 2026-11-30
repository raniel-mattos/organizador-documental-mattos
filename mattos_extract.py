"""Leitura local de PDF/Office/OCR em processo separado; originais são somente lidos."""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree

HOME = Path(__file__).resolve().parent
PDF_EXT = {".pdf"}
OFFICE_EXT = {".docx", ".odt"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
SUPPORTED = PDF_EXT | OFFICE_EXT | IMAGE_EXT
DEFAULTS = {"max_file_mb": 64, "max_pages": 200, "timeout_seconds": 120,
            "max_chars": 2_000_000, "ocr_dpi": 200, "tesseract": ""}


class ExtractionError(Exception):
    pass


def options_with_defaults(options=None):
    value = {**DEFAULTS, **(options or {})}
    for key, lo, hi in (("max_file_mb", 1, 1024), ("max_pages", 1, 2000),
                         ("timeout_seconds", 5, 1800), ("max_chars", 1000, 10_000_000), ("ocr_dpi", 100, 300)):
        if isinstance(value[key], bool) or not isinstance(value[key], (int, float)) or not lo <= value[key] <= hi:
            raise ExtractionError(f"Limite inválido: {key}.")
        value[key] = int(value[key])
    return value


def find_tesseract(configured=""):
    candidates = [configured, os.environ.get("MATTOS_TESSERACT", "")]
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(env):
            candidates.append(str(Path(os.environ[env]) / "Tesseract-OCR" / "tesseract.exe"))
    candidates.append(shutil.which("tesseract") or "")
    return next((str(Path(p).absolute()) for p in candidates if p and Path(p).is_file()), None)


def subprocess_flags():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def worker_python():
    executable = Path(sys.executable)
    if executable.stem.lower() == "pythonw":
        console = executable.with_name("python.exe")
        if console.is_file():
            return str(console)
    return str(executable)


def diagnostics(options=None):
    options = options_with_defaults(options)
    exe = find_tesseract(options["tesseract"])
    result = {"pdf": "PDFium incluído (Windows x64)", "office": "DOCX e ODT, sem abrir o Office",
              "ocr_executable": exe or "Tesseract não localizado", "portuguese_model": (HOME / "ocr_data/por.traineddata").is_file()}
    if exe:
        try:
            r = subprocess.run([exe, "--version"], capture_output=True, timeout=5, **subprocess_flags())
            result["ocr_version"] = r.stdout.decode("utf-8", "replace").splitlines()[0]
        except (OSError, subprocess.SubprocessError, IndexError) as e:
            result["ocr_error"] = str(e)
    return result


def _bitmap_bmp(bitmap, output):
    """BMP 24 bits, sem Pillow ou dependência vinculada a uma versão do Python."""
    width, height, stride = bitmap.width, bitmap.height, bitmap.stride
    channels = bitmap.n_channels
    if channels not in (3, 4) or bitmap.rev_byteorder:
        raise ExtractionError("Formato de bitmap inesperado.")
    rowbytes = (width * 3 + 3) & ~3
    size = rowbytes * height
    with Path(output).open("wb") as f:
        f.write(struct.pack("<2sIHHI", b"BM", size + 54, 0, 0, 54))
        # Altura negativa = linhas de cima para baixo, como o buffer do PDFium.
        f.write(struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 24, 0, size, 7874, 7874, 0, 0))
        data = bytes(bitmap.buffer)
        for y in range(height):
            row = data[y * stride:y * stride + width * channels]
            if channels == 4:
                rgb = bytearray(width * 3)
                rgb[0::3], rgb[1::3], rgb[2::3] = row[0::4], row[1::4], row[2::4]
                row = rgb
            f.write(row)
            f.write(b"\0" * (rowbytes - len(row)))


def _ocr(image_path, options, deadline):
    exe = find_tesseract(options["tesseract"])
    if not exe:
        raise ExtractionError("OCR indisponível: instale/localize o Tesseract em Opções de conteúdo.")
    model = HOME / "ocr_data/por.traineddata"
    if not model.is_file():
        raise ExtractionError("Modelo português ausente. Extraia o pacote completo, incluindo ocr_data.")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ExtractionError("Tempo limite do documento esgotado.")
    command = [exe, str(image_path), "stdout", "--tessdata-dir", str(model.parent), "-l", "por",
               "--oem", "1", "--psm", "3", "-c", "tessedit_create_tsv=1"]
    try:
        r = subprocess.run(command, capture_output=True, timeout=min(45, remaining), **subprocess_flags())
    except subprocess.TimeoutExpired as e:
        raise ExtractionError("Tempo limite de OCR atingido; conteúdo não completamente pesquisado.") from e
    if r.returncode:
        raise ExtractionError("Falha de OCR: " + r.stderr.decode("utf-8", "replace")[:500])
    if len(r.stdout) > options["max_chars"] * 30:
        raise ExtractionError("Saída de OCR excede o limite de segurança.")
    lines, scores, last_line = [], [], None
    for row in csv.DictReader(io.StringIO(r.stdout.decode("utf-8", "replace")), delimiter="\t"):
        word = row.get("text", "").strip()
        if not word:
            continue
        line = tuple(row.get(k) for k in ("page_num", "block_num", "par_num", "line_num"))
        if line != last_line:
            lines.append([])
            last_line = line
        lines[-1].append(word)
        try:
            score = float(row.get("conf", "-1"))
            if score >= 0:
                scores.append(score)
        except ValueError:
            pass
    return "\n".join(" ".join(line) for line in lines), round(sum(scores) / len(scores), 1) if scores else 0


def _office(path, options):
    with zipfile.ZipFile(path) as z:
        if path.suffix.lower() == ".docx":
            parts = [p for p in z.infolist() if p.filename == "word/document.xml" or
                     (p.filename.startswith(("word/header", "word/footer", "word/footnotes", "word/endnotes")) and p.filename.endswith(".xml"))]
            tags = {"t"}
        else:
            parts = [p for p in z.infolist() if p.filename == "content.xml"]
            tags = None
        if not parts:
            raise ExtractionError("Documento Office sem conteúdo principal reconhecível.")
        if sum(p.file_size for p in parts) > 32 * 1024 * 1024:
            raise ExtractionError("Conteúdo Office descompactado excede 32 MiB.")
        texts = []
        for part in parts:
            root = ElementTree.fromstring(z.read(part))
            if tags:
                text = " ".join(node.text or "" for node in root.iter() if node.tag.rsplit("}", 1)[-1] in tags)
            else:
                text = " ".join(root.itertext())
            texts.append(text)
        text = "\n".join(texts)
        warnings = []
        if len(text) > options["max_chars"]:
            warnings.append("Texto Office truncado pelo limite configurado; resultado parcial.")
        return {"units": [{"page": None, "text": text[:options["max_chars"]], "method": path.suffix[1:].upper()}], "warnings": warnings}


def _worker(path, enable_ocr, options):
    deadline = time.monotonic() + options["timeout_seconds"]
    if path.suffix in OFFICE_EXT:
        return _office(path, options)
    if path.suffix in IMAGE_EXT:
        if not enable_ocr:
            raise ExtractionError("Imagem não pesquisada: marque Usar OCR para reconhecer seu conteúdo.")
        text, score = _ocr(path, options, deadline)
        warnings = [] if text and score >= 70 else ["OCR vazio ou com baixa confiança; confira a imagem original."]
        if len(text) > options["max_chars"]:
            warnings.append("Texto OCR truncado pelo limite configurado; resultado parcial.")
        return {"units": [{"page": None, "text": text[:options["max_chars"]], "method": "OCR", "confidence": score}], "warnings": warnings}
    sys.path.insert(0, str(HOME / "vendor"))
    try:
        import pypdfium2 as pdfium
    except (ImportError, OSError) as e:
        raise ExtractionError("Leitor PDF indisponível. Use Windows/Python x64 e extraia a pasta vendor inteira.") from e
    units, warnings, chars = [], [], 0
    with pdfium.PdfDocument(str(path)) as document:
        limit = min(len(document), options["max_pages"])
        if limit < len(document):
            warnings.append(f"PDF com {len(document)} páginas: somente {limit} pesquisadas pelo limite configurado.")
        for i in range(limit):
            if time.monotonic() >= deadline:
                warnings.append(f"Tempo limite: páginas {i + 1} em diante não pesquisadas.")
                break
            with closing(document[i]) as page:
                with closing(page.get_textpage()) as textpage:
                    text = textpage.get_text_bounded()
                method, score = "PDF texto", None
                if enable_ocr:
                    try:
                        width, height = page.get_size()
                        scale = options["ocr_dpi"] / 72
                        if width * height * scale * scale > 16_000_000:
                            raise ExtractionError("Página muito grande para renderização OCR (limite 16 megapixels).")
                        image_path = path.parent / "pagina.bmp"
                        with closing(page.render(scale=scale, force_bitmap_format=pdfium.raw.FPDFBitmap_BGR)) as bitmap:
                            _bitmap_bmp(bitmap, image_path)
                        recognized, score = _ocr(image_path, options, deadline)
                        text += "\n" + recognized
                        method += " + OCR"
                        if not recognized or score < 70:
                            warnings.append(f"Página {i + 1}: OCR vazio/baixa confiança; confira o original.")
                    except (ExtractionError, OSError) as e:
                        warnings.append(f"Página {i + 1}: {e}")
                elif not text.strip():
                    warnings.append(f"Página {i + 1} sem camada de texto; ative OCR para pesquisar a imagem.")
                remaining = options["max_chars"] - chars
                units.append({"page": i + 1, "text": text[:remaining], "method": method, "confidence": score})
                chars += len(text)
                if chars > options["max_chars"]:
                    warnings.append("Limite de texto atingido; documento parcialmente pesquisado.")
                    break
    return {"units": units, "warnings": warnings}


def extract_document(source, enable_ocr=False, options=None):
    """Copia somente para temporário privado; lê e confere o original sem modificá-lo."""
    options = options_with_defaults(options)
    source = Path(source)
    if source.suffix.lower() not in SUPPORTED:
        raise ExtractionError("Formato sem extrator de conteúdo. DOC antigo deve ser convertido para DOCX/PDF.")
    before = source.stat()
    maximum = options["max_file_mb"] * 1024 * 1024
    if before.st_size > maximum:
        raise ExtractionError(f"Arquivo excede {options['max_file_mb']} MiB; ajuste Opções de conteúdo.")
    with tempfile.TemporaryDirectory(prefix="mattos_leitura_") as temporary:
        staged = Path(temporary) / ("documento" + source.suffix.lower())
        with source.open("rb") as original, staged.open("xb") as output:
            total = 0
            while block := original.read(1024 * 1024):
                total += len(block)
                if total > maximum:
                    raise ExtractionError("Arquivo cresceu durante a leitura; extração interrompida.")
                output.write(block)
        after = source.stat()
        attrs = ("st_dev", "st_ino", "st_size", "st_mtime_ns")
        if any(getattr(before, a) != getattr(after, a) for a in attrs):
            raise ExtractionError("Original mudou durante a leitura; atualize o inventário.")
        request = {"path": str(staged), "enable_ocr": bool(enable_ocr), "options": options}
        process = subprocess.Popen([worker_python(), "-B", str(Path(__file__).resolve()), "--worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **subprocess_flags())
        try:
            out, error = process.communicate(json.dumps(request).encode("utf-8"), timeout=options["timeout_seconds"] + 15)
        except subprocess.TimeoutExpired as e:
            try:
                if os.name == "nt":
                    subprocess.run([str(Path(os.environ.get("SystemRoot", "C:\\Windows")) / "System32/taskkill.exe"),
                                    "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=10, **subprocess_flags())
            except (OSError, subprocess.SubprocessError):
                pass
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate()
            raise ExtractionError("Leitor atingiu o tempo limite; processo encerrado e arquivo não completamente pesquisado.") from e
        if process.returncode:
            raise ExtractionError("Leitor encerrado com falha: " + error.decode("utf-8", "replace")[:400])
        try:
            result = json.loads(out.decode("utf-8"))
        except (ValueError, UnicodeError) as e:
            raise ExtractionError("Resposta inválida do leitor de conteúdo.") from e
        if "error" in result:
            raise ExtractionError(result["error"])
        final = source.stat()
        if any(getattr(before, a) != getattr(final, a) for a in attrs):
            raise ExtractionError("Original mudou durante a extração; resultado descartado.")
        return result


if __name__ == "__main__":
    if sys.argv[1:] != ["--worker"]:
        raise SystemExit("Este módulo é executado pelo Organizador Documental.")
    try:
        request = json.load(sys.stdin.buffer)
        result = _worker(Path(request["path"]), request["enable_ocr"], options_with_defaults(request["options"]))
    except Exception as error:
        result = {"error": f"Conteúdo indisponível/protegido/corrompido: {type(error).__name__}: {str(error)[:500]}"}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
