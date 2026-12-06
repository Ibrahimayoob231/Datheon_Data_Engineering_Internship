"""Lock file so two runs (e.g. cron + manual) never overlap."""
from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path


class PipelineBusy(RuntimeError):
    pass


class RunLock:
    def __init__(self, path: Path, stale_minutes: int = 120) -> None:
        self.path, self.stale_seconds = Path(path), stale_minutes * 60

    def __enter__(self) -> "RunLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in (1, 2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                age = time.time() - self.path.stat().st_mtime
                if attempt == 1 and age > self.stale_seconds:   # crashed run left it behind
                    self.path.unlink(missing_ok=True)
                    continue
                raise PipelineBusy(f"another run is in progress (lock file {self.path.name}, "
                                   f"{int(age)}s old)")
            with os.fdopen(fd, "w") as f:
                f.write(f"pid={os.getpid()} started={datetime.now().isoformat(timespec='seconds')}\n")
            return self
        raise PipelineBusy("could not acquire lock")

    def __exit__(self, *exc) -> None:
        self.path.unlink(missing_ok=True)
