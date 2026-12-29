"""The Cloud folder's MCU and SIMULATOR: what moves there, what stays, and that saved paths follow."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from main.core import cloud_folders, config  # noqa: E402

LINK = json.dumps({"schema": 1, "uid": "u", "sketch_id": "s", "revision": 1, "files": []})


class CloudFoldersTest(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.cloud = Path(self._temporary.name).resolve() / "Cloud"
        self.cloud.mkdir()

    def project(self, name, *files):
        for file in files:
            path = self.cloud / name / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(LINK if file.endswith(".json") else f"{name}/{file}", encoding="utf-8")
        return self.cloud / name

    def names(self):
        return sorted(path.relative_to(self.cloud).as_posix() for path in self.cloud.rglob("*") if path.is_dir())

    def test_each_kind_gets_its_folder_and_every_file_comes_along(self):
        self.project("Blink", "Blink.ino", ".mcu_cloud_link.json", "data/index.html", ".mcu_flasher_build_cache/a")
        self.project("OS", "OS.mcusim", ".components/sd_card/a.img", "sketches/Uno/Uno.ino")
        self.project("Both", "Both.ino", "Both.mcusim")
        self.project("Python", "main.py")
        self.project("Emptied", ".mcu_cloud_link.json")
        self.project("Photos", "a.jpg")
        self.project(".hidden", "a.ino")
        moved = cloud_folders.organize(self.cloud, opened=lambda folder: False)
        self.assertEqual({Path(old).name: Path(new).parent.name for old, new in moved.items()},
                         {"Blink": "MCU", "OS": "SIMULATOR", "Both": "MCU", "Python": "MCU", "Emptied": "MCU"})
        self.assertEqual((self.cloud / "SIMULATOR/OS/.components/sd_card/a.img").read_text(), "OS/.components/sd_card/a.img")
        self.assertTrue((self.cloud / "MCU/Blink/.mcu_flasher_build_cache/a").is_file())
        self.assertTrue((self.cloud / "Photos/a.jpg").is_file(), "what is no project stays")
        self.assertEqual(cloud_folders.organize(self.cloud, opened=lambda folder: False), {}, "a second start finds nothing")

    def test_the_owners_folder_of_december_2026(self):
        """Eight projects side by side, as an older version left them. All of them move at the first start."""
        link = ".mcu_cloud_link.json"
        for name in ("FINAL_SKETCH_TEST", "MP3_test", "OTA-Test"):
            self.project(name, f"{name}.ino", link, "AGENTS.md", "src/h/a.h", ".mcu_flasher_build_cache/b/c.o", ".opencode/x.md")
        self.project("MySketch1", "main.py", "web_page.py", link, ".venv/lib/python/site.py")
        self.project("TFT_UNO", "TFT_UNO.ino", link, "PINOUT.md", ".agents/skills/a/SKILL.md")
        self.project("OS", "OS.mcusim", link, "sketches/ESP32/ESP32.ino", ".components/sd_card/a.txt", ".mcu_simulator/sim.cmd", ".claude/x")
        self.project("STRESS_TEST_1", "TEST.mcusim", link, "sketches/MotorController/MotorController.ino")
        self.project("STRESS_TEST_2", "STRESS_TEST_2.mcusim", link)
        files = lambda: {path.relative_to(self.cloud).as_posix(): path.read_text() for path in self.cloud.rglob("*") if path.is_file()}
        before = files()
        cloud_folders.organize(self.cloud, opened=lambda folder: False)
        self.assertEqual(sorted(path.name for path in self.cloud.iterdir()), ["MCU", "SIMULATOR"])
        self.assertEqual(sorted(path.name for path in (self.cloud / "SIMULATOR").iterdir()), ["OS", "STRESS_TEST_1", "STRESS_TEST_2"])
        after = files()
        self.assertEqual(len(after), len(before))
        self.assertEqual({name.split("/", 1)[1]: text for name, text in after.items()}, before)

    def test_an_open_project_and_a_taken_name_stay(self):
        self.project("Open", "Open.ino")
        self.project("Twice", "Twice.ino")
        self.project("MCU/Twice", "Twice.ino")
        self.assertEqual(cloud_folders.organize(self.cloud, opened=lambda folder: folder.name == "Open"), {})
        self.assertEqual((self.cloud / "Twice/Twice.ino").read_text(), "Twice/Twice.ino")
        self.assertEqual((self.cloud / "MCU/Twice/Twice.ino").read_text(), "MCU/Twice/Twice.ino")
        with patch.object(cloud_folders.os, "rename", side_effect=PermissionError("in use")):
            self.assertEqual(cloud_folders.organize(self.cloud, opened=lambda folder: False), {})
        self.assertTrue((self.cloud / "Open/Open.ino").is_file())
        moved = cloud_folders.organize(self.cloud, opened=lambda folder: False)
        self.assertEqual([Path(new).relative_to(self.cloud).as_posix() for new in moved.values()], ["MCU/Open"], "a later start moves it")

    def test_a_project_with_the_name_of_a_kind(self):
        self.project("MCU", "MCU.ino")
        self.project("SIMULATOR", "SIMULATOR.mcusim")
        with patch.object(cloud_folders.os, "rename", wraps=os.rename) as rename:
            self.assertEqual(cloud_folders.kind_folder(self.cloud, "MCU"), self.cloud, "Until it can move, new ones go beside it")
            cloud_folders.organize(self.cloud, opened=lambda folder: False)
            self.assertEqual(rename.call_count, 4)
        self.assertEqual(self.names(), ["MCU", "MCU/MCU", "SIMULATOR", "SIMULATOR/SIMULATOR"])
        (self.cloud / "MCU/loose.ino").write_text("")
        self.assertEqual(cloud_folders.organize(self.cloud, opened=lambda folder: False), {})
        self.assertEqual(cloud_folders.kind_folder(self.cloud, "MCU"), self.cloud / "MCU")

    def test_saved_paths_follow(self):
        old = self.project("Blink", "Blink.ino")
        other = str(Path(self._temporary.name) / "Elsewhere")
        settings = Path(self._temporary.name) / "gui_config.json"
        settings.write_text(json.dumps({"last_sketch_dir": str(old), "shared": {
            "recent_projects": [str(old), other], "project_board_map": {str(old): "uno", other: "esp32"}, "theme_mode": "dark"}}))
        with patch.object(config, "LOCAL_GUI_CONFIG", settings), patch.object(cloud_folders, "is_open", lambda folder: False), \
                patch.object(cloud_folders.organize, "__kwdefaults__", {"opened": lambda folder: False}):
            cloud_folders.organize_downloads(self.cloud.parent)
        data, new = json.loads(settings.read_text()), str(self.cloud / "MCU/Blink")
        self.assertEqual(data["last_sketch_dir"], new)
        self.assertEqual(data["shared"], {"recent_projects": [new, other], "project_board_map": {new: "uno", other: "esp32"}, "theme_mode": "dark"})
        self.assertEqual(cloud_folders.current(str(old / "Blink.ino")), str(Path(new) / "Blink.ino"))
        self.assertEqual((cloud_folders.current(new), cloud_folders.current(other)), (new, other))
        self.assertEqual((cloud_folders.before(new), cloud_folders.before(other)), (str(old), other))


if __name__ == "__main__":
    unittest.main()
