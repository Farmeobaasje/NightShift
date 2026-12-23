"""OS-released cross-process lease; crash cannot leave a permanent benchmark lock."""
from contextlib import contextmanager
from pathlib import Path
import os

def lock_file():
    from nightshift_intelligence_service import DATA
    DATA.mkdir(parents=True,exist_ok=True)
    return DATA/'benchmark.lease'

@contextmanager
def benchmark_lease():
    with lock_file().open('a+b') as handle:
        handle.seek(0,2)
        if handle.tell()==0:handle.write(b'0');handle.flush()
        handle.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as e:raise RuntimeError('Er loopt al een programmeerbenchmark; wacht of stop deze eerst') from e
        try:yield
        finally:
            handle.seek(0)
            if os.name=='nt':msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(handle,fcntl.LOCK_UN)

def require_no_benchmark():
    with benchmark_lease():pass
