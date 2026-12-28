"""Thread-scoped browser interaction boundary for processing jobs."""
from contextlib import contextmanager
from contextvars import ContextVar
import threading

_adapter = ContextVar("splined_browser_adapter",default=None)
_provider_check = ContextVar("splined_provider_cancelled", default=None)

@contextmanager
def use_adapter(adapter):
    if _adapter.get() is not None:
        raise RuntimeError("A browser adapter is already active on this worker")
    token=_adapter.set(adapter)
    try: yield
    finally: _adapter.reset(token)

def active(): return _adapter.get() is not None


def search_stop_event():
    """Pass just the direct request's stop signal to HTTP worker threads."""
    event = getattr(_adapter.get(), "stop_event", None)
    return event if isinstance(event, threading.Event) else None


def provider_worker(work):
    """Carry only the originating operation's STOP check into a pool task."""
    check = getattr(_adapter.get(), "cancelled", None)
    if check is None:
        return work

    def run(item):
        token = _provider_check.set(check)
        try:
            return work(item)
        finally:
            _provider_check.reset(token)

    return run


def scan_preview():
    """Capture only the read-only presentation sink, never worker decision authority."""
    return getattr(_adapter.get(), "preview", None)


def emit(event,**payload):
    adapter=_adapter.get()
    if adapter is not None: adapter.emit(event,payload)

def cancelled():
    check = _provider_check.get()
    if check is not None:
        return check()
    adapter=_adapter.get()
    return bool(adapter and adapter.cancelled())

def read_input(prompt="",**context):
    adapter=_adapter.get()
    if adapter is None: raise RuntimeError("This operation requires an active browser job")
    return adapter.read(prompt,context)
