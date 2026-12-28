#!/usr/bin/env python3
"""Headless JSON-lines adapter to an unchanged MCU Flasher backend snapshot."""
from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
from pathlib import Path
import platform
import queue
import re
import shutil
import stat
import subprocess
import sys
import threading
import time

from cloud import LiteCloud
from keys import LiteKeys
from isolation import (adopt_legacy_state, child_setup, environment, protect_original, share_sketch_cache,
                       state_directory, writable_here)
from preparation import main_core_directory
from search import BoardSearch, rank_libraries
from resources import Inventory, main_download_directory
from review import LiteReview

LITE = Path(__file__).resolve().parents[1]
ORIGINAL = LITE.parent
SOURCE_EXTENSIONS = {".ino", ".h", ".hpp", ".cpp", ".c", ".s"}
BUILD_SOURCE_EXTENSIONS = {".ino", ".cpp", ".c", ".s"}
PYTHON_SOURCE_EXTENSIONS = {".py", ".txt"}
# Notes and pages at the sketch root: tabs in the main app, so the code editor lists them. Builds ignore them.
NOTE_EXTENSIONS = {".md", ".txt", ".html", ".css", ".js"}
ARDUINO_ENTRY_REQUIRED = "Choose a folder containing a non-empty root .ino, .cpp or .c file"
MICROPYTHON_UPDATE_REQUIRED = "Close the other Lite windows and reopen Lite to update MicroPython support"
MAX_SOURCE_BYTES = 8 * 1024 * 1024
SOURCE_REFRESH_SECONDS = 2.0
EDIT_SETTLE_SECONDS = 0.4  # An edit is read once its file has rested for .35 s, as in the main app.
PORT_REFRESH_SECONDS = 1.0
MAX_EDIT_BYTES = 1024 * 1024  # The largest file the code editor opens (MAX_BYTES in src/editor.rs).
MAX_FRAME = 8 * 1024 * 1024  # One such file as JSON, which may write a byte as six.
# The rates Lite's menus offer, as listed in src/preferences.rs and main.core.constants:
# the Arduino IDE Serial Monitor's rates plus 1500000, and the ESP upload speeds.
MONITOR_RATES = frozenset({300, 600, 750, 1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880,
                           115200, 230400, 250000, 460800, 500000, 921600, 1000000, 1500000, 2000000})
UPLOAD_RATES = frozenset({115200, 230400, 460800, 921600, 1500000, 2000000})


def window_speeds(state):
    """The monitor baud and upload speed in the window's own state file, if usable."""
    try:
        with (state / "window.json").open("rb") as stream:
            text = stream.read(16 * 1024 + 1)
        left = json.loads(text) if len(text) <= 16 * 1024 else {}
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(left, dict):
        return {}
    return {key: left[key] for key, rates in (("baud", MONITOR_RATES), ("upload_speed", UPLOAD_RATES))
            if type(left.get(key)) is int and left[key] in rates}


