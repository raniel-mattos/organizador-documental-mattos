"""Conector local somente de leitura. Não segue links, junções nem entradas especiais."""
import hashlib
import json
import os
import stat
from contextlib import contextmanager

import mattos_core as c

if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _BasicInfo(ctypes.Structure):
        _fields_ = [(name, ctypes.c_longlong) for name in
                    ("created", "accessed", "written", "changed")] + [("attributes", wintypes.DWORD)]

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _kernel.CreateFileW.restype = wintypes.HANDLE
    _kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _kernel.CloseHandle.argtypes = [wintypes.HANDLE]


def stamp(info):
    # IDs NTFS podem ultrapassar 64 bits; armazenar em JSON evita truncá-los no SQLite.
    return json.dumps([info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
                       info.st_ctime_ns], separators=(",", ":"))


def file_stamp(path, info=None, fd=None):
    info = info or c.native(path).lstat()
    if os.name != "nt":
        return stamp(info)
    # st_ctime no Python/Windows ainda pode representar criação. ChangeTime detecta
    # alterações mesmo quando alguém restaura o tamanho e a data de modificação.
    owned = fd is None
    handle = _kernel.CreateFileW(str(c.native(path)), 0x80, 7, None, 3, 0x02200000, None) if owned else msvcrt.get_osfhandle(fd)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        basic = _BasicInfo()
        if not _kernel.GetFileInformationByHandleEx(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic)):
            raise ctypes.WinError(ctypes.get_last_error())
        return json.dumps([info.st_dev, info.st_ino, info.st_size, basic.written, basic.changed], separators=(",", ":"))
    finally:
        if owned:
            _kernel.CloseHandle(handle)


@contextmanager
def stable_reader(path):
    """Confere caminho e descritor antes/depois da leitura; falha se houver mudança."""
    path = c.native(path)
    c.check_chain(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or c.link_blocked(path):
        c.fail("Leitura bloqueada: arquivo especial ou redirecionamento.")
    before_stamp = file_stamp(path, before)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as handle:
        opened = os.fstat(handle.fileno())
        opened_stamp = file_stamp(path, opened, handle.fileno())
        if opened_stamp != before_stamp:
            c.fail("Arquivo substituído antes da leitura; atualize o inventário.")
        yield handle, opened_stamp
        c.check_chain(path)
        if file_stamp(path, os.fstat(handle.fileno()), handle.fileno()) != opened_stamp or file_stamp(path) != opened_stamp:
            c.fail("Arquivo mudou durante a leitura; resultado descartado.")


def hash_file(path, token):
    digest, total = hashlib.sha256(), 0
    with stable_reader(path) as (handle, identity):
        while True:
            token.check()
            block = handle.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
            total += len(block)
    return identity, digest.hexdigest(), total


def equal_files(left, right, token):
    """Confirma igualdade byte a byte; um SHA-256 igual sozinho não decide."""
    equal = True
    with stable_reader(left["path"]) as (a, stamp_a), stable_reader(right["path"]) as (b, stamp_b):
        if stamp_a != left["stamp"] or stamp_b != right["stamp"]:
            c.fail("Candidato a duplicata mudou desde o inventário; inventarie novamente.")
        while True:
            token.check()
            block_a, block_b = a.read(1024 * 1024), b.read(1024 * 1024)
            if block_a != block_b:
                equal = False
                break
            if not block_a:
                break
    return equal


class LocalConnector:
    """Enumera uma pasta por vez, mantendo no máximo um iterador de diretório aberto."""
    def __init__(self, scope):
        self.scope = scope
        c.check_chain(scope.root)
        self.root_identity = c.dir_id(scope.root)

    def check_root(self):
        c.check_chain(self.scope.root)
        if c.dir_id(self.scope.root) != self.root_identity:
            c.fail("Raiz do escopo substituída durante a leitura; inventário interrompido.")

    def directory(self, relative):
        path = self.scope.root.joinpath(*relative.split("/")) if relative else self.scope.root
        self.check_root()
        c.check_chain(path)
        return path

    def entries(self, relative):
        folder = self.directory(relative)
        # A ordem física não é usada como checkpoint: a retomada repete só a pasta incompleta.
        with os.scandir(folder) as entries:
            for entry in entries:
                p = c.native(entry.path)
                try:
                    if c.link_blocked(p):
                        c.fail("Link, junção ou redirecionamento: não percorrido.")
                    # No Windows, DirEntry.stat pode devolver dev/ino=0; lstat identifica o arquivo.
                    info = p.lstat()
                    is_dir = stat.S_ISDIR(info.st_mode)
                    if not is_dir and not stat.S_ISREG(info.st_mode):
                        c.fail("Entrada especial: não inventariada.")
                    yield {"scope": self.scope.id, "relative": p.relative_to(self.scope.root).as_posix(),
                           "path": c.full(p), "name": entry.name, "type": "dir" if is_dir else "file",
                           "extension": p.suffix.lower() if not is_dir else "", "size": 0 if is_dir else info.st_size,
                           "mtime_ns": info.st_mtime_ns, "stamp": file_stamp(p, info) if not is_dir else stamp(info)}
                except (OSError, c.SafetyError) as error:
                    yield {"path": c.full(p), "error": str(error)}
