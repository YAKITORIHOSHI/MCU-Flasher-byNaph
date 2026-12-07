#!/usr/bin/env python3
"""Upload with "nobuild" must write the same images a full build declares.

PlatformIO's framework script is what lists an ESP32's bootloader, partition
table and boot_app0, and "nobuild" skips that script: uploads wrote only the
application. src/modules/platformio_build_hook.py records the list when a build
runs and restores it for nobuild uploads; it can also leave the chip in its
bootloader when the application restarts the board through the Serial Monitor.

The unit checks run the real hook against a simulated SCons environment. The
optional checks use an owned core with an installed espressif32 platform. One
compiles a bench sketch and verifies the Android package against both desktop
recipes. The envdump target assembles an upload command without running it.
"""
from __future__ import annotations

import json
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from main.core import android_export, compiled_cache  # noqa: E402
from src.modules.platformio_build_env import ANDROID_PLAN, ANDROID_PLAN_TOKEN, HOOK, RUN_OPTIONS, build_environment  # noqa: E402
from src.modules.platform_runtime import native_platformio_dir  # noqa: E402

AUDIT = ROOT / "temp/audit/upload-images"


class FakeEnv(dict):
    """The parts of a SCons environment the hook reads and writes."""

    def __init__(self, build_dir: Path, **values):
        super().__init__(values)
        self.build_dir = str(build_dir)

    def subst(self, value):
        return str(value).replace("${BUILD_DIR}", self.build_dir).replace("$BUILD_DIR", self.build_dir)

    def Replace(self, **values):  # noqa: N802 - SCons API
        self.update(values)

    def GetLibBuilders(self):  # noqa: N802 - SCons API
        return []

    def CacheDir(self, path):  # noqa: N802 - SCons API
        self["cache"] = path


def run_hook(env: FakeEnv, targets, environ=None):
    """Execute the hook once, exactly as SCons does for each extra-script pass."""
    script = types.ModuleType("SCons.Script")
    script.COMMAND_LINE_TARGETS = list(targets)
    package = types.ModuleType("SCons")
    package.Script = script
    namespace = {"Import": lambda _name: None, "env": env, "__name__": "platformio_build_hook"}
    with patch.dict(sys.modules, {"SCons": package, "SCons.Script": script}), \
            patch.dict(os.environ, environ or {}, clear=False):
        if not environ:
            os.environ.pop("MCU_FLASHER_ESPTOOL_AFTER", None)
        exec(compile(HOOK.read_text(encoding="utf-8"), str(HOOK), "exec"), namespace)


