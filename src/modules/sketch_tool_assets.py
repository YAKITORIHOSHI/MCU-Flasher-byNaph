"""Files shared by desktop Sketch Tools and the toolkit-free Bootstrap checks."""
from pathlib import Path


_ASSET_DIRECTORY = Path("src/assets/sketch_tools")
ASSET_ROOT = Path(__file__).resolve().parents[2] / _ASSET_DIRECTORY
ASSET_FILES = (
    *(_ASSET_DIRECTORY / name for name in (
        "iana-tlds.txt", "public-boards.json", "wiring.html", "wiring_routes.js", "wiring_boards.js", "wiring_export.js",
        "vendor/LICENSE-wokwi-elements.txt", "vendor/wokwi-elements-1.9.2.min.js", "vendor/wokwi-parts-1.9.2.json",
    )),
    Path("src/assets/icons/actions/side-panel.svg"),
)
