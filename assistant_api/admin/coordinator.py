"""Single-process read/write gate. Failed writes stay closed until repaired."""
from contextlib import contextmanager
from threading import Condition

class Busy(Exception):
    pass

class Coordinator:
    def __init__(self):
        self.condition = Condition()
        self.readers = {}
        self.blocked = set()
        self.writers = set()

    @contextmanager
    def read(self, mode):
        with self.condition:
            if mode in self.blocked:
                raise Busy()
            self.readers[mode] = self.readers.get(mode, 0) + 1
        try:
            yield
        finally:
            with self.condition:
                self.readers[mode] -= 1
                self.condition.notify_all()

    @contextmanager
    def write(self, mode):
        with self.condition:
            if mode in self.writers:
                raise Busy()
            self.writers.add(mode)
            self.blocked.add(mode)
            self.condition.wait_for(lambda: not self.readers.get(mode, 0))
        try:
            yield
        except BaseException:
            raise
        else:
            with self.condition:
                self.blocked.discard(mode)
        finally:
            with self.condition:
                self.writers.discard(mode)
                self.condition.notify_all()