class HookChecks(unittest.TestCase):
    def setUp(self):
        AUDIT.mkdir(parents=True, exist_ok=True)
        self.temp = Path(tempfile.mkdtemp(dir=AUDIT))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.temp, ignore_errors=True))
        self.build = self.temp / ".pio/build/mcu_env"
        self.build.mkdir(parents=True)
        self.framework = self.temp / "framework"
        self.framework.mkdir()
        self.declared = [("0x1000", "$BUILD_DIR/bootloader.bin"), ("0x8000", "$BUILD_DIR/partitions.bin"),
                         ("0xe000", str(self.framework / "boot_app0.bin"))]

    def record_build(self):
        env = FakeEnv(self.build)
        run_hook(env, [])  # pre pass of a build
        env["FLASH_EXTRA_IMAGES"] = list(self.declared)  # the framework script ran
        run_hook(env, [])  # post pass
        return json.loads((self.build / "mcu-flash-images.json").read_text(encoding="utf-8"))

    def create_images(self):
        for name in ("bootloader.bin", "partitions.bin"):
            (self.build / name).write_bytes(b"fixture image")
        (self.framework / "boot_app0.bin").write_bytes(b"fixture otadata")

    def test_build_records_and_nobuild_upload_restores_every_image(self):
        record = self.record_build()
        self.assertEqual(record["images"], [
            ["0x1000", str(self.build / "bootloader.bin")], ["0x8000", str(self.build / "partitions.bin")],
            ["0xe000", str(self.framework / "boot_app0.bin")]])
        self.create_images()
        upload = FakeEnv(self.build)
        run_hook(upload, ["nobuild", "upload"])  # pre pass, before the platform script
        self.assertEqual(upload["FLASH_EXTRA_IMAGES"], [(offset, path) for offset, path in record["images"]])

    def test_a_missing_recorded_image_fails_instead_of_writing_a_partial_set(self):
        self.record_build()
        self.create_images()
        (self.build / "partitions.bin").unlink()
        with self.assertRaisesRegex(FileNotFoundError, "partitions.bin"):
            run_hook(FakeEnv(self.build), ["nobuild", "upload"])

    def test_without_a_valid_record_platformio_keeps_its_own_behavior(self):
        for content in (None, "{not json", json.dumps({"schema": 2, "images": []}),
                        json.dumps({"schema": 1, "images": [["0x0"]]})):
            with self.subTest(content=content):
                path = self.build / "mcu-flash-images.json"
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(content, encoding="utf-8")
                env = FakeEnv(self.build)
                run_hook(env, ["nobuild", "upload"])
                self.assertNotIn("FLASH_EXTRA_IMAGES", env)

    def test_a_full_build_upload_keeps_the_framework_list(self):
        self.record_build()
        env = FakeEnv(self.build, FLASH_EXTRA_IMAGES=[("0x0", "framework-chosen.bin")])
        run_hook(env, ["upload"])
        self.assertEqual(env["FLASH_EXTRA_IMAGES"], [("0x0", "framework-chosen.bin")])

    def test_monitor_owned_restart_leaves_the_chip_in_its_bootloader(self):
        for spelling, expected in (("hard-reset", "no-reset"), ("hard_reset", "no_reset")):
            for targets, environ, result in (
                    (["nobuild", "upload"], {"MCU_FLASHER_ESPTOOL_AFTER": "no-reset"}, expected),
                    (["nobuild", "upload"], None, spelling),
                    (["nobuild"], {"MCU_FLASHER_ESPTOOL_AFTER": "no-reset"}, spelling)):
                with self.subTest(spelling=spelling, targets=targets, environ=environ):
                    env = FakeEnv(self.build, MCU_FLASHER_HOOK_PRE_DONE=True,
                                  UPLOADERFLAGS=["--chip", "esp32", "--before", "default-reset",
                                                 "--after", spelling, "write-flash", "-z"])
                    run_hook(env, targets, environ)
                    flags = env["UPLOADERFLAGS"]
                    self.assertEqual(flags[flags.index("--after") + 1], result)
                    self.assertEqual(flags[:4], ["--chip", "esp32", "--before", "default-reset"])


ESP32_PLATFORM = "espressif32"


def prepared_esp32_store() -> Path | None:
    override = os.environ.get("MCU_FLASHER_VERIFY_PLATFORMIO_STORE")
    store = Path(override).expanduser().resolve() if override else native_platformio_dir()
    needed = [store / "platforms" / ESP32_PLATFORM / "platform.json",
              store / "packages/framework-arduinoespressif32/package.json",
              store / "packages/tool-scons/package.json"]
    return store if sys.platform.startswith("linux") and all(path.is_file() for path in needed) else None


def dumped_list(output: str, name: str) -> list[str]:
    """Pull one list variable out of PlatformIO's envdump text."""
    match = re.search(rf"'{name}':\s*(\[.*?\])\s*,\s*\n\s*'", output, re.DOTALL)
    if not match:
        return []
    # The dump is a Python repr; long paths are split into adjacent literals.
    import ast
    return [str(value) for value in ast.literal_eval(match.group(1))]


