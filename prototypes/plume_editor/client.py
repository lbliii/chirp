"""Talk to the render worker: one child process, a time limit, a cache by content hash."""

import hashlib
import json
import queue
import shutil
import subprocess
import sys
import threading
from collections import OrderedDict
from pathlib import Path

WORKER = Path(__file__).with_name("worker.py")
NO_NETWORK = "(version 1)(allow default)(deny network*)"


class RenderStoppedError(RuntimeError):
    """The worker went past its time limit or memory cap and was replaced."""


class RenderWorker:
    def __init__(self, *, timeout: float = 5.0, memory_mb: int = 512, cache_size: int = 64) -> None:
        self.timeout = timeout
        self.memory_mb = memory_mb
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, dict] = OrderedDict()
        self._cache_size = cache_size
        self._next = 0
        self.restarts = 0

    def command(self) -> list[str]:
        cmd = [sys.executable, "-I", "-B", str(WORKER), str(self.memory_mb)]
        if sys.platform == "darwin" and shutil.which("sandbox-exec"):
            cmd = ["sandbox-exec", "-p", NO_NETWORK, *cmd]
        return cmd

    def _start(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self._lines = queue.Queue()
        proc = subprocess.Popen(  # noqa: S603 - fixed argv: this interpreter and the worker file
            self.command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            cwd="/",
        )
        lines = self._lines

        def pump() -> None:
            for line in proc.stdout or ():
                lines.put(line)
            lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        self._proc = proc
        return proc

    def _kill(self) -> None:
        if self._proc is not None:
            self._proc.kill()
            self._proc.wait()
            self._proc = None
            self.restarts += 1

    def request(self, payload: dict) -> dict:
        key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            proc = self._start()
            self._next += 1
            body = json.dumps({**payload, "id": self._next})
            if proc.stdin is None:
                self._kill()
                raise RenderStoppedError("render worker has no input pipe")
            try:
                proc.stdin.write(body + "\n")
                proc.stdin.flush()
                line = self._lines.get(timeout=self.timeout)
            except queue.Empty:
                self._kill()
                raise RenderStoppedError(f"render stopped after {self.timeout:g}s") from None
            except BrokenPipeError:
                line = None
            if line is None:
                self._kill()
                raise RenderStoppedError("render worker stopped (memory cap or crash)")
            reply = json.loads(line)
            if payload.get("kind") != "probe":
                self._cache[key] = reply
                if len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
            return reply

    def close(self) -> None:
        if self._proc is not None:
            self._proc.kill()
            self._proc.wait()
            self._proc = None
