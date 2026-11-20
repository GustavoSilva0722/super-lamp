# GustavoBot 2.0: UCI chess agent

A chess agent that plays through UCI, the standard protocol tournament programs use.

## What makes it hard to stop

- **Main brain: Stockfish.** Set up for maximum strength: every CPU core but one, a hash table sized to your RAM (up to 2 GB), a safety margin so it never flags, and Syzygy endgame tablebases if you add a `syzygy` folder next to `agent.py`.
- **Several Stockfish builds are tried.** Drop in more than one (for example AVX2 and plain x86-64). The agent prefers the fastest and silently skips one your CPU can't run.
- **Crash-proof.** If Stockfish dies mid-game, the built-in engine answers that move immediately, Stockfish is restarted, and it picks up the game where it left off. The opponent never notices.
- **Hang-proof.** If Stockfish stops answering, a watchdog plays a built-in move at 60% of your remaining clock and restarts it.
- **Last resort.** If Stockfish cannot be restarted at all, the built-in engine plays the rest of the game.
- **Built-in engine** (used as safety net or when Stockfish is missing): alpha-beta search, transposition table, quiescence, null-move pruning, late-move reductions, PeSTO evaluation plus pawn structure (passed, isolated, doubled), king shelter, rook files and endgame mop-up. About 130 Elo stronger than version 1.0 in head-to-head tests (16.5/24).

## Setup (5 minutes)

1. Install **Python 3.8+** from python.org. On Windows, tick "Add Python to PATH".
2. Run: `pip install chess` (the agent also tries to install it by itself when it needs it).
3. Download Stockfish from **stockfishchess.org/download**:
   - Windows: the "AVX2" build (or "x86-64" on an older PC). Unzip it.
   - Mac: the "Apple Silicon" or "x86-64" build.
4. Put the Stockfish file in this folder, next to `agent.py` (a sub-folder works too). Any file whose name starts with `stockfish` is found.

```
chess_agent/
  agent.py
  run_agent.bat        (Windows launcher)
  run_agent.sh         (Mac/Linux launcher)
  stockfish-windows-x86-64-avx2.exe   (or the Mac file)
  syzygy/              (optional: tablebase files)
```

## Add it to the tournament program

**Cute Chess:** Tools, Settings, Engines, **+**
- Name: GustavoBot
- Command: `python agent.py` (on Mac: `python3 agent.py`)
- Working directory: this folder
- Protocol: UCI

**Arena** (or any program that wants a single file): Engines, Install New Engine, choose `run_agent.bat` (Windows) or `run_agent.sh` (Mac/Linux, after `chmod +x run_agent.sh`). Type: UCI.

## Check it works

```
python agent.py --selftest
```

It reports Python, python-chess, which Stockfish it found, and plays a 1-second test search. You should see `id name GustavoBot 2.0` and `ALL GOOD`. If you see `(built-in)`, Stockfish wasn't found.

## Options

| Option | Meaning |
|---|---|
| `--stockfish PATH` | use Stockfish from another location (also: `STOCKFISH_PATH` env var) |
| `--builtin` | force the built-in engine (for example if rules forbid Stockfish) |
| `--threads N` | Stockfish threads (default: all cores but one) |
| `--hash MB` | Stockfish hash size (default: automatic) |
| `--overhead MS` | safety margin per move, default 100; lower it for very fast games |
| `--log FILE` | write every command and reply to FILE, for debugging |
| `--selftest` | check the setup and exit |

Change the engine's name at the top of `agent.py` (`AGENT_NAME`).