def upload_speed_value(value):
    """The backend keeps its upload speed as text; the window shows a number."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def fixed_upload_speed(info):
    """What Upload speed shows when this board's speed is not the window's to choose.

    None: no board yet, or an ESP serial board, whose speed is chosen from the menu.
    0: the board uploads through its own USB or programmer recipe, with no serial speed.
    Otherwise the rate its bootloader uses (Arduino UNO: 115200), exactly as uploads use it.
    """
    from main.core.target_profile import requires_upload_port, serial_upload_speed
    if not info:
        return None
    platform = str(info.get("platform") or "").lower()
    if (platform in {"espressif32", "espressif8266"} and info.get("backend") != "arduino-cli"
            and requires_upload_port(info)):
        return None
    speed = serial_upload_speed(info)
    return int(speed) if speed else 0


def developer_launch_options():
    """Suppress the helper's console without hiding its first native Qt window."""
    if sys.platform != "win32":
        return {"start_new_session": True}
    # The borrowed backend's subprocess hook hides unknown programs with
    # SW_HIDE. That startup state overrides Qt's first ShowWindow call even
    # though Qt considers the dialog shown. A visible, nonactivating show state
    # preserves the user's foreground app until Lite grants activation after
    # readiness. CREATE_NO_WINDOW hides only Python's console and leaves the
    # piped readiness/command protocol available.
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 4  # SW_SHOWNOACTIVATE
    return {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": startup}


def owned_portal_pid(process, pid):
    """Windows venv python.exe may be a redirector, not the GUI's real PID."""
    if type(pid) is not int or not 0 < pid < 0xFFFFFFFF:
        return False
    if pid == process.pid:
        return True
    if sys.platform != "win32":
        return False
    import psutil
    try:
        current = psutil.Process(pid)
        for _ in range(8):
            current = current.parent()
            if current is None:
                break
            if current.pid == process.pid:
                return True
    except psutil.Error:
        pass
    return False


def host_check():
    if sys.platform == "win32":
        if platform.machine().lower() not in {"amd64", "x86_64"}:
            raise RuntimeError("Lite currently supports Windows x64 only")
        if sys.getwindowsversion().major < 10:
            raise RuntimeError("Lite requires Windows 10 or 11")
    elif sys.platform.startswith("linux"):
        release = platform.freedesktop_os_release()
        if release.get("ID") != "ubuntu" or not re.fullmatch(r"\d+\.\d+", release.get("VERSION_ID", "")):
            raise RuntimeError("Lite supports native Ubuntu 24.04+ and Windows 10/11 x64 only")
        if tuple(map(int, release["VERSION_ID"].split("."))) < (24, 4):
            raise RuntimeError("Lite requires Ubuntu 24.04 or newer")
    else:
        raise RuntimeError("Lite supports Ubuntu and Windows only")
    try:
        import psutil
        cores = psutil.cpu_count(logical=False) or psutil.cpu_count() or 1
    except ImportError:
        cores = os.cpu_count() or 1
    if cores < 4:
        raise RuntimeError("The reused MCU Flasher tool backend requires at least four CPU cores")


def snapshot_engine(original, state):
    """Copy code, never settings/caches/runtimes, into the private backend root."""
    engine = state / "engine"
    paths = list((original / "main").rglob("*.py"))
    paths += list((original / "src/modules").glob("*.py"))
    paths += list((original / "src/dbs").glob("*.py"))
    paths += list((original / "src").glob("*.py"))
    paths += list((original / "src/assets/icons").rglob("*.svg"))
    if (original / "src/assets/mcu_icon.ico").is_file():
        paths.append(original / "src/assets/mcu_icon.ico")
    if not (original / "main/web_bridge.py").is_file():
        raise RuntimeError("Keep LITE-MODE beside the main application's main/ and src/ folders")
    manifest = {}
    for source in paths:
        if source.is_symlink() or "__pycache__" in source.parts:
            continue
        destination = engine / source.relative_to(original)
        data = source.read_bytes()
        manifest[source.relative_to(original).as_posix()] = hashlib.sha256(data).hexdigest()
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.is_file() or destination.read_bytes() != data:
            temporary = destination.with_suffix(".lite-tmp")
            temporary.write_bytes(data)
            temporary.replace(destination)
    manifest_path = state / "engine-manifest.json"
    try:
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        previous = {}
    for name, digest in previous.items():
        relative = Path(name)
        if name in manifest or relative.is_absolute() or ".." in relative.parts or relative.suffix not in {".py", ".svg", ".ico"}:
            continue
        target = engine / relative
        if (target.is_file() and not target.is_symlink() and target.resolve().is_relative_to(engine.resolve())
                and hashlib.sha256(target.read_bytes()).hexdigest() == digest):
            target.unlink()
    site = (
        f"import sys\nsys.path.insert(0, {str(LITE / 'python')!r})\n"
        "from isolation import child_setup\nchild_setup()\n"
    )
    (engine / "sitecustomize.py").write_text(site, encoding="utf-8")
    # Package discovery must never inherit the main downloader's output folder.
    settings = engine / "src/dbs/arduino_browser_settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"download_dir": str(state / "downloads")}), encoding="utf-8")
    # Written last: other Lite windows reuse only a complete snapshot.
    manifest_path.write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return engine


def project_folder(source):
    source = Path(source).expanduser().resolve(strict=True)
    if source.is_file():
        source = source.parent
    if not source.is_dir():
        raise ValueError("Choose an existing sketch folder")
    return source


def _layout_folders(language):
    """The main app's sketch folders besides the root: (folder, extensions, or None for any file)."""
    try:
        from main.core.file_utils import ORGANIZED_FOLDERS, WEB_FOLDER
    except ImportError:  # An older engine snapshot builds root sources only.
        return ()
    from main.core import file_utils
    # C/C++ files in src, src/h and src/cpp; an engine from before src counted only src/h headers and src/cpp sources.
    folders = getattr(file_utils, "SOURCE_FOLDERS", None)
    code = (() if language == "micropython" else
            tuple((folder, set(file_utils.C_SOURCE_EXTENSIONS)) for folder in folders) if folders else
            tuple((folder, {extension}) for extension, folder in ORGANIZED_FOLDERS.items()))
    # data/ with its subfolders: the LittleFS image holds the whole folder, as in the main app.
    return (*code, (WEB_FOLDER, None))


def _folder_entries(path, wanted):
    """(entry, name under path) of a folder's files; a folder of any files (wanted None) includes its
    subfolders, without hidden names or links."""
    with os.scandir(path) as scan:
        entries = list(scan)
    found = []
    for entry in entries:
        if wanted is not None:
            if Path(entry.name).suffix.lower() in wanted:
                found.append((entry, entry.name))
        elif not entry.name.startswith("."):
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_reparse_tag", 0):
                found.extend((inner, f"{entry.name}/{name}") for inner, name in _folder_entries(entry.path, None))
            else:
                found.append((entry, entry.name))
    return found


@functools.lru_cache(maxsize=256)
def _is_app_note(path, _changed):
    """The AI's instruction files stay out of the list, as in the main app; a note saved again is read again."""
    try:
        from main.core.file_utils import is_app_instruction_note
    except ImportError:  # An older engine cannot tell them from the user's own.
        return path.lower().endswith(".md")
    return is_app_instruction_note(path)


def project_source_inventory(source, *, language="arduino"):
    """A shallow metadata scan. File bytes still decide build and upload reuse."""
    root = source.lstat()
    junction = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)
    if not stat.S_ISDIR(root.st_mode) or getattr(root, "st_reparse_tag", 0) == junction:
        raise ValueError("The open sketch path is no longer a regular folder")
    files = {}
    size = 0
    extensions = PYTHON_SOURCE_EXTENSIONS if language == "micropython" else SOURCE_EXTENSIONS
    for folder, wanted in (("", extensions), *_layout_folders(language)):
        try:
            entries = _folder_entries(source / folder, wanted)
        except (FileNotFoundError, NotADirectoryError):
            if not folder:
                raise
            continue  # This sketch does not use that folder.
        for entry, relative in entries:
            name = f"{folder}/{relative}" if folder else relative
            info = os.stat(entry.path, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == junction:
                raise ValueError(f"Linked sources are not supported: {name}")
            if not stat.S_ISREG(info.st_mode):
                continue
            files[name] = (info.st_size, info.st_mtime_ns, info.st_ctime_ns,
                           info.st_dev, info.st_ino)
            size += info.st_size
            if len(files) > 128 or size > MAX_SOURCE_BYTES:
                raise ValueError("Sketch files exceed Lite's 128-file / 8 MiB snapshot budget")
    for entry, name in _folder_entries(source, NOTE_EXTENSIONS):
        info = os.stat(entry.path, follow_symlinks=False)
        # A note that does not fit is left out; only sources may refuse the sketch.
        if (name not in files and not name.startswith(".") and stat.S_ISREG(info.st_mode) and len(files) < 128
                and info.st_size <= min(MAX_EDIT_BYTES, MAX_SOURCE_BYTES - size)
                and not _is_app_note(entry.path, info.st_mtime_ns)):
            files[name] = (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_dev, info.st_ino)
            size += info.st_size
    return (root.st_dev, root.st_ino), files


def _has_arduino_source(contents):
    return any("/" not in name and Path(name).suffix.lower() in BUILD_SOURCE_EXTENSIONS and data.strip()
               for name, data in contents.items())


def _first_root_file(files):
    """The file an action starts from: a root source, never a note or one in src/h, src/cpp or data/."""
    return next((name for name in files if "/" not in name and Path(name).suffix.lower() not in NOTE_EXTENSIONS),
                files[0])


def read_project_sources(source, *, inventory=None, require_sketch=True, language="arduino"):
    """Capture verifiable root bytes and reject changed membership or contents."""
    if inventory is None:
        inventory = project_source_inventory(source, language=language)
    files = inventory[1]
    contents = {}
    changed = "Sketch files changed during capture. Try again after the editor finishes saving."
    for name, (size, *_) in files.items():
        with (source / name).open("rb") as stream:
            data = stream.read(size + 1)
        if len(data) != size:
            raise ValueError(changed)
        contents[name] = data
    for name, data in contents.items():
        with (source / name).open("rb") as stream:
            if stream.read(len(data) + 1) != data:
                raise ValueError(changed)
    if project_source_inventory(source, language=language) != inventory:
        raise ValueError(changed)
    if require_sketch:
        if language == "micropython":
            if not contents.get("main.py", b"").strip():
                raise ValueError("Open a MicroPython sketch with a non-empty root main.py file")
        elif not _has_arduino_source(contents):
            raise ValueError(ARDUINO_ENTRY_REQUIRED)
    return inventory, contents


def _shared_micropython_store():
    return ORIGINAL / "src" / ("micropython" if sys.platform == "win32" else ".micropython")


def _secret_keys_home():
    """The main app's Secret Keys folder (isolation points the engine at it): the Secret Keys window writes
    there, e.g. this computer's key on first use, Global Keys and the Cloud Keys cache."""
    try:
        from main.core import secret_keys
        return Path(secret_keys._home())
    except Exception:  # An older engine has no Secret Keys.
        return None


def _micropython_tools():
    # A concurrent older window may still own the previous engine snapshot.
    try:
        from src.modules import micropython_tools
    except ImportError:
        return None
    return micropython_tools if hasattr(micropython_tools, "_lite_engine_path") else None


def read_project_selection(source):
    """Recognize the main app's MicroPython projects and keep Lite's native C/C++ inputs."""
    tools = _micropython_tools()
    python_main = (source / "main.py").is_file()
    hint = MICROPYTHON_UPDATE_REQUIRED if python_main and tools is None else ""
    if tools is not None:
        managed = tools.project_environment_record(source)
        if managed or python_main:
            from main.core.sketch_project import inspect_sketch_root
            validation = inspect_sketch_root(source)
            if validation.get("language") == "micropython":
                if validation["success"]:
                    if not tools.idf_ready():
                        raise ValueError("Install ESP-IDF in Resources → MicroPython before opening this sketch")
                    return "micropython", *read_project_sources(source, language="micropython")
                hint = validation["error"]
                if managed:
                    raise ValueError(hint)
    inventory, contents = read_project_sources(source, require_sketch=False)
    if not _has_arduino_source(contents):
        raise ValueError(hint or f"{ARDUINO_ENTRY_REQUIRED}, or a MicroPython sketch with a root main.py")
    _refuse_duplicate_main(source)
    return "arduino", inventory, contents


def _refuse_duplicate_main(source):
    """Like the main app, build nothing while a root .ino and a root .c (or two .c files) each claim the main."""
    try:
        from main.core.sketch_project import duplicate_main_message, main_sketch_files
    except ImportError:  # An older engine snapshot knows only .ino mains.
        return
    mains = main_sketch_files(source)
    if len(mains) > 1:
        raise ValueError(duplicate_main_message(mains))


def stage_project_sources(source, state, contents):
    """Update the private source copies while keeping unchanged files untouched."""
    key = hashlib.sha256(os.path.normcase(str(source)).encode()).hexdigest()[:20]
    destination = state / "projects" / key / source.name
    destination.mkdir(parents=True, exist_ok=True)
    changed = False
    for entry in destination.iterdir():
        if (entry.is_file() and entry.suffix.lower() in (SOURCE_EXTENSIONS | PYTHON_SOURCE_EXTENSIONS | NOTE_EXTENSIONS)
                and entry.name not in contents and not _is_app_note(str(entry), entry.stat().st_mtime_ns)):
            entry.unlink()
            changed = True
    # Only Lite writes the copy's layout folders, so whatever the sketch no longer has goes.
    for folder, _ in _layout_folders("arduino"):
        for entry in sorted((destination / folder).rglob("*"), reverse=True):  # Files before their folders.
            name = f"{folder}/{entry.relative_to(destination / folder).as_posix()}"
            if entry.is_file() and name not in contents:
                entry.unlink()
                changed = True
            elif entry.is_dir() and not any(key.startswith(name + "/") for key in contents):
                shutil.rmtree(entry, ignore_errors=True)
    for name, data in contents.items():
        target = destination / name
        if not target.is_file() or target.read_bytes() != data:
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(target.suffix + ".lite-tmp")
            temporary.write_bytes(data)
            temporary.replace(target)
            changed = True
    _stage_sealed_keys(source, destination)
    return destination, changed


def _stage_sealed_keys(source, destination):
    """The sketch's own Secret Keys, still sealed, where a build of the copy looks for them."""
    try:
        from main.core.secret_keys import local_path
    except ImportError:  # An older engine has no Secret Keys.
        return
    staged = local_path(destination)
    try:
        sealed = local_path(source).read_bytes()
    except FileNotFoundError:
        staged.unlink(missing_ok=True)
        return
    if not staged.is_file() or staged.read_bytes() != sealed:
        staged.parent.mkdir(parents=True, exist_ok=True)
        temporary = staged.with_suffix(".lite-tmp")
        temporary.write_bytes(sealed)
        temporary.replace(staged)


def snapshot_sources(source, state):
    """Capture sources into Lite's private build workspace."""
    language, inventory, contents = read_project_selection(source)
    destination, _ = stage_project_sources(source, state, contents)
    return source, destination, sorted(contents), inventory, language


def _fingerprint(data):
    """Which bytes the code editor's text came from; empty when there is no file."""
    return "" if data is None else hashlib.sha256(data).hexdigest()


def _editor_text(name, data):
    """A file as the code editor shows it, with plain line ends; saving restores the file's own."""
    if len(data) > MAX_EDIT_BYTES:
        raise ValueError(f"{name} is larger than 1 MB, the most the code editor opens.")
    try:
        if b"\0" not in data:
            return data.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        pass
    raise ValueError(f"{name} is not UTF-8 text, so the code editor cannot show it.")


class Output:
    def __init__(self):
        self.stream = sys.stdout
        self.queue = queue.Queue(maxsize=1024)
        self.broken = threading.Event()
        self.thread = threading.Thread(target=self._write, name="LiteProtocol", daemon=True)
        self.thread.start()

    def send(self, event, data=None):
        while not self.broken.is_set():
            try:
                self.queue.put({"event": event, "data": data}, timeout=.2)
                return
            except queue.Full:
                continue

    def _write(self):
        while True:
            record = self.queue.get()
            try:
                if self.broken.is_set():
                    continue
                self.stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                self.stream.flush()
            except (OSError, BrokenPipeError):
                # Continue discarding queued records so shutdown can flush even
                # if the UI has vanished while a programmer is finishing.
                self.broken.set()
            finally:
                self.queue.task_done()


# The actions "Clear on action" clears the build monitor before, as in the main window.
_CLEARING_ACTIONS = frozenset({"compile", "upload", "clean"})

class Worker:
    def __init__(self, state, output, *, main_core=None, main_download=None, session=None):
        self.state, self.output = state, output
        # Per-window scratch: other Lite windows share the state directory.
        self.session = Path(session) if session is not None else state / "sessions" / str(os.getpid())
        self.session.mkdir(parents=True, exist_ok=True)
        self.developer_lock = None
        # Serializes the portal lock between launches and helper watchers.
        self._developer_guard = threading.Lock()
        self.main_core = Path(main_core).resolve() if main_core is not None else None
        self.package_events = Path(os.environ.get("MCU_LITE_MAIN_EVENTS") or state / "package-events")
        self._action_lock = threading.RLock()
        self.board_search = BoardSearch()
        self.micropython_search = BoardSearch()
        self.inventory = Inventory(state, self.main_core, main_download)
        self._reader_guard = threading.Lock()
        self._reader_pending = None
        self._reader_thread = None
        self._reader_cancel = threading.Event()
        self.source = None
        self._source_inventory = None
        self._opened = set()  # The open sketch's files the code editor may save.
        self._source_watch = None
        self._stop_source_watch = threading.Event()
        self.resource_busy = False
        self.starting = False
        self.process = None
        self.catalog_thread = None
        self.developer_process = None
        self.developer_ready = False
        self.developer_pid = None
        self.closing = False
        self.cancel = threading.Event()
        self.last_ports = []
        self._ports_shown = None
        # The Wi-Fi upload's open question: its id, kind and the backend's answer callback.
        self._question_lock = threading.Lock()
        self._question = (0, "", None)
        # The settings lock is shared with the main app for port claims.
        self.protected = protect_original(ORIGINAL, writable=tuple(
            path for path in (self.main_core, self.package_events, _shared_micropython_store(),
                              ORIGINAL / "src" / "gui_config.json.lock", _secret_keys_home()) if path is not None))
        if main_download is not None:
            self.protected.append(Path(main_download).resolve())
        # The Open sketch dialog's Cloud tab: Cloud sketches download into the main app's Cloud folder.
        self.cloud = LiteCloud(output, main_download or main_download_directory(ORIGINAL), lambda: self.source)
        self.cloud.organize()
        self.keys = LiteKeys(output, self.cloud, lambda: self.source)
        from main.web_bridge import MCUWebBackendAPI, SUPPORTED_BOARDS
        self.boards = SUPPORTED_BOARDS
        # Official PlatformIO catalog, bundled for offline board selection.
        # It is a picker catalog, never evidence that a board is attached or a
        # toolchain is installed. Native installed manifests override it later.
        from main.core.board_catalog import _native_board_entry, merge_board_rows
        catalog = {}
        records = json.loads((LITE / "assets/boards.json").read_text(encoding="utf-8"))
        for record in records:
            if not record.get("frameworks"):
                continue
            record = dict(record)
            record["frameworks"] = set(record["frameworks"])
            record["hwids"] = record["arduino_defines"] = set()
            name = f"{record['name']} [{record['platform']}:{record['id']}]"
            catalog[name] = _native_board_entry(record)
        self.catalog_boards = catalog
        from main.core.target_profile import target_problem

        def one_row_per_target(rows):
            # The bundled list and the main catalog describe many of the same
            # boards. They are one row per build target, never one per source.
            return merge_board_rows({**catalog, **{name: info for name, info in rows.items()
                                                   if not target_problem(info)}})
        self.boards.replace(one_row_per_target(dict(self.boards.items())))
        owner = self

        class LiteBackend(MCUWebBackendAPI):
            monitor_follows_port = False  # Only Connect opens a port here.

            def emit(self, name, data=None):
                # No Qt windows, notifications database, hardware-state generation
                # or journal persistence is driven by this view's event transport.
                if name == "boards:updated" and isinstance(data, dict) and isinstance(data.get("boards"), dict):
                    # Unresolved Arduino aliases must never replace an exact
                    # native definition or become a selectable build target.
                    owner.boards.replace(one_row_per_target(data["boards"]))
                    self.adopt_catalog_labels()
                if name in {"compat_confirm:requested", "ota_password:requested"} and isinstance(data, dict):
                    owner.ask(name, data)
                    return
                if name == "serial_access:needed" and isinstance(data, dict):
                    owner.offer_serial_access(str(data.get("port", "")), str(data.get("group", "")))
                    return
                if name not in {"console:log", "serial:log", "console:clear", "serial:clear", "operation:phase", "serial:status", "console:progress", "notification", "port:reset"}:
                    return
                if name == "notification" and isinstance(data, dict):
                    data = {key: str(data.get(key, ""))[:2048] for key in ("title", "message", "type")}
                if name in {"console:log", "serial:log"} and isinstance(data, dict):
                    data = dict(data)
                    text = str(data.get("text", ""))
                    if name == "console:log" and "Compatible Devices" in text and "analysis updated" in text:
                        return  # This optional main-workspace tab is not in Lite.
                    # Legacy status emoji may occur in backend messages. Preserve
                    # all user serial bytes, replacing only generated status marks.
                    if name == "console:log" or not data.get("stream", False):
                        # Keep the backend's character-counted table padding.
                        text = re.sub("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", text)
                    data["text"] = text
                    if name == "console:log" and data.get("replace_pattern") and not data.get("progress_key"):
                        data["progress_key"] = f"{getattr(self, '_op_session_id', 0)}:pattern:{data['replace_pattern']}"
                output.send(name, data)
                if name == "operation:phase" and hasattr(owner, "api"):
                    output.send("stop:state", owner.stop_state())

            def _sync_project_hardware_state(self, *args, **kwargs):
                pass  # Lite has no AI-generated project instructions or live cache journal.

            def _get_qt_signals(self):
                return None

            def _resolve_requested_target(self, action, *, hand_over=False):
                # The guarded build/upload worker calls this after both tool
                # preparation stages. Check saved bytes before deciding whether
                # the selected framework or an existing build still applies.
                if not hand_over and not owner._capture_operation_sources(lambda: self._stop_requested):
                    return False
                return super()._resolve_requested_target(action, hand_over=hand_over)

            def _shared_sketch(self, project_dir=None):
                """The original sketch for Lite's private copy of it, else None."""
                staged = self.sketch_dir_path
                target = Path(project_dir or staged or ".")
                if owner.source is None or staged is None:
                    return None
                try:
                    return owner.source if target.resolve() == Path(staged).resolve() else None
                except OSError:
                    return None

            def _effective_cache_root(self, project_dir=None):
                # Builds use the original sketch's cache, as in the main app: one build serves both.
                original = self._shared_sketch(project_dir)
                return super()._effective_cache_root(original or project_dir)

            def _project_cache_root(self, project_dir=None):
                original = self._shared_sketch(project_dir)
                return super()._project_cache_root(original or project_dir)

            def _flavour_project_dir(self):
                return owner.source  # The sketch's own Flavour, shared with the main app.

            def _web_bundle_dir(self, platform=None):
                # The original data/ folder, the one the main app names, keeps platformio.ini identical.
                folder = super()._web_bundle_dir(platform)
                return (owner.source / "data") if folder is not None and owner.source is not None else folder

            def _library_search_directories(self, platformio_core):
                return list(dict.fromkeys(path for path, origin in owner.inventory.library_roots()
                                          if "framework" not in origin and path.is_dir()))

            def _restore_returned_port(self, port):
                # Lite reselects its returning port but never opens it without Connect.
                self._returning_port = ""
                from main.core.config import claim_serial_port
                with owner._action_lock:
                    if self.current_port or not claim_serial_port(port):
                        return
                    self.current_port = port
                owner.log(f"{port} is back; it stays selected in this window.", "info")
                owner.status()

        self.api = LiteBackend()
        self.api.project_language = "arduino"
        self.micropython_tools = _micropython_tools()
        # Use the main catalog's board defaults. Older Lite versions exposed a
        # framework selector; its saved overrides must not silently select a
        # different build target now that board selection owns this choice.
        self.api._board_frameworks = {}
        if self.api.current_board not in self.boards or target_problem(self.api._resolve_board_info()):
            # The main backend's legacy default is not a user selection.
            self.api.current_board = ""
        self.api.reset_on_baud_change = False
        self._restore_speeds()
        # Each action brings this window's own choices; the main window's never apply here.
        self.api.clear_console_on_action = self.api.clear_serial_on_action = False
        self.api.skip_compile = True
        self.api._package_event_root = str(self.package_events)
        # Lite reviews AI edits itself (review.py); the backend's own watcher needs a window.
        self.api.ai_watcher = None
        self.api.ai_review_manager = None
        self.review = LiteReview(state, output, self.log)

    def _restore_speeds(self):
        """The monitor baud and upload speed this window was left with."""
        left = window_speeds(self.state)
        if "baud" in left:
            self.api.current_baud = left["baud"]
        if "upload_speed" in left:
            self.api.set_upload_speed(left["upload_speed"])

    def read_resource(self, request):
        """One active disk reader plus one latest request; no UI-thread scans."""
        with self._reader_guard:
            self._reader_pending = request
            self._reader_cancel.set()
            if self._reader_thread is not None and self._reader_thread.is_alive():
                return
            self._reader_thread = threading.Thread(target=self._read_resources, name="LiteInventory", daemon=True)
            self._reader_thread.start()

    def _read_resources(self):
        while True:
            with self._reader_guard:
                request, self._reader_pending = self._reader_pending, None
                if request is None or self.closing:
                    self._reader_thread = None
                    return
                self._reader_cancel = cancel = threading.Event()
            kind = request["cmd"]
            token = request.get("token", 0)
            self.output.send("resources:loading", {"kind": kind, "token": token})
            try:
                if kind == "resources":
                    libraries = self.inventory.scan(cancel)
                    from main.core.board_catalog import _load_platformio_board_catalog, _native_board_entry, board_target
                    installed = []
                    for row in _load_platformio_board_catalog():
                        if cancel.is_set():
                            raise InterruptedError("Resource scan stopped")
                        entry = _native_board_entry(row)
                        # Keep the board's one picker row; add it only when it is new.
                        name = self.boards.label_for(board_target(row["name"], entry))
                        if not name:
                            name = f"{row['name']} [{row['platform']}:{row['id']}]"
                            self.boards.set_definition(name, entry)
                        elif not self.boards[name].get("arduino_source_file"):
                            self.boards.set_definition(name, dict(entry, label=self.boards[name].get("label") or row["name"]))
                        installed.append({"name": name, "platform": row["platform"], "mcu": row.get("mcu", ""),
                                          "id": row["id"], "frameworks": entry["frameworks"]})
                    payloads = [("resources:libraries", libraries), ("resources:boards", installed)]
                elif kind == "samples":
                    payloads = [("resources:samples", self.inventory.examples(str(request.get("library", "")), cancel))]
                else:
                    source = self.inventory.source(str(request.get("sample", "")))
                    value = source.pop("text")
                    payloads = [("resources:source", [dict(source, text=value[index:index + 16384])
                                  for index in range(0, max(1, len(value)), 16384)])]
                with self._reader_guard:
                    if cancel.is_set() or self.closing:
                        continue
                    for event, items in payloads:
                        batch = 1 if event == "resources:source" else 64
                        for start in range(0, max(1, len(items)), batch):
                            self.output.send(event, {"token": token, "reset": start == 0,
                                "items": items[start:start + batch], "done": start + batch >= len(items)})
                    self.output.send("resources:loaded", {"token": token})
            except InterruptedError:
                pass
            except Exception as exc:
                if not cancel.is_set():
                    self.output.send("resources:error", {"token": token, "message": str(exc)})

    def busy(self):
        return (self.resource_busy or self.api.is_busy or self.api._operation_worker_alive()
                or self.api._catalog_refresh_running)

    def starting_up(self):
        """Only work Lite began by itself is running. Stop is not offered for it, and
        the window may close: it ends at its next safe point."""
        if self.starting:
            return True
        return (self.api._catalog_refresh_running and not self.resource_busy and not self.api.is_busy
                and not self.api._operation_worker_alive())

    def consolidate_packages(self):
        """Upgrade old stores off the command thread, as part of starting."""
        from shared_store import legacy_cores
        if self.main_core is None or not any((old / folder).is_dir() for old in legacy_cores(self.state)
                                            for folder in ("platforms", "packages", "lib")):
            return False
        self.cancel.clear()
        self.resource_busy = True
        # Part of starting, not something the user began: Stop stays off, and
        # closing the window ends it at its next safe point.
        self.starting = True
        self.output.send("resource:busy", True)
        self.output.send("console:progress", {"action": "Finishing start"})
        self.status()

        def work():
            from shared_store import consolidate
            group = 0
            def cleanup_log(message):
                nonlocal group
                if message.startswith("Checking shared package:"):
                    group += 1
                self.log(message, progress_key=f"shared-cleanup:{os.getpid()}:{group}" if message.startswith("Package files:") else None)
            try:
                cleanup = consolidate(self.state, self.main_core, events=self.package_events, apply=True,
                                      log=cleanup_log, cancel=self.cancel, own_pid=os.getpid())
                scratch = self.state / "shared-store-cleanup.tmp"
                scratch.write_text(json.dumps(cleanup, indent=2), encoding="utf-8")
                scratch.replace(self.state / "shared-store-cleanup.json")
                if self.cancel.is_set():
                    raise InterruptedError("Old-store cleanup stopped; shared tools remain selected")
                if cleanup["deferred"]:
                    self.log(cleanup["reason"], "warning")
                elif cleanup["removed_bytes"] or cleanup["moved_bytes"]:
                    self.log(f"Shared board tools are ready; reclaimed {cleanup['removed_bytes'] / (1024 ** 3):.2f} GiB from Lite's duplicated store.", "success")
            except Exception as exc:
                self.log(f"Shared tools are selected; old-store cleanup was deferred: {exc}", "warning")
            finally:
                with self._action_lock:
                    if not self.closing:
                        self.api.refresh_board_catalog(invalidate_parsed=True)
                    self.resource_busy = False
                    self.starting = False
                    self.output.send("resource:busy", False)
                    self.status()
        self.catalog_thread = threading.Thread(target=work, name="LiteSharedStore", daemon=True)
        self.catalog_thread.start()
        return True

    def ask(self, name, data):
        """Show a question in the window; `answer` returns the reply to what waits for it."""
        kind = "confirm" if name == "compat_confirm:requested" else "password"
        with self._question_lock:
            ident = self._question[0] + 1
            self._question = (ident, kind, data.get("callback"))
        if kind == "confirm":
            self.output.send("question", {"id": ident, "kind": kind, "title": str(data.get("title", ""))[:200],
                                          "message": str(data.get("message", ""))[:4096],
                                          "accept": str(data.get("accept", ""))[:24]})
        else:
            self.output.send("question", {"id": ident, "kind": kind, "failed": data.get("failed") is True,
                                          "title": (f"{'WebREPL' if data.get('webrepl') else 'OTA'} password for "
                                                    f"{data.get('hostname') or data.get('address')}")[:200]})

    def offer_serial_access(self, port, group):
        """Linux: this account may not open the board's port. Offer to change that, with the system's own password question."""
        from src.modules.platform_runtime import serial_access_command
        manual = f"sudo usermod -aG {group} $USER"
        command = serial_access_command(group)
        if command is None:
            self.log(f"Lite cannot open {port}: your account is not in the {group} group. Run this in a terminal, "
                     f"then close Lite and open it again: {manual}", "warning")
            return

        def allow(accepted):
            if accepted:
                threading.Thread(target=work, name="LiteSerialAccess", daemon=True).start()

        def work():
            try:
                code = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, check=False).returncode
            except OSError:
                code = -1
            if code == 0:
                self.log(f"Your account is now in the {group} group. Close Lite and open it again to use {port}.", "success")
            else:
                self.log(f"Your account was not added to {group}. To allow it later, run this in a terminal, then close "
                         f"Lite and open it again: {manual}", "warning")

        self.ask("compat_confirm:requested", {
            "title": "Allow USB access?", "accept": "Allow", "callback": allow,
            "message": f"Lite cannot open {port} because your account is not in the {group} group, which owns the "
                       "boards' serial ports.\n\nAdd your account to it now? Your system asks for your password. "
                       "Afterwards, close Lite and open it again."})

    def answer(self, request):
        with self._question_lock:
            ident, kind, callback = self._question
            if request.get("id") != ident or callback is None:
                return  # Stopped, timed out or already answered.
            self._question = (ident, kind, None)
        value = request.get("value")
        if kind == "confirm":
            callback(value is True)
        else:
            callback(value[:256] if isinstance(value, str) and value else None)

    def log(self, text, tag="info", *, progress_key=None):
        self.output.send("console:log", {"text": text, "tag": tag, "newline": True,
                                       **({"progress_key": progress_key} if progress_key else {})})

    def stop_state(self):
        """Describe the same cancellation boundaries the backend enforces."""
        operation = getattr(self.api, "active_operation", None)
        phase = getattr(self.api, "_current_op_phase", None)
        if operation in {"flash", "reset", "hard_reset", "soft_reset"} or phase in {"flashing", "writing", "erasing", "resetting"}:
            return {"enabled": False, "reason": "Firmware writes and device restarts must finish before stopping"}
        if operation == "clean" or phase == "cleaning":
            return {"enabled": False, "reason": "Wait for cache cleanup to finish"}
        if getattr(self.api, "_framework_download_active", False):
            return {"enabled": False, "reason": "Wait for the native package installation to finish"}
        if self.starting_up():
            return {"enabled": False, "reason":
                "Lite is finishing its start. This step ends by itself" if self.starting else
                "Lite is reading its board list. This step ends by itself"}
        if self.resource_busy:
            return {"enabled": not self.cancel.is_set(), "reason":
                "Stopping the resource operation" if self.cancel.is_set() else
                "Stop preparation, search or downloads before the build/upload starts"}
        if self.api.is_busy:
            stopping = getattr(self.api, "_stop_requested", False)
            return {"enabled": not stopping, "reason":
                "Stopping the current operation" if stopping else
                "Stop compilation or the upload connection before firmware writing begins"}
        return {"enabled": False, "reason":
            "Wait for the current worker to finish" if self.busy() else
            "No cancellable operation is running"}

    def flavour(self):
        """The Flavour menu: the selected board's Arduino IDE options, kept with the sketch."""
        if not hasattr(self.api, "flavour_state"):
            state = {"available": False, "reason": "Flavour needs the current MCU Flasher app.", "menus": []}
        elif self.source is None:
            state = {"available": False, "reason": "Open a sketch to set its board options.", "menus": [],
                     "board": self.api.current_board}
        else:
            try:
                state = self.api.flavour_state()
            except Exception as exc:
                state = {"available": False, "reason": f"This board's options could not be read: {exc}",
                         "menus": [], "board": self.api.current_board}
        state["locked"] = bool(state.get("locked")) or self.busy()
        self.output.send("flavour", state)

    def change_flavour(self, request):
        try:
            if self.busy():
                raise ValueError("Board options cannot change while compiling or uploading.")
            if self.source is None:
                raise ValueError("Open a sketch first")
            if request.get("cmd") == "flavour_restore":
                self.api.restore_flavour()
                self.log("Board options are back to their defaults for this sketch.", "success")
            else:
                menu, option = str(request.get("menu", "")), str(request.get("option", ""))
                self.api.set_flavour(menu, option)
                self.log(f"{request.get('title') or menu}: {request.get('label') or option}. Kept with this sketch; "
                         "the next Compile uses it.", "success")
        finally:
            self.flavour()
            self.status()

    def status(self):
        target = self.api._resolve_board_info() or {}
        fixed_speed = fixed_upload_speed(target)
        tools = self.micropython_tools
        micropython = {}
        if tools is not None:
            from main.core.constants import MICROPYTHON_REPL_BAUD
            from main.core.micropython_backend import firmware_board, program_target, serial_chip
            if self.api.is_micropython:
                fixed_speed = MICROPYTHON_REPL_BAUD
            micropython = {"idf_version": tools.IDF_VERSION, "idf_ready": tools.idf_ready(),
                           "compile_board": program_target(target), "upload_board": bool(serial_chip(target)), "firmware_board": firmware_board(target)}
        self.output.send("state", {
            "busy": self.busy(), "board": self.api.current_board,
            # A board restored from this window or the sketch's settings sends no "target"
            # event; without its framework the window kept Compile and Upload disabled.
            "platform": target.get("platform", ""),
            "framework": target.get("framework", "arduino") if target else "",
            "port": self.api.current_port, "baud": self.api.current_baud,
            "upload_speed": upload_speed_value(self.api.upload_speed),
            "fixed_upload_speed": fixed_speed,
            "micropython": micropython,
            "starting": self.starting_up(),
            "monitor": self.api.serial_running, "phase": self.api.active_operation or "idle",
            "stop": self.stop_state(),
            "developer_access": self.developer_process is not None and self.developer_process.poll() is None,
            "state_path": str(self.state), "source": str(self.source or ""),
        })

    def ports(self):
        ports = self.api._scan_ports()
        from main.core import port_inventory
        devices = {p["device"] for p in ports}
        previous = {p["device"]: p for p in self.last_ports}
        if self.api.current_port and self.api.current_port not in devices and not self.api.is_busy:
            self.api._stop_serial_monitor()
            # Keep the claim while the device is absent so no other window can
            # take it; it is reselected below when its board returns.
            self.api._returning_identity = port_inventory.usb_identity(previous.get(self.api.current_port))
            self.api._returning_port = self.api.current_port
            self.api.current_port = ""
            self.log("Selected port disconnected; it stays reserved for this window until it returns.", "warning")
        self.api._restore_if_returned(ports, devices - set(previous))
        self.last_ports = ports
        from main.core.config import annotate_port_owners, get_occupied_folders
        shown = (annotate_port_owners(ports), {"open_elsewhere": sorted(get_occupied_folders())})
        if shown != self._ports_shown:
            self._ports_shown = shown
            self.output.send("ports", shown[0])
            self.output.send("sketches", shown[1])

    def _watch_ports(self):
        """Refresh the port list on a thread of its own; it never opens a port."""
        while not self.api._stop_port_monitor.wait(PORT_REFRESH_SECONDS):
            with self._action_lock:
                if self.closing:
                    return
                try:
                    self.ports()
                except Exception:
                    continue  # A list that cannot be read now is read again a second later.

    def select_project(self, path, *, open_in_new_window=False):
        source = project_folder(path)
        if source.is_relative_to(self.state):
            raise ValueError("Choose an original sketch folder, outside Lite's private state")
        from main.core.config import get_occupied_folders, set_active_sketch_dir
        from main.core.constants import is_application_codebase_dir
        if is_application_codebase_dir(source):
            raise ValueError("The MCU Flasher application folder cannot be opened as a sketch")
        if open_in_new_window and self.source is not None and source != self.source:
            if any(Path(folder) == source for folder in get_occupied_folders()):
                raise ValueError(f"{source.name} is already open in another Lite window")
            read_project_selection(source)
            self.output.send("project:window", {"path": str(source)})
            return
        if not set_active_sketch_dir(str(source)):
            raise ValueError(f"{source.name} is already open in another Lite window")
        try:
            source, staged, files, inventory, language = snapshot_sources(source, self.state)
        except Exception:
            set_active_sketch_dir(str(self.source) if self.source else None)
            raise
        if source not in self.protected:
            self.protected.append(source)
        from main.core.constants import PROJECT_BUILD_CACHE_DIR
        share_sketch_cache(source / PROJECT_BUILD_CACHE_DIR)
        switching = self.source is not None and self.source != source
        self.source = source
        self._source_inventory = inventory
        if switching:
            self._opened.clear()
        self.api.sketch_dir_path = staged
        self.api.project_language = language
        # Another sketch starts with no board and no port, as if both were unselected:
        # the serial link closes quietly and leaves DTR/RTS alone, so the board keeps running.
        release = getattr(self.api, "_release_hardware_for_new_sketch", None)  # Absent from an older engine.
        match_board = getattr(self.api, "_match_board_to_language", None)
        if switching and release is not None:
            release()
        elif match_board is not None:
            match_board()
        self.api.active_file_path = str(staged / ("main.py" if language == "micropython" else _first_root_file(files)))
        self.api.modified_files.clear()
        self.api._restore_project_compile_state()
        from main.core.config import add_recent_project
        add_recent_project(str(source))
        from main.core.log_channels import source_channels
        from main.core.cloud_sketch_service import read_project_link
        self.output.send("project", {"path": str(source), "name": source.name, "files": files, "language": language,
                                     "channels": source_channels(source),
                                     # A Cloud sketch's own copy: the main app pushes its edits, so Save to Cloud stays off.
                                     "cloud": read_project_link(source) is not None})
        self.history(expected_project=str(source))
        self.log(f"Opened {source.name} ({len(files)} files). Only the code editor's Save and Reject change them.")
        self.review.open(source)
        self.review.note_names(files)
        if self._source_watch is None:
            watch = threading.Thread(target=self._watch_sources, name="LiteSketchWatch", daemon=True)
            watch.start()
            self._source_watch = watch

    def _watch_sources(self):
        # One reader per window. Removable shares can be slow, so read them
        # outside the command lock and check ownership again before staging.
        pause = SOURCE_REFRESH_SECONDS
        while not self._stop_source_watch.wait(pause):
            pause = SOURCE_REFRESH_SECONDS
            # A save can temporarily replace or lock a file. Leave it for
            # the next poll; an explicit action reports any capture error.
            with contextlib.suppress(OSError, ValueError):
                self._refresh_idle_sources()
            with contextlib.suppress(OSError, ValueError):
                # A build reads its own copy, so an edit made meanwhile is reviewed after it.
                if not self.busy() and self.review.scan():
                    pause = EDIT_SETTLE_SECONDS

    def _refresh_idle_sources(self, *, quiet=False):
        with self._action_lock:
            if self.closing or self.source is None or self.busy():
                return
            source, previous = self.source, self._source_inventory
            language = self.api.project_language
        inventory = project_source_inventory(source, language=language)
        if inventory == previous:
            return
        inventory, contents = read_project_sources(source, inventory=inventory, require_sketch=False, language=language)
        with self._action_lock:
            # An action or project switch may have published newer inputs
            # during the read. It owns the copies, even if it has since finished.
            if (self.closing or self.busy() or self.source != source
                    or self._source_inventory is not previous):
                return
            self._publish_sources(source, inventory, contents, quiet=quiet)

    def _capture_operation_sources(self, cancelled):
        if self.closing or cancelled():
            return False
        source = self.source
        inventory, contents = read_project_sources(source, language=self.api.project_language)
        with self._action_lock:
            if self.closing or cancelled() or self.source != source:
                return False
            self._publish_sources(source, inventory, contents)
            return True

    def _publish_sources(self, source, inventory, contents, *, quiet=False):
        """Under the action lock, update only the owning window's build inputs."""
        destination, changed = stage_project_sources(source, self.state, contents)
        previous = self._source_inventory
        self._source_inventory = inventory
        if changed or previous is None or previous[1].keys() != contents.keys():
            files = sorted(contents)
            self.review.note_names(files)
            if not self.api.active_file_path or Path(self.api.active_file_path).name not in contents:
                self.api.active_file_path = str(destination / _first_root_file(files)) if files else None
            from main.core.log_channels import source_channels
            self.output.send("project:files", {"path": str(source), "files": files, "channels": source_channels(source)})
            if not quiet:
                self.log(f"Refreshed {source.name} from disk ({len(files)} files).")

    def edit_source(self, request):
        """The code editor's two commands. Each gets exactly one `source` answer, a problem included."""
        name, base, saving = str(request.get("name", "")), request.get("base"), request["cmd"] == "source_save"
        try:
            answer = self.save_source(name, base, str(request.get("text", ""))) if saving else self.open_source(name, base)
        except OSError as exc:
            from src.modules.file_access import file_access_message
            answer = {"error": file_access_message(self.source / name, exc)}
        except (RuntimeError, ValueError) as exc:
            answer = {"error": str(exc)}
        self.output.send("source", {"path": str(self.source), "name": name, "saving": saving, **answer})
        if answer.get("saved"):
            with contextlib.suppress(OSError, ValueError):
                self.review.saved(name)
            with contextlib.suppress(OSError, ValueError):  # The next poll reads the sketch again.
                self._refresh_idle_sources(quiet=True)

    def decide_review(self, request):
        """Accept or Reject an AI edit. Reject puts the file's earlier text back, the one other change Lite makes to a sketch."""
        name = self.review.decide(request)
        if name is None:
            return
        if name in self._opened and (self.source / name).is_file():
            self.edit_source({"cmd": "source_open", "name": name})
        with contextlib.suppress(OSError, ValueError):
            self._refresh_idle_sources(quiet=True)

    def open_source(self, name, base):
        """A file's text, left out when the window already has it."""
        if self.source is None or name not in self._source_inventory[1]:
            raise ValueError(f"{name} is not a file of the open sketch.")
        data = (self.source / name).read_bytes()
        answer = {"base": _fingerprint(data)}
        if answer["base"] != base:
            answer["text"] = _editor_text(name, data)
        self._opened.add(name)
        return answer

    def save_source(self, name, base, text):
        """Write one edited file, the only change Lite makes to a sketch, unless the disk holds something else
        than the text it was edited from: then the window gets that and asks."""
        if name not in self._opened:
            raise ValueError(f"Open {name} before saving it.")
        from main.core.file_utils import ensure_file_writable, write_source_text
        target = self.source / name
        try:
            previous = target.read_bytes()
        except FileNotFoundError:
            previous = None
        if _fingerprint(previous) != base:
            return {"base": _fingerprint(previous), "conflict": True,
                    "text": None if previous is None else _editor_text(name, previous)}
        if previous and previous.count(b"\r\n") * 2 > previous.count(b"\n"):
            text = text.replace("\n", "\r\n")
        with writable_here(target.parent):
            ensure_file_writable(target)
            write_source_text(target, text, expected=previous)
        return {"base": _fingerprint(text.encode("utf-8")), "saved": True}

    def micropython_boards(self):
        """MicroPython's own boards for a MicroPython sketch; None otherwise or with an older engine."""
        if not self.api.is_micropython:
            return None
        try:
            from main.core.micropython_backend import boards
        except ImportError:
            return None
        from main.core.board_catalog import BoardCatalog
        return BoardCatalog(boards())  # Searchable like PlatformIO's catalog.

    def history(self, *, expected_project=None, expected_board=None):
        from main.core.config import load_recent_projects, load_recent_boards
        projects = load_recent_projects()[:10]
        # Recent boards are PlatformIO's; a MicroPython sketch picks from MicroPython's own boards.
        micropython = self.micropython_boards() is not None
        current = () if micropython else (self.boards.canonical(name) for name in load_recent_boards())
        boards = list(dict.fromkeys(name for name in current if name))[:5]
        self.output.send("history", {"projects": projects, "boards": boards})
        if ((expected_project and expected_project not in projects)
                or (expected_board and not micropython and expected_board not in boards)):
            self.log("The selection is active, but recent history could not be saved. Check Lite's settings permissions.", "warning")

    def require_action_ready(self, action):
        if self.source is None:
            raise ValueError("Open a sketch folder first")
        is_python = self.api.project_language == "micropython"
        if not self.api.current_board or (not is_python and self.api.current_board not in self.boards):
            raise ValueError("Select a board first")
        if is_python:
            from main.core.micropython_backend import program_target, serial_chip
            info = self.api._resolve_board_info()
            if action == "compile" and not program_target(info):
                raise ValueError("Select a MicroPython board in the board picker")
            if action == "upload" and not serial_chip(info):
                raise ValueError("Select a MicroPython board in the board picker")
        else:
            from main.core.target_profile import target_problem
            problem = target_problem(self.api._resolve_board_info(), arduino_sketch=False)
            if problem:
                raise ValueError(problem)
        if action == "upload":
            self.require_connected_port("Upload")
            from main.core.ota import is_network_port
            if is_network_port(self.api.current_port):
                from main.core.ota_upload import wifi_upload_problem
                # A MicroPython board on Wi-Fi takes uploads through its WebREPL.
                problem = "" if is_python else wifi_upload_problem(self.api._resolve_board_info())
                if problem:
                    raise ValueError(problem)

    def require_connected_port(self, action):
        if not self.api.current_port:
            raise ValueError(f"Select a connected serial port before {action}")
        if self.api.current_port not in {item["device"] for item in self.api._scan_ports()}:
            raise ValueError(f"The selected port disconnected. Select a connected port before {action}")
        self.require_port_owned()

    def require_port_owned(self):
        from main.core.config import port_owner_window
        owner = port_owner_window(self.api.current_port)
        if owner:
            raise ValueError(f"{self.api.current_port} is selected in {owner}. Release it there first.")

    def pio_environment(self):
        core = self.inventory.core
        env = dict(os.environ)
        for name, directory in {
            "PLATFORMIO_CORE_DIR": core, "PLATFORMIO_PLATFORMS_DIR": core / "platforms",
            "PLATFORMIO_PACKAGES_DIR": core / "packages", "PLATFORMIO_CACHE_DIR": core / ".cache",
            "PLATFORMIO_GLOBALLIB_DIR": core / "lib",
        }.items():
            directory.mkdir(parents=True, exist_ok=True)
            env[name] = str(directory)
        env["PLATFORMIO_SETTING_ENABLE_TELEMETRY"] = "no"
        env["PLATFORMIO_SETTING_ENABLE_CACHE"] = "yes"
        if self.main_core is not None:
            env["MCU_LITE_MAIN_CORE"] = str(self.main_core)
        else:
            env.pop("MCU_LITE_MAIN_CORE", None)
        return env

    def run_pio(self, arguments, *, timeout=1200):
        return self.run_tool(["-m", "platformio", *arguments], timeout=timeout)

    def run_tool(self, arguments, *, timeout=1200):
        from src.modules.bootstrap_pip_monitor import _exited
        if self.cancel.is_set():
            raise InterruptedError("Resource operation cancelled before launch")
        env = self.pio_environment()
        for key in ("MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_WORKSPACE_RUNTIME", "PIP_NO_INDEX"):
            env.pop(key, None)
        job = None
        if sys.platform == "win32":
            from src.modules.bootstrap_pip_monitor import _WindowsJob
            job = _WindowsJob()
            options = {"creationflags": 0x08000004}  # No console; assign while suspended.
        else:
            options = {"start_new_session": True}
        try:
            process = subprocess.Popen([sys.executable, "-B", "-u", *arguments],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", env=env, cwd=self.state, **options)
            process._lite_owned_job = job
            if job is not None:
                try:
                    job.assign_and_resume(process)
                except Exception:
                    # Assignment failed before resume: the original process
                    # handle names the suspended child, which has no children.
                    process.terminate()
                    process.wait(timeout=10)
                    process.stdout.close()
                    raise
        except Exception:
            if job is not None:
                job.close()
            raise
        self.process = process
        # A draining reader lets the owner enforce elapsed budgets even when a
        # downloader is silent. Cancellation is of this process tree only.
        lines = queue.Queue(maxsize=256)
        abandoned = threading.Event()
        def publish(line):
            while not abandoned.is_set():
                try:
                    lines.put(line, timeout=.1)
                    return
                except queue.Full:
                    continue
        def drain():
            try:
                while line := process.stdout.readline(8192):
                    publish(line)
            finally:
                publish(None)
        threading.Thread(target=drain, daemon=True).start()
        deadline = time.monotonic() + timeout
        file_progress = None
        file_group = 0
        try:
            while True:
                if self.cancel.is_set() or time.monotonic() >= deadline:
                    raise RuntimeError("Resource operation cancelled" if self.cancel.is_set() else f"Resource operation exceeded its {timeout:g}-second budget")
                try:
                    line = lines.get(timeout=.1)
                except queue.Empty:
                    continue
                if line is None:
                    break
                text = line.rstrip()
                progress = re.fullmatch(r"Package files:\s*(\d+)/(\d+)", text)
                if progress:
                    if file_progress is None or int(progress[1]) == 0:
                        file_group += 1
                        file_progress = f"resource:{process.pid}:files:{file_group}"
                    self.log(text, progress_key=file_progress)
                else:
                    file_progress = None
                    self.log(text)
            while not _exited(process):
                if self.cancel.is_set() or time.monotonic() >= deadline:
                    raise RuntimeError("Resource operation cancelled" if self.cancel.is_set() else f"Resource operation exceeded its {timeout:g}-second budget")
                time.sleep(.05)
        finally:
            abandoned.set()
            # Retain the POSIX parent PID until this group's retirement; Windows
            # uses the assigned Job and the original process handle throughout.
            # Venv redirectors can exit while descendants retain the output pipe.
            try:
                self.stop_owned_process(process)
            finally:
                if job is not None:
                    job.close()
                process.stdout.close()
                self.process = None
        if self.cancel.is_set():
            raise InterruptedError("Resource operation cancelled")
        if process.returncode:
            raise RuntimeError(f"Resource tool exited with code {process.returncode}; see Build monitor")

    @staticmethod
    def stop_owned_process(process):
        from src.modules.bootstrap_pip_monitor import _stop
        job = getattr(process, "_lite_owned_job", None)
        if sys.platform == "win32" and job is None:
            raise RuntimeError("Cannot stop a resource process without its owned Windows job")
        _stop(process, job)

    def package_lock(self):
        """One Lite window at a time changes the shared package store."""
        return hold_lock(self.state / "packages.lock", budget=1200, cancel=self.cancel, notify=self.log,
                         waiting="Waiting for another Lite window to finish installing tools or libraries...")

    def prepare_board(self, info):
        from main.core.target_profile import target_problem
        problem = target_problem(info, arduino_sketch=False)
        if problem:
            raise ValueError(problem)
        target = self.session / "prepare"
        target.mkdir(parents=True, exist_ok=True)
        values = [str(info[key]) for key in ("platform", "board", "framework")]
        if any("\n" in value or "\r" in value for value in values):
            raise ValueError("Invalid target definition")
        config = target / "platformio.ini"
        text = "[env:lite]\nplatform = " + values[0] + "\nboard = " + values[1] + "\nframework = " + values[2] + "\n"
        protocol = str(info.get("upload_protocol") or "")
        if protocol:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", protocol):
                raise ValueError("Invalid upload protocol")
            text += "upload_protocol = " + protocol + "\n"
        if not config.is_file() or config.read_text(encoding="utf-8") != text:
            config.write_text(text, encoding="utf-8")
        self.log("Checking compiler, framework and upload tools for " + values[1])
        self.output.send("console:progress", {"action": "Checking build and upload tools"})
        result = target / "result.json"
        self.run_tool([str(LITE / "python/preparation.py"), "--config", str(config), "--result", str(result)])
        report = json.loads(result.read_text(encoding="utf-8"))
        # Publish the real installed manifests before computing a build key.
        # An asynchronous catalog change must never race firmware certification.
        self.api.refresh_board_catalog(invalidate_parsed=True)
        deadline = time.monotonic() + 60
        while self.api._catalog_refresh_running:
            if self.cancel.is_set():
                raise InterruptedError("Preparation cancelled before the action started")
            if time.monotonic() > deadline:
                raise RuntimeError("Board catalog is still loading; try again when it finishes")
            time.sleep(.05)
        return report

    def resources(self, request, *, after=None):
        action = request["cmd"]
        board = self.api.current_board
        info = dict(self.api._resolve_board_info(board)) if action == "board_install" and board else None
        if action == "board_install" and not info:
            raise ValueError("Select a board first")
        self.resource_busy = True
        self.cancel.clear()
        self.output.send("resource:busy", True)
        self.output.send("console:progress", {"action": {
            "library_search": "Searching libraries", "library_install": "Installing library",
            "board_install": "Preparing board tools", "micropython_source": "Reading MicroPython sketch",
            "micropython_install": "Installing ESP-IDF"}[action]})
        def work():
            handed_off = False
            try:
                if after is not None and not self._capture_operation_sources(self.cancel.is_set):
                    raise InterruptedError("Preparation cancelled before the action started")
                if action == "library_search":
                    query = str(request.get("query", ""))[:200]
                    result = self.session / "library-search.json"
                    self.run_tool([str(LITE / "python/registry.py"), "--query=" + query,
                                   "--result", str(result)], timeout=30)
                    results = json.loads(result.read_text(encoding="utf-8"))
                    completed = "libraries", {"query": query, "items": rank_libraries(results, query)}
                elif action == "library_install":
                    spec = str(request.get("spec", ""))
                    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_. +()-]+@[A-Za-z0-9_.+-]+", spec):
                        raise ValueError("Select a versioned library from the registry results")
                    self.log(f"Installing {spec} into the shared library store")
                    with self.package_lock():
                        self.run_tool([str(LITE / "python/preparation.py"), "--library", spec,
                                       "--result", str(self.session / "library-result.json")])
                    completed = "resource:installed", {"spec": spec}
                elif action == "board_install":
                    with self.package_lock():
                        self.prepare_board(info)
                    completed = "resource:installed", {"spec": board}
                elif action == "micropython_install":
                    tools = self.micropython_tools
                    completed = "resource:installed", {"spec": f"ESP-IDF {tools.IDF_VERSION}"}
                    if hasattr(tools, "SetupProgress"):
                        # One replace-in-place line; setup.log keeps the installer's output.
                        key = f"esp-idf-setup:{os.getpid()}"
                        # While a board's firmware is prepared: its header above the build log, and its whole output.
                        header, results, options = {}, [], {}

                        def progress(status, version=tools.IDF_VERSION):
                            if header:
                                header["percent"] = status.percent
                                self.output.send("firmware", dict(header))
                                return
                            shown = f" · {status.percent}%" if status.percent is not None else "…"
                            self.log(f"ESP-IDF {version} · {status.phase} {status.item}{shown}", progress_key=key)

                        def report(line):
                            if header:
                                from src.modules.bootstrap_micropython import firmware_line_tone
                                self.log(line, firmware_line_tone(line))

                        def firmware(entry, index, count, ok):
                            from src.modules.bootstrap_micropython import firmware_detail, firmware_result
                            if ok is None:
                                header.update(name=entry.name, tag=entry.id, step=f"Board {index + 1} of {count}",
                                              detail=firmware_detail(entry), percent=0)
                                self.output.send("console:clear", None)  # Each board's log starts clean.
                                self.output.send("firmware", dict(header))
                            else:
                                results.append(firmware_result(entry, ok))

                        if hasattr(tools, "BOARDS"):  # An older engine has no per-board callback.
                            options["firmware"] = firmware
                        self.log(f"Installing ESP-IDF {tools.IDF_VERSION}. Its full output is in "
                                 f"{tools.tool_store() / 'setup.log'}")
                        try:
                            failed = tools.install_idf(report=report, cancelled=self.cancel.is_set,
                                                       progress=progress, **options)
                        finally:
                            header.clear()
                            self.output.send("firmware", None)
                        for text, tag in results:
                            self.log(text, "success" if tag == "ok" else "warning")
                        if failed:
                            self.log(f"The {', '.join(failed)} firmware did not build; flashing it from "
                                     "Resources → MicroPython builds it again. See setup.log.", "warning")
                    else:
                        tools.install_idf(report=self.log, cancelled=self.cancel.is_set)
                else:
                    completed = None  # The capture above is all a MicroPython sketch needs before handoff.
                if after is None:
                    # Stop and publication share ownership: a stopped request
                    # cannot publish late results/success or block a new search.
                    with self._action_lock:
                        if self.cancel.is_set():
                            raise InterruptedError("Resource operation cancelled")
                        if completed is not None:
                            self.output.send(*completed)
                        self.log("Resource operation completed", "success")
                        self.resource_busy = False
                        self.output.send("resource:busy", False)
                        self.status()
                        handed_off = True
                else:
                    # Stop and the handoff share a lock: a late Stop either
                    # cancels preparation or reaches the original operation.
                    with self._action_lock:
                        if self.cancel.is_set():
                            raise InterruptedError("Preparation cancelled before the action started")
                        if self.api.current_board != board:
                            raise RuntimeError("The selected board changed; try the action again")
                        self.require_action_ready(after)
                        if completed is not None:
                            self.output.send(*completed)
                        if after == "upload" and self.api.project_language != "micropython":
                            self.api.skip_compile = True
                        {"compile": self.api.compile_sketch, "upload": self.api.upload_sketch}[after]()
                        self.resource_busy = False
                        self.output.send("resource:busy", False)
                        self.status()
                        handed_off = True
            except Exception as exc:
                self.output.send("error", {"message": str(exc)})
                self.log(str(exc), "error")
            finally:
                if not handed_off:
                    with self._action_lock:
                        self.resource_busy = False
                        self.output.send("resource:busy", False)
                        self.status()
        self.catalog_thread = threading.Thread(target=work, name="LiteResources", daemon=True)
        self.catalog_thread.start()

    def dispatch(self, request):
        with self._action_lock:
            return self._dispatch(request)

    def open_developer_access(self):
        process = self.developer_process
        if process is not None and process.poll() is None:
            if self.developer_ready:
                self.output.send("developer:ready", {"pid": self.developer_pid})
            return
        with self._developer_guard:
            # A finished helper's watcher must not release the lock this launch holds.
            self.developer_process = None
            if self.developer_lock is None:
                self.developer_lock = try_lock(self.state / "developer-access.lock")
                if self.developer_lock is None:
                    raise RuntimeError("Developer Access is already open in another Lite window.")
        log_path = self.state / "developer-access.log"
        log = log_path.open("wb")
        try:
            command = [sys.executable, "-B", str(LITE / "python/developer.py")]
            options = developer_launch_options()
            process = subprocess.Popen(command, env=environment(self.state), cwd=self.state / "engine",
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, **options)
        except Exception:
            log.close()
            self._release_developer_lock()
            raise
        self.developer_process = process
        self.developer_ready = False
        self.developer_pid = None
        self.output.send("developer:status", True)
        self.log("Opening Developer Access...", "info")

        def startup_slow():
            if self.developer_process is process and process.poll() is None and not self.developer_ready:
                self.output.send("error", {"message": f"Developer Access is taking longer to open. Details: {log_path}"})

        notice = threading.Timer(20, startup_slow)
        notice.daemon = True
        notice.start()

        def read_ready():
            line = process.stdout.readline(256)
            try:
                frame = json.loads(line)
                if (isinstance(frame, dict) and set(frame) == {"event", "pid"}
                        and frame["event"] == "ready" and process.poll() is None
                        and owned_portal_pid(process, frame["pid"])):
                    self.developer_pid = frame["pid"]
                    self.developer_ready = True
                    notice.cancel()
                    self.output.send("developer:ready", {"pid": self.developer_pid})
                    self.log("Developer Access is ready.", "info")
            except (ValueError, TypeError):
                pass

        threading.Thread(target=read_ready, name="LiteDeveloperReady", daemon=True).start()

        def watch():
            result = process.wait()
            notice.cancel()
            log.close()
            with self._developer_guard:
                current = self.developer_process is process
            if current:
                self.developer_ready = False
                self.developer_pid = None
                self._release_developer_lock(process)
                self.output.send("developer:status", False)
            if result and not self.closing:
                self.output.send("error", {"message": f"Developer Access could not start. Details: {log_path}"})

        threading.Thread(target=watch, name="LiteDeveloperAccess", daemon=True).start()

    def _release_developer_lock(self, process=None):
        """Release the cross-window portal lock; a stale helper's watcher cannot."""
        with self._developer_guard:
            if process is not None and self.developer_process is not process:
                return
            lock, self.developer_lock = self.developer_lock, None
        if lock is not None:
            lock.close()

    def activate_developer_access(self):
        process = self.developer_process
        if process is None or process.poll() is not None or not self.developer_ready:
            raise RuntimeError("Developer Access is not ready. Retry the five-click gesture.")
        try:
            process.stdin.write(b"activate\n")
            process.stdin.flush()
        except (BrokenPipeError, OSError):
            raise RuntimeError("Developer Access is closing. Retry the five-click gesture.") from None

    def _dispatch(self, request):
        cmd = request.get("cmd")
        if "clear_build" in request:
            # This window's "Clear on action" choices. The build monitor clears here, before the
            # action prepares its tools; the shared backend clears the serial monitor where the main window does.
            if request["clear_build"] and cmd in _CLEARING_ACTIONS:
                self.output.send("console:clear")
            self.api.clear_serial_on_action = bool(request.get("clear_serial"))
        if cmd == "shutdown":
            if self.busy() and not self.starting_up():
                raise RuntimeError("Wait for the current operation before closing Lite")
            return False
        if cmd == "stop":
            policy = self.stop_state()
            if policy["enabled"]:
                if self.resource_busy:
                    self.cancel.set()
                else:
                    self.api.stop_operation()
            self.status()
            return True
        if cmd == "status":
            self.status()
            return True
        if cmd == "ports":
            if request.get("scan") is True:
                self.api.request_port_scan()  # Refresh: look for Wi-Fi boards now.
            self.ports()
            return True
        if cmd == "answer":
            self.answer(request)
            return True
        if cmd == "history":
            self.history()
            return True
        if cmd == "developer_access":
            self.open_developer_access()
            return True
        if cmd == "developer_activate":
            self.activate_developer_access()
            return True
        if cmd == "boards":
            query = str(request.get("query", ""))[:200]
            micropython = self.micropython_boards()
            self.output.send("boards", self.board_search.find(self.boards, query) if micropython is None
                             else self.micropython_search.find(micropython, query))
            return True
        if cmd in {"resources", "samples", "sample_source"}:
            self.read_resource(request)
            return True
        if cmd == "cloud":
            self.cloud.request(request)  # On its own thread: a compile or upload may run meanwhile.
            return True
        if cmd == "secret_keys":
            self.keys.request(request)  # Also on its own thread; a build reads the keys as they are saved.
            return True
        if cmd in {"source_open", "source_save"}:
            self.edit_source(request)  # Also during a build, which reads its own copy.
            return True
        if cmd == "review_watch":
            self.review.watching = request.get("on") is True
            return True
        if cmd in {"review_accept", "review_reject"}:
            self.decide_review(request)
            return True
        if cmd == "flavour":
            self.flavour()
            return True
        if cmd in {"flavour_set", "flavour_restore"}:
            self.change_flavour(request)
            return True
        if self.busy():
            raise RuntimeError("Wait for the current operation to finish")
        if cmd == "project":
            self.select_project(str(request.get("path", "")),
                                open_in_new_window=request.get("open_in_new_window") is True)
        elif cmd == "board":
            name = str(request.get("name", ""))
            micropython = self.micropython_boards()
            if request.get("restore") is True:
                # The board this window was left with. One the catalog no longer
                # knows as an exact target simply stays unselected.
                from main.core.target_profile import target_problem
                name = name if micropython is not None else self.boards.canonical(name)
                if not name or self.api.current_board or target_problem(self.api._resolve_board_info(name)):
                    self.status()
                    return True
            if name not in (self.boards if micropython is None else micropython):
                raise ValueError("Select an exact board from search results")
            self.api.select_board(name)
            info = self.api._resolve_board_info(name)
            self.output.send("target", {"name": name, "platform": info.get("platform", ""),
                "framework": info.get("framework", "arduino")})
            self.history(expected_board=name)
        elif cmd == "port":
            value = str(request.get("value", ""))
            # Select without opening: only the explicit Connect action attaches.
            if value and value not in {item["device"] for item in self.api._scan_ports()}:
                raise ValueError("Port is no longer connected")
            self.api._stop_serial_monitor()
            from main.core.config import claim_serial_port, port_owner_window
            if not claim_serial_port(value):
                owner = port_owner_window(value)
                raise ValueError(f"{value} is selected in {owner}. Release it there first." if owner
                                 else "Could not save the port selection. Check Lite's settings permissions.")
            self.api._returning_port = ""
            self.api.current_port = value
        elif cmd == "monitor":
            if request.get("connect"):
                if not self.api.current_port:
                    raise ValueError("Select a connected port first")
                self.require_port_owned()
                self.api._start_serial_monitor()
            else:
                self.api._stop_serial_monitor()
        elif cmd == "baud":
            self.api.set_baud_rate(int(request["value"]), allow_reset=False)
        elif cmd == "upload_speed":
            if self.api.project_language == "micropython":
                raise ValueError("MicroPython sketch uploads use the REPL's fixed baud rate")
            self.api.set_upload_speed(int(request["value"]))
        elif cmd == "send":
            self.api.serial_send(str(request.get("text", ""))[:16384], str(request.get("ending", "both")))
        elif cmd in {"compile", "upload", "clean"}:
            if self.source is None:
                raise ValueError("Open a sketch folder first")
            is_python = self.api.project_language == "micropython"
            if cmd != "clean":
                self.review.require_decided(cmd.capitalize())
                self.require_action_ready(cmd)
                preparation = "micropython_source" if is_python else "board_install"
                self.resources({"cmd": preparation}, after=cmd)
            else:
                # Lite's private copy: a MicroPython sketch's caches and .venv, or the Arduino build cache.
                self.api.clean_cache()
        elif cmd == "micropython_install":
            if self.micropython_tools is None:
                raise ValueError(MICROPYTHON_UPDATE_REQUIRED)
            self.resources(request)
        elif cmd in {"library_search", "library_install", "board_install"}:
            self.resources(request)
        else:
            raise ValueError("Unknown Lite command")
        self.status()
        return True

    def close(self):
        with self._action_lock:
            self.closing = True
            self._stop_source_watch.set()
            self._reader_cancel.set()
            self.cancel.set()
        self.review.close()
        # The workspace asks users to close the portal first. A lost workspace
        # leaves its portal alive rather than losing an unsaved draft or write.
        self.api._stop_port_monitor.set()
        if self.resource_busy and self.catalog_thread:
            self.catalog_thread.join(timeout=25)
        if self.api.is_busy:
            self.api.stop_operation()
            # Never terminate a programmer during its write. Lost UI waits for
            # the original backend's flash/restart worker to complete.
            while self.api._operation_worker_alive():
                time.sleep(.2)
        self.api._stop_serial_monitor()
        # Release the port and sketch at once: a window reopened while this
        # worker finishes closing can select them again.
        from main.core.config import claim_serial_port, set_active_sketch_dir
        claim_serial_port("")
        set_active_sketch_dir(None)
        self.api._serial_send_queue.stop()
        self.api._stop_serial_notifications()


