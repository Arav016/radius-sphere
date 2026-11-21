"""In-process stand-in for concurrent.futures.ProcessPoolExecutor.

sqlglot's optimizer and executor tests fan work out to a spawn-based process
pool sized to os.cpu_count(). Running the same work in-process keeps every
executed line visible to instrumentation and avoids paying for dozens of fresh
interpreters. Arguments, initializer arguments and results are still pickled
and unpickled, so a change that breaks picklability still fails as it would in
a real pool. Exceptions propagate through the Future just as with a pool.
"""

from __future__ import annotations

import concurrent.futures
import pickle
from concurrent.futures import Executor, Future


class InProcessPoolExecutor(Executor):
    def __init__(self, max_workers=None, mp_context=None, initializer=None, initargs=(),
                 *, max_tasks_per_child=None):
        self._initializer = initializer
        self._initargs = initargs
        self._initialized = False
        self._shutdown = False

    def submit(self, fn, /, *args, **kwargs):
        if self._shutdown:
            raise RuntimeError("cannot schedule new futures after shutdown")
        future: Future = Future()
        try:
            if not self._initialized:
                self._initialized = True
                if self._initializer is not None:
                    self._initializer(*pickle.loads(pickle.dumps(self._initargs)))
            fn = pickle.loads(pickle.dumps(fn))
            a, k = pickle.loads(pickle.dumps((args, kwargs)))
            result = fn(*a, **k)
            future.set_result(pickle.loads(pickle.dumps(result)))
        except Exception as error:  # noqa: BLE001 - delivered through the future
            # Only ordinary exceptions go through the future. A timeout
            # (pytest-timeout raises a BaseException in the main thread) or an
            # interrupt must end the test, as it would with a real pool where
            # the main thread is the one waiting; swallowing it here would let
            # the next task loop again with no alarm left.
            future.set_exception(error)
        return future

    def shutdown(self, wait=True, *, cancel_futures=False):
        self._shutdown = True


def install() -> None:
    concurrent.futures.ProcessPoolExecutor = InProcessPoolExecutor
    try:
        import concurrent.futures.process as process_module
        process_module.ProcessPoolExecutor = InProcessPoolExecutor
    except Exception:  # noqa: BLE001
        pass
