#!/usr/bin/env python3
"""
GustavoBot - a UCI chess agent that does not stop.

How it works
  1. It looks for Stockfish (see find_stockfish_candidates). If one works, the
     agent runs it as its "brain", tuned for maximum strength (all cores but
     one, big hash, Syzygy tablebases if a 'syzygy' folder exists).
  2. Safety net around Stockfish:
       - candidates are tried one by one (a build your CPU can't run is skipped);
       - if Stockfish crashes or hangs mid-game, the built-in engine answers the
         move on the spot and Stockfish is restarted and resynchronised;
       - if Stockfish cannot be restarted, the built-in engine plays on.
     So the agent never forfeits because of an engine failure.
  3. With no Stockfish at all it plays with its own engine (alpha-beta search,
     PeSTO evaluation + pawn structure, king shelter, rook files, mop-up).

Run it in any UCI tournament program (Cute Chess, Arena, Banksia, lichess-bot):
    python agent.py
Options:
    --stockfish PATH   use this Stockfish binary
    --builtin          force the built-in engine
    --threads N        Stockfish threads (default: all cores but one)
    --hash MB          Stockfish hash in MB (default: automatic)
    --overhead MS      safety margin per move in ms (default 100)
    --log FILE         write everything sent/received to FILE (debugging)
    --selftest         check the setup and exit
Requires: Python 3.8+ and `pip install chess` (only for the built-in engine;
the agent tries to install it by itself if it is missing and needed).
"""
import os
import sys
import time
import glob
import queue
import shutil
import platform
import threading
import subprocess
import traceback

AGENT_NAME = "GustavoBot 2.0"
AGENT_AUTHOR = "Gustavo Mota e Silva"
HERE = os.path.dirname(os.path.abspath(__file__))

_out_lock = threading.Lock()
_log_file = None


def log(msg):
    if _log_file:
        try:
            _log_file.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
            _log_file.flush()
        except (OSError, ValueError):
            pass


def out(line):
    with _out_lock:
        try:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except (OSError, ValueError):
            pass
    log(f"<< {line}")


def argval(argv, name, cast=str, default=None):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            try:
                return cast(argv[i + 1])
            except ValueError:
                pass
    return default


def load_chess(install=False):
    """Import python-chess; optionally try to pip-install it when missing."""
    try:
        import chess
        return chess
    except ImportError:
        pass
    if install:
        for extra in ([], ["--user"]):
            try:
                subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", *extra, "chess"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
                import importlib, site
                importlib.invalidate_caches()
                try:
                    if site.getusersitepackages() not in sys.path:
                        sys.path.append(site.getusersitepackages())
                except Exception:
                    pass
                import chess
                return chess
            except Exception:
                continue
    return None


# ---------------------------------------------------------------------------
# UCI helpers
# ---------------------------------------------------------------------------
GO_INTS = ("wtime", "btime", "winc", "binc", "movestogo", "movetime", "depth", "nodes")


def parse_go(tokens):
    p, i = {}, 0
    while i < len(tokens):
        t = tokens[i]
        if t in GO_INTS and i + 1 < len(tokens):
            try:
                p[t] = int(tokens[i + 1])
            except ValueError:
                pass
            i += 2
        elif t == "infinite":
            p["infinite"] = True; i += 1
        elif t == "ponder":
            p["ponder"] = True; i += 1
        else:
            i += 1
    return p


def white_to_move(position_line):
    """Side to move from a raw 'position ...' line (no board needed)."""
    try:
        t = position_line.split()
        n_moves = len(t) - t.index("moves") - 1 if "moves" in t else 0
        white = t[3] == "w" if len(t) > 3 and t[1] == "fen" else True
        return white if n_moves % 2 == 0 else not white
    except (ValueError, IndexError):
        return True


def setoption_name(tokens):
    try:
        i = tokens.index("name") + 1
        j = tokens.index("value") if "value" in tokens else len(tokens)
        return " ".join(tokens[i:j]).lower()
    except ValueError:
        return ""


# ---------------------------------------------------------------------------
# Part 1: Stockfish mode
# ---------------------------------------------------------------------------
SKIP_EXT = (".tar", ".zip", ".txt", ".md", ".nnue", ".pdb", ".dll", ".py", ".bat", ".sh",
            ".gz", ".7z", ".log", ".json", ".ini", ".sig")
BUILD_RANK = ("vnni512", "avx512", "avxvnni", "bmi2", "avx2", "sse41", "ssse3", "popcnt",
              "apple-silicon", "armv8", "x86-64")


def _build_score(path):
    name = os.path.basename(path).lower()
    for i, tag in enumerate(BUILD_RANK):
        if tag in name:
            return i
    return len(BUILD_RANK)


def find_stockfish_candidates(argv):
    """All plausible Stockfish binaries, best first: --stockfish, STOCKFISH_PATH,
    files named stockfish* next to this script (up to 3 folders deep), then PATH."""
    found = []

    def add(p):
        if p and os.path.isfile(p) and os.path.abspath(p) not in found:
            found.append(os.path.abspath(p))

    add(argval(argv, "--stockfish"))
    add(os.environ.get("STOCKFISH_PATH"))
    local = []
    base_depth = HERE.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(HERE):
        if root.count(os.sep) - base_depth >= 3:
            dirs[:] = []
        for f in files:
            lf = f.lower()
            if not lf.startswith("stockfish") or lf.endswith(SKIP_EXT):
                continue
            if platform.system() == "Windows" and not lf.endswith(".exe"):
                continue
            local.append(os.path.join(root, f))
    for p in sorted(local, key=lambda p: (_build_score(p), p)):
        add(p)
    add(shutil.which("stockfish"))
    for p in ("/usr/games/stockfish", "/usr/local/bin/stockfish", "/opt/homebrew/bin/stockfish",
              "/usr/bin/stockfish", "/snap/bin/stockfish"):
        add(p)
    return found


