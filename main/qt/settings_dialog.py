#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.qt.settings_dialog — Comprehensive Settings Dialog for MCU Flasher.

Uses the active glass palette with structured, resource-aware configuration:
  • Performance Settings (CPU multithreading, Continuous panel resize, Console font size, Warning filter)
  • Appearance & Theme (Glass Smoked Dark, Frosted Light, Solarized and OS following)
  • File Editor (Offline Monaco with automatic low-end resource settings)
  • Auto-Save (Toggle & millisecond delay; Cloud Auto-Save every chosen number of seconds)
  • Startup (Bootstrap pipeline indicator)
  • Hardware Reset Operations (Hard Reset Bootloader/Erase & Soft Reset Flash)
"""
from __future__ import annotations

import os
import copy
from typing import Optional, TYPE_CHECKING
from pathlib import Path
from uuid import uuid4

if TYPE_CHECKING:
    from main.web_bridge import MCUWebBackendAPI

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QComboBox, QCheckBox, QSpinBox, QGroupBox, QScrollArea,
    QMessageBox, QBoxLayout,
)
from main.qt.glass import GlassDialog
from main.qt.theme import group_title_room
from main.qt.interface_size import (INTERFACE_SIZES, interface_choice, automatic_scale_for, effective_scale,
                                    started_scale, environment_override, restart_can_apply)
from main.qt.icons import ActionButton as QPushButton

from main.core.constants import board_reset_capabilities
from main.core.ota import is_network_port
from main.core.target_profile import target_problem
from main.core.board_catalog import SUPPORTED_BOARDS
from main.core.theme import DEFAULT_THEME
from main.core.config import (
    _load_raw_config, _save_raw_config,
    get_theme_settings, _detect_system_theme,
    get_monitor_font_size, get_hide_build_console_warnings,
    get_autosave_settings, get_cloud_autosave, get_reset_on_baud_change, get_editor_auto_pairs,
    CLOUD_AUTOSAVE_SECONDS, get_cloud_autosave_seconds,
    AI_ASSISTANT_SCALES, get_ai_assistant_scale, get_ai_auto_mode,
)
from main.core.toolchain import _resource_safe_worker_count, _system_reserved_cpu_count
from main.qt.signals import signals
from main.qt.responsive import fit_dialog, ScreenWatcher


from main.qt.icons import IconLabel as QLabel

def _percent(scale: float) -> str:
    return f"{scale * 100:g}%"


class SettingsDialog(GlassDialog):
    """
    Comprehensive application settings dialog.
    Scrollable multi-section layout with live applying capabilities.
    """

    def __init__(self, backend: "MCUWebBackendAPI", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._backend = backend
        self.setWindowTitle("Settings — MCU Flasher")

        fit_dialog(self, (560, 680), (340, 300))
        _this_file = Path(__file__).resolve()
        _project_root = _this_file.parent.parent.parent
        _icons_dir = _project_root / "src" / "assets" / "icons"
        self._icon_checked = (_icons_dir / "checkbox_checked.svg").as_posix()
        self._icon_checked_dim = (_icons_dir / "checkbox_checked_disabled.svg").as_posix()

        self._raw_cfg = _load_raw_config()
        self._shared = self._raw_cfg.get("shared", {})
        self.offline_mode_restart_requested = False
        self.offline_mode_previous = self._shared.get("offline_enabled") is True
        self.esp_idf_install_requested = False
        self.arduino_install_requested = False
        # The interface size is Qt's start-up factor: a change needs this window restarted.
        self.interface_restart_requested = False
        self._interface_restart_pending = False
        self._auto_here = self._automatic_here()

        self._build_ui()
        self._screen_watcher = ScreenWatcher(self, lambda _screen: self._adapt_rows())

        from main.core.config import get_theme_mode
        self._apply_dialog_theme(get_theme_mode())

        try:
            from main.qt.signals import signals
            signals.theme_changed.connect(self._apply_dialog_theme)
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Ensure dialog always starts scrolled to top so Performance Settings is visible
        if hasattr(self, "scroll") and self.scroll.verticalScrollBar():
            self.scroll.verticalScrollBar().setValue(0)
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self, lambda: self.scroll.verticalScrollBar().setValue(0))
        if hasattr(self, "btn_save"):
            self.btn_save.setFocus()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_form_rows"):
            self._adapt_rows()

    def _adapt_rows(self) -> None:
        available = self.width() - 64
        for row, label in self._form_rows:
            field = row.itemAt(1).widget()
            stacked = available < 164 + field.minimumSizeHint().width() + row.spacing()
            row.setDirection(QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight)
            label.setMinimumWidth(0 if stacked else 158)
            label.setMaximumWidth(16777215 if stacked else 158)
            label.setWordWrap(stacked)
        narrow = available < 440
        for row in (self._autosave_row, self._cloud_row, self._reset_row):
            row.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        if hasattr(self, "_offline_box"):
            self._offline_box.setMaximumWidth(max(0, self.width() - 52))

    def _apply_dialog_theme(self, mode: str) -> None:
        from main.core.log_colors import themed_log_colors
        from main.qt.theme import get_palette, glass_tokens
        pal = get_palette(mode)
        bg, fg = pal["BG_DARK"], pal["TEXT"]
        glass = glass_tokens(mode)
        group_bg, group_border = glass["glass"], glass["rim"]
        group_title = themed_log_colors(mode)["system"]
        combo_bg, combo_fg, combo_border = glass["well"], pal["TEXT"], glass["rim"]
        chk_bg, chk_border = glass["well"], glass["rim"]
        chk_checked_bg, chk_checked_hover = pal["CYAN_DIM"], pal["BTN_MONITOR_H"]
        title_room = group_title_room(self)

        self.setStyleSheet(f"""
            QDialog {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {pal['BG_MID']}, stop:1 {bg});
                color: {fg};
            }}
            QScrollArea {{
                background: transparent;
                border: none;
            }}
            QGroupBox {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {glass['glass_highlight']}, stop:1 {group_bg});
                border: 1px solid {group_border};
                border-top-color: {glass['sheet_spec']};
                border-radius: 14px;
                font-size: 11px;
                font-weight: 600;
                margin-top: {title_room}px;
                padding-top: 10px;
                color: {group_title};
            }}
            /* The title sits in the margin above the rim, never across it: a glass card's
               fill is translucent, so it cannot mask the rim behind a legend-style title. */
            QGroupBox::title {{
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 10px;
                top: 0px;
                padding: 0 4px;
                background: transparent;
            }}
            QLabel {{
                color: {fg};
            }}
            QComboBox, QSpinBox {{
                background-color: {combo_bg};
                color: {combo_fg};
                border: 1px solid {combo_border};
                border-radius: 10px;
                padding: 4px 8px;
                min-height: 22px;
            }}
            QComboBox:focus, QSpinBox:focus {{
                border-color: {group_title};
            }}
            QComboBox::drop-down {{
                border: none;
                width: 20px;
            }}
            QCheckBox {{
                color: {fg};
                font-size: 11px;
                spacing: 8px;
            }}
            QCheckBox::indicator {{
                width: 16px;
                height: 16px;
                border-radius: 5px;
                border: 1px solid {chk_border};
                background: {chk_bg};
            }}
            QCheckBox::indicator:hover {{
                border-color: {group_title};
            }}
            QCheckBox::indicator:checked {{
                background-color: {chk_checked_bg};
                border-color: {group_title};
                image: url("{self._icon_checked}");
            }}
            QCheckBox::indicator:checked:hover {{
                background-color: {chk_checked_hover};
                border-color: {group_title};
                image: url("{self._icon_checked}");
            }}
            QCheckBox::indicator:disabled {{
                background: {group_bg};
                border-color: {combo_border};
                opacity: 0.5;
            }}
            QCheckBox::indicator:checked:disabled {{
                background: {combo_bg};
                border-color: {combo_border};
                image: url("{self._icon_checked_dim}");
            }}
        """)

        # Every action is the theme's glass, as in the workspace: Save is accent glass, the
        # device resets danger and accent glass, the rest clear glass.
        from main.qt.theme import liquid_button_sheet
        for name, role in (("btn_reset", "glass"), ("btn_cancel", "glass"), ("btn_save", "accent"),
                           ("btn_hard_reset", "danger"), ("btn_soft_reset", "accent")):
            button = getattr(self, name, None)
            if button is not None:
                button.setStyleSheet(liquid_button_sheet(mode, role, radius=11, font_size=11, padding="0 12px"))

    def _build_ui(self) -> None:
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(12, 12, 12, 12)
        outer_layout.setSpacing(10)

        # Scroll container
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        
        container = QWidget()
        # Scoped: a bare declaration cascades into every descendant, including each
        # combo's popup list, which then lost its fill and showed light rows on white.
        container.setObjectName("settings-content")
        container.setStyleSheet("QWidget#settings-content { background: transparent; }")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 8, 4)
        layout.setSpacing(12)

        # ── 1. Performance Settings ──────────────────────────────────────────
        perf_box = QGroupBox("Performance Settings")
        pv = QVBoxLayout(perf_box)
        pv.setSpacing(10)

        # CPU multithreading
        cpu_row = QHBoxLayout()
        cpu_lbl = QLabel("CPU Cores Multithreading:")
        cpu_lbl.setFixedWidth(158)
        cpu_row.addWidget(cpu_lbl)

        total_processors = os.cpu_count() or 4
        reserved_processors = _system_reserved_cpu_count(total_processors)
        low_jobs = _resource_safe_worker_count("LOW", total_processors)
        med_jobs = _resource_safe_worker_count("MEDIUM", total_processors)
        high_jobs = _resource_safe_worker_count("HIGH", total_processors)

        self._low_val = f"LOW ({low_jobs} Jobs)"
        self._med_val = f"MEDIUM ({med_jobs} Jobs)"
        self._high_val = f"HIGH ({high_jobs} Jobs + {reserved_processors} Reserved)"

        current_cpu = self._shared.get("cpu_multithreading", "HIGH")
        self.cpu_combo = QComboBox()
        self.cpu_combo.addItems([self._low_val, self._med_val, self._high_val])
        if current_cpu == "LOW":
            self.cpu_combo.setCurrentText(self._low_val)
        elif current_cpu == "MEDIUM":
            self.cpu_combo.setCurrentText(self._med_val)
        else:
            self.cpu_combo.setCurrentText(self._high_val)
        cpu_row.addWidget(self.cpu_combo, stretch=1)
        pv.addLayout(cpu_row)

        # Continuous splitter resize; retain the legacy persistence key.
        self.cb_g_accel = QCheckBox("Continuous panel resizing")
        self.cb_g_accel.setToolTip("Turn off on slower devices to show a divider preview until you release it. This controls splitter resizing; GPU policy is managed automatically.")
        from src.modules.runtime_resources import performance_profile
        self._default_continuous_resize = not performance_profile().constrained
        current_g = self._shared.get("graphics_acceleration", "ON" if self._default_continuous_resize else "OFF")
        self.cb_g_accel.setChecked(current_g == "ON")
        pv.addWidget(self.cb_g_accel)

        # Font size
        font_row = QHBoxLayout()
        font_lbl = QLabel("Monitor font size:")
        font_lbl.setFixedWidth(158)
        font_row.addWidget(font_lbl)

        self.font_combo = QComboBox()
        for sz in range(6, 49):
            self.font_combo.addItem(f"{sz} pt", userData=sz)
        cur_font_size = get_monitor_font_size()
        font_idx = self.font_combo.findData(cur_font_size)
        if font_idx >= 0:
            self.font_combo.setCurrentIndex(font_idx)
        else:
            self.font_combo.setCurrentIndex(self.font_combo.findData(11))
        self.font_combo.setFixedWidth(90)
        font_row.addWidget(self.font_combo)
        font_row.addStretch()
        pv.addLayout(font_row)

        # Hide console warnings
        self.cb_hide_warnings = QCheckBox("Hide warnings in Build Console")
        self.cb_hide_warnings.setChecked(get_hide_build_console_warnings())
        pv.addWidget(self.cb_hide_warnings)

        hide_note = QLabel("Only warning-tagged lines are hidden from the Build Console; compiler and toolchain behavior is unchanged.")
        hide_note.setProperty("role", "dim")
        hide_note.setWordWrap(True)
        pv.addWidget(hide_note)

        layout.addWidget(perf_box)

        # ── 2. Appearance & Theme ─────────────────────────────────────────────
        theme_box = QGroupBox("Appearance && Theme")
        tv = QVBoxLayout(theme_box)
        tv.setSpacing(10)

        theme_row = QHBoxLayout()
        theme_lbl = QLabel("Color Theme:")
        theme_lbl.setFixedWidth(158)
        theme_row.addWidget(theme_lbl)

        self._theme_map = {
            "Glass (Smoked blue)": "default",
            "Glass (Frosted light)": "light",
            "Solarized Dark (Teal / Cyan)": "solarized_dark",
        }
        self._theme_rev = {v: k for k, v in self._theme_map.items()}
        self._theme_rev["dark"] = "Glass (Smoked blue)"

        self.theme_combo = QComboBox()
        for label in self._theme_map.keys():
            self.theme_combo.addItem(label)

        cur_saved_theme, cur_follow_sys = get_theme_settings()
        self._last_manual_theme = "default" if cur_saved_theme == "dark" else cur_saved_theme
        self.theme_combo.setCurrentText(self._theme_rev.get(self._last_manual_theme, self._theme_rev[DEFAULT_THEME]))
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        theme_row.addWidget(self.theme_combo, stretch=1)
        tv.addLayout(theme_row)

        self.cb_theme_system = QCheckBox("Follow system appearance")
        self.cb_theme_system.setToolTip("Follow the operating system’s light or dark appearance; retain your manual theme for when this is disabled.")
        self.cb_theme_system.setChecked(cur_follow_sys)
        self.cb_theme_system.toggled.connect(self._on_theme_system_toggled)
        tv.addWidget(self.cb_theme_system)
        self._on_theme_system_toggled(cur_follow_sys)

        size_row = QHBoxLayout()
        size_label = QLabel("Interface size:")
        size_label.setFixedWidth(158)
        size_row.addWidget(size_label)
        self.size_combo = QComboBox()
        for label, value in INTERFACE_SIZES:
            if value == "auto" and self._auto_here is not None:
                # Say what Automatic picks here: on an ordinary monitor it is 100%.
                label = f"Automatic ({_percent(self._auto_here)} on this display)"
            self.size_combo.addItem(label, userData=value)
        self.size_combo.setCurrentIndex(max(0, self.size_combo.findData(interface_choice())))
        # The Automatic label names this display's choice; it may elide on a
        # narrow screen (the list shows it whole) instead of widening Settings.
        self.size_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.size_combo.setMinimumContentsLength(14)
        size_tip = ("Automatic enlarges the interface on small, high-resolution screens and "
                    "tightens it on small screens at a high display scale; other monitors stay at 100%. "
                    "Choose a size to set it yourself.")
        if environment_override():
            size_tip += ("\n\nQT_SCALE_FACTOR is set in this session's environment, so it decides the size "
                         "and this setting has no effect until it is removed.")
        self.size_combo.setToolTip(size_tip)
        size_row.addWidget(self.size_combo, stretch=1)
        tv.addLayout(size_row)

        theme_note = QLabel("Theme changes apply across the main UI, editor and terminal right away. "
                            "A new interface size applies when the window restarts; Save offers to do that now."
                            + (" QT_SCALE_FACTOR in the environment currently overrides it." if environment_override() else ""))
        theme_note.setProperty("role", "dim")
        theme_note.setWordWrap(True)
        tv.addWidget(theme_note)

        layout.addWidget(theme_box)

        # ── AI Assistant ─────────────────────────────────────────────────────
        assistant_box = QGroupBox("AI Assistant")
        av = QVBoxLayout(assistant_box)
        av.setSpacing(10)
        scale_row = QHBoxLayout()
        scale_label = QLabel("Assistant text size:")
        scale_label.setFixedWidth(158)
        scale_row.addWidget(scale_label)
        self.assistant_scale_combo = QComboBox()
        self.assistant_scale_combo.setAccessibleName("Assistant text size")
        for percent in AI_ASSISTANT_SCALES:
            self.assistant_scale_combo.addItem(f"{percent}%" + (" (standard)" if percent == 100 else ""), userData=percent)
        self.assistant_scale_combo.setCurrentIndex(max(0, self.assistant_scale_combo.findData(get_ai_assistant_scale())))
        self.assistant_scale_combo.setToolTip("Sizes the coding assistant's text on its own, for large or high-resolution screens.")
        scale_row.addWidget(self.assistant_scale_combo)
        scale_row.addStretch()
        av.addLayout(scale_row)
        scale_note = QLabel("Scales the AI Assistant's text relative to the monitor font size. It applies right away "
                            "on Linux, and when the assistant next starts on Windows.")
        scale_note.setProperty("role", "dim")
        scale_note.setWordWrap(True)
        av.addWidget(scale_note)
        self.cb_ai_auto_mode = QCheckBox("Auto Mode (accept AI edits automatically)", assistant_box)
        self.cb_ai_auto_mode.setChecked(get_ai_auto_mode())
        self.cb_ai_auto_mode.setToolTip("Accepts each AI edit as soon as it arrives. AI Changes can still revert it; "
                                        "an edit that conflicts with unsaved editor changes still waits for you.")
        av.addWidget(self.cb_ai_auto_mode)
        layout.addWidget(assistant_box)

        # ── 3. File Editor ───────────────────────────────────────────────────
        editor_box = QGroupBox("File Editor")
        ev = QVBoxLayout(editor_box)
        ev.setSpacing(10)

        ed_row = QHBoxLayout()
        ed_lbl = QLabel("Editor Engine:")
        ed_lbl.setFixedWidth(158)
        ed_row.addWidget(ed_lbl)

        editor_label = QLabel("Offline Monaco", editor_box)
        editor_label.setObjectName("editor-engine-label")
        ed_row.addWidget(editor_label, stretch=1)
        ev.addLayout(ed_row)

        editor_note = QLabel("CPU and RAM detection automatically reduce editor animation, minimap and background checks on constrained devices.")
        editor_note.setProperty("role", "dim")
        editor_note.setWordWrap(True)
        ev.addWidget(editor_note)
        self.cb_auto_pairs = QCheckBox("Automatically close brackets and quotes", editor_box)
        self.cb_auto_pairs.setChecked(get_editor_auto_pairs())
        self.cb_auto_pairs.setToolTip("Pair and wrap brackets and quotes according to the source language.")
        ev.addWidget(self.cb_auto_pairs)

        layout.addWidget(editor_box)

        # ── 4. Auto-Save ─────────────────────────────────────────────────────
        autosave_box = QGroupBox("Auto-Save")
        av = QVBoxLayout(autosave_box)
        av.setSpacing(10)

        cur_autosave_en, cur_autosave_delay = get_autosave_settings()
        self._ghost_autosave_locked = getattr(self._backend, "is_ghost_sketch", False) is True

        as_row = QHBoxLayout()
        self.cb_autosave = QCheckBox("Enable Auto-Save")
        self.cb_autosave.setChecked(cur_autosave_en)
        self.cb_autosave.setEnabled(not self._ghost_autosave_locked)
        as_row.addWidget(self.cb_autosave)

        delay_lbl = QLabel("Delay (ms):")
        as_row.addWidget(delay_lbl)

        self.autosave_spin = QSpinBox(autosave_box)
        self.autosave_spin.setObjectName("autosave-delay")
        # With a stylesheet, Qt's NoButtons mode can give the native line edit
        # a one-pixel rectangle. Keep the normal edit-field layout and remove
        # both button hit areas explicitly instead.
        self.autosave_spin.setStyleSheet("""
            QSpinBox::up-button, QSpinBox::down-button {
                width: 0px; height: 0px; border: none;
            }
            QSpinBox::up-arrow, QSpinBox::down-arrow {
                image: none; width: 0px; height: 0px;
            }
            QSpinBox QLineEdit {
                background: transparent; border: none; border-radius: 0px;
                padding: 0px; margin: 0px;
            }
        """)
        self.autosave_spin.lineEdit().setTextMargins(9, 0, 9, 0)
        self.autosave_spin.setAccessibleName("Auto-save delay in milliseconds")
        self.autosave_spin.setRange(500, 10000)
        self.autosave_spin.setSingleStep(500)
        self.autosave_spin.setValue(int(cur_autosave_delay))
        self.autosave_spin.setEnabled(cur_autosave_en and not self._ghost_autosave_locked)
        self.cb_autosave.toggled.connect(
            lambda enabled: self.autosave_spin.setEnabled(enabled and not self._ghost_autosave_locked))
        as_row.addWidget(self.autosave_spin)
        as_row.addStretch()
        av.addLayout(as_row)

        as_note = QLabel("Automatically saves modified files after you stop typing for the given delay.")
        if self._ghost_autosave_locked:
            as_note.setText("Save this Ghost Sketch to a permanent folder before using Auto-Save.")
        as_note.setProperty("role", "dim")
        as_note.setWordWrap(True)
        av.addWidget(as_note)

        cloud_row = QHBoxLayout()
        self.cb_cloud_autosave = QCheckBox("Cloud Auto-Save")
        self.cb_cloud_autosave.setChecked(get_cloud_autosave())
        cloud_row.addWidget(self.cb_cloud_autosave)
        cloud_row.addWidget(QLabel("Every (s):"))
        self.cloud_autosave_spin = QSpinBox(autosave_box)
        self.cloud_autosave_spin.setObjectName("cloud-autosave-seconds")
        self.cloud_autosave_spin.setStyleSheet(self.autosave_spin.styleSheet())
        self.cloud_autosave_spin.lineEdit().setTextMargins(9, 0, 9, 0)
        self.cloud_autosave_spin.setAccessibleName("Cloud Auto-Save interval in seconds")
        self.cloud_autosave_spin.setRange(CLOUD_AUTOSAVE_SECONDS[0], CLOUD_AUTOSAVE_SECONDS[-1])
        self.cloud_autosave_spin.setValue(get_cloud_autosave_seconds())
        self.cloud_autosave_spin.setEnabled(self.cb_cloud_autosave.isChecked())
        self.cb_cloud_autosave.toggled.connect(self.cloud_autosave_spin.setEnabled)
        cloud_row.addWidget(self.cloud_autosave_spin)
        cloud_row.addStretch()
        av.addLayout(cloud_row)
        cloud_note = QLabel("Pushes an open cloud sketch's saved changes in the background while the app is idle, "
                            "at most once per the seconds you enter (5 to 3600).")
        cloud_note.setProperty("role", "dim")
        cloud_note.setWordWrap(True)
        av.addWidget(cloud_note)

        layout.addWidget(autosave_box)

        # ── 5. Serial Monitor ────────────────────────────────────────────────
        serial_box = QGroupBox("Serial Monitor")
        sm_v = QVBoxLayout(serial_box)
        sm_v.setSpacing(8)

        self.cb_reset_on_baud = QCheckBox("Reset MCU when baud rate changes")
        self.cb_reset_on_baud.setToolTip("Reset the MCU via DTR/RTS when the serial monitor baud rate changes.")
        self.cb_reset_on_baud.setChecked(get_reset_on_baud_change())
        sm_v.addWidget(self.cb_reset_on_baud)

        reset_baud_note = QLabel(
            "Automatically triggers a hardware reset pulse (DTR/RTS) when changing the Serial Monitor baud rate, "
            "rebooting the microcontroller so setup() runs at the newly selected speed."
        )
        reset_baud_note.setProperty("role", "dim")
        reset_baud_note.setWordWrap(True)
        sm_v.addWidget(reset_baud_note)

        layout.addWidget(serial_box)

        # ── 6. Startup ───────────────────────────────────────────────────────
        startup_box = QGroupBox("Startup")
        sv = QVBoxLayout(startup_box)
        startup_lbl = QLabel("Each Windows start checks for an application update and runs every installation check, with its log, before the workspace opens; a window opened while the workspace already runs opens directly. Ubuntu uses its native Python environment. Resource limits apply automatically on 4- and 6-core devices.")
        startup_lbl.setWordWrap(True)
        startup_lbl.setProperty("role", "dim")
        sv.addWidget(startup_lbl)
        layout.addWidget(startup_box)

        offline_box = QGroupBox("Offline Mode")
        self._offline_box = offline_box
        ov = QVBoxLayout(offline_box)
        self.cb_offline = QCheckBox("Prepare everything to work without internet", offline_box)
        self.cb_offline.setToolTip("Download now what Compile and Upload would fetch on first use, so they work offline. "
                                   "Cloud, AI assistants and Developer Access still need internet.")
        self.cb_offline.setChecked(self.offline_mode_previous)
        ov.addWidget(self.cb_offline)
        offline_note = QLabel(
            "For coding and testing where there is no internet, such as outdoors. Enabling restarts into "
            "Bootstrap, which downloads now what Compile and Upload would otherwise fetch on first use: the AVR, "
            "ESP32 and ESP8266 Arduino toolchains with common libraries, and for MicroPython ESP-IDF, every "
            "board's firmware and the sketch tools. This needs many gigabytes of disk space. Afterwards the app "
            "installs nothing by itself, and boards you already used keep working. Cloud sketches, AI assistants "
            "and Developer Access still need internet. Close other project windows before changing it.", offline_box)
        offline_note.setProperty("role", "dim")
        offline_note.setWordWrap(True)
        ov.addWidget(offline_note)
        layout.addWidget(offline_box)

        # ── 7. Hardware Reset Operations ─────────────────────────────────────
        reset_box = QGroupBox("Hardware Reset Operations")
        rv = QVBoxLayout(reset_box)
        rv.setSpacing(10)

        # Query board reset capabilities
        board_name = getattr(self._backend, "current_board", "")
        binfo = {}
        if self._backend and hasattr(self._backend, "_resolve_board_info"):
            try:
                binfo = self._backend._resolve_board_info(board_name)
            except Exception:
                binfo = {}
        if not binfo:
            binfo = SUPPORTED_BOARDS.get(board_name, {})

        platform = str(binfo.get("platform", "")).lower()
        reset_caps = board_reset_capabilities(
            platform,
            binfo.get("board", ""),
            board_name,
            binfo.get("framework", ""),
        )
        target_valid = bool(binfo) and not target_problem(binfo)
        can_soft = target_valid and bool(reset_caps.get("soft_reset"))
        micropython = getattr(self._backend, "is_micropython", False) is True

        btn_row = QHBoxLayout()
        hard_reset_label = (
            "Hard Reset (Erase Flash)"
            if micropython or reset_caps.get("hard_strategy") == "esp8266_erase"
            else "Hard Reset (Bootloader)"
        )
        self.btn_hard_reset = QPushButton(hard_reset_label)
        self.btn_hard_reset.setFixedHeight(30)
        self.btn_hard_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_hard_reset.clicked.connect(self._run_hard_reset)
        btn_row.addWidget(self.btn_hard_reset)

        self.btn_soft_reset = QPushButton("Soft Reset (Reset Flash)", icon_name="reload")
        self.btn_soft_reset.setFixedHeight(30)
        self.btn_soft_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_soft_reset.clicked.connect(self._run_soft_reset)
        btn_row.addWidget(self.btn_soft_reset)
        self.btn_soft_reset.setVisible(not micropython)
        rv.addLayout(btn_row)

        has_board = bool(board_name and target_valid)
        port = getattr(self._backend, "current_port", "")
        wifi = is_network_port(port)
        can_hard = target_valid and bool(reset_caps.get("hard_reset_ui"))
        busy = bool(getattr(self._backend, "is_busy", False) or getattr(self._backend, "active_operation", None))
        if not has_board or not port or wifi or busy:
            self.btn_hard_reset.setEnabled(False)
            self.btn_hard_reset.setCursor(Qt.CursorShape.ArrowCursor)
            self.btn_soft_reset.setEnabled(False)
            self.btn_soft_reset.setCursor(Qt.CursorShape.ArrowCursor)
            if busy:
                reset_hint = "Wait for the current operation to finish before resetting."
            elif wifi:
                reset_hint = "Select the board's USB port in Controls to use Hardware Reset."
            else:
                reset_hint = "Select a resolved MCU board and serial port to use Hardware Reset."
            warn_lbl = QLabel(reset_hint)
            warn_lbl.setProperty("role", "dim")
            warn_lbl.setWordWrap(True)
            rv.addWidget(warn_lbl)
        else:
            if not can_hard:
                self.btn_hard_reset.setEnabled(False)
                self.btn_hard_reset.setCursor(Qt.CursorShape.ArrowCursor)
                self.btn_hard_reset.setToolTip(
                    f"Hard Reset (bootloader flash) is not supported for {board_name or 'this board'}.\n"
                    "Only ESP32 and ESP8266 boards support this operation."
                )
                self.btn_hard_reset.set_icon("erase")
                self.btn_hard_reset.setText("Hard Reset (Not Supported)")
            if not can_soft:
                self.btn_soft_reset.setEnabled(False)
                self.btn_soft_reset.setCursor(Qt.CursorShape.ArrowCursor)
                self.btn_soft_reset.setText("Soft Reset unavailable")
                self.btn_soft_reset.setToolTip("Soft reset requires a supported board using the Arduino framework.")

        layout.addWidget(reset_box)

        self._arduino_card = QGroupBox("Standard Arduino setup", container)
        arduino_layout = QVBoxLayout(self._arduino_card)
        arduino_note = QLabel("This installation is set up for MicroPython only. Install the Standard Arduino "
                              "boards, libraries, toolchains and PlatformIO in Bootstrap to build C++ sketches. "
                              "Your sketch is saved and reopens after setup.", self._arduino_card)
        arduino_note.setWordWrap(True)
        arduino_layout.addWidget(arduino_note)
        install_arduino = QPushButton("Install Standard Arduino tools", self._arduino_card)
        install_arduino.clicked.connect(self._install_arduino)
        arduino_layout.addWidget(install_arduino, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._arduino_card)
        try:
            from src.modules.setup_purpose import wants_arduino
            self._arduino_card.setVisible(not wants_arduino())
        except Exception:
            self._arduino_card.setVisible(False)

        self._idf_card = QGroupBox("MicroPython setup", container)
        idf_layout = QVBoxLayout(self._idf_card)
        description = QLabel("Install ESP-IDF in Bootstrap to use MicroPython sketches. "
                             "Your sketch is saved and reopens after setup.", self._idf_card)
        description.setWordWrap(True)
        idf_layout.addWidget(description)
        self._idf_problem = QLabel(self._idf_card)
        self._idf_problem.setWordWrap(True)
        self._idf_problem.setTextFormat(Qt.TextFormat.PlainText)
        self._idf_problem.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._idf_problem.hide()
        idf_layout.addWidget(self._idf_problem)
        install = QPushButton("Install ESP-IDF", self._idf_card)
        install.clicked.connect(self._install_esp_idf)
        idf_layout.addWidget(install, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._idf_card)

        self._firmware_card = QGroupBox("MicroPython Firmware", container)
        firmware_layout = QVBoxLayout(self._firmware_card)
        firmware_note = QLabel("Build the board’s runtime with ESP-IDF; ESP8266 uses MicroPython’s official firmware. "
                               "Use Upload in the workspace to send your sketch.", self._firmware_card)
        firmware_note.setWordWrap(True)
        firmware_layout.addWidget(firmware_note)
        firmware_actions = QHBoxLayout()
        self._build_firmware = QPushButton("Build firmware", self._firmware_card)
        self._flash_firmware = QPushButton("Flash firmware…", self._firmware_card)
        self._build_firmware.clicked.connect(lambda: self._run_micropython_firmware())
        self._flash_firmware.clicked.connect(lambda: self._run_micropython_firmware(flash=True))
        firmware_actions.addWidget(self._build_firmware)
        firmware_actions.addWidget(self._flash_firmware)
        firmware_actions.addStretch()
        firmware_layout.addLayout(firmware_actions)
        layout.addWidget(self._firmware_card)
        self._refresh_micropython_cards()

        # Finish scroll setup
        self.scroll.setWidget(container)
        self._form_rows = [(cpu_row, cpu_lbl), (font_row, font_lbl), (theme_row, theme_lbl), (ed_row, ed_lbl),
                           (size_row, size_label)]
        self._autosave_row, self._cloud_row, self._reset_row = as_row, cloud_row, btn_row
        self._adapt_rows()
        outer_layout.addWidget(self.scroll, stretch=1)

        # ── Dialog Action Buttons (Reset Defaults / Cancel / Save) ───────────
        act_row = QHBoxLayout()

        self.btn_reset = QPushButton("Reset Defaults")
        self.btn_reset.setFixedHeight(30)
        self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset.clicked.connect(self._reset_defaults)
        act_row.addWidget(self.btn_reset)

        act_row.addStretch()

        # Applying a theme restyles every window; show that work instead of a frozen dialog.
        from main.qt.circular_spinner import CircularSpinner
        self._apply_spinner = CircularSpinner(self, size=18, line_width=2.2)
        self._apply_spinner.setAccessibleName("Applying settings")
        size_policy = self._apply_spinner.sizePolicy()
        size_policy.setRetainSizeWhenHidden(True)
        self._apply_spinner.setSizePolicy(size_policy)
        self._apply_spinner.hide()
        act_row.addWidget(self._apply_spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        self._apply_status = QLabel("")
        self._apply_status.setObjectName("settings-apply-status")
        act_row.addWidget(self._apply_status, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setFixedSize(85, 30)
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        act_row.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("Save")
        self.btn_save.setProperty("role", "primary")
        self.btn_save.setFixedSize(85, 30)
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.clicked.connect(lambda: self._save_and_apply(show_progress=True))
        act_row.addWidget(self.btn_save)

        outer_layout.addLayout(act_row)

    # ── Slots & Logic ────────────────────────────────────────────────────────
    def _reset_defaults(self) -> None:
        """Reset all configuration values to their factory defaults."""
        ret = QMessageBox.question(
            self,
            "Reset All Settings",
            "Are you sure you want to restore all settings to their default values?\n\n"
            "This will reset CPU Multithreading, Panel Resize, Font Size, Console Warnings, Theme, Auto-Save, Serial Monitor, and Offline Mode options to resource-aware defaults.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ret != QMessageBox.StandardButton.Yes:
            return

        # Restore UI controls
        self.cpu_combo.setCurrentText(self._high_val)
        self.cb_g_accel.setChecked(self._default_continuous_resize)
        idx_11 = self.font_combo.findData(11)
        if idx_11 >= 0:
            self.font_combo.setCurrentIndex(idx_11)
        self.cb_hide_warnings.setChecked(False)

        self.cb_theme_system.setChecked(False)
        self.theme_combo.setEnabled(True)
        self.theme_combo.setCurrentText(self._theme_rev[DEFAULT_THEME])
        self.size_combo.setCurrentIndex(0)
        self.assistant_scale_combo.setCurrentIndex(self.assistant_scale_combo.findData(100))
        self.cb_ai_auto_mode.setChecked(False)

        self.cb_autosave.setChecked(False)
        self.autosave_spin.setValue(1500)
        self.cb_cloud_autosave.setChecked(False)
        self.cloud_autosave_spin.setValue(15)
        self.cb_auto_pairs.setChecked(True)
        self.cb_reset_on_baud.setChecked(False)
        self.cb_offline.setChecked(False)

        # Apply and save
        self._save_and_apply()
    def _on_theme_combo_changed(self, index: int) -> None:
        if self.theme_combo.isEnabled():
            chosen = self._theme_map.get(self.theme_combo.currentText(), DEFAULT_THEME)
            self._last_manual_theme = chosen

    def _on_theme_system_toggled(self, checked: bool) -> None:
        if checked:
            if self.theme_combo.isEnabled():
                chosen = self._theme_map.get(self.theme_combo.currentText(), self._last_manual_theme)
                self._last_manual_theme = chosen
            self.theme_combo.setEnabled(False)
            detected = _detect_system_theme()
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentText(self._theme_rev.get(detected, self._theme_rev[DEFAULT_THEME]))
            self.theme_combo.blockSignals(False)
        else:
            self.theme_combo.setEnabled(True)
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentText(self._theme_rev.get(self._last_manual_theme, self._theme_rev[DEFAULT_THEME]))
            self.theme_combo.blockSignals(False)

    def _reset_target(self, hard: bool = False):
        """Recheck live state before a destructive reset confirmation."""
        backend = self._backend
        if not backend or getattr(backend, "is_busy", False) or getattr(backend, "active_operation", None):
            QMessageBox.warning(self, "Reset unavailable", "Wait for the current operation to finish.")
            return None
        name = getattr(backend, "current_board", "")
        port = getattr(backend, "current_port", "")
        if is_network_port(port):
            QMessageBox.warning(self, "Reset unavailable", "Select the board's USB port in Controls to reset it.")
            return None
        try:
            info = backend._resolve_board_info(name) if name else {}
        except Exception:
            info = {}
        caps = board_reset_capabilities(info.get("platform", ""), info.get("board", ""), name, info.get("framework", ""))
        if not port or not info or target_problem(info) or not caps.get("hard_reset_ui" if hard else "soft_reset"):
            message = "Select a resolved board and serial port with a supported reset strategy."
            if not hard:
                message += " Soft Reset requires the Arduino framework."
            QMessageBox.warning(self, "Reset unavailable", message)
            return None
        if hard and getattr(backend, "is_micropython", False) is True:
            from src.modules.micropython_tools import idf_ready

            if not idf_ready():
                QMessageBox.warning(self, "Hard Reset unavailable", "Install ESP-IDF from MicroPython setup first.")
                return None
        return name, port, dict(info), caps

    def _refresh_micropython_cards(self):
        from main.core.micropython_backend import firmware_board
        from src.modules.micropython_tools import idf_ready, setup_problem, tool_store

        ready = idf_ready()
        self._idf_card.setVisible(not ready)
        problem = "" if ready else setup_problem()
        self._idf_problem.setText(f"The last setup did not complete:\n{problem}\n\nFull log: {tool_store() / 'setup.log'}"
                                  if problem else "")
        self._idf_problem.setVisible(bool(problem))
        backend = self._backend
        micropython = getattr(backend, "is_micropython", False) is True
        self._firmware_card.setVisible(ready and micropython)
        if micropython:
            valid = bool(firmware_board(backend._resolve_board_info()))
            busy = backend.is_busy or backend.active_operation
            port = backend.current_port
            can_flash = ready and valid and not busy and bool(port) and not is_network_port(port)
            self._build_firmware.setEnabled(ready and valid and not busy)
            self._flash_firmware.setEnabled(can_flash)
            self.btn_hard_reset.setEnabled(can_flash)
            self.btn_hard_reset.setCursor(Qt.CursorShape.PointingHandCursor if can_flash else Qt.CursorShape.ArrowCursor)
            if not ready:
                hint = "Install ESP-IDF from MicroPython setup first."
            elif busy:
                hint = "Wait for the current operation to finish."
            elif not valid:
                hint = "Select a MicroPython board in Controls."
            elif not port or is_network_port(port):
                hint = "Select the board's USB port in Controls."
            else:
                hint = ""
            self._build_firmware.setToolTip("Select a MicroPython board in Controls." if not valid else "")
            self._flash_firmware.setToolTip(hint)
            self.btn_hard_reset.setToolTip(hint or "Erase all flash and reinstall MicroPython firmware.")

    def _install_arduino(self):
        backend = self._backend
        if getattr(backend, "is_busy", False) or getattr(backend, "active_operation", None):
            QMessageBox.warning(self, "Standard Arduino setup", "Wait for the current operation to finish before running Bootstrap.")
            return
        parent = self.parentWidget()
        warning = getattr(parent, "project_session_warning", lambda: "")()
        if warning and QMessageBox.question(
                self, "Install Standard Arduino tools in Bootstrap?",
                f"This workspace will reopen after setup.\n\n{warning}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        self.arduino_install_requested = True
        self.accept()

    def _install_esp_idf(self):
        from src.modules.micropython_tools import idf_ready

        if idf_ready():
            self._refresh_micropython_cards()
            return
        backend = self._backend
        if getattr(backend, "is_busy", False) or getattr(backend, "active_operation", None):
            QMessageBox.warning(self, "ESP-IDF setup", "Wait for the current operation to finish before running Bootstrap.")
            return
        parent = self.parentWidget()
        warning = getattr(parent, "project_session_warning", lambda: "")()
        if warning and QMessageBox.question(
                self, "Install ESP-IDF in Bootstrap?",
                f"This workspace will reopen after setup.\n\n{warning}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        self.esp_idf_install_requested = True
        self.accept()

    def _run_micropython_firmware(self, *, flash=False):
        from main.core.micropython_backend import firmware_board
        from src.modules.micropython_tools import idf_ready

        backend = self._backend
        if not backend or not backend.is_micropython or backend.is_busy or backend.active_operation or not idf_ready():
            return
        selection = (backend.sketch_dir_path, backend.current_board, backend.current_port)
        board, port = selection[1:]
        runtime = firmware_board(backend._resolve_board_info())
        if not runtime or (flash and (not port or is_network_port(port))):
            return
        erase = False
        if flash:
            dialog = QMessageBox(QMessageBox.Icon.Warning, "Flash MicroPython firmware?",
                                 f"Replace the firmware on {board} at {port} with {runtime}?",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
            checkbox = QCheckBox("Erase the board’s existing flash data first", dialog)
            dialog.setCheckBox(checkbox)
            dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
            confirmed = dialog.exec() == QMessageBox.StandardButton.Yes
            erase = checkbox.isChecked()
            dialog.deleteLater()
            if not confirmed or selection != (backend.sketch_dir_path, backend.current_board, backend.current_port):
                return
        backend.build_micropython_firmware(flash=flash, erase=erase)
        self.accept()

    def _run_hard_reset(self) -> None:
        target = self._reset_target(hard=True)
        if target is None:
            return
        bname, port, binfo, reset_caps = target
        plat = str(binfo.get("platform", "")).lower()
        strategy = reset_caps.get("hard_strategy")
        micropython = getattr(self._backend, "is_micropython", False) is True
        if micropython:
            title = "Hard Reset MicroPython?"
            msg = (
                f"Erase all flash on {bname} at '{port}' and reinstall MicroPython firmware?\n\n"
                "This deletes the board's sketch files, settings, and filesystem data. "
                "Use Upload to send your sketch again after the reset."
            )
        elif strategy == "esp32_recovery":
            title = "ESP32 Full Erase + Burn Bootloader"
            msg = (
                f"This is a destructive hard reset on port '{port}'. It will erase the ENTIRE "
                "ESP32 flash, including the current application, NVS settings, OTA state, and filesystem data.\n\n"
                "After erasing, it will write only bootloader.bin and partitions.bin from "
                "the dedicated compiled recovery project, plus boot_app0. The board will be left in a clean, "
                "state ready for a fresh upload; no application will be installed.\n\n"
                "After preparation, esptool will show a live BOOT connection indicator. "
                "Press and HOLD BOOT until the indicator turns green, then release it.\n\n"
                "Continue with the full erase?"
            )
        elif strategy == "esp8266_erase":
            title = "ESP8266 Full Flash Erase"
            msg = (
                f"This is a destructive hard reset on port '{port}'. It will erase the ENTIRE "
                "ESP8266 flash, including the application, settings, OTA state, and filesystem data.\n\n"
                "The ESP8266 ROM bootloader is built into the chip and will not be erased or rewritten. "
                "After the erase, use Upload to install a project sketch again.\n\n"
                "If the module or USB adapter has no automatic reset circuit, hold BOOT/GPIO0 LOW when "
                "prompted and release it after the connection indicator turns green.\n\n"
                "Continue with the full flash erase?"
            )
        else:
            # Unsupported board — do not present a misleading confirmation.
            # The button should already be disabled, but guard here as a safety net.
            QMessageBox.warning(
                self,
                "Hard Reset Not Supported",
                f"Hard Reset (flash erase) is not supported for board '{bname}' "
                f"(platform: '{plat}').\n\n"
                "Only ESP32 and ESP8266 boards support Hard Reset.\n"
                "For other boards, use Upload to push a new sketch.",
            )
            return

        ret = QMessageBox.question(
            self,
            title,
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ret == QMessageBox.StandardButton.Yes and self._backend:
            if self._reset_target(hard=True) != target:
                return
            erase = micropython or strategy == "esp8266_erase"
            self._backend.hard_reset(erase_flash=erase)
            self.accept()

    def _run_soft_reset(self) -> None:
        target = self._reset_target()
        if target is None:
            return
        bname, port, _, _ = target
        ret = QMessageBox.question(
            self,
            "Soft Reset (Reset Flash)",
            f"Are you sure you want to perform a Soft Reset on port '{port}' for '{bname}'?\n\n"
            "This will compile and upload a minimal safe recovery sketch to clear "
            "any corrupted user code, bad application state, or crash bootloops.\n\n"
            "Continue with Soft Reset?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ret == QMessageBox.StandardButton.Yes and self._backend:
            if self._reset_target() != target:
                return
            self._backend.soft_reset()
            self.accept()


    @staticmethod
    def _automatic_here():
        try:
            from PySide6.QtGui import QGuiApplication
            screen = QGuiApplication.primaryScreen()
            return automatic_scale_for(screen) if screen is not None else None
        except Exception:
            return None

    def _save_and_apply(self, *, show_progress: bool = False) -> None:
        """Persist all settings and emit console log confirmations.

        From the Save button the work runs on the next event-loop turn, after the
        dialog has painted its spinner; called directly it completes at once.
        """
        data = copy.deepcopy(_load_raw_config())
        if "shared" not in data or not isinstance(data["shared"], dict):
            data["shared"] = {}
        requested_offline = self.cb_offline.isChecked()
        current_offline = data["shared"].get("offline_enabled") is True
        mode_changed = requested_offline != current_offline
        if mode_changed:
            from src.modules.offline_mode import transition_blocker
            blocker = transition_blocker(self._backend)
            if blocker:
                QMessageBox.warning(self, "Offline mode cannot change", blocker)
                return
            if requested_offline:
                title = "Prepare offline packages and restart?"
                message = (
                    "Bootstrap will download every Arduino board toolchain and library in the offline plan, and "
                    "for MicroPython ESP-IDF, every board's firmware and the sketch tools, so Compile and Upload "
                    "work without internet. This can use many gigabytes of disk space and take a long time.\n\n"
                    "The app will restart into Bootstrap after your sketch files are saved. Continue?")
            else:
                title = "Disable offline mode and remove extras?"
                message = (
                    "Bootstrap will delete application-owned offline preparation records and retained offline "
                    "archives. Installed runtimes and toolchains, your projects, settings and AI edit history "
                    "will be kept.\n\nThe app will restart after your sketch files are saved. Continue?")
            warning = getattr(self.parentWidget(), "project_session_warning", lambda: "")()
            if warning:
                message += "\n\n" + warning
            if QMessageBox.question(self, title, message,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            # A dialog can remain open while another window or operation starts.
            blocker = transition_blocker(self._backend)
            if blocker:
                QMessageBox.warning(self, "Offline mode cannot change", blocker)
                return
            data["shared"]["offline_enabled"] = requested_offline
            data["shared"]["offline_preparation_pending"] = True

        # 1. CPU Multithreading
        cpu_text = self.cpu_combo.currentText()
        if cpu_text == self._low_val:
            cpu_key = "LOW"
        elif cpu_text == self._med_val:
            cpu_key = "MEDIUM"
        else:
            cpu_key = "HIGH"
        data["shared"]["cpu_multithreading"] = cpu_key

        # 2. Splitter resize preference (legacy config key retained)
        g_accel = "ON" if self.cb_g_accel.isChecked() else "OFF"
        data["shared"]["graphics_acceleration"] = g_accel

        # 3. Monitor Font Size
        new_font_size = self.font_combo.currentData() or 11
        data["shared"]["monitor_font_size"] = new_font_size

        # 4. Hide Warnings in Build Console
        hide_warn = self.cb_hide_warnings.isChecked()
        data["shared"]["hide_build_console_warnings"] = hide_warn

        # 5. Appearance & Theme
        follow_sys = self.cb_theme_system.isChecked()
        if follow_sys:
            saved_mode = self._last_manual_theme
            active_theme = _detect_system_theme()
        else:
            chosen_theme = self._theme_map.get(self.theme_combo.currentText(), DEFAULT_THEME)
            saved_mode = chosen_theme
            active_theme = chosen_theme
            self._last_manual_theme = chosen_theme

        data["shared"]["theme_mode"] = saved_mode
        data["shared"]["theme_follow_system"] = follow_sys
        size_choice = self.size_combo.currentData()
        data["shared"]["interface_size"] = size_choice
        if size_choice == "auto" and self._auto_here is not None:
            # Record this display's choice now, so the next window starts at it
            # instead of measuring first and applying only the launch after.
            data["shared"]["interface_scale_auto"] = self._auto_here
        wanted = (self._auto_here if size_choice == "auto" and self._auto_here is not None
                  else effective_scale(size_choice))
        self._interface_restart_pending = restart_can_apply() and abs(wanted - started_scale()) > 1e-6

        # 6. AI Assistant text size
        new_scale = self.assistant_scale_combo.currentData() or 100
        self._assistant_scale_change = new_scale if new_scale != get_ai_assistant_scale() else None
        data["shared"]["ai_assistant_scale"] = new_scale
        data["shared"]["ai_auto_mode"] = self.cb_ai_auto_mode.isChecked()

        # Preserve legacy editor_mode data; the Qt workspace uses offline Monaco
        # with an automatic resource profile and has no alternative engine.

        # 7. Auto-Save
        as_enabled = self.cb_autosave.isChecked()
        as_delay = self.autosave_spin.value()
        if getattr(self._backend, "is_ghost_sketch", False) is True:
            as_enabled, as_delay = get_autosave_settings()
        data["shared"]["autosave_enabled"] = as_enabled
        data["shared"]["autosave_delay_ms"] = as_delay
        data["shared"]["cloud_autosave"] = self.cb_cloud_autosave.isChecked()
        data["shared"]["cloud_autosave_seconds"] = self.cloud_autosave_spin.value()
        data["shared"]["editor_auto_pairs"] = self.cb_auto_pairs.isChecked()

        # 8. Serial Monitor (Reset on Baud Change)
        reset_on_baud = self.cb_reset_on_baud.isChecked()
        data["shared"]["reset_on_baud_change"] = reset_on_baud
        from main.core.theme import Theme
        theme_changed = active_theme != Theme.active_theme
        font_changed = new_font_size != get_monitor_font_size()
        work = (data, mode_changed, current_offline, active_theme, theme_changed, font_changed, follow_sys,
                cpu_key, g_accel, new_font_size, hide_warn, as_enabled, as_delay, reset_on_baud)
        if not show_progress:
            self._finish_save(*work)
            return
        self._set_applying(True, "Applying theme…" if theme_changed else "Saving…")
        # Paint the spinner before the work below holds the event loop.
        from PySide6.QtCore import QTimer
        QTimer.singleShot(30, self, lambda: self._finish_save(*work))

    def reject(self) -> None:
        # Escape and the window's close button wait while Save is applying, so a
        # half-applied save can never be discarded; Save closes the dialog itself.
        if getattr(self, "_applying", False):
            return
        super().reject()

    def _set_applying(self, busy: bool, message: str = "") -> None:
        self._applying = busy
        for button in (self.btn_save, self.btn_cancel, self.btn_reset):
            button.setEnabled(not busy)
        self._apply_status.setText(message if busy else "")
        self._apply_spinner.set_busy(busy)
        self._apply_spinner.setVisible(busy)

    def _finish_save(self, data, mode_changed, current_offline, active_theme, theme_changed, font_changed,
                     follow_sys, cpu_key, g_accel, new_font_size, hide_warn, as_enabled, as_delay,
                     reset_on_baud) -> None:
        # Persist the complete preference set once before applying it live.
        if _save_raw_config(data) is False:
            if getattr(self, "_applying", False):
                self._set_applying(False)
            QMessageBox.critical(self, "Settings not saved", "The configuration files could not be written. Check that your user folder is writable and try again.")
            return
        self.offline_mode_restart_requested = mode_changed
        self.offline_mode_previous = current_offline
        self.interface_restart_requested = self._interface_restart_pending and not mode_changed

        from main.core.theme import Theme
        Theme.apply_theme(active_theme)
        # The workspace restyles the application once, from the theme signal below, and
        # this dialog follows the same signal. Restyling here as well doubled the
        # slowest part of closing Settings, even when the theme had not changed.

        if self._backend and hasattr(self._backend, "set_reset_on_baud_change"):
            self._backend.set_reset_on_baud_change(reset_on_baud)
        if hasattr(signals, "reset_on_baud_changed"):
            signals.reset_on_baud_changed.emit(reset_on_baud)

        # Record into persistent Notification database and emit to Notifications tab
        theme_str = f"System Default ({active_theme.replace('_', ' ').title()})" if follow_sys else active_theme.replace('_', ' ').title()
        autosave_str = f"ON ({as_delay} ms)" if as_enabled else "OFF"
        cloud_str = f"ON (every {self.cloud_autosave_spin.value()} s)" if self.cb_cloud_autosave.isChecked() else "OFF"
        warn_str = "Hidden" if hide_warn else "Visible"
        reset_baud_str = "Enabled" if reset_on_baud else "Disabled"

        notif_msg = (
            f"• CPU Multithreading: {cpu_key}\n"
            f"• Continuous Panel Resize: {g_accel}\n"
            f"• Monitor & Terminal Font: {new_font_size} pt\n"
            f"• AI Assistant Text: {self.assistant_scale_combo.currentData() or 100}%\n"
            f"• AI Auto Mode: {'ON' if self.cb_ai_auto_mode.isChecked() else 'OFF'}\n"
            f"• Console Warnings: {warn_str}\n"
            f"• Theme Mode: {theme_str}\n"
            f"• Auto-Save: {autosave_str}\n"
            f"• Cloud Auto-Save: {cloud_str}\n"
            f"• Reset on Baud Change: {reset_baud_str}"
        )
        history_saved = False
        notification_id = "notif_" + uuid4().hex
        try:
            from src.dbs import dbs_create
            history_saved = dbs_create.add_notification(
                category="system",
                level="success",
                title="Settings Applied",
                message=notif_msg,
                notification_id=notification_id,
            ) is not None
        except Exception:
            pass

        signals.notification.emit({
            "title": "Settings Applied",
            "id": notification_id,
            "message": (f"Preferences updated successfully ({new_font_size} pt font)." if history_saved
                        else "Preferences saved, but the notification could not be saved to activity history."),
            "history_message": notif_msg if history_saved else "Preferences saved, but the notification could not be saved to activity history.",
            "type": "success" if history_saved else "warning",
        })

        # Apply font size and theme live to child panels, only when they changed:
        # each one re-lays out or restyles every open panel.
        if font_changed:
            signals.font_size_changed.emit(new_font_size)
        if getattr(self, "_assistant_scale_change", None):
            signals.ai_assistant_scale_changed.emit(self._assistant_scale_change)
            self._assistant_scale_change = None
        if theme_changed:
            signals.theme_changed.emit(active_theme)

        # Apply hide warnings live to Build Console
        if hasattr(signals, "hide_warnings_changed"):
            signals.hide_warnings_changed.emit(hide_warn)

        # Apply autosave settings live to Monaco Editor
        if hasattr(signals, "autosave_settings_changed"):
            signals.autosave_settings_changed.emit(as_enabled, as_delay)
        if hasattr(signals, "editor_auto_pairs_changed"):
            signals.editor_auto_pairs_changed.emit(self.cb_auto_pairs.isChecked())
        if hasattr(signals, "ai_auto_mode_changed"):
            signals.ai_auto_mode_changed.emit(self.cb_ai_auto_mode.isChecked())

        # Apply continuous resizing live to splitters.
        if hasattr(signals, "graphics_accel_changed"):
            signals.graphics_accel_changed.emit(g_accel == "ON")

        self._applying = False
        self.accept()
