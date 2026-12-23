"""The simulator's setup: which systems it takes, its shipped files, downloads, repair, and that it misses no package."""

import ast
import hashlib
import http.server
import os
import subprocess
import sys
import threading
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import bootstrap
from sim import host
from sim.avr import native_core_path

ARCHES = ("xtensa", "riscv32")


class Quiet(bootstrap.Report):
    """A report without a log file."""

    def __init__(self):
        self.lines, self.cancelled = [], threading.Event()

    def write(self, text):
        self.lines.append(text)


def refused(action, *words) -> None:
    try:
        action()
    except bootstrap.SetupError as error:
        assert all(word in str(error) for word in words), error
    else:
        raise AssertionError(f"This must be refused: {words}")


def test_admission() -> None:
    assert bootstrap.admit()
    for machine in ("aarch64", "arm64", "armv7l", "i686"):
        with patch.object(bootstrap, "_machine", lambda machine=machine: machine):
            refused(bootstrap.admit, "AMD64", "ARM is not supported")
    if not host.WINDOWS:
        from src.modules import ubuntu_release
        with patch.object(ubuntu_release, "linux_distribution", side_effect=RuntimeError("MCU Flasher needs Ubuntu")):
            refused(bootstrap.admit, "MCU Simulator needs Ubuntu")


def test_shipped_files() -> None:
    """Every supported Python has a fast processor for today's source, and the emulators have today's patch."""
    cores = {path.name for path in (bootstrap.NATIVE_CORES / native_core_path().parent.name).glob("core.*")}
    expected = {f"core.cpython-{tag}-x86_64-linux-gnu.so" for tag in ("312", "313", "314", "315")} | {"core.cp314-win_amd64.pyd"}
    assert cores == expected, f"Run build_avr.py: the source changed or a file is missing ({expected - cores})"
    for system, suffix in (("linux", ""), ("windows", ".exe")):
        with zipfile.ZipFile(bootstrap.SIMULATOR / "prebuilt" / f"qemu-{system}-amd64.zip") as bundle:
            names = set(bundle.namelist())
            assert {f"qemu/bin/qemu-system-{arch}{suffix}" for arch in ARCHES} <= names, system
            assert sum(name.endswith("rom.bin") for name in names) >= 3 and "qemu/COPYING" in names, system
            patched = bundle.read("qemu/esp32-gpio.patch").replace(b"\r\n", b"\n")
        assert patched == (bootstrap.SIMULATOR / "esp32-gpio.patch").read_bytes().replace(b"\r\n", b"\n"), \
            f"Run build-qemu.sh {system}: the patch changed"
    for name in ("WINDOWS.exe", "UBUNTU", "LINUX_MINT", "FEDORA", "run.sh"):
        path = bootstrap.SIMULATOR / name
        assert path.is_file() and (host.WINDOWS or os.access(path, os.X_OK)), name
    bootstrap.check_folder()


def test_no_package_is_missed() -> None:
    """Whatever the simulator imports is Python's own, this checkout's, or in the list that setup installs."""
    installed = {url.rsplit("/", 1)[-1].split("-")[0].lower() for url, _digest in bootstrap.WHEELS}
    known = {"PySide6" if "pyside6_essentials" in installed else "", *installed} | {"shiboken6"}
    local = {path.stem for path in HERE.iterdir()} | {"src", "main", "direct"} | \
            {path.stem for path in (bootstrap.ROOT / "src" / "modules").iterdir()}
    for path in [*HERE.glob("*.py"), *HERE.glob("gui/**/*.py"), *HERE.glob("sim/**/*.py")]:
        if path.name == "build_avr.py":
            continue  # Only for whoever changes the processor. It fetches its own tools.
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import) else
                     [node.module] if isinstance(node, ast.ImportFrom) and not node.level else [])
            for name in names:
                top = name.split(".")[0]
                assert top in sys.stdlib_module_names or top in local or top in known, f"{path.name} imports {name}"


def test_downloads() -> None:
    payload, requests = b"tool" * 100_000, []

    class Server(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            broken = self.path == "/flaky.zip" and requests.count(self.path) == 1
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload[:1000] if broken else payload)

        def log_message(self, *_arguments):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address, digest = f"http://127.0.0.1:{server.server_port}", hashlib.sha256(payload).hexdigest()
    with TemporaryDirectory() as folder, patch.object(bootstrap.time, "sleep", lambda _seconds, wait=threading.Event().wait: wait(.01)):
        folder = Path(folder)
        good, flaky = bootstrap.download(((address + "/good.zip", digest), (address + "/flaky.zip", digest)), folder, Quiet(), "test")
        assert good.read_bytes() == flaky.read_bytes() == payload and requests.count("/flaky.zip") == 2
        bootstrap.download(((address + "/good.zip", digest),), folder, Quiet(), "test")
        assert requests.count("/good.zip") == 1, "A finished file is not fetched again"
        refused(lambda: bootstrap.download(((address + "/bad.zip", "0" * 64),), folder, Quiet(), "test"), "bad.zip", "checksum")
        assert not (folder / "bad.zip").exists()
        stopped = Quiet()
        stopped.cancelled.set()
        try:
            bootstrap.download(((address + "/stopped.zip", digest),), folder, stopped, "test")
        except bootstrap.Cancelled:
            pass
        else:
            raise AssertionError("Closing the window stops a download")
    server.shutdown()


