"""Cancelamento cooperativo e exclusão entre gravadores, sem encerrar processos à força."""
import os
import threading
from contextlib import contextmanager

from mattos_core import SafetyError


class Cancelled(Exception):
    """O usuário solicitou uma pausa em uma operação de leitura."""


class CancelToken:
    def __init__(self):
        self.event = threading.Event()

    def cancel(self):
        self.event.set()

    def check(self):
        if self.event.is_set():
            raise Cancelled("Pausa solicitada; o progresso confirmado foi preservado.")


@contextmanager
def file_lock(path):
    """O sistema operacional libera o bloqueio também após queda da instância."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, 2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise SafetyError("Outro inventário está usando este catálogo. Aguarde sua conclusão.") from error
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)
