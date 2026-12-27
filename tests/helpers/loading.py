"""For the tests that open scans through the editor's server: it loads a scan on a thread of its own, which still writes into
the scan's app-cache after the request was answered. The test's folder can only be removed once that has ended."""
import threading


def finish(timeout: float = 60.0) -> None:
    """Waits for every openscan.Scan.load that still runs (Python names a thread after its target: "Thread-7 (load)")."""
    for thread in threading.enumerate():
        if thread.name.endswith("(load)"):
            thread.join(timeout)
            assert not thread.is_alive(), "a scan is still being loaded"