def test_repair() -> None:
    """A tool that is damaged, or left over from an older release, is put back."""
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(bootstrap, "RUNTIME", Path(folder)):
        report = Quiet()
        bootstrap.prepare_qemu(report)
        emulator = Path(folder) / "qemu" / "bin" / f"qemu-system-xtensa{host.EXE}"
        size = emulator.stat().st_size
        first = emulator.stat().st_mtime_ns
        bootstrap.prepare_qemu(report)
        assert emulator.stat().st_mtime_ns == first, "A working emulator is left alone"
        emulator.write_bytes(b"broken")
        bootstrap.prepare_qemu(report)
        assert emulator.stat().st_size == size
        assert [path.name for path in Path(folder).iterdir()] == ["qemu"], "Nothing is left behind"

        old, new = Path(folder) / "tool", Path(folder) / "work"
        old.mkdir()
        (old / "a").write_text("old")
        refused(lambda: bootstrap.publish(new, old), "Could not replace")
        assert (old / "a").read_text() == "old", "A failed swap keeps the old tool"


def test_private_python() -> None:
    """Windows' own Python leaves the script's folder off the import path, like -I does."""
    import PySide6
    load = (f"import runpy, sys; sys.path.append({str(Path(PySide6.__file__).parents[1])!r}); "
            f"runpy.run_path({str(HERE / 'bootstrap.py')!r}); import bootstrap_window")
    subprocess.run([sys.executable, "-I", "-B", "-c", load], check=True)


def test_esp32_question() -> None:
    """A sketch whose circuit has only Unos opens without the question about the large ESP32 compiler."""
    with TemporaryDirectory() as folder, patch.object(host, "esp_arduino_data", return_value=None):
        project = Path(folder) / "My Blink"
        project.mkdir()
        circuit, asked = project / "My Blink.mcusim", []
        report = SimpleNamespace(log=lambda *_line: None, offer_esp32=lambda: asked.append(1))

        def asks(sketch) -> bool:
            asked.clear()
            bootstrap.prepare_esp32(report, sketch=sketch)
            return bool(asked)

        assert asks("") and asks(str(project)), "A new circuit can still get any board"
        circuit.write_text('{"boards": [{"type": "uno"}]}', "utf-8")
        assert not any(map(asks, (str(project), str(circuit), str(project / "My Blink.ino"))))
        circuit.write_text('{"boards": [{"type": "uno"}, {"type": "esp32s3"}]}', "utf-8")
        assert asks(str(project))


def test_window():
    """Every step has a trace on the board, the ESP32 offer waits for an answer, and a failure stays on screen."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import bootstrap_window as setup
    app = setup.theme.application(["test"])
    assert len(setup.STEPS) == len(setup.PINS) == 7
    source = Path(bootstrap.__file__).read_text("utf-8")
    for step in setup.STEPS:
        assert f'"{step}: ' in source, f"No line in setup finishes the row {step}"

    def steps(install, fail=False):
        window = setup.SetupWindow()
        report = setup.WindowReport(window)
        report.write = lambda text: None
        window.show()
        answers = []

        def work():
            for step in setup.STEPS[:5]:
                report.status(f"{step}…")
                report.live("Downloading", f"the {step}", "1 of 2 MB", 50)
                report.log(f"{step}: ready", "ok")
            report.status("ESP32 compiler…")
            answers.append(report.offer_esp32())
            if not fail:
                report.log("ESP32 compiler: not installed. Setup offers it again", "dim")

        thread = threading.Thread(target=work)
        thread.start()
        while thread.is_alive() or (not fail and window.board.states["ESP32 compiler"] != "skipped"):
            app.processEvents()
            if window._answer is not None:
                assert window.board.states["Uno compiler"] == "done" and not window.notice.text() == ""
                (window.install_button if install else window.stop_button).click()
        assert answers == [install], answers
        return window

    window = steps(install=False)
    assert window.board.states["Menu entry"] == "waiting" and not window.board._clock.isActive()
    window.running = False
    window.close()
    window = steps(install=True, fail=True)
    window.finish(bootstrap.SetupError("No route to host"))
    assert window.isVisible() and not window.succeeded and "No route" in window.notice.text()
    assert window.board.states["ESP32 compiler"] == "failed" and window.stop_button.text() == "Close"
    window.close()
    assert not bootstrap.Report.cancelled.is_set(), "Closing after a failure cancels nothing"
    assert window.board.grab().width() == window.board.width()


if __name__ == "__main__":
    for test in (test_admission, test_shipped_files, test_no_package_is_missed, test_downloads, test_repair, test_private_python, test_esp32_question, test_window):
        test()
        print(test.__name__.removeprefix("test_").replace("_", " "), "passed")
