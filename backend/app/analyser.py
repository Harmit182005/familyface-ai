"""Runs the face analysis in a separate, short-lived helper process (used on small servers such as Render's 512 MB).

OpenCV's face detector keeps memory it never gives back (about 20 MB per photo on Render), so a long scan in the web
server's own process grows until the host kills the whole server. Here the analysis runs in a helper process that is
replaced every few photos, and before each video. When a process ends, all its memory goes back to the system,
whatever leaked inside it.

The web server process never loads the face models, so it stays small. If one file still needs too much memory, the
system kills the helper (it volunteers to be killed first), not the web server: that file is marked as an error and the
scan simply goes on with a new helper.
"""
import multiprocessing as mp
import os
import time

RECYCLE_MB = int(os.environ.get("FAMILYFACE_HELPER_MAX_MB", "260"))   # replace the helper once it is this big
RECYCLE_EVERY = int(os.environ.get("FAMILYFACE_HELPER_FILES", "15"))  # ...or after this many files
FILE_TIMEOUT = 20 * 60                                                 # seconds one file may take (long videos)


class HelperDied(RuntimeError):
    pass


def _rss_mb() -> float:
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576
    except Exception:
        return 0.0


def _helper_main(conn):
    """The helper process: analyse the files the web server sends, one at a time."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")   # if memory runs out, the system kills this helper first, never the web server
    except OSError:
        pass
    import cv2
    cv2.setNumThreads(1)      # one thread: each extra OpenCV thread keeps its own buffers (and it isn't slower here)
    from . import db, pipeline
    while True:
        photo_id = conn.recv()
        if photo_id is None:
            return
        try:
            p = db.q1("SELECT * FROM photos WHERE id=?", (photo_id,))
            conn.send(("ok", pipeline.process_photo(p), _rss_mb()))
        except Exception as e:
            conn.send(("error", f"{type(e).__name__}: {e}"[:500], _rss_mb()))


class Analyser:
    """Hands files to the helper process and replaces the helper when it has grown or done enough work."""

    def __init__(self):
        self.proc = None
        self.conn = None
        self.files = 0
        self.rss = 0.0

    def _start(self):
        ctx = mp.get_context("spawn")   # a clean new process, not a copy of the web server's memory
        self.conn, child = ctx.Pipe()
        self.proc = ctx.Process(target=_helper_main, args=(child,), daemon=True, name="familyface-helper")
        self.proc.start()
        child.close()
        self.files, self.rss = 0, 0.0

    def stop(self):
        if not self.proc:
            return
        try:
            self.conn.send(None)
            self.proc.join(10)
        except Exception:
            pass
        if self.proc.is_alive():
            self.proc.kill()
            self.proc.join(5)
        self.conn.close()
        self.proc = self.conn = None

    def analyse(self, photo, is_video: bool) -> int:
        # a video needs the most room: start it in a fresh helper; otherwise replace the helper once it has grown
        if self.proc and (self.rss > RECYCLE_MB or self.files >= RECYCLE_EVERY or (is_video and self.files)):
            print(f"[scan] fresh helper process (old one: {self.files} files, {self.rss:.0f} MB)", flush=True)
            self.stop()
        if not self.proc:
            self._start()
        self.conn.send(photo["id"])
        deadline = time.time() + FILE_TIMEOUT
        while not self.conn.poll(1):
            if not self.proc.is_alive() or time.time() > deadline:
                code = self.proc.exitcode
                self.stop()
                if code is None:
                    raise HelperDied("Took too long to analyse, skipped")
                raise HelperDied("Ran out of memory while analysing this file, skipped"
                                 if code in (-9, 137) else f"The analysis stopped unexpectedly (code {code})")
        try:
            kind, value, self.rss = self.conn.recv()
        except EOFError:
            self.stop()
            raise HelperDied("Ran out of memory while analysing this file, skipped")
        self.files += 1
        if kind == "error":
            raise RuntimeError(value)
        return value


def use_helper(limit_mb) -> bool:
    """Small servers analyse in the helper process; FAMILYFACE_HELPER=1/0 forces it on/off."""
    v = os.environ.get("FAMILYFACE_HELPER", "")
    if v in ("0", "1"):
        return v == "1"
    return bool(limit_mb and limit_mb < 1024)
