"""What this installation is for: Standard Arduino, MicroPython or both.

The first start asks before anything is downloaded (boards, libraries, toolchains,
PlatformIO or ESP-IDF), so a MicroPython user never waits for Arduino's toolchains
and an Arduino user never downloads ESP-IDF. The answer lives in the shared
configuration (``shared.setup_purpose``); Bootstrap and the launch checks read it.
The part left out can be added later: Settings starts Bootstrap with
``--install-arduino`` or ``--install-esp-idf``, which adds that part here first.

An installation that predates the question is never asked: what it already has
decides, so an update changes nothing for it.
"""
from __future__ import annotations

from pathlib import Path

KEY = "setup_purpose"
ARDUINO, MICROPYTHON, BOTH = "arduino", "micropython", "both"
PURPOSES = (ARDUINO, MICROPYTHON, BOTH)
# Without an answer (no window and no terminal to ask in) setup does what it always did:
# Standard Arduino now, MicroPython when asked for.
DEFAULT = ARDUINO
LABELS = {ARDUINO: "Standard Arduino", MICROPYTHON: "MicroPython", BOTH: "Standard Arduino and MicroPython"}
QUESTION = "What will you use MCU Flasher for?"
EXPLANATION = ("Only what you choose is downloaded now. You can add the other one later "
               "in Settings. Standard Arduino also builds PLC (.S) sketches.")
INSTALL_ARDUINO_FLAG = "--install-arduino"
INSTALL_MICROPYTHON_FLAG = "--install-esp-idf"


def _configuration():
    from main.core.config import _load_raw_config
    return _load_raw_config(fresh=True)


def saved(config=None) -> str | None:
    """The recorded answer, or None when this installation was never asked."""
    data = _configuration() if config is None else config
    shared = data.get("shared", {}) if isinstance(data, dict) else {}
    value = shared.get(KEY) if isinstance(shared, dict) else None
    return value if value in PURPOSES else None


def save(purpose: str) -> bool:
    if purpose not in PURPOSES:
        raise ValueError(f"Unknown setup purpose: {purpose!r}")
    from main.core.config import _load_raw_config, _save_raw_config
    data = _load_raw_config(fresh=True)
    shared = data.get("shared")
    if not isinstance(shared, dict):
        shared = data["shared"] = {}
    shared[KEY] = purpose
    return _save_raw_config(data) is not False


def current(config=None) -> str:
    return saved(config) or DEFAULT


def wants_arduino(config=None) -> bool:
    return current(config) in (ARDUINO, BOTH)


def wants_micropython(config=None) -> bool:
    return current(config) in (MICROPYTHON, BOTH)


def combine(purpose: str | None, part: str) -> str:
    """The purpose once ``part`` (arduino or micropython) is added to it."""
    if part not in (ARDUINO, MICROPYTHON):
        raise ValueError(f"Unknown setup part: {part!r}")
    if purpose in (None, part):
        return part
    return BOTH


def add(part: str) -> str:
    """Record that ``part`` is wanted from now on, keeping what was there."""
    purpose = combine(saved(), part)
    save(purpose)
    return purpose


def arduino_present(core) -> bool:
    """Whether PlatformIO already holds Arduino tools: an installation older than the question."""
    core = Path(core)
    for name in ("platforms", "packages"):
        folder = core / name
        try:
            if folder.is_dir() and any(folder.iterdir()):
                return True
        except OSError:
            continue
    return False


def micropython_present() -> bool:
    try:
        from src.modules import micropython_tools
        return micropython_tools.idf_ready()
    except Exception:
        return False


def needs_question(core, arguments=()) -> bool:
    """True only on a first start: nothing recorded and nothing of either part installed.

    An existing installation is recorded from what it has, silently."""
    if saved() is not None:
        return False
    arduino, micropython = arduino_present(core), micropython_present()
    if arduino or micropython:
        save(BOTH if arduino and micropython else ARDUINO if arduino else MICROPYTHON)
        return False
    if INSTALL_ARDUINO_FLAG in arguments or INSTALL_MICROPYTHON_FLAG in arguments:
        return False  # The request itself says what is wanted.
    return True


def apply_requests(arguments) -> str:
    """Add what this start was asked to install, then return the purpose to prepare."""
    if INSTALL_ARDUINO_FLAG in arguments:
        add(ARDUINO)
    if INSTALL_MICROPYTHON_FLAG in arguments:
        add(MICROPYTHON)
    return current()


def parse_terminal_answer(text: str) -> str | None:
    value = (text or "").strip().casefold()
    return {"1": ARDUINO, "a": ARDUINO, "arduino": ARDUINO, "c++": ARDUINO, "arduino c++": ARDUINO,
            "s": ARDUINO, "standard": ARDUINO, "standard arduino": ARDUINO,
            "2": MICROPYTHON, "m": MICROPYTHON, "micropython": MICROPYTHON,
            "3": BOTH, "b": BOTH, "both": BOTH}.get(value)


def ask_in_terminal(stream_in=None, stream_out=None) -> str:
    """The same question for a launch with only a terminal; Enter keeps the default."""
    import sys
    stream_in = sys.stdin if stream_in is None else stream_in
    stream_out = sys.stdout if stream_out is None else stream_out
    try:
        interactive = stream_in.isatty()
    except (AttributeError, ValueError, OSError):
        interactive = False
    if not interactive:
        return DEFAULT
    print(f"\n{QUESTION}\n  1) Standard Arduino\n  2) MicroPython\n  3) Both\n{EXPLANATION}",
          file=stream_out, flush=True)
    for _attempt in range(3):
        try:
            stream_out.write("Choose 1, 2 or 3 [1]: ")
            stream_out.flush()
            answer = stream_in.readline()
        except (OSError, ValueError):
            return DEFAULT
        if not answer or not answer.strip():
            return DEFAULT
        purpose = parse_terminal_answer(answer)
        if purpose is not None:
            return purpose
    return DEFAULT
