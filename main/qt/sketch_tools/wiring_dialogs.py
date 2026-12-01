"""Window-owned Workbench dialogs and schematic instructions."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialogButtonBox, QFrame, QHeaderView, QHBoxLayout, QLabel, QLineEdit,
    QScrollArea, QSizePolicy, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from main.core.log_colors import themed_log_colors
from main.core.theme import Theme, get_palette
from main.qt.combo_popup import install_combo_popup
from main.qt.glass import GlassDialog, WorkspaceTabBar
from main.qt.icons import ActionButton, IconLabel
from main.qt.responsive import ScreenWatcher, active_screen, work_area
from main.qt.theme import glass_tokens
from src.modules.ui_metrics import preferred_size

from .pin_comments import component_catalog, pin_modes


_PIN_EXAMPLES = (
    ("LED with a 1 kΩ series resistor", (("LED_PIN", 21, "LED%OUTPUT%RESISTOR#1000"),)),
    ("Buzzer", (("BUZZER_PIN", 23, "BUZZER%OUTPUT"),)),
    ("Button", (("BUTTON_PIN", 18, "BUTTON%INPUT_PULLUP"),)),
    ("DHT22 sensor", (("TEMP_PIN", 4, "DHT22%INOUT%PIN#DATA"),)),
    ("RFID module select", (("RFID_CS", 5, "MFRC522%OUTPUT%PIN#SS"),)),
    ("Servo signal", (("SERVO_PIN", 19, "SERVO%PWM"),)),
    ("Two signals on one OLED", (
        ("OLED_SDA", 16, "OLED%INOUT%ID#screen%PIN#SDA"),
        ("OLED_SCL", 17, "OLED%OUTPUT%ID#screen%PIN#SCL"),
    )),
)


def wiring_comment_instruction(*, micropython):
    if micropython:
        return "Add a # wiring comment with a <start-%...%-end> tag after a pin assignment."
    return "Add a // wiring comment with a <start-%...%-end> tag after a pin declaration."


def _pin_examples(*, micropython):
    declaration = "{name} = {pin}  # " if micropython else "#define {name} {pin} //"
    return tuple((title, tuple(
        declaration.format(name=name, pin=pin) + f"<start-%{tag}%-end>"
        for name, pin, tag in pins
    )) for title, pins in _PIN_EXAMPLES)


class WorkbenchDialog(GlassDialog):
    def __init__(self, parent, preferred: QSize, *, fit_text: bool = False):
        super().__init__(parent)
        self._preferred = preferred
        self._fit_text = fit_text
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, False)
        self.setSizeGripEnabled(False)
        self._screen_watcher = ScreenWatcher(self, self._fit_size)

    def open(self) -> None:
        self._fit_size(active_screen(self.parentWidget()))
        super().open()

    def _fit_size(self, screen):
        self.ensurePolished()
        area = work_area(self, screen)
        frame = self.frameGeometry().size() - self.size()
        # Qt already expresses this work area and frame in logical pixels.
        clearance = (max(32, frame.width()), max(52, frame.height()))
        width, height_limit = preferred_size(area, self._preferred.width(), area.height, clearance=clearance)
        height = self._preferred.height()
        if self._fit_text:
            height = max(height, self.layout().totalHeightForWidth(width))
        self.setFixedSize(width, min(height, height_limit))


class _WorkbenchText(QScrollArea):
    def __init__(self, parent, spacing):
        super().__init__(parent)
        self.setObjectName("workbench-dialog-text")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidgetResizable(True)
        body = QWidget(self)
        body.setObjectName("workbench-dialog-text-content")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(spacing)
        self.setWidget(body)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setStyleSheet(
            "QScrollArea#workbench-dialog-text, QWidget#workbench-dialog-text-content { background: transparent; }"
        )
        self.viewport().setAutoFillBackground(False)

    def heightForWidth(self, width):
        return self.widget().layout().totalHeightForWidth(width)


def add_text_body(layout):
    scroll = _WorkbenchText(layout.parentWidget(), layout.spacing())
    layout.addWidget(scroll, 1)
    return scroll.widget().layout()


class GroundSocketsDialog(WorkbenchDialog):
    def __init__(self, parent, devices, sockets):
        super().__init__(parent, QSize(540, min(430, 106 + 40 * len(devices))))
        self.setObjectName("wiring-ground-dialog")
        self.setWindowTitle("Ground sockets")
        layout = QVBoxLayout(self)
        intro = QLabel("Choose a board ground socket for each device. Devices on the same socket share a rail.", self)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(scroll)
        content.setObjectName("ground-socket-rows")
        scroll.setWidget(content)
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, 1, 8, 1)
        rows.setSpacing(6)
        self.pickers = {}
        for device_id, name, selected in devices:
            row = QHBoxLayout()
            caption = QLabel(name, content)
            caption.setTextFormat(Qt.TextFormat.PlainText)
            caption.setWordWrap(True)
            caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            picker = QComboBox(content)
            picker.setAccessibleName(f"{name} ground socket")
            picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            picker.setMinimumContentsLength(16)
            for socket in sockets:
                picker.addItem(socket.label, socket.pin)
            picker.setCurrentIndex(max(0, picker.findData(selected)))
            picker.setEnabled(len(sockets) > 1)
            install_combo_popup(picker)
            caption.setBuddy(picker)
            row.addWidget(caption, 1)
            row.addWidget(picker, 1)
            rows.addLayout(row)
            self.pickers[device_id] = picker
        rows.addStretch()
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setStyleSheet("QScrollArea, QWidget#ground-socket-rows { background: transparent; }")

    def assignments(self):
        return {device_id: picker.currentData() for device_id, picker in self.pickers.items()}


def _dialog_body(dialog):
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(18, 16, 18, 14)
    layout.setSpacing(10)
    return layout


def _close_button(dialog, layout):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, dialog)
    buttons.button(QDialogButtonBox.StandardButton.Close).setAutoDefault(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)


def open_wiring_notice(parent):
    dialog = WorkbenchDialog(parent, QSize(438, 200), fit_text=True)
    dialog.setObjectName("wiring-warning-dialog")
    dialog.setWindowTitle("Schematic warning")
    layout = _dialog_body(dialog)
    body = add_text_body(layout)
    heading = IconLabel("Warning", dialog, icon_name="warning")
    heading.setObjectName("wiring-warning-heading")
    ink = themed_log_colors(Theme.active_theme)["warning"]
    heading.setStyleSheet(f"color: {ink}; font-size: 20px; font-weight: 700;")
    body.addWidget(heading)
    _guide_label(body, "This diagram shows the signal and ground connections inferred from your sketch.")
    _guide_label(body, "Some components may be missing. Your circuit may require resistors, diodes, or other parts.")
    _guide_label(body, "Verify the board pinout and the complete circuit before wiring or applying power.")
    _close_button(dialog, layout)
    dialog.open()
    return dialog


def _guide_page(tabs, title):
    page = QScrollArea(tabs)
    page.setObjectName("wiring-guide-page")
    page.setFrameShape(QFrame.Shape.NoFrame)
    page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    page.setWidgetResizable(True)
    content = QWidget(page)
    content.setObjectName("wiring-guide-content")
    page.setWidget(content)
    tabs.addTab(page, title)
    layout = QVBoxLayout(content)
    layout.setContentsMargins(5, 6, 10, 6)
    layout.setSpacing(8)
    return layout


def _guide_label(layout, text, role="body", *, rich=False):
    label = QLabel(layout.parentWidget())
    label.setProperty("guideRole", role)
    label.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    layout.addWidget(label)
    return label


def _guide_examples(layout, examples, inks):
    card = QFrame(layout.parentWidget())
    card.setObjectName("wiring-guide-example")
    body = QVBoxLayout(card)
    body.setContentsMargins(10, 8, 10, 9)
    body.setSpacing(5)
    row = QHBoxLayout()
    picker = QComboBox(card)
    picker.setAccessibleName("Pin comment example")
    picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    for title, _ in examples:
        picker.addItem(title)
    install_combo_popup(picker)
    row.addWidget(picker, 1)
    button = ActionButton("Copy example", card, icon_name="copy")
    button.clicked.connect(lambda: QApplication.clipboard().setText("\n".join(examples[picker.currentIndex()][1])))
    row.addWidget(button)
    body.addLayout(row)
    snippet = _guide_label(body, "", "code", rich=True)
    snippet.setMinimumHeight(44)

    def show_example(index):
        highlighted = []
        for line in examples[index][1]:
            prefix, _, tag = line.partition("<start-%")
            fields = tag.removesuffix("%-end>").split("%")
            colors = (inks["info"], inks["success"]) + (inks["purple"],) * (len(fields) - 2)
            fields = [f'<b style="color:{color}">{escape(field)}</b>' for field, color in zip(fields, colors)]
            highlighted.append(escape(prefix) + "&lt;start-%" + "%".join(fields) + "%-end&gt;")
        snippet.setText("<code>" + "<br>".join(highlighted) + "</code>")

    picker.currentIndexChanged.connect(show_example)
    show_example(0)
    layout.addWidget(card)


def _device_reference(tabs):
    page = QWidget(tabs)
    layout = QVBoxLayout(page)
    layout.setContentsMargins(5, 6, 5, 3)
    layout.setSpacing(6)
    _guide_label(layout, "Use the device type as the first field in a pin comment.")
    search = QLineEdit(page)
    search.setPlaceholderText("Find a device type or category")
    search.setAccessibleName("Find a device type or category")
    search.setClearButtonEnabled(True)
    layout.addWidget(search)
    catalog = QTreeWidget(page)
    catalog.setAccessibleName("Device comment types")
    catalog.setHeaderLabels(["Device type", "Category"])
    catalog.setRootIsDecorated(False)
    catalog.setUniformRowHeights(True)
    catalog.header().setStretchLastSection(False)
    catalog.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    catalog.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
    rows = []
    for _, group, names in component_catalog():
        for name in names:
            item = QTreeWidgetItem(catalog, [name, group])
            rows.append((item, f"{name.replace('_', ' ')} {group}".casefold()))
    layout.addWidget(catalog, 1)
    copy = ActionButton("Copy type", page, icon_name="copy")
    copy.setEnabled(False)
    catalog.currentItemChanged.connect(lambda item, _previous: copy.setEnabled(item is not None))
    copy.clicked.connect(lambda: QApplication.clipboard().setText(catalog.currentItem().text(0)))
    layout.addWidget(copy, alignment=Qt.AlignmentFlag.AlignLeft)
    _guide_label(layout, "For another device, use its name with GROUP#MODULE or another category.")

    def filter_types(text):
        terms = text.casefold().replace("_", " ").split()
        for item, keywords in rows:
            item.setHidden(not all(term in keywords for term in terms))
        if catalog.currentItem() and catalog.currentItem().isHidden():
            catalog.setCurrentItem(None)

    search.textChanged.connect(filter_types)
    tabs.addTab(page, "Device types")


def open_schematic_guide(parent, *, pin_comments=False, micropython=False):
    dialog = WorkbenchDialog(parent, QSize(612, 482))
    dialog.setObjectName("wiring-guide-dialog")
    dialog.setWindowTitle("Schematic guide (MicroPython)" if micropython else "Schematic guide")
    theme = Theme.active_theme
    palette, glass = get_palette(theme), glass_tokens(theme)
    inks = themed_log_colors(theme, background=palette["BG_MID"])
    dialog.setStyleSheet(f"""
        QScrollArea#wiring-guide-page, QWidget#wiring-guide-content {{ background: transparent; }}
        QFrame#wiring-guide-example {{
            background: {palette['BG_MID']}; border: 1px solid {glass['rim']}; border-radius: 8px;
        }}
        QLabel[guideRole] {{ color: {palette['TEXT']}; background: transparent; }}
        QLabel[guideRole="title"] {{ font-weight: 700; }}
        QLabel[guideRole="code"] {{ font-family: monospace; }}
    """)
    layout = _dialog_body(dialog)
    tabs = QTabWidget(dialog)
    tabs.setObjectName("workspace-tabs")
    tabs.setTabBar(WorkspaceTabBar(tabs))
    tabs.setDocumentMode(True)
    tabs.tabBar().setDrawBase(False)
    tabs.tabBar().setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    tabs.setAccessibleName("Schematic guide sections")

    start = _guide_page(tabs, "Quick start")
    _guide_label(start, "Add a wiring comment", "title")
    _guide_label(start, wiring_comment_instruction(micropython=micropython)
                 + " Pin comments identify the device and any series resistor.")
    _guide_label(start, "Check the board and grounds", "title")
    _guide_label(start, "Select a board in Controls before opening Schematic. "
                        "For ESP32 and ESP32-S3 Dev Modules, choose the pin count beside Ground sockets. "
                        "The 38- and 44-pin drawings use the DevKitC headers. The 32- and 36-pin drawings place logical "
                        "GPIO on the board. Check the model's pinout for physical positions. "
                        "Use Ground sockets to choose each device's return.")
    _guide_label(start, "Trace wires and save a PNG", "title")
    _guide_label(start, "Hover a wire to see its GPIO. Humps mark crossings and dots mark junctions. "
                        "Zoom with +, −, or Ctrl+wheel over the drawing. − goes one step below Fit. "
                        "Save diagram puts the full PNG in MCU Flasher Snapshots in Pictures.")
    start.addStretch()

    comments = _guide_page(tabs, "Pin comments")
    prefix = "#" if micropython else "//"
    declaration = "assignment" if micropython else "declaration"
    _guide_label(comments, f"Start the comment with <code>{prefix}</code> after the pin {declaration}. In the tag, write the "
                 f'<b style="color:{inks["info"]}">device type</b>, '
                 f'<b style="color:{inks["success"]}">MCU pin mode</b>, and any '
                 f'<b style="color:{inks["purple"]}">options</b>.',
                 rich=True)
    _guide_examples(comments, _pin_examples(micropython=micropython), inks)
    _guide_label(comments, "Options", "title")
    _guide_label(comments, "RESISTOR#1000 adds a 1 kΩ series resistor.")
    _guide_label(comments, "Repeat ID#name to group pins on one device. PIN#name labels each terminal.")
    _guide_label(comments, "GND#name labels the return. Use GND#NONE for a floating device.")
    _guide_label(comments, "GROUP#SENSOR sets the drawing category of a custom device.")
    _guide_label(comments, "Pin modes include " + ", ".join(pin_modes()) + ".")
    comments.addStretch()

    _device_reference(tabs)
    if pin_comments:
        tabs.setCurrentIndex(1)
    layout.addWidget(tabs, 1)
    _close_button(dialog, layout)
    dialog.open()
    return dialog
