"""Resources: the libraries that are installed, and the Arduino library index to install more from.

MCU Flasher's own browser does the work, so both apps share one Libs folder. Boards are left out: the simulator
prepares the cores of the boards it draws by itself.
"""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMainWindow

from gui import theme
from main.qt import package_browser
from main.qt.theme import glass_tokens
from src.modules import arduino_lib_req as engine

INDEX, INSTALLED = 0, 2  # MCU Flasher's Boards page keeps place 1, hidden


class Resources(package_browser.ArduinoBrowser):
    def __init__(self, compiling=lambda: False):
        self._compiling = compiling
        super().__init__()
        self.setWindowTitle("Resources — MCU Simulator BETA")
        self.setWindowIcon(theme.sim_icon())
        QTimer.singleShot(0, self._initial_load)

    def _build_ui(self):
        super()._build_ui()
        self._brand.setText("Resources")
        self.refresh_btn.setText("Refresh index")
        self.sources_btn.hide()
        self._sources_card.hide()
        self.notebook.setTabVisible(1, False)
        self.notebook.setTabText(INDEX, "Library index")
        self.notebook.setTabText(INSTALLED, "Installed libraries")
        self.notebook.setCurrentIndex(INSTALLED)
        page = self.installed_tab
        page.use_toggle.hide()  # MCU Flasher's own builds have this switch; the simulator's use every library
        page.use_toggle.setVisible = lambda _visible: None
        page._disabled = set()
        page.search_entry.setPlaceholderText("Filter installed libraries (Ctrl+F)")

    # ── libraries only ───────────────────────────────────────────────────────
    def _load_both(self, force_refresh=False):
        path = engine.LIBRARY_CACHE_FILE
        libraries = engine._read_library_catalog(path)
        if libraries is not None:
            self._post_ui(self._publish_catalogs, libraries, None)
        offline = ""
        if force_refresh or libraries is None or not self._cache_is_fresh(path):
            data = self._load_index(engine.LIBRARY_INDEX_URL, path, True, "library")
            self._is_online = data is not None
            if data is not None:
                libraries = engine._read_library_catalog(path, data)
                self._post_ui(self._publish_catalogs, libraries, None)
            else:
                offline = ", from the last saved index because the online one could not be read"
        self._post_ui(self._finish_load, f"{len(libraries or {})} libraries in the index{offline}")

    def _scan_inventory_request(self, request, cancel):
        items = super()._scan_inventory_request(request, cancel)
        return items and [item for item in items if item["type"] == "Library"]

    def _build_running(self) -> bool:
        if self._compiling():
            self._set_status("A sketch is compiling. Try again when it finishes.")
            return True
        return super()._build_running()

    # ── a window of the simulator, not MCU Flasher's shared process ──────────
    def _apply_current_theme(self, force=False):
        self.setStyleSheet(package_browser._EXTRA_STYLE.format(
            **{name.lower(): value for name, value in theme.Theme.PALETTES[theme.Theme.active_theme].items()},
            **glass_tokens(theme.Theme.active_theme)))
        if hasattr(self, "notebook"):
            self._central.invalidate_cache()
            for tab in (self.lib_tab, self.installed_tab):
                tab.model.refresh_icons()

    def _start_manager_listener(self):
        self._channel_notifier = None

    def _publish_window_handle(self):
        pass

    def _publish_visibility(self, visible):
        pass

    def showEvent(self, event):
        QMainWindow.showEvent(self, event)
        self._compute_installed_items_async()

    def hideEvent(self, event):
        QMainWindow.hideEvent(self, event)

    def open(self):
        self._unhide_window()

    def shut_down(self):
        """The simulator is closing. A download that is still running is cancelled, never half installed."""
        self._exiting = True
        self._cancel_event.set()
        self._tasks.close()
        self.close()
        self.deleteLater()
