
class DummyProc:
    def __bool__(self): return False
    def terminate(self): pass
    def kill(self): pass
    def wait(self, timeout=None): pass
    def poll(self): return None

class DummyThread:
    def __bool__(self): return False
    def is_alive(self): return False
    def join(self, timeout=None): pass


class DummyProxy:
    def start(self):
        print("Dummy SSH proxy started (no real connection).")

    def stop(self):
        print("Dummy SSH proxy stopped.")

    def is_alive(self):
        return True