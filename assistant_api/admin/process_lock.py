"""Exclusive lifetime ownership of an admin-enabled database directory."""
from pathlib import Path

class ProcessLock:
    def __init__(self, path):
        self.path = Path(path)
        self.handle = None

    def acquire(self):
        if self.handle is not None:
            raise RuntimeError('Lock already held')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = self.path.open('a+b')
        try:
            if __import__('os').name == 'nt':
                import msvcrt
                if not self.path.stat().st_size:
                    f.write(b'0'); f.flush()
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            f.close()
            raise
        self.handle = f

    def close(self):
        if self.handle is not None:
            self.handle.close()
            self.handle = None


def cli_owner():
    """Hold ownership until interpreter exit; never run CLI against managed sources."""
    import atexit
    import os
    from paths import DB_DIR
    if os.getenv('RAG_ADMIN_ENABLED') == '1':
        raise SystemExit('Managed database: use administration API instead of CLI')
    lock = ProcessLock(DB_DIR / 'admin' / 'owner.lock')
    lock.acquire()
    atexit.register(lock.close)