def ram_mb():
    try:
        system = platform.system()
        if system == "Linux":
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // (1024 * 1024)
        if system == "Darwin":
            return int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], timeout=5)) // (1024 * 1024)
        if system == "Windows":
            import ctypes

            class MEMSTAT(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong),
                            ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong),
                            ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong),
                            ("ev", ctypes.c_ulonglong)]
            m = MEMSTAT(); m.l = ctypes.sizeof(MEMSTAT)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.total) // (1024 * 1024)
    except Exception:
        pass
    return 4096


def best_settings(argv):
    cores = os.cpu_count() or 1
    threads = max(1, cores - 1) if cores > 2 else cores   # leave a core for the GUI/opponent
    threads = argval(argv, "--threads", int, threads)
    # hash: biggest power of two <= 1/4 of RAM, between 16 MB and 2048 MB
    hash_mb = 1 << max(4, min(11, (ram_mb() // 4).bit_length() - 1))
    hash_mb = argval(argv, "--hash", int, hash_mb)
    return max(1, threads), max(1, hash_mb)


class StockfishProxy:
    """Sits between the GUI and Stockfish. Passes everything through, and keeps
    enough state (last position, pending search) to recover from a crash/hang."""

    def __init__(self, candidates, argv):
        self.candidates = candidates
        self.argv = argv
        self.threads, self.hash_mb = best_settings(argv)
        self.overhead = argval(argv, "--overhead", int, 100)
        self.proc = None
        self.path = None
        self.hs = None                 # handshake queue while (re)starting
        self.banner = []
        self.options = {}              # option name -> raw setoption line from the GUI
        self.position = None           # last raw 'position ...' line
        self.pending = None            # params dict of the search in progress
        self.watchdog = None
        self.lock = threading.RLock()  # serialises commands and recovery
        self.plock = threading.Lock()  # guards self.pending
        self.quitting = False
        self.fb = None                 # built-in engine used for emergencies
        self.dead = False              # True once we gave up on Stockfish
        threading.Thread(target=self._prewarm, daemon=True).start()

    # ---- built-in engine for emergencies -----------------------------------
    def _prewarm(self):
        try:
            self._get_fb(install=True)
        except Exception:
            log("prewarm failed: " + traceback.format_exc())

    def _get_fb(self, install=False):
        if self.fb is None:
            chess = load_chess(install)
            if chess is None:
                return None
            self.fb = BuiltinEngine(chess)
            self.fb.move_overhead = self.overhead
        return self.fb

    def _fallback_move(self, params):
        """Move from the built-in engine for the position we last received."""
        try:
            fb = self._get_fb()
            if fb is None or not self.position:
                return None
            fb.halt()
            fb.set_position(self.position.split()[1:])
            white = fb.board.turn
            mine = params.get("wtime" if white else "btime")
            inc = params.get("winc" if white else "binc", 0) or 0
            if "movetime" in params:
                budget = params["movetime"]
            elif mine is not None:
                budget = mine / 30 + inc * 0.75
                budget = min(budget, mine * 0.1)
            else:
                budget = 1000
            budget = int(max(60 + fb.move_overhead, min(budget + fb.move_overhead, 4000)))
            return fb.quick_move(budget)
        except Exception:
            log("fallback failed: " + traceback.format_exc())
            return None

    # ---- process management -------------------------------------------------
    def start(self):
        for path in self.candidates:
            if self._spawn(path):
                self.path = path
                return True
        return False

    def _raw_send(self, proc, line):
        try:
            proc.stdin.write(line + "\n")
            proc.stdin.flush()
            log(f">> {line}")
            return True
        except (OSError, ValueError):
            return False

    def _send(self, line):
        p = self.proc
        return bool(p) and self._raw_send(p, line)

    def _kill(self, proc):
        if proc is None:
            return
        try:
            proc.kill()
        except OSError:
            pass

    def _spawn(self, path):
        proc = None
        try:
            if platform.system() != "Windows":
                os.chmod(path, os.stat(path).st_mode | 0o111)
            kw = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}
            proc = subprocess.Popen([path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                    cwd=os.path.dirname(path) or None, **kw)
        except OSError:
            return False
        q = queue.Queue()
        self.proc, self.hs = proc, q
        threading.Thread(target=self._reader, args=(proc,), daemon=True).start()
        try:
            self._raw_send(proc, "uci")
            banner = self._wait(q, "uciok", 20)
            if banner is None:
                raise RuntimeError("no uciok")
            if not self.banner:
                self.banner = [l for l in banner if l.startswith(("id ", "option "))]
            names = {l.split(" type ")[0][len("option name "):].lower()
                     for l in banner if l.startswith("option name ")}
            setopt = lambda n, v: self._raw_send(proc, f"setoption name {n} value {v}")
            if "threads" in names:
                setopt("Threads", self.threads)
            if "hash" in names:
                setopt("Hash", self.hash_mb)
            if "move overhead" in names:
                setopt("Move Overhead", self.overhead)
            syz = os.path.join(HERE, "syzygy")
            if "syzygypath" in names and os.path.isdir(syz):
                setopt("SyzygyPath", syz)
            for line in list(self.options.values()):   # GUI options win over our defaults
                self._raw_send(proc, line)
            self._raw_send(proc, "isready")
            if self._wait(q, "readyok", 30) is None:
                raise RuntimeError("no readyok")
        except Exception:
            log("spawn failed: " + path)
            self.proc, self.hs = None, None
            self._kill(proc)
            return False
        self.hs = None
        log(f"Stockfish ready: {path} (threads={self.threads}, hash={self.hash_mb})")
        return True

    @staticmethod
    def _wait(q, token, timeout):
        lines, end = [], time.time() + timeout
        while True:
            try:
                line = q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                return None
            if line is None:
                return None
            if line == token:
                return lines
            lines.append(line)

    def _reader(self, proc):
        try:
            for line in proc.stdout:
                self._on_line(proc, line.rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        self._on_exit(proc)

    def _on_line(self, proc, line):
        if proc is not self.proc:
            return
        hs = self.hs
        if hs is not None:
            hs.put(line)
            return
        log(f"SF {line}")
        if line.startswith("bestmove"):
            with self.plock:
                if self.pending is None:       # stale answer: already handled
                    return
                self.pending = None
                self._cancel_watchdog()
                out(line)
            return
        out(line)

    def _on_exit(self, proc):
        hs = self.hs
        if hs is not None and proc is self.proc:
            hs.put(None)
            return
        with self.lock:
            if proc is not self.proc or self.quitting:
                return
            log("Stockfish exited unexpectedly")
            self._recover()

    def _recover(self):
        """Called with self.lock held after Stockfish died or was killed."""
        self._cancel_watchdog()
        with self.plock:
            pend = self.pending
        if pend is not None and not (pend.get("infinite") or pend.get("ponder")):
            mv = self._fallback_move(pend)
            if mv:
                with self.plock:
                    if self.pending is pend:
                        self.pending = None
                        out(f"bestmove {mv}")
        self.proc = None
        order = [self.path] + [c for c in self.candidates if c != self.path]
        ok = False
        for path in order * 2:
            if self._spawn(path):
                self.path, ok = path, True
                break
        with self.plock:
            pend = self.pending
        if ok:
            if self.position:
                self._send(self.position)
            if pend is not None:
                self._send(pend["_raw"])
                self._arm_watchdog(pend)
            return
        log("could not restart Stockfish: switching to built-in engine")
        fb = self._get_fb(install=True)
        if fb is None:
            sys.stderr.write("Stockfish failed and python-chess is missing: cannot continue.\n")
            os._exit(1)
        self.dead = True
        if self.position:
            fb.handle_line(self.position)
        if pend is not None:
            with self.plock:
                self.pending = None
            fb.handle_line(pend["_raw"])

    # ---- watchdog: if Stockfish never answers, answer ourselves -------------
    def _arm_watchdog(self, params):
        self._cancel_watchdog()
        if params.get("infinite") or params.get("ponder"):
            return
        ov = self.overhead
        if "movetime" in params:
            limit = params["movetime"] + 300
        else:
            white = white_to_move(self.position) if self.position else True
            left = params.get("wtime" if white else "btime")
            if left is None:
                return
            limit = left - ov * 0.5 if params.get("movestogo") == 1 else min(left * 0.6, left - ov * 0.5)
        t = threading.Timer(max(0.05, limit / 1000.0), self._watchdog_fire, args=(params,))
        t.daemon = True
        self.watchdog = t
        t.start()

    def _cancel_watchdog(self):
        t, self.watchdog = self.watchdog, None
        if t:
            t.cancel()

    def _watchdog_fire(self, params):
        with self.lock:
            with self.plock:
                if self.pending is not params:
                    return
            log("watchdog: Stockfish did not answer in time")
            proc = self.proc
            mv = self._fallback_move(params)
            if mv:
                with self.plock:
                    if self.pending is params:
                        self.pending = None
                        out(f"bestmove {mv}")
            self._kill(proc)       # its reader then triggers _recover()

    # ---- GUI side ------------------------------------------------------------
    def banner_to_gui(self):
        out(f"id name {AGENT_NAME}")
        out(f"id author {AGENT_AUTHOR}")
        for l in self.banner:
            if l.startswith("option "):
                out(l)
        out("uciok")

    def handle(self, line):
        """Returns True when the GUI asked us to quit."""
        tokens = line.split()
        cmd = tokens[0]
        with self.lock:
            if self.dead:
                return self.fb.handle_line(line)
            if cmd == "uci":
                self.banner_to_gui()
            elif cmd == "setoption":
                name = setoption_name(tokens)
                if name:
                    self.options[name] = line
                self._send(line)
            elif cmd == "position":
                self.position = line
                self._send(line)
            elif cmd == "ucinewgame":
                self.position = None
                self._send(line)
            elif cmd == "go":
                params = parse_go(tokens[1:])
                params["_raw"] = line
                with self.plock:
                    self.pending = params
                self._arm_watchdog(params)
                self._send(line)
            elif cmd == "quit":
                self.quitting = True
                self._cancel_watchdog()
                self._send("quit")
                return True
            else:                       # isready, stop, ponderhit, d, ...
                self._send(line)
        return False

    def run(self):
        for raw in sys.stdin:
            line = raw.strip()
            if not line:
                continue
            log(f">> GUI {line}")
            try:
                if self.handle(line):
                    break
            except Exception:
                log("handler error: " + traceback.format_exc())
        self.quitting = True
        self._cancel_watchdog()
        if self.fb:
            self.fb.halt()
        p = self.proc
        if p:
            self._raw_send(p, "quit")
            try:
                p.wait(timeout=2)
            except Exception:
                self._kill(p)


# PeSTO piece values and piece-square tables (tables listed from a8 to h1)
MG_VAL = [0, 82, 337, 365, 477, 1025, 0]
EG_VAL = [0, 94, 281, 297, 512, 936, 0]
PHASE = [0, 0, 1, 1, 2, 4, 0]
MG_T = {
    1: [0, 0, 0, 0, 0, 0, 0, 0, 98, 134, 61, 95, 68, 126, 34, -11, -6, 7, 26, 31, 65, 56, 25, -20,
        -14, 13, 6, 21, 23, 12, 17, -23, -27, -2, -5, 12, 17, 6, 10, -25, -26, -4, -4, -10, 3, 3, 33, -12,
        -35, -1, -20, -23, -15, 24, 38, -22, 0, 0, 0, 0, 0, 0, 0, 0],
    2: [-167, -89, -34, -49, 61, -97, -15, -107, -73, -41, 72, 36, 23, 62, 7, -17, -47, 60, 37, 65, 84, 129, 73, 44,
        -9, 17, 19, 53, 37, 69, 18, 22, -13, 4, 16, 13, 28, 19, 21, -8, -23, -9, 12, 10, 19, 17, 25, -16,
        -29, -53, -12, -3, -1, 18, -14, -19, -105, -21, -58, -33, -17, -28, -19, -23],
    3: [-29, 4, -82, -37, -25, -42, 7, -8, -26, 16, -18, -13, 30, 59, 18, -47, -16, 37, 43, 40, 35, 50, 37, -2,
        -4, 5, 19, 50, 37, 37, 7, -2, -6, 13, 13, 26, 34, 12, 10, 4, 0, 15, 15, 15, 14, 27, 18, 10,
        4, 15, 16, 0, 7, 21, 33, 1, -33, -3, -14, -21, -13, -12, -39, -21],
    4: [32, 42, 32, 51, 63, 9, 31, 43, 27, 32, 58, 62, 80, 67, 26, 44, -5, 19, 26, 36, 17, 45, 61, 16,
        -24, -11, 7, 26, 24, 35, -8, -20, -36, -26, -12, -1, 9, -7, 6, -23, -45, -25, -16, -17, 3, 0, -5, -33,
        -44, -16, -20, -9, -1, 11, -6, -71, -19, -13, 1, 17, 16, 7, -37, -26],
    5: [-28, 0, 29, 12, 59, 44, 43, 45, -24, -39, -5, 1, -16, 57, 28, 54, -13, -17, 7, 8, 29, 56, 47, 57,
        -27, -27, -16, -16, -1, 17, -2, 1, -9, -26, -9, -10, -2, -4, 3, -3, -14, 2, -11, -2, -5, 2, 14, 5,
        -35, -8, 11, 2, 8, 15, -3, 1, -1, -18, -9, 10, -15, -25, -31, -50],
    6: [-65, 23, 16, -15, -56, -34, 2, 13, 29, -1, -20, -7, -8, -4, -38, -29, -9, 24, 2, -16, -20, 6, 22, -22,
        -17, -20, -12, -27, -30, -25, -14, -36, -49, -1, -27, -39, -46, -44, -33, -51, -14, -14, -22, -46, -44, -30, -15, -27,
        1, 7, -8, -64, -43, -16, 9, 8, -15, 36, 12, -54, 8, -28, 24, 14],
}
EG_T = {
    1: [0, 0, 0, 0, 0, 0, 0, 0, 178, 173, 158, 134, 147, 132, 165, 187, 94, 100, 85, 67, 56, 53, 82, 84,
        32, 24, 13, 5, -2, 4, 17, 17, 13, 9, -3, -7, -7, -8, 3, -1, 4, 7, -6, 1, 0, -5, -1, -8,
        13, 8, 8, 10, 13, 0, 2, -7, 0, 0, 0, 0, 0, 0, 0, 0],
    2: [-58, -38, -13, -28, -31, -27, -63, -99, -25, -8, -25, -2, -9, -25, -24, -52, -24, -20, 10, 9, -1, -9, -19, -41,
        -17, 3, 22, 22, 22, 11, 8, -18, -18, -6, 16, 25, 16, 17, 4, -18, -23, -3, -1, 15, 10, -3, -20, -22,
        -42, -20, -10, -5, -2, -20, -23, -44, -29, -51, -23, -15, -22, -18, -50, -64],
    3: [-14, -21, -11, -8, -7, -9, -17, -24, -8, -4, 7, -12, -3, -13, -4, -14, 2, -8, 0, -1, -2, 6, 0, 4,
        -3, 9, 12, 9, 14, 10, 3, 2, -6, 3, 13, 19, 7, 10, -3, -9, -12, -3, 8, 10, 13, 3, -7, -15,
        -14, -18, -7, -1, 4, -9, -15, -27, -23, -9, -23, -5, -9, -16, -5, -17],
    4: [13, 10, 18, 15, 12, 12, 8, 5, 11, 13, 13, 11, -3, 3, 8, 3, 7, 7, 7, 5, 4, -3, -5, -3,
        4, 3, 13, 1, 2, 1, -1, 2, 3, 5, 8, 4, -5, -6, -8, -11, -4, 0, -5, -1, -7, -12, -8, -16,
        -6, -6, 0, 2, -9, -9, -11, -3, -9, 2, 3, -1, -5, -13, 4, -20],
    5: [-9, 22, 22, 27, 27, 19, 10, 20, -17, 20, 32, 41, 58, 25, 30, 0, -20, 6, 9, 49, 47, 35, 19, 9,
        3, 22, 24, 45, 57, 40, 57, 36, -18, 28, 19, 47, 31, 34, 39, 23, -16, -27, 15, 6, 9, 17, 10, 5,
        -22, -23, -30, -16, -16, -23, -36, -32, -33, -28, -22, -43, -5, -32, -20, -41],
    6: [-74, -35, -18, -18, -11, 15, 4, -17, -12, 17, 14, 17, 17, 38, 23, 11, 10, 17, 23, 15, 20, 45, 44, 13,
        -8, 22, 24, 27, 26, 33, 26, 3, -18, -4, 21, 24, 27, 23, 9, -11, -19, -3, 11, 21, 23, 16, 7, -9,
        -27, -11, 4, 13, 14, 4, -5, -17, -53, -34, -21, -11, -28, -14, -24, -43],
}


# ---------------------------------------------------------------------------
# Part 2: built-in engine (fallback)
# ---------------------------------------------------------------------------
INF = 10 ** 9
MATE = 100000
EXACT, LOWER, UPPER = 0, 1, 2

# Pawn structure / piece activity terms (middlegame, endgame), centipawns
PASS_MG = [0, 2, 5, 10, 20, 38, 65, 0]
PASS_EG = [0, 6, 12, 28, 52, 90, 150, 0]
ISOLATED = (9, 14)
DOUBLED = (8, 18)
ROOK_OPEN = (22, 10)
ROOK_SEMI = (10, 8)
SHIELD_MG = 11
FULL = (1 << 64) - 1


class BuiltinEngine:
    def __init__(self, chess=None):
        chess = chess or load_chess(install=True)
        if chess is None:
            raise ImportError("python-chess is required for the built-in engine: pip install chess")
        self.chess = chess
        # PST[color][piece] -> 64 values indexed by python-chess square (a1 = 0), value included
        self.MG = {c: {} for c in (True, False)}
        self.EG = {c: {} for c in (True, False)}
        for p in range(1, 7):
            self.MG[True][p] = [MG_VAL[p] + MG_T[p][sq ^ 56] for sq in range(64)]
            self.EG[True][p] = [EG_VAL[p] + EG_T[p][sq ^ 56] for sq in range(64)]
            self.MG[False][p] = [MG_VAL[p] + MG_T[p][sq] for sq in range(64)]
            self.EG[False][p] = [EG_VAL[p] + EG_T[p][sq] for sq in range(64)]
        F, R = chess.BB_FILES, chess.BB_RANKS
        self.ADJ = [(F[f - 1] if f else 0) | (F[f + 1] if f < 7 else 0) for f in range(8)]
        self.FILE = F
        ahead = {True: [], False: []}
        for sq in range(64):
            r = sq >> 3
            ahead[True].append(FULL & ~((1 << (8 * (r + 1))) - 1))
            ahead[False].append((1 << (8 * r)) - 1)
        self.PASSED = {c: [(F[sq & 7] | self.ADJ[sq & 7]) & ahead[c][sq] for sq in range(64)] for c in (True, False)}
        self.AHEAD_FILE = {c: [F[sq & 7] & ahead[c][sq] for sq in range(64)] for c in (True, False)}
        # king shelter: own pawns on the king's file and neighbours, up to two ranks in front
        self.SHIELD = {}
        for c in (True, False):
            tab = []
            for sq in range(64):
                r = sq >> 3
                rows = [r + 1, r + 2] if c else [r - 1, r - 2]
                m = 0
                for rr in rows:
                    if 0 <= rr < 8:
                        m |= R[rr]
                tab.append(m & (F[sq & 7] | self.ADJ[sq & 7]))
            self.SHIELD[c] = tab
        self.CENTER_DIST = [max(3 - (sq & 7), (sq & 7) - 4, 0) + max(3 - (sq >> 3), (sq >> 3) - 4, 0) for sq in range(64)]
        self.pawn_cache = {}
        self.board = chess.Board()
        self.keys = [self.key()]
        self.tt = {}
        self.tt_limit = 64 * 4000
        self.thread = None
        self.stop = False
        self.move_overhead = 100
        self.root_best, self.root_score = None, 0
        self.hard_deadline, self.max_nodes, self.nodes = None, 0, 0
        self.killers = [[None, None] for _ in range(128)]
        self.history = {True: [0] * 4096, False: [0] * 4096}

    # ---- helpers -----------------------------------------------------------
    def key(self):
        return hash(self.board._transposition_key())

    def pawn_terms(self, wp, bp):
        k = (wp, bp)
        r = self.pawn_cache.get(k)
        if r is not None:
            return r
        chess = self.chess
        mg = eg = 0
        for color, sign, own, opp in ((True, 1, wp, bp), (False, -1, bp, wp)):
            for sq in chess.scan_forward(own):
                f = sq & 7
                rel = (sq >> 3) if color else 7 - (sq >> 3)
                if not (opp & self.PASSED[color][sq]):
                    mg += sign * PASS_MG[rel]
                    eg += sign * PASS_EG[rel]
                if not (own & self.ADJ[f]):
                    mg -= sign * ISOLATED[0]
                    eg -= sign * ISOLATED[1]
                if own & self.AHEAD_FILE[color][sq]:
                    mg -= sign * DOUBLED[0]
                    eg -= sign * DOUBLED[1]
        if len(self.pawn_cache) > 60000:
            self.pawn_cache.clear()
        self.pawn_cache[k] = (mg, eg)
        return mg, eg

    def evaluate(self):
        b, chess = self.board, self.chess
        mg = eg = phase = 0
        wp = b.pawns & b.occupied_co[True]
        bp = b.pawns & b.occupied_co[False]
        for p in range(1, 7):
            for color, sign in ((True, 1), (False, -1)):
                bb = b.pieces_mask(p, color)
                if not bb:
                    continue
                tm, te = self.MG[color][p], self.EG[color][p]
                for sq in chess.scan_forward(bb):
                    mg += sign * tm[sq]
                    eg += sign * te[sq]
                    phase += PHASE[p]
                    if p == 4:   # rook on open / semi-open file
                        fm = self.FILE[sq & 7]
                        own, opp = (wp, bp) if color else (bp, wp)
                        if not (own & fm):
                            if not (opp & fm):
                                mg += sign * ROOK_OPEN[0]; eg += sign * ROOK_OPEN[1]
                            else:
                                mg += sign * ROOK_SEMI[0]; eg += sign * ROOK_SEMI[1]
        if chess.popcount(b.bishops & b.occupied_co[True]) >= 2:
            mg += 30; eg += 50
        if chess.popcount(b.bishops & b.occupied_co[False]) >= 2:
            mg -= 30; eg -= 50
        pm, pe = self.pawn_terms(wp, bp)
        mg += pm; eg += pe
        wk, bk = b.king(True), b.king(False)
        if wk is not None and bk is not None:
            mg += SHIELD_MG * (chess.popcount(wp & self.SHIELD[True][wk]) - chess.popcount(bp & self.SHIELD[False][bk]))
        phase = min(phase, 24)
        score = (mg * phase + eg * (24 - phase)) // 24
        if phase <= 14 and abs(score) > 180 and wk is not None and bk is not None:
            # mop-up: the stronger side drives the other king to the edge and brings its own close
            loser, winner = (bk, wk) if score > 0 else (wk, bk)
            md = abs((wk & 7) - (bk & 7)) + abs((wk >> 3) - (bk >> 3))
            bonus = 7 * self.CENTER_DIST[loser] + 3 * (14 - md)
            score += bonus if score > 0 else -bonus
        return score + 8 if b.turn else -score + 8   # small tempo bonus

    def has_pieces(self, color):
        b = self.board
        return bool(b.occupied_co[color] & ~(b.pawns | b.kings))

    def order(self, moves, tt_move, ply):
        b = self.board
        killers = self.killers[ply] if ply < len(self.killers) else ()
        hist = self.history[b.turn]
        scored = []
        for m in moves:
            if m == tt_move:
                s = 10_000_000
            elif b.is_capture(m):
                victim = b.piece_type_at(m.to_square) or 1
                s = 1_000_000 + victim * 10 - b.piece_type_at(m.from_square)
            elif m.promotion:
                s = 900_000 + m.promotion
            elif m in killers:
                s = 800_000
            else:
                s = hist[m.from_square * 64 + m.to_square]
            scored.append((s, m))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [m for _, m in scored]

    def check_time(self):
        if self.hard_deadline and time.time() >= self.hard_deadline:
            self.stop = True
        if self.max_nodes and self.nodes >= self.max_nodes:
            self.stop = True

    # ---- search ------------------------------------------------------------
    def qsearch(self, alpha, beta, ply):
        self.nodes += 1
        if (self.nodes & 1023) == 0:
            self.check_time()
        if self.stop:
            return 0
        stand = self.evaluate()
        if stand >= beta:
            return stand
        if stand > alpha:
            alpha = stand
        b = self.board
        caps = []
        for m in b.generate_legal_captures():
            victim = b.piece_type_at(m.to_square) or 1
            if not m.promotion and stand + MG_VAL[victim] + 200 < alpha:
                continue  # delta pruning
            caps.append((victim * 10 - b.piece_type_at(m.from_square), m))
        caps.sort(key=lambda x: x[0], reverse=True)
        for _, m in caps:
            b.push(m)
            score = -self.qsearch(-beta, -alpha, ply + 1)
            b.pop()
            if self.stop:
                return 0
            if score >= beta:
                return score
            if score > alpha:
                alpha = score
        return alpha

    def negamax(self, depth, alpha, beta, ply, can_null=True):
        b = self.board
        self.nodes += 1
        if (self.nodes & 1023) == 0:
            self.check_time()
        if self.stop:
            return 0
        pv_node = beta - alpha > 1
        key = self.keys[-1]
        if ply > 0:
            if b.halfmove_clock >= 100:
                return 0
            hm = b.halfmove_clock
            n = len(self.keys)
            if key in self.keys[max(0, n - 1 - hm):n - 1]:
                return 0
            if not (b.pawns or b.rooks or b.queens) and b.is_insufficient_material():
                return 0
            # mate distance pruning
            alpha = max(alpha, -MATE + ply)
            beta = min(beta, MATE - ply - 1)
            if alpha >= beta:
                return alpha
        in_check = b.is_check()
        if in_check:
            depth += 1
        if depth <= 0:
            return self.qsearch(alpha, beta, ply)

        tt_move = None
        entry = self.tt.get(key)
        if entry:
            d, flag, s, tt_move = entry
            if s > MATE - 1000: s -= ply
            elif s < -MATE + 1000: s += ply
            if d >= depth and ply > 0 and not pv_node:
                if flag == EXACT or (flag == LOWER and s >= beta) or (flag == UPPER and s <= alpha):
                    return s
        if ply == 0 and self.root_best:
            tt_move = self.root_best

        static = -INF if in_check else self.evaluate()
        if not pv_node and not in_check:
            if depth <= 3 and static - 120 * depth >= beta:          # reverse futility
                return static
            if can_null and depth >= 3 and static >= beta and self.has_pieces(b.turn):
                R = 2 + depth // 4
                b.push(self.chess.Move.null())
                self.keys.append(self.key())
                score = -self.negamax(depth - 1 - R, -beta, -beta + 1, ply + 1, False)
                b.pop(); self.keys.pop()
                if self.stop:
                    return 0
                if score >= beta:
                    return beta

        moves = list(b.generate_legal_moves())
        if not moves:
            return -MATE + ply if in_check else 0
        moves = self.order(moves, tt_move, ply)

        futile = (not pv_node and not in_check and depth <= 2 and static + 150 * depth <= alpha)
        best, best_move, orig_alpha, searched = -INF, None, alpha, 0
        for m in moves:
            quiet = not b.is_capture(m) and not m.promotion
            if futile and quiet and searched > 0 and not b.gives_check(m):
                continue
            b.push(m)
            self.keys.append(self.key())
            if searched == 0:
                score = -self.negamax(depth - 1, -beta, -alpha, ply + 1)
            else:
                r = 0
                if depth >= 3 and searched >= 3 and quiet and not in_check and not b.is_check():
                    r = 1 + (searched >= 6) + (depth >= 6) - (1 if pv_node else 0)
                    r = max(0, min(r, depth - 2))
                score = -self.negamax(depth - 1 - r, -alpha - 1, -alpha, ply + 1)
                if score > alpha and r > 0:
                    score = -self.negamax(depth - 1, -alpha - 1, -alpha, ply + 1)
                if alpha < score < beta:
                    score = -self.negamax(depth - 1, -beta, -alpha, ply + 1)
            b.pop(); self.keys.pop()
            if self.stop:
                return 0
            searched += 1
            if score > best:
                best, best_move = score, m
                if score > alpha:
                    alpha = score
                    if ply == 0:
                        self.root_best = m
                        self.root_score = score
                    if score >= beta:
                        if quiet:
                            if ply < len(self.killers) and m not in self.killers[ply]:
                                self.killers[ply] = [m, self.killers[ply][0]]
                            idx = m.from_square * 64 + m.to_square
                            h = self.history[b.turn]
                            h[idx] = min(h[idx] + depth * depth, 700_000)
                        break
        flag = EXACT if orig_alpha < best < beta else (LOWER if best >= beta else UPPER)
        s = best
        if s > MATE - 1000: s += ply
        elif s < -MATE + 1000: s -= ply
        if len(self.tt) > self.tt_limit:
            self.tt.clear()
        self.tt[key] = (depth, flag, s, best_move)
        return best

    def pv_line(self, first, max_len=10):
        b, line, seen = self.board.copy(stack=False), [], set()
        m = first
        while m and len(line) < max_len and m in b.legal_moves:
            line.append(m.uci()); b.push(m)
            k = hash(b._transposition_key())
            if k in seen:
                break
            seen.add(k)
            e = self.tt.get(k)
            m = e[3] if e else None
        return " ".join(line)

    def search(self, params):
        b = self.board
        self.nodes, self.stop = 0, False
        self.killers = [[None, None] for _ in range(128)]
        self.history = {True: [0] * 4096, False: [0] * 4096}
        self.root_best, self.root_score = None, 0
        start = time.time()
        max_depth = params.get("depth", 64)
        self.max_nodes = params.get("nodes", 0)
        soft = hard = None
        if "movetime" in params:
            soft = hard = max(0.01, (params["movetime"] - self.move_overhead) / 1000)
        elif not params.get("infinite"):
            mine = params.get("wtime" if b.turn else "btime")
            inc = params.get("winc" if b.turn else "binc", 0) or 0
            if mine is not None:
                mtg = params.get("movestogo", 30)
                left = max(10, mine - self.move_overhead)
                soft = (left / max(mtg, 1) + inc * 0.75) / 1000
                hard = min(left * 0.4 / 1000, soft * 4)
                soft = min(soft, hard)
        self.hard_deadline = start + hard if hard else None

        legal = list(b.legal_moves)
        if not legal:
            return None
        best = legal[0]
        if len(legal) == 1 and soft is not None:
            return best
        score, prev = 0, 0
        for depth in range(1, max_depth + 1):
            if depth >= 4:   # aspiration window
                window = 40
                while True:
                    a, be = prev - window, prev + window
                    score = self.negamax(depth, a, be, 0)
                    if self.stop or a < score < be:
                        break
                    window *= 3
                    if window > 1000:
                        score = self.negamax(depth, -INF, INF, 0)
                        break
            else:
                score = self.negamax(depth, -INF, INF, 0)
            if self.root_best:
                best = self.root_best
            if self.stop:
                break
            prev = score
            el = time.time() - start
            if abs(score) > MATE - 1000:
                mate_in = (MATE - abs(score) + 1) // 2
                sc = f"mate {mate_in if score > 0 else -mate_in}"
            else:
                sc = f"cp {score}"
            out(f"info depth {depth} score {sc} nodes {self.nodes} nps {int(self.nodes / max(el, 1e-3))} "
                f"time {int(el * 1000)} pv {self.pv_line(best)}")
            if soft is not None and el > soft * 0.6:
                break
            if abs(score) > MATE - 1000 and depth > 2 * (MATE - abs(score)) + 2:
                break
        return best

    def quick_move(self, budget_ms):
        """Synchronous short search; returns a UCI move string or None."""
        mv = self.search({"movetime": budget_ms})
        return mv.uci() if mv else None

    # ---- UCI loop ----------------------------------------------------------
    def set_position(self, tokens):
        chess = self.chess
        if "moves" in tokens:
            i = tokens.index("moves")
            pos, moves = tokens[:i], tokens[i + 1:]
        else:
            pos, moves = tokens, []
        board = chess.Board(" ".join(pos[1:])) if pos and pos[0] == "fen" else chess.Board()
        keys = [hash(board._transposition_key())]
        applied = []
        for mv in moves:
            try:
                board.push_uci(mv)
            except ValueError:
                log(f"illegal move in position command: {mv}")
                break
            keys.append(hash(board._transposition_key()))
        self.board, self.keys = board, keys

    def go(self, tokens):
        params = parse_go(tokens)
        if params.pop("ponder", None):
            params["infinite"] = True

        def run():
            mv = None
            try:
                mv = self.search(params)
            except Exception:
                log("search crashed: " + traceback.format_exc())
                mv = self.root_best
            if mv is None:   # never leave the GUI without an answer
                legal = list(self.board.legal_moves)
                mv = legal[0] if legal else None
            while params.get("infinite") and not self.stop:
                time.sleep(0.01)   # UCI: wait for "stop" before answering
            out(f"bestmove {mv.uci() if mv else '0000'}")

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def halt(self):
        if self.thread and self.thread.is_alive():
            self.stop = True
            self.thread.join()

    def handle_line(self, raw):
        """Process one UCI command. Returns True on 'quit'."""
        tokens = raw.split()
        if not tokens:
            return False
        cmd = tokens[0]
        if cmd == "uci":
            out(f"id name {AGENT_NAME} (built-in)")
            out(f"id author {AGENT_AUTHOR}")
            out("option name Move Overhead type spin default 100 min 0 max 5000")
            out("option name Hash type spin default 64 min 1 max 1024")
            out("uciok")
        elif cmd == "isready":
            out("readyok")
        elif cmd == "setoption":
            name = setoption_name(tokens)
            try:
                value = int(tokens[tokens.index("value") + 1])
                if name == "move overhead":
                    self.move_overhead = value
                elif name == "hash":
                    self.tt_limit = max(1, min(value, 1024)) * 4000
            except (ValueError, IndexError):
                pass
        elif cmd == "ucinewgame":
            self.halt(); self.tt.clear(); self.pawn_cache.clear()
        elif cmd == "position":
            self.halt(); self.set_position(tokens[1:])
        elif cmd == "go":
            self.halt(); self.go(tokens[1:])
        elif cmd == "stop":
            self.halt()
        elif cmd == "d":
            out(str(self.board)); out(self.board.fen())
        elif cmd == "quit":
            self.halt()
            return True
        return False

    def loop(self):
        for raw in sys.stdin:
            log(f">> GUI {raw.strip()}")
            try:
                if self.handle_line(raw):
                    break
            except Exception:
                log("handler error: " + traceback.format_exc())


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------
def selftest(argv):
    print(f"{AGENT_NAME} self-test")
    print(f"  python         : {sys.version.split()[0]}")
    print(f"  python-chess   : {'ok' if load_chess() else 'MISSING (pip install chess)'}")
    cands = find_stockfish_candidates(argv)
    print(f"  Stockfish found: {cands if cands else 'none (built-in engine will be used)'}")
    cmd = [sys.executable, os.path.abspath(__file__)] + [a for a in argv if a != "--selftest"]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    q = queue.Queue()
    threading.Thread(target=lambda: [q.put(l.rstrip()) for l in p.stdout] and q.put(None), daemon=True).start()

    def talk(cmd_line, until, timeout):
        p.stdin.write(cmd_line + "\n"); p.stdin.flush()
        end, got = time.time() + timeout, []
        while time.time() < end:
            try:
                l = q.get(timeout=0.2)
            except queue.Empty:
                continue
            if l is None:
                break
            got.append(l)
            if l.startswith(until):
                return got
        return None

    ok = True
    r = talk("uci", "uciok", 30)
    name = next((l for l in (r or []) if l.startswith("id name")), None)
    print(f"  engine id      : {name}")
    ok &= r is not None
    ok &= talk("isready", "readyok", 30) is not None
    talk("position startpos moves e2e4 e7e5", "zzz", 0.1)
    t0 = time.time()
    r = talk("go movetime 1000", "bestmove", 10)
    if r:
        print(f"  search test    : {r[-1]} in {time.time() - t0:.2f}s (asked for 1.00s)")
    else:
        print("  search test    : NO ANSWER"); ok = False
    p.stdin.write("quit\n"); p.stdin.flush()
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()
    print("  RESULT         :", "ALL GOOD" if ok else "PROBLEM FOUND")
    return 0 if ok else 1


def main():
    global _log_file
    argv = sys.argv[1:]
    lf = argval(argv, "--log")
    if lf:
        try:
            _log_file = open(lf, "a", encoding="utf-8")
        except OSError:
            pass
    if "--selftest" in argv:
        sys.exit(selftest(argv))
    if "--builtin" not in argv:
        cands = find_stockfish_candidates(argv)
        if cands:
            proxy = StockfishProxy(cands, argv)
            if proxy.start():
                proxy.run()
                return
            log("no working Stockfish: using built-in engine")
    try:
        engine = BuiltinEngine()
    except ImportError as e:
        sys.stderr.write(f"{e}\n")
        sys.exit(1)
    engine.loop()


if __name__ == "__main__":
    main()