def try_lock(path):
    """Open and exclusively lock `path` without waiting; None when it is held.
    Process exit releases the lock, so a crashed window never strands it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a+b")
    try:
        if sys.platform == "win32":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return stream
    except OSError:
        stream.close()
        return None


def hold_lock(path, *, budget, cancel=None, notify=None, waiting=""):
    """Wait for a shared-state lock within a finite elapsed-time budget."""
    deadline = time.monotonic() + budget
    announced = False
    while (stream := try_lock(path)) is None:
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Stopped while waiting for another Lite window")
        if time.monotonic() >= deadline:
            raise RuntimeError("Another Lite window is still using shared tools. Try again when it finishes.")
        if not announced and waiting:
            announced = True
            (notify or (lambda text: print(text, file=sys.stderr, flush=True)))(waiting)
        time.sleep(.1)
    return stream


def live_workers(state, own=None):
    """PIDs of other Lite windows' workers; each holds its own lock while alive."""
    live = set()
    for path in (state / "workers").glob("*.lock"):
        if not path.stem.isdigit() or int(path.stem) == own:
            continue
        stream = try_lock(path)
        if stream is None:
            live.add(int(path.stem))
        else:
            stream.close()
            try:
                path.unlink()
            except OSError:
                pass
    return live


def start_session(state):
    """Register this window's worker and give it private scratch storage.

    Several Lite windows share one state directory: settings, packages and the
    backend snapshot. Each worker holds its own lock for its lifetime, keeps
    per-window scratch under sessions/<pid>, and refreshes the shared backend
    snapshot only while no other Lite window is running from it."""
    pid = os.getpid()
    lock = try_lock(state / "workers" / f"{pid}.lock")
    if lock is None:
        raise RuntimeError("Lite could not register this window. Close Lite and try again.")
    others = live_workers(state, pid)
    sessions = state / "sessions"
    sessions.mkdir(exist_ok=True)
    for folder in sessions.iterdir():
        if folder.name.isdigit() and int(folder.name) != pid and int(folder.name) not in others and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)
    session = sessions / str(pid)
    session.mkdir(exist_ok=True)
    with hold_lock(state / "engine.lock", budget=120,
                   waiting="Waiting for another Lite window to finish starting..."):
        if live_workers(state, pid) and (state / "engine-manifest.json").is_file():
            engine = state / "engine"
            print("Another Lite window is open; this window shares its backend snapshot.", file=sys.stderr, flush=True)
        else:
            engine = snapshot_engine(ORIGINAL, state)
    return lock, session, engine