@unittest.skipUnless(prepared_esp32_store(), "Real PlatformIO ESP32 packages are not prepared on this host")
class RealPlatformIO(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        AUDIT.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=AUDIT)))
        store = prepared_esp32_store()
        self.core = self.root / "core"
        for folder in ("platforms", "packages", "lib", ".tmp"):
            (self.core / folder).mkdir(parents=True)
        # Packages stay read-only; only this owned core's state is written.
        os.symlink(store / "platforms" / ESP32_PLATFORM, self.core / "platforms" / ESP32_PLATFORM)
        for package in (store / "packages").iterdir():
            if package.is_dir() and not package.name.startswith("."):
                os.symlink(package, self.core / "packages" / package.name)
        self.project = self.root / "workspace"
        (self.project / "src").mkdir(parents=True)
        (self.project / "src/main.cpp").write_text(
            "#include <Arduino.h>\nvoid setup() {}\nvoid loop() {}\n", encoding="utf-8")
        (self.project / "platformio.ini").write_text(
            "[env:mcu_env]\nplatform = espressif32\nboard = esp32dev\nframework = arduino\n"
            "upload_protocol = esptool\nupload_speed = 460800\n", encoding="utf-8")
        home = self.root / "home"
        home.mkdir()
        self.stack.enter_context(patch.dict(os.environ, {"HOME": str(home), "XDG_CACHE_HOME": str(self.root / "xdg")}))

    def pio(self, *arguments, extra=None):
        from main.core.toolchain import find_pio_executable
        environment = build_environment(os.environ, self.core, 2)
        environment.update(extra or {})
        command = [*(find_pio_executable() or [sys.executable, "-m", "platformio"]),
                   "run", *RUN_OPTIONS, "-e", "mcu_env", *arguments]
        return subprocess.run(command, cwd=self.project, env=environment, capture_output=True,
                              text=True, timeout=600)

    def test_android_package_agrees_with_both_uploaders_for_real_build(self):
        marker = f"MCU_FLASHER_ANDROID_ESP32DEV_BENCH_{uuid4().hex}"
        source = self.project / "src/main.cpp"
        source.write_text("#include <Arduino.h>\nvoid setup() { Serial.begin(115200); }\n"
                          f'void loop() {{ Serial.println("{marker}"); delay(1000); }}\n', encoding="utf-8")
        token = "verified-android-build"
        result = self.pio(extra={ANDROID_PLAN_TOKEN: token})
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-5000:])
        build = self.project / ".pio/build/mcu_env"
        plan = json.loads((build / ANDROID_PLAN).read_text(encoding="utf-8"))
        framework = Path(plan["framework_path"])
        stock_selection = framework / "tools/partitions/boot_app0.bin"
        self.assertIn(marker.encode(), (build / "firmware.bin").read_bytes())
        fast = {"platform": "espressif32", "bootloader_addr": "0x1000", "bootloader": build / "bootloader.bin",
                "partitions": build / "partitions.bin", "boot_app0": stock_selection, "firmware": build / "firmware.bin"}
        snapshot = android_export.capture_plan(build, self.core, token, fast)
        with self.assertRaisesRegex(ValueError, "stale"):
            android_export.capture_plan(build, self.core, "previous-compile", fast)
        dump = self.pio("-t", "nobuild", "-t", "upload", "-t", "envdump", "--upload-port", "/dev/null")
        self.assertEqual(dump.returncode, 0, (dump.stdout + dump.stderr)[-5000:])
        flags = dumped_list(dump.stdout, "UPLOADERFLAGS")
        self.assertTrue(flags, dump.stdout[-4000:])
        app_offset = re.search(r"'ESP32_APP_OFFSET':\s*'([^']+)'", dump.stdout)
        self.assertIsNotNone(app_offset, dump.stdout[-4000:])
        command = self.core / "packages/tool-esptool/esptool"
        if not command.is_file():
            command = Path(sys.executable)
            prefix = [str(command), "-m", "esptool"]
        else:
            prefix = [str(command)]

        self.assertEqual(flags[12:18:2], plan["flags"][12:18:2])
        self.assertEqual(flags[17], plan["flags"][17])
        # envdump prints the raw board helper expressions, while the post-build
        # record contains their SCons substitutions from this exact environment.
        pio_flags = plan["flags"][12:18] + flags[18:] + [app_offset.group(1), str(build / "firmware.bin")]
        fast_flags = android_export.fast_flash_arguments(fast)
        # Match the mobile gate's exact detected size without connecting esptool.
        fast_flags[5] = "4MB"
        final_images = []
        for name, uploader, upload in (("platformio", prefix, pio_flags),
                                      ("fast", [sys.executable, "-m", "esptool"], fast_flags)):
            target = self.root / f"{name}.hex"
            merged = subprocess.run([*uploader, "--chip", "esp32", "merge-bin", "--format", "hex",
                                     "-o", str(target), *upload], capture_output=True, text=True, timeout=30)
            self.assertEqual(merged.returncode, 0, merged.stdout + merged.stderr)
            from intelhex import IntelHex
            image = IntelHex(str(target))
            final_images.append(image)
        revision = hashlib.sha256(source.read_bytes()).hexdigest()
        compiled_cache.write_receipt(self.project, board_key="fixture-esp32dev", board_name="ESP32 Dev Module",
                                     source_hash=revision, metadata={"android_export": snapshot})

        def verify_current(board="fixture-esp32dev"):
            valid, reason = compiled_cache.validate_receipt(
                self.project, board_key=board, source_hash=hashlib.sha256(source.read_bytes()).hexdigest())
            if not valid:
                raise ValueError(reason)

        destination = self.root / "bench.mcu-firmware.zip"
        build_id = android_export.export_package(destination, "USB bench", revision, snapshot, build, fast, verify_current)
        with ZipFile(destination) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["provenance"]["build_id"], build_id)
            self.assertNotIn(str(self.root), json.dumps(manifest))
            self.assertEqual([item["offset"] for item in manifest["flash_plan"]["images"]], list(android_export.OFFSETS))
            for item in manifest["flash_plan"]["images"]:
                data = archive.read(item["name"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
                for image in final_images:
                    self.assertEqual(bytes(image.tobinarray(start=item["offset"], size=len(data))), data)
            for image in final_images:
                self.assertEqual(sum(end - start for start, end in image.segments()),
                                 sum(item["bytes"] for item in manifest["flash_plan"]["images"]))
        archived = destination.read_bytes()
        with self.assertRaises(FileExistsError):
            android_export.export_package(destination, "USB bench", revision, snapshot, build, fast, verify_current)
        self.assertEqual(destination.read_bytes(), archived)

        rejected = self.root / "stale.mcu-firmware.zip"
        with self.assertRaisesRegex(ValueError, "another board"):
            android_export.export_package(rejected, "USB bench", revision, snapshot, build, fast,
                                          lambda: verify_current("other-target"))
        source.write_text("changed source", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "sources changed"):
            android_export.export_package(rejected, "USB bench", revision, snapshot, build, fast, verify_current)
        self.assertFalse(rejected.exists())
        self.assertFalse(list(self.root.glob(".mcu-android-*.tmp")))

        # Copy the external image into the owned fixture before simulating damage.
        owned_selection = self.root / "boot_app0.bin"
        modified = {**fast, "boot_app0": owned_selection}
        local_snapshot = {**snapshot, "paths": [str(path.resolve()) for path in
                          (fast["bootloader"], fast["partitions"], owned_selection, fast["firmware"])]}
        with self.assertRaises(FileNotFoundError):
            android_export.export_package(rejected, "USB bench", revision, local_snapshot, build, modified, lambda: None)
        data = stock_selection.read_bytes()
        owned_selection.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        with self.assertRaisesRegex(ValueError, "bytes changed"):
            android_export.export_package(rejected, "USB bench", revision, local_snapshot, build, modified, lambda: None)
        self.assertFalse(rejected.exists())
        if os.environ.get("MCU_FLASHER_VERIFY_KEEP_ANDROID_PACKAGE") == "1":
            (AUDIT / destination.name).write_bytes(archived)
            print(f"\nAndroid bench package {AUDIT / destination.name}\nBuild {build_id}\nBoot marker {marker}")

    def test_nobuild_upload_command_carries_all_four_images_and_monitor_restart(self):
        reading = self.pio("-t", "envdump")
        self.assertEqual(reading.returncode, 0, (reading.stdout + reading.stderr)[-4000:])
        record = self.project / ".pio/build/mcu_env/mcu-flash-images.json"
        self.assertTrue(record.is_file(), "The build pass did not record its flash images")
        images = json.loads(record.read_text(encoding="utf-8"))["images"]
        names = [Path(path).name for _offset, path in images]
        self.assertIn("partitions.bin", names)
        self.assertIn("boot_app0.bin", names)
        self.assertTrue(any(name.startswith("bootloader") for name in names), names)
        for _offset, path in images:
            # envdump stops before compiling; stand in for the generated images.
            if not Path(path).exists():
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                Path(path).write_bytes(b"fixture image")
        dump = self.pio("-t", "nobuild", "-t", "upload", "-t", "envdump", "--upload-port", "/dev/null",
                        extra={"MCU_FLASHER_ESPTOOL_AFTER": "no-reset"})
        self.assertEqual(dump.returncode, 0, (dump.stdout + dump.stderr)[-4000:])
        flags = dumped_list(dump.stdout, "UPLOADERFLAGS")
        self.assertTrue(flags, dump.stdout[-3000:])
        for offset, path in images:
            self.assertIn(offset, flags)
            self.assertIn(path, flags)
            self.assertEqual(flags[flags.index(path) - 1], offset)
        self.assertIn(flags[flags.index("--after") + 1], ("no-reset", "no_reset"))
        # Without the request, esptool keeps restarting the chip itself.
        plain = self.pio("-t", "nobuild", "-t", "upload", "-t", "envdump", "--upload-port", "/dev/null")
        self.assertEqual(plain.returncode, 0, (plain.stdout + plain.stderr)[-4000:])
        plain_flags = dumped_list(plain.stdout, "UPLOADERFLAGS")
        self.assertIn(plain_flags[plain_flags.index("--after") + 1], ("hard-reset", "hard_reset"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