def main():
    host_check()
    main_core = main_core_directory(ORIGINAL)
    main_download = main_download_directory(ORIGINAL)
    os.environ["MCU_LITE_MAIN_CORE"] = str(main_core)
    os.environ["MCU_LITE_MAIN_DOWNLOAD"] = str(main_download)
    os.environ["MCU_LITE_MAIN_EVENTS"] = str(ORIGINAL / "logs/package-jobs")
    # The copied backend shares the original application's private tools.
    if sys.platform == "win32":
        main_python = ORIGINAL / "src/_python/python.exe"
    else:
        main_python = ORIGINAL / ".venv-linux/bin/python"
    os.environ["MCU_LITE_MICROPYTHON_PYTHON"] = str(main_python if main_python.is_file() else Path(sys.executable).absolute())
    os.environ["MCU_LITE_MICROPYTHON_STORE"] = str(_shared_micropython_store().absolute())
    state = state_directory()
    adopt_legacy_state(state)
    state.mkdir(parents=True, exist_ok=True)
    for folder in ("tmp", "data", "cache", "config", "windows-local", "windows-roaming"):
        (state / folder).mkdir(exist_ok=True)
    lock, session, engine = start_session(state)
    isolated = environment(state)
    for key in os.environ.keys() - isolated.keys():
        del os.environ[key]
    os.environ.update(isolated)
    sys.path.insert(0, str(engine))
    child_setup()
    # Backend startup diagnostics never enter the JSON protocol.
    output = Output()
    sys.stdout = sys.stderr
    from PySide6.QtCore import QCoreApplication
    application = QCoreApplication.instance() or QCoreApplication([])
    from main.core import config
    # Ports are shared with the main app: read its live instances as well.
    config._peer_instance_registries = lambda: ((ORIGINAL / "src" / "gui_config.json",),)
    config._OWN_PRODUCT_WINDOW, config._PEER_PRODUCT_WINDOW = "another Lite window", "the MCU Flasher app"
    worker = Worker(state, output, main_core=main_core, main_download=main_download, session=session)
    # Wi-Fi (OTA) boards join the port list as the main app finds them, over mDNS.
    threading.Thread(target=worker.api._network_monitor_loop, name="LiteNetworkPorts", daemon=True).start()
    if not worker.consolidate_packages():
        worker.api.refresh_board_catalog()
    output.send("ready", {"protocol": 1, "state_path": str(state), "host": platform.system()})
    worker.history()
    worker.ports()
    threading.Thread(target=worker._watch_ports, name="LitePorts", daemon=True).start()
    worker.status()
    try:
        while line := sys.stdin.buffer.readline(MAX_FRAME + 1):
            if len(line) > MAX_FRAME:
                output.send("error", {"message": "Command exceeds the 8 MiB limit"})
                break
            request = None
            try:
                request = json.loads(line)
                if not isinstance(request, dict):
                    raise ValueError("Expected a JSON object")
                if not worker.dispatch(request):
                    break
            except Exception as exc:
                output.send("error", {"message": str(exc)})
                worker.status()
            finally:
                if isinstance(request, dict) and isinstance(request.get("id"), int):
                    output.send("ack", {"id": request["id"]})
            application.processEvents()
    finally:
        worker.close()
        output.send("closed")
        output.queue.join()
        lock.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Fatal startup is still machine-readable; Rust keeps its window open.
        print(json.dumps({"event": "fatal", "data": {"message": str(exc)}}), file=sys.__stdout__, flush=True)
        raise SystemExit(1)
