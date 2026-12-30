"""What the AI assistant can do in the window: one method for each ``sim`` command.

Each method changes the circuit through the same functions as the person's mouse and buttons, so the owner's rules, undo and
saving hold for both. A docstring starts with how the command is written, which ``sim help`` shows. A method that waits is a
generator: the window goes on between two of its steps."""

import inspect
import re
import time
from fnmatch import fnmatchcase
from itertools import groupby
from pathlib import Path

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QLabel

from gui import board_sketches, theme
from gui.canvas_items import BoardItem, BreadboardItem, PartItem, make_part_item
from gui.chip_programming import NO_UNO, programmer, put_isp_sketch, steps
from gui.circuit_canvas import drawn_picture
from gui.component_library import CATEGORIES
from gui.languages import by_word, language_of, languages, names
from gui.map_layout import Arranger, Tangle, advice
from gui.panels import PartsPanel
from gui.pins_panel import pin_connections, pin_reading
from gui.schematic import MOST_BOARD_MA
from gui.schematic_view import CircuitSchematic
from gui.sketch_project import SKETCHES, BoardSketch, find_entry
from gui.trigger_keys import NAMED, key_from
from gui.uno_sketch import new_sketch
from gui.wireless import typed_value, value_text
from main.core.constants import MONITOR_BAUD_RATES
from main.core.ghost_sketch import sketch_name_problem
from main.qt.sketch_tools.wiring_theme import drawing_theme
from sim.bluetooth import uuid_name
from sim.parts import create_part
from sim.parts.base import NOTE_LIMIT, TEXT_LIMIT, choice_text
from sim.parts.basic import BreadboardPart
from sim.parts.keypads import KeypadPart
from sim.pinhub import JUNCTION, MCU, board_pin

PRACTICE = Path(__file__).resolve().parents[1] / "assistant" / "skills" / "simulator-parts" / "SKILL.md"
LONGEST = 100  # seconds one command may wait, less than the time limit of the assistants' own tools
LIVE = {kind: {"temperature", "humidity"} for kind in ("dht11", "dht22")}


class Refused(Exception):
    """Why a command was not done, in words for the assistant."""


def _number(text, low, high, what="number"):
    try:
        value = float(text)
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        raise Refused(f"{text} is not a {what} from {low:g} to {high:g}.")
    return value


def _brief(value):
    """A property as text. Of a picture or a drawing only how much there is."""
    return f"({len(value)} characters)" if isinstance(value, str) and len(value) > NOTE_LIMIT else value


def _in_practice(kind) -> list[str]:
    """What the assistants' skill about parts says of one kind: its entries start with the kinds they are about."""
    text = re.sub(r"\n +", " ", PRACTICE.read_text(encoding="utf-8"))
    return [f"in practice: {advice}".replace("{sim}", "sim") for kinds, advice in re.findall(r"^- ((?:`[^`]+`(?:, )?)+): (.+)$", text, re.M)
            if any(fnmatchcase(kind, name) for name in re.findall(r"`([^`]+)`", kinds))]


def _tail(text, lines=0, characters=6000):
    kept = "\n".join(text.strip().splitlines()[-lines:])
    return kept if len(kept) <= characters else "…" + kept[-characters:]


def _short_names(names):
    """A breadboard's hundreds of holes as "A1-A63", and other pins as they are."""
    runs = []
    for letters, group in groupby(names, lambda name: re.fullmatch(r"(.*?)(\d*)", name)[1]):
        group = list(group)
        runs += [f"{group[0]} to {group[-1]}"] if len(group) > 6 else group
    return ", ".join(runs)


def _places_text(points):
    return " ".join(f"{x:g},{y:g}" for x, y in points)


def _places(words):
    """Points as the commands write them: 120,40 300,40"""
    places = []
    for word in words:
        x, comma, y = word.partition(",")
        if not comma:
            raise Refused(f"'{word}' is not a place. Write each one as X,Y, such as 120,40.")
        places.append((_number(x, -20000, 20000, "position"), _number(y, -20000, 20000, "position")))
    return places


def _place_text(item):
    box = item.mapRectToScene(item.wire_body())
    turned = f", turned {item.rotation():g}°" if item.rotation() else ""
    return (f"at {item.x():g},{item.y():g}{turned}{', mirrored' if getattr(item, 'mirrored', False) else ''} "
            f"(covers x {box.left():g} to {box.right():g}, y {box.top():g} to {box.bottom():g})")


class Commands:
    def __init__(self, window, folder: Path):
        self.window, self.folder = window, folder
        self._told = set()  # the kinds whose practice the assistant has read
        self._cards = None  # Inspector cards that are only read, whichever page the person has open

    def run(self, words):
        name, *rest = words or ["help"]
        command = getattr(self, "do_" + name.lower(), None)
        if command is None:
            raise Refused(f"There is no command '{name}'. `sim help` lists them.")
        try:
            inspect.signature(command).bind(*rest)
        except TypeError:
            raise Refused(f"Use: sim {inspect.getdoc(command).splitlines()[0]}") from None
        return command(*rest)

    # ── finding things ───────────────────────────────────────────────────────
    @property
    def scene(self):
        return self.window.scene

    def _items(self):
        return {**self.scene.boards, **self.scene.part_items}

    def _item(self, uid):
        if (item := self._items().get(uid)) is None:
            raise Refused(f"There is no part or board '{uid}'. The circuit has {', '.join(self._items()) or 'nothing'}.")
        return item

    def _part(self, uid):
        self._item(uid)
        if (part := self.window.engine.part(uid)) is None:
            raise Refused(f"{uid} is a board, not a part.")
        return part

    def _program(self, board):
        """A board's program. Without a name it is the only board, or the one that is open in the window."""
        programs = self.window._programs
        uid = board or (next(iter(programs)) if len(programs) == 1 else self.window._active_board)
        if uid not in programs:
            raise Refused(f"There is no board '{uid or ''}'. The circuit has {', '.join(programs) or 'no boards'}.")
        return uid, programs[uid]

    def _serial(self, board):
        uid, program = self._program(board)
        if program.sketch.attiny:
            raise Refused("An ATtiny has no USB and no Serial Monitor. Wire its PB0 (TX) to the RX pin of another board "
                          "whose sketch prints what it receives, and read that board.")
        return uid, program

    def _pin(self, text):
        uid, dot, name = text.partition(".")
        item = self._item(uid)
        pad = item.pad_named(name) or next((pad for pad in item.pads() if pad.name.casefold() == name.casefold()), None)
        if not dot or pad is None:
            raise Refused(f"Name a pin of {uid} as {uid}.PIN. It has {_short_names([pad.name for pad in item.pads()])}.")
        return item, pad

    def _editable(self):
        if not self.scene.editable:
            raise Refused("The circuit cannot change while it runs. Use `sim pause` or `sim stop` first.")

    def _changed(self):
        self.scene._route_wires()
        self.scene.edited.emit()

    def _wire_end(self, end):
        return "junction " + str(end[1]) if end[0] == JUNCTION else f"{end[0]}.{end[1]}"

    def _path(self, uid):
        corners = self.scene._routes[uid][1:-1]
        return (f" through {_places_text(corners)}" if corners else "") + (
            " (placed by hand)" if uid in self.scene._manual_routes else "")

    def _plugged(self, uid=None):
        """What stands in which breadboard: "led003 in bre001: A in E5, K in E6". And the pins that touch each other."""
        rows, holes = {}, self.scene.in_holes()
        for pin, hole in holes:
            if uid in (None, pin[0], hole[0]):
                rows.setdefault((pin[0], hole[0]), []).append(f"{pin[1]} in {hole[1]}")
        return [f"plugged {part} into {board}: {', '.join(pins)}" for (part, board), pins in rows.items()] + [
            f"{self._wire_end(a)} touches {self._wire_end(b)}, which joins them without a wire"
            for a, b in self.scene._joints if (a, b) not in holes and uid in (None, a[0], b[0])]

    def _where(self, uid):
        """A part's place after a change, with its pins and the holes that they are in."""
        item = self._item(uid)
        lines = [f"{uid} {self._title(item)} {_place_text(item)}"]
        if not isinstance(item, (BreadboardItem, BoardItem)):
            lines.append("pins " + ", ".join("{} at {:g},{:g}".format(pad.name, *item.mapToScene(pad.pos).toTuple())
                                             for pad in item.pads()))
        lines += self._plugged(uid)
        held = sum(pin[0] == uid for pin, _ in self.scene.in_holes())
        if 0 < held < len(item.pads()):
            lines.append(f"{len(item.pads()) - held} of its pins are not in a hole.")
        return "\n".join(lines)

    @staticmethod
    def _title(item):
        return f"{item.name} ({item.reference})" if isinstance(item, BoardItem) else item.part.LABEL

    # ── reading ──────────────────────────────────────────────────────────────
    def do_help(self, command=None):
        """help [COMMAND]
        List the commands, or explain one."""
        if command is not None and hasattr(self, "do_" + command.lower()):
            return "sim " + inspect.getdoc(getattr(self, "do_" + command.lower()))
        methods = dict.fromkeys(method for name, method in type(self).__dict__.items() if name.startswith("do_"))
        rows = [inspect.getdoc(method).splitlines()[:2] for method in methods]
        return "\n".join([*(f"sim {use:<46} {what.strip()}" for use, what in rows),
                          "These commands are all that the Simulator offers. Its own program files are off limits."])

    def do_status(self):
        """status
        What the simulation, its boards and their sketches are doing, with every warning."""
        window = self.window
        saved = ("a Ghost Sketch, which the person did not save yet" if window._saved_folder is None
                 else "with changes that are not saved" if window._unsaved() else "saved")
        lines = [f"project {window._folder.root} ({saved})",
                 f"simulation {window._status_chip.text()}. The circuit "
                 + ("can be changed." if self.scene.editable else "cannot be changed before `sim pause` or `sim stop`.")]
        for uid, program in window._programs.items():
            reading = {name: value for name, value in window._board_reading(uid).items() if value}
            folder = program.sketch.files.folder
            lines.append(f"board {uid} {self._title(self.scene.boards[uid])}: "
                         + ". ".join(f"{name} {str(value).rstrip('.')}" for name, value in reading.items())
                         + (f". Code in {(folder.root / folder.entry).relative_to(window._folder.root).as_posix()}" if folder else ""))
            if note := program.serial._link_note:
                lines.append(f"  serial line: {note}")
        for uid, (title, detail, *_) in window.engine.alerts.items():
            lines.append(f"warning {uid} {title}. {detail}")
        return "\n".join(lines)

    def do_circuit(self):
        """circuit
        Every board, part, wire and plugged pin, with ids, places, properties and the corners of each wire."""
        lines = []
        for uid, item in self._items().items():
            props = "" if uid in self.scene.boards else "".join(f" {name}={_brief(value)}" for name, value in item.part.props.items())
            kind = f"board:{item.board_key}" if uid in self.scene.boards else item.part.KIND
            keys = "".join(f" {name}:{key}" for name, key in item.trigger_keys.items())
            lines.append(f"{uid} {kind} {_place_text(item)}{props}{' keys' if keys else ''}{keys}")
        for uid, ends in self.scene.wire_signatures.items():
            lines.append(f"wire {uid} {' to '.join(map(self._wire_end, ends))}{self._path(uid)}")
        lines += self._plugged()
        return "\n".join(lines) or "The map is empty. `sim parts` lists what can be placed."

    def do_parts(self, kind=None):
        """parts [KIND]
        The kinds of parts that can be placed, or the pins and properties of one kind."""
        if kind is None:
            rows = []
            for category, kinds in CATEGORIES.items():
                for name in kinds:
                    label = (BoardItem(board_key=name.removeprefix("board:")).name if name.startswith("board:")
                             else create_part(name, "").LABEL)
                    rows.append(f"{category}: {name}  {label}")
            return "\n".join(rows)
        if kind.startswith("board:") and kind in CATEGORIES["Boards"]:
            item, props = BoardItem(board_key=kind.removeprefix("board:")), {}
        elif (part := create_part(kind, "")) is not None:
            item, props = make_part_item(part), part.prop_defs()
        else:
            raise Refused(f"There is no part '{kind}'. `sim parts` lists them.")
        box = item.wire_body()
        lines = [f"{kind} {item.name if kind.startswith('board:') else item.part.LABEL}, "
                 f"{box.width():g} wide and {box.height():g} high"]
        if isinstance(item, BreadboardItem):
            lines.append("holes " + _short_names([pad.name for pad in item.pads()]))
        else:
            lines += [f"pin {pad.name}" + (f" ({pad.label})" if pad.label and pad.label != pad.name else "")
                      + f" at {pad.pos.x():g},{pad.pos.y():g}" for pad in item.pads()]
        for name, prop in props.items():
            choice = (f"one of {', '.join(map(choice_text, prop.choices))}" if prop.ptype == "choice" else "true or false"
                      if prop.ptype == "bool" else "text" if prop.ptype == "str" else "only a person makes it, on the map" if prop.ptype == "data" else
                      r"text, with \n for a new line" if prop.ptype == "note" else
                      f"{prop.minimum if prop.minimum is not None else 'any'} to "
                      f"{prop.maximum if prop.maximum is not None else 'any'}" + (f", {prop.minimum} is '{prop.lowest}'" if prop.lowest else ""))
            lines.append(f"property {name} ({prop.label}): {choice}, starts as {prop.default}")
        self._told.add(kind)
        return "\n".join(lines + _in_practice(kind))

    def do_pins(self, item):
        """pins ID
        Where each pin of a placed part or board is, and what is connected to it."""
        placed, nets, together = self._item(item), self.scene.nets(), {}
        for uid, other in self._items().items():
            if not isinstance(other, BreadboardItem):
                for pad in other.pads():
                    if (net := nets.get(self.scene._to_engine((uid, pad.name)))) is not None:
                        together.setdefault(net, []).append(f"{uid}.{pad.name}")
        used = {hole: self._wire_end(pin) for pin, hole in self.scene.in_holes()}
        used |= {end: "a wire" for ends in self.scene.wire_signatures.values() for end in ends}
        lines = []
        for pad in placed.pads():
            x, y = placed.mapToScene(pad.pos).toTuple()
            if isinstance(placed, BreadboardItem):
                if (item, pad.name) in used:
                    lines.append(f"{item}.{pad.name} at {x:g},{y:g} holds {used[item, pad.name]}")
                continue
            net = nets.get(self.scene._to_engine((item, pad.name)))
            others = [name for name in together.get(net, ()) if name != f"{item}.{pad.name}"]
            lines.append(f"{item}.{pad.name} at {x:g},{y:g} " + (f"connected to {', '.join(others)}" if others else "free"))
        return "\n".join(lines) or "Nothing is in its holes."

    def do_inspect(self, *ids):
        """inspect [ID...]
        The Inspector and Pins pages as they read now: state, voltages, levels and currents."""
        window, lines = self.window, []
        for uid in ids:
            self._item(uid)
        with window.engine_thread.lock:
            for uid, program in window._programs.items():
                if ids and uid not in ids:
                    continue
                board = self.scene.boards[uid]
                lines.append(f"{uid} {self._title(board)}")
                lines += [f"  {name}: {value}" for name, value in window._board_reading(uid).items() if value]
                if (radio := window.engine.air.status.get(uid)) and radio.page:
                    lines.append(f"  web page from this computer: http://127.0.0.1:{window.engine.air.door(uid)}/")
                pins = board.esp.gpio_pins if board.esp else board.avr.PINS
                infos, hint = window._pin_infos(uid)
                for pin, names in pin_connections(window.engine.hub, uid, pins, window._short_title).items():
                    label = f"GPIO{pin}" if board.esp else pins[pin].label.lstrip("~")
                    analog = board.esp is None and pin in board.avr.ANALOG_PINS.values()
                    reading = pin_reading(infos(pin), window.engine.hub, uid, pin, analog=analog,
                                          full_scale=window.engine.hub.logic_volts.get(uid, 5.0)) if infos else None
                    live = f"{reading.doing} {reading.value} {reading.note}".strip() if reading else hint
                    lines.append(f"  pin {label} to {', '.join(names)}: {live}")
            if self._cards is None:
                self._cards = PartsPanel(window)
                self._cards.hide()
            self._cards.sync([("", [part for uid, part in window.engine.parts.items()
                                    if (not ids or uid in ids) and not isinstance(part, BreadboardPart)])])
            self._cards.refresh()
            for uid, card in self._cards.cards.items():
                texts = [label.text().strip().replace("\n", " ") for label in card.findChildren(QLabel)]
                lines.append(f"{uid} {self._part(uid).LABEL}: {'. '.join(filter(None, texts)) or 'no readings'}")
        lines += [f"warning {uid} {title}. {detail}" for uid, (title, detail, *_) in window.engine.alerts.items()
                  if not ids or uid in ids]
        return "\n".join(lines) or "The map is empty."

    def do_diagnostics(self):
        """diagnostics
        What will not run and what would burn or short once the circuit is on, with how to fix it. Look here after wiring."""
        found = self.window.diagnostics.checker.now()
        if not found:
            return "No problems found."
        lines = []
        for finding in found:
            lines.append(f"{finding.severity} {finding.code} {finding.owner}: {finding.text} Fix: {finding.fix}")
            lines += [f"  sim wire {self._engine_end(a)} {self._engine_end(b)}" for a, b in finding.wires]
            if finding.remove and (wire := self.scene.wire_between(*finding.remove)):
                lines.append(f"  sim delete {wire}")
        return "\n".join(lines)

    def _engine_end(self, end):
        pads = self.scene.pads_of(end)
        return ".".join(pads[0]) if pads else f"{end[0]}.{end[1]}"

    def do_batch(self, *commands):
        """batch "COMMAND" "COMMAND"...
        Do several commands in one call, each in quotes, in order. It stops at the first one that cannot be done."""
        answers, started = [], time.monotonic()
        for number, line in enumerate(commands, 1):
            words = line.split()
            try:
                if not words or words[0].lower() == "batch":
                    raise Refused("Give each command in quotes, such as sim batch \"move led003 120 40\" \"wire led003.A mcu.13\".")
                if time.monotonic() - started > LONGEST / 2:
                    raise Refused("These commands took too long together. Send the rest in another call.")
                answer = self.run(words)
                answers.append(f"[{line}]\n{(yield from answer) if hasattr(answer, 'send') else answer}")
            except Refused as why:
                raise Refused("\n".join([*answers, f"[{line}] was not done: {why}",
                                         f"{number - 1} of {len(commands)} commands were done."])) from None
            yield  # the window draws and answers between two of them
        return "\n".join(answers)

    # ── the circuit ──────────────────────────────────────────────────────────
    def do_add(self, kind, *place):
        """add KIND [X Y] [turn=90] [NAME=VALUE...]
        Place a part or board. Without X and Y it goes to a free spot. Prints its id and pins."""
        self._editable()
        spots = [word for word in place if "=" not in word]
        values = dict(word.split("=", 1) for word in place if "=" in word)
        if len(spots) not in (0, 2):
            raise Refused("Give both X and Y, or neither.")
        position = QPointF(*(_number(spot, -20000, 20000, "position") for spot in spots)) if spots else None
        turn = _number(values.pop("turn", "0"), 0, 315, "turn")
        if turn % (90 if kind.startswith("breadboard") else 45):
            raise Refused("A part turns in steps of 45, and a breadboard in steps of 90.")
        if kind.startswith("board:") and (values or turn):
            raise Refused("A board has no properties and does not turn.")
        if not self.window._can_place_component(kind):
            raise Refused(f"The circuit has no room for another board like {kind}.")
        if values:
            self._parsed(create_part(kind, "") or self._no_kind(kind), values)  # refuse before anything is placed
        if kind in ("image", "drawing"):
            raise Refused("Only a person puts a picture or a drawing on the map. `text` is yours to use.")
        uid = self.window._add_part(kind, position, int(turn))
        if uid is None:
            self._no_kind(kind)
        if position is not None:
            self._put(self._item(uid), position)
        if uid in self.scene.boards:
            self.window._save_project()  # the new board's sketch gets its folder, where the code can be edited
        if values:
            self._set(uid, values)
        self._changed()
        advice = [] if kind in self._told else _in_practice(kind)
        self._told.add(kind)
        return "\n".join([self._where(uid), *advice])

    @staticmethod
    def _no_kind(kind):
        raise Refused(f"There is no part '{kind}'. `sim parts` lists them.")

    def _put(self, item, position):
        scene = self.scene
        if isinstance(item, BreadboardItem):
            scene._carry(item, scene.snap(position) - item.pos())
        item.setPos(scene._onto_holes(item, scene.snap(position)))

    def do_move(self, item, x, y, *more):
        """move ID X Y [ID X Y...]
        Move parts or boards. Pins that land on a breadboard's holes are plugged in."""
        self._editable()
        words = item, x, y, *more
        if len(words) % 3:
            raise Refused("Use: sim move ID X Y, and three words again for each other part.")
        moves = [(self._item(uid), QPointF(_number(left, -20000, 20000, "position"), _number(top, -20000, 20000, "position")))
                 for uid, left, top in zip(words[::3], words[1::3], words[2::3])]
        for part, position in moves:
            self._put(part, position)
        self._changed()
        return "\n".join(map(self._where, words[::3]))

    def do_plug(self, pin, hole):
        """plug ID.PIN BREADBOARD.HOLE
        Move a part so that this pin stands in this hole. Its other pins land in the holes under them."""
        self._editable()
        (item, pad), (board, spot) = self._pin(pin), self._pin(hole)
        if not isinstance(board, BreadboardItem) or isinstance(item, BreadboardItem):
            raise Refused("Plug a part into a breadboard: sim plug led003.A bre001.E5")
        self._put(item, item.pos() + board.mapToScene(spot.pos) - item.mapToScene(pad.pos))
        self._changed()
        return self._where(pin.partition(".")[0])

    def do_turn(self, item, degrees="90"):
        """turn ID [DEGREES]
        Rotate a part clockwise, by 90 or another multiple of 45. A breadboard turns by multiples of 90."""
        self._editable()
        part = self._item(item)
        if not isinstance(part, PartItem) or not degrees.isdecimal() or int(degrees) % part.TURN:
            raise Refused("Only parts turn, in steps of 45, and a breadboard in steps of 90.")
        self.scene._rotate_part(part, -int(degrees) if part.mirrored else int(degrees))
        self._changed()
        return self._where(item)

    def do_mirror(self, item):
        """mirror ID
        Flip a part."""
        self._editable()
        if not isinstance(part := self._item(item), PartItem):
            raise Refused("Only parts can be mirrored.")
        self.scene._mirror_part(part)
        self._changed()
        return self._where(item)

    def do_delete(self, *ids):
        """delete ID...
        Delete parts, boards or wires. `sim undo` brings them back."""
        self._editable()
        for uid in ids:
            if uid not in self.scene.wire_items:
                self._item(uid)
        for uid in ids:
            self.scene.remove_wire(uid) if uid in self.scene.wire_items else self.window._delete_part(uid)
        self._changed()
        return f"Deleted {', '.join(ids)}." if ids else "Nothing to delete."

    def do_wire(self, start, end, color=None):
        """wire ID.PIN ID.PIN [COLOR]
        Connect two pins or breadboard holes. The color is a name or #rrggbb."""
        self._editable()
        for text in (start, end):
            self._pin(text)
        if color is not None and not QColor(color).isValid():
            raise Refused(f"'{color}' is not a color. Use a name such as red, or #rrggbb.")
        ends = [(text.partition(".")[0], self._pin(text)[1].name) for text in (start, end)]
        uid = self.scene.wire(*ends)
        if uid is None:
            raise Refused("A wire needs two different pins.")
        if color is not None:
            self.scene.wire_items[uid].color_override = QColor(color)
            self.scene._wire_styles_key = None
            self.scene.wire_items[uid].update()
        self._changed()
        return f"wire {uid} {start} to {end}"

    def do_route(self, wire, *places):
        """route WIRE auto|X,Y...
        Lead a wire of the map through these corners, or let it find its own way again."""
        self._editable()
        if wire not in self.scene.wire_items:
            raise Refused(f"There is no wire '{wire}'. `sim circuit` lists them.")
        if not places:
            raise Refused("Use: sim route WIRE auto, or sim route WIRE X,Y X,Y")
        self.scene.lead_wire(wire, () if places == ("auto",) else _places(places))
        return f"wire {wire} {' to '.join(map(self._wire_end, self.scene.wire_signatures[wire]))}{self._path(wire)}"

    def do_align(self, line, first, *others):
        """align row|column ID ID...
        Put parts of the map level with the first one: their middles in one row, or in one column."""
        self._editable()
        if line not in ("row", "column") or not others:
            raise Refused("Use: sim align row ID ID, or sim align column ID ID")

        def middle(item):
            return item.mapRectToScene(item.wire_body()).center()

        target = middle(self._item(first))
        for uid in others:
            self._item(uid)
        for uid in others:
            away = target - middle(self._item(uid))
            self._put(self._item(uid), self._item(uid).pos() + (QPointF(0, away.y()) if line == "row" else QPointF(away.x(), 0)))
        self._changed()
        return "\n".join(self._where(uid) for uid in (first, *others))

    def do_layout(self):
        """layout
        How neat the map is: which wires cross, which run over a part, and which parts to move."""
        if not self._items():
            raise Refused("The map is empty.")
        self.scene._route_wires()
        lines = advice(self.scene)
        more = [f"and {len(lines) - 25} more"] if len(lines) > 25 else []
        return "\n".join([Tangle(self.scene).summary(), *(lines[:25] or ["Nothing crosses or overlaps."]), *more])

    def do_arrange(self, *ids):
        """arrange [ID...]
        Place these parts, or all, so that their wires are short and cross little. Boards, breadboards and plugged parts stay.
        Wires that were led by hand find their own way again. `sim undo` takes it back."""
        self._editable()
        for uid in ids:
            self._part(uid)
        window, scene = self.window, self.scene
        scene._route_wires()
        arranger, before, saved = Arranger(scene, ids), Tangle(scene), window._circuit_snapshot()
        if not arranger.loose:
            raise Refused("No loose part with a wire is there. Boards, breadboards and what is plugged into them stay where they are.")
        window.view.setEnabled(False)  # nobody moves a part meanwhile
        try:
            for _ in arranger.run():
                window._history_timer.stop()  # it is one step to undo
                yield
                if window.scene is not scene or not scene.editable:
                    raise Refused("The circuit changed meanwhile. Try again.")
        finally:
            window.view.setEnabled(True)
        after = Tangle(scene)
        if after.cost >= before.cost:
            window._history_timer.stop()
            window._restore_edit(saved)
            return f"The parts stay as they were, because no better places were found: {before.summary()}."
        self._changed()
        return "\n".join([f"before: {before.summary()}", f"now: {after.summary()}", *map(self._where, arranger.loose), *advice(scene)[:12]])

    # ── the schematic ────────────────────────────────────────────────────────
    def _diagram(self):
        if not self._items():
            raise Refused("The map is empty.")
        return CircuitSchematic(self.scene, self.scene.nets(), self.scene.schematic_layout)

    def _names_of_pins(self, diagram):
        """How the commands name the pins that the schematic draws."""
        names = {}
        for uid, item in self._items().items():
            for pad in item.pads():
                names.setdefault(self._schematic_pin(uid, pad), f"{uid}.{pad.name}")
        return {key: names.get(key, diagram.pins[key][1]) for key in diagram.pins}

    def _schematic_pin(self, uid, pad):
        if uid in self.scene.boards and pad.name.startswith("ICSP"):
            return MCU, board_pin(uid, pad.name)
        return self.scene._to_engine((uid, pad.name))

    def _wired_pin(self, diagram, text):
        key = self._schematic_pin(text.partition(".")[0], self._pin(text)[1])
        if key not in diagram.pin_nets:
            raise Refused(f"{text} has no wire in the schematic.")
        return key

    def _symbol(self, diagram, uid):
        self._item(uid)
        if (symbol := diagram.symbol(uid)) is None:
            raise Refused(f"{uid} is not in the schematic. Breadboards and wireless parts are left out of it.")
        return symbol

    def _described(self, diagram, uids=None):
        """The symbols and nets of the schematic as text, all of them or those around some parts."""
        names, lines = self._names_of_pins(diagram), []
        for symbol in diagram.symbols:
            if uids is None or symbol.uid in uids:
                box = symbol.rect
                pins = [f"{names[pin.key].partition('.')[2]} at {diagram.pins[pin.key][0][0]:g},{diagram.pins[pin.key][0][1]:g}"
                        for pin in symbol.pins if pin.key in diagram.pin_nets]
                lines.append(f"{symbol.uid} {symbol.title} at {symbol.position.x():g},{symbol.position.y():g}"
                             + (f", turned {symbol.rotation}°" if symbol.rotation else "")
                             + (", mirrored" if symbol.mirror < 0 else "")
                             + f" (covers x {box.left():g} to {box.right():g}, y {box.top():g} to {box.bottom():g})"
                             + (f", wired pins {', '.join(pins)}" if pins else ", no wires"))
        nets = diagram.trees if uids is None else diagram._touching(uids)
        for net, tree in diagram.trees.items():
            if net in nets:
                lines.append(f"net {diagram.names[net]} starts at {names[tree.root]}")
                lines += [f"  wire of {names[link.pin]}: {_places_text(link.points)}" + (" (placed by hand)" if link.manual else "")
                          + (" to its own mark, as another piece of this net" if link.mark else "") for link in tree.links]
        problems = diagram.problems()
        return "\n".join(lines + ([f"to improve: {'. '.join(problems[:20])}."] if problems else ["Nothing overlaps or crosses."]))

    def do_schematic(self, action="", *words):
        """schematic [ACTION...]
        See every symbol, net, wire corner, overlap and crossing of the schematic, or arrange it.
          schematic move ID X Y                    put the middle of a symbol there
          schematic turn ID [90|180|270]           turn it clockwise
          schematic mirror ID                      flip it
          schematic align row|column ID ID...      put symbols level with the first one
          schematic route ID.PIN auto|X,Y...       lead the wire of a pin through these corners, or automatically
          schematic rewire ID.PIN ID.PIN           move the wires of one pin to another, which changes the circuit
          schematic arrange                        lay everything out automatically again
        Only `rewire` changes the map. The others also work while the circuit runs, and `sim undo` takes them back."""
        diagram, window = self._diagram(), self.window
        uids = None
        if action == "move" and len(words) == 3:
            symbol = self._symbol(diagram, words[0])
            uids = (symbol.uid,)
            diagram.aligned(symbol.uid, QPointF(*(_number(word, -20000, 20000, "position") for word in words[1:])))
            diagram.settle(uids, clear=True)
        elif action == "turn" and len(words) in (1, 2) and words[1:] in ((), ("90",), ("180",), ("270",)):
            uids = (self._symbol(diagram, words[0]).uid,)
            diagram.turn(words[0], rotation=int((*words, "90")[1]))
        elif action == "mirror" and len(words) == 1:
            uids = (self._symbol(diagram, words[0]).uid,)
            diagram.turn(words[0], mirror=True)
        elif action == "align" and len(words) > 2 and words[0] in ("row", "column"):
            first, *others = (self._symbol(diagram, uid) for uid in words[1:])
            for symbol in others:
                symbol.position = (QPointF(symbol.position.x(), first.position.y()) if words[0] == "row"
                                   else QPointF(first.position.x(), symbol.position.y()))
            uids = words[1:]
            diagram.settle(uids, clear=True)
        elif action == "route" and len(words) > 1:
            pin = self._wired_pin(diagram, words[0])
            if words[1:] == ("auto",):
                diagram.reroute(diagram.pin_nets[pin])
            elif not diagram.lead(pin, _places(words[1:])):
                raise Refused(f"The other wires of this net run to {words[0]}. Route those: `sim schematic` lists them.")
            uids = (words[0].partition(".")[0],)
        elif action == "rewire" and len(words) == 2:
            self._editable()
            source = self._wired_pin(diagram, words[0])
            target = self._schematic_pin(words[1].partition(".")[0], self._pin(words[1])[1])
            window._schematic_arranged(diagram)  # the other wires stay where they are
            if not self.scene.rewire(source, target):
                raise Refused("This pin is joined without a wire. Use `sim plug` or `sim move`." if self.scene.plugged(source)
                              else "These two pins are joined already.")
            window._history_timer.start(0)
            window._refresh_schematic()
            return self._described(self._diagram(), {word.partition(".")[0] for word in words})
        elif action == "arrange" and not words:
            window._auto_arrange()
            return self._described(self._diagram())
        elif action:
            raise Refused("Use: sim " + inspect.getdoc(self.do_schematic))
        if uids is not None:
            window._schematic_arranged(diagram)
            window._refresh_schematic()
        return self._described(diagram, uids)

    def _parsed(self, part, values):
        """Property values as the property window would give them."""
        props, parsed = part.prop_defs(), {}
        for name, text in values.items():
            if (prop := props.get(name)) is None:
                raise Refused(f"{part.LABEL} has no property '{name}'. It has {', '.join(props) or 'none'}.")
            if prop.ptype == "data":
                raise Refused(f"Only a person makes the {prop.label.casefold()} of this, on the map.")
            if prop.ptype == "choice":
                value = next((choice for choice in prop.choices if choice_text(choice).casefold() == text.casefold()), None)
                if value is None:
                    raise Refused(f"{name} is one of {', '.join(map(choice_text, prop.choices))}.")
            elif prop.ptype == "bool":
                if text.casefold() not in ("true", "false", "on", "off", "1", "0"):
                    raise Refused(f"{name} is true or false.")
                value = text.casefold() in ("true", "on", "1")
            elif prop.ptype in ("int", "float"):
                low, high = (limit if limit is not None else edge for limit, edge in
                             ((prop.minimum, -1e6), (prop.maximum, 1e6)))
                value = _number(text, low, high)
                value = int(value) if prop.ptype == "int" else value
            elif prop.ptype == "note":
                value = text.replace("\\n", "\n")[:NOTE_LIMIT]
            else:
                value = text[:TEXT_LIMIT]
            parsed[name] = value
        return parsed

    def _set(self, uid, values):
        window, part = self.window, self._part(uid)
        values = self._parsed(part, values)
        if not self.scene.editable and values.keys() <= {*part.LIVE, *LIVE.get(part.KIND, ())}:
            for name, value in values.items():  # its slider in the Inspector
                window._prop_changed(uid, name, value)
            return
        if not window._can_edit_properties(part):
            raise Refused("While the circuit runs, only sliders, resistors, supplies, meters and wireless parts change. "
                          "Use `sim pause` or `sim stop` first.")
        with window.engine_thread.lock:
            window.engine.change_part(uid, values)
        window._history_timer.start(0)
        self._item(uid).refresh()
        window._refresh_live()

    def do_set(self, item, *values):
        """set ID NAME=VALUE...
        Change a part's properties, or with own_ma what a board takes for itself. Sensors, potentiometers, resistors, supplies, multimeters and wireless parts also
        change while it runs."""
        if not values or any("=" not in value for value in values):
            raise Refused("Use: sim set ID NAME=VALUE. `sim parts KIND` lists the names.")
        values = dict(value.split("=", 1) for value in values)
        if (board := self.scene.boards.get(item)) is not None:
            if values.keys() != {"own_ma"} or not re.fullmatch(r"\d{1,4}(\.\d+)?", values["own_ma"]) or float(values["own_ma"]) > MOST_BOARD_MA:
                raise Refused(f"A board has one value, its own current: sim set {item} own_ma={board.usual_ma:g}")
            self.window._set_own_current(item, float(values["own_ma"]))
            return f"{item} own_ma={board.own_ma:g}"
        self._set(item, values)
        return f"{item} " + " ".join(f"{name}={_brief(value)}" for name, value in self._part(item).props.items())

    def do_key(self, item, key=None, move=""):
        """key ID [KEY|none] [move]
        Which key of the keyboard works a button or switch for the person while it runs, or set it: a letter, a digit, a sign, or one such as Space, Left or F2.
        A part with several has them as DIP.s2, KEYPAD.5 or BOARD.RESET. A key works one of them, and `move` takes it away from another."""
        uid, _, own = item.partition(".")
        controls, keys = self._item(uid).controls(), self.window.trigger_keys
        if not controls:
            raise Refused(f"{uid} has no button or switch.")
        name = next((name for name in controls if name.casefold() == own.casefold()), None) if own else next(iter(controls)) if len(controls) == 1 else None
        if name is None and (own or key is not None):
            raise Refused(f"Name one of its buttons or switches, such as {uid}.{next(iter(controls))}. It has {' '.join(controls)}.")
        if key is not None:
            chosen = "" if key.casefold() == "none" else key_from(key)
            if not chosen and key.casefold() != "none":
                raise Refused(f"{key} cannot be used. Name a letter, a digit, a sign or one of {', '.join(dict.fromkeys(NAMED.values()))}.")
            if move not in ("", "move"):
                raise Refused("Use: sim key ID KEY move")
            other = keys.owner(chosen) if chosen else None
            if other not in (None, (uid, name)) and not move:
                raise Refused(f"{chosen} already works {keys.title(*other)}. Ask the person. `sim key {item} {key} move` takes it away from there.")
            keys.give(uid, name, chosen)
        return "\n".join(f"{keys.title(uid, one)}: {keys.key(uid, one) or 'no key'}" for one in controls if name in (None, one))

    def do_usb(self, board, state):
        """usb BOARD on|off
        Plug the board's USB cable in or out."""
        uid, _ = self._program(board)
        if state not in ("on", "off"):
            raise Refused("Use: sim usb BOARD on|off")
        if self.window.scene.boards[uid].chip:
            raise Refused("An ATtiny has no USB. Wire a supply to its VCC and GND pins.")
        self.window._set_usb_enabled(uid, state == "on")
        return self.do_status()

    def do_undo(self):
        """undo
        Take back the last change of the circuit."""
        self._editable()
        self.window._undo_edit()
        return self.do_circuit()

    def do_redo(self):
        """redo
        Make the change again that was taken back."""
        self._editable()
        self.window._redo_edit()
        return self.do_circuit()

    def do_save(self):
        """save
        Save the circuit and every sketch, as Ctrl+S does."""
        if not self.window._save_project():
            raise Refused("The project could not be saved.")
        if self.window._saved_folder is None:
            return "This is a Ghost Sketch in a temporary folder. Ask the person to press Ctrl+S, which asks for its name and place."
        return f"Saved {self.window._folder.circuit}"

    # ── sketches ─────────────────────────────────────────────────────────────
    def do_sketch(self, board=None, action=None, name=None, language=None):
        """sketch [BOARD new NAME [arduino|c|microbit|micropython]] or [BOARD use|rename NAME] or [BOARD copy PATH]
        List the project's sketches, or give a board a new one, another one, or a copy of one from outside."""
        window = self.window
        if action is None:
            users = {program.sketch.files.folder.root.name: uid for uid, program in window._programs.items()
                     if program.sketch.files.folder is not None}
            rows = [f"sketches/{sketch}/{find_entry(window._folder.root / SKETCHES / sketch)} runs on {users.get(sketch, 'no board')}"
                    for sketch in window._folder.names()]
            return "\n".join(rows) or "The project has no sketches. Add a board first."
        uid, program = self._program(board)
        if action not in ("new", "use", "rename", "copy") or not name:
            raise Refused("Use: sim sketch BOARD new NAME [LANGUAGE], sim sketch BOARD use|rename NAME, or sim sketch BOARD copy PATH")
        if language is not None and action != "new":
            raise Refused("Only a new sketch takes a language.")
        folder = program.sketch.files.folder
        if action != "copy" and (problem := sketch_name_problem(name)):
            raise Refused(problem)
        try:
            if action == "rename":
                problem = window.rename_board_sketch(uid, name) if folder.root.name != name else ""
            elif action == "copy":
                problem = board_sketches.add_copy(window, uid, Path(name).expanduser())
            elif action == "new":
                if name in window._folder.names():
                    raise Refused(f"The project has a sketch named {name} already.")
                now = language_of(program.sketch.files.sketch(), program.key)  # Arduino C++ while nobody has chosen
                window.set_board_sketch(uid, BoardSketch(new_sketch(by_word(program.key, language) if language else now, name)))
                problem = ""
            else:
                owner = next((other for other, row in window._programs.items() if other != uid
                              and row.sketch.files.folder is not None and row.sketch.files.folder.root.name == name), None)
                if owner is not None:
                    raise Refused(f"{name} runs on {owner}. Each board has a sketch of its own.")
                own = window._folder.sketch_folder(name)
                if (written := language_of(own.sketch(), program.key)) not in languages(program.key):
                    raise Refused(f"{name} is written in {written.label}. {uid} takes {names(program.key)}.")
                window.set_board_sketch(uid, BoardSketch(own.sketch(), own))
                problem = ""
        except (OSError, ValueError) as exc:
            problem = str(exc)
        if problem:
            raise Refused(problem)
        window._save_project()
        return self.do_sketch()

    def do_isp(self, chip):
        """isp CHIP
        Put Arduino's ArduinoISP sketch on the Uno that programs this ATtiny, and list what an upload to the chip still needs."""
        window, (uid, program) = self.window, self._program(chip)
        if not program.sketch.attiny:
            raise Refused(f"{uid} has USB and needs no programmer. Use: sim upload {uid}")
        if programmer(window, uid) is None:
            raise Refused(NO_UNO)
        if window._project_action_busy():
            raise Refused("Something is being built or started already. Use `sim wait`.")
        put_isp_sketch(window, uid)
        window._save_project()
        if window._compiling:
            yield from self._built([programmer(window, uid)])
        return "\n".join([f"{'done   ' if done else 'missing'} {text}" for done, text in steps(window, uid)]
                         + [f"When all are done: sim upload {uid}"])

    def do_log(self, board=None):
        """log [BOARD]
        The board's build output."""
        return _tail(self._program(board)[1].sketch.console.toPlainText()) or "The Build Console is empty. Nothing was built since the start or the last Reset."

    # ── running ──────────────────────────────────────────────────────────────
    def _until(self, busy, seconds=LONGEST):
        """Wait while ``busy()``. Returns whether it ended in time."""
        end = time.monotonic() + seconds
        while busy():
            if time.monotonic() > end:
                return False
            yield
        return True

    def _built(self, boards):
        """Wait for the builds, then give their output."""
        window = self.window
        if not (yield from self._until(lambda: window._compiling)):
            return "Still building. `sim wait` waits for it, and `sim log` shows how far it is."
        text = "\n\n".join(f"{uid}: {_tail(window._programs[uid].sketch.console.toPlainText(), characters=4000)}"
                           for uid in boards if uid in window._programs)
        if window._failed_builds:
            raise Refused(text)
        return text

    def do_upload(self, board=None):
        """upload [BOARD]
        Compile the code of one board, or of all with USB, and load it. A running board restarts on it. An ATtiny gets its
        program through an Uno, see `sim isp`."""
        window = self.window
        if window._project_action_busy():
            raise Refused("Something is being built or started already. Use `sim wait`.")
        boards = [self._program(board)[0]] if board else [
            uid for uid, program in window._programs.items() if not program.sketch.attiny]
        if not boards:
            raise Refused("There is no board to upload to. Add one with `sim add board:uno`.")
        window._request_run(boards, upload=True)
        return (yield from self._built(boards))

    do_compile = do_upload

    def do_play(self):
        """play
        Build what changed and run the circuit."""
        window = self.window
        if not window._play_btn.isEnabled():
            raise Refused(f"Play is not available now: {window._status_chip.text()}.")
        window._play()
        text = yield from self._built(list(window._programs))
        yield from self._until(lambda: window._status_text in ("compiling", "starting"), 30)
        return "\n\n".join(filter(None, (text if window._programs else "", self.do_status())))

    def do_pause(self):
        """pause
        Freeze the simulation. The circuit can be changed then, and everything else in it stays as it is. `sim play` goes on."""
        if not self.window._pause_btn.isEnabled():
            raise Refused("Nothing is running.")
        self.window._pause()
        return self.do_status()

    def do_stop(self):
        """stop
        Stop the simulation, or a build. The circuit can be changed again."""
        self.window._stop_simulation()
        yield from self._until(lambda: not self.scene.editable, 15)
        return self.do_status()

    def do_reset(self):
        """reset
        Restart the boards and repair what burned out."""
        if not self.window._reset_btn.isEnabled():
            raise Refused("There is nothing to reset yet.")
        self.window._reset()
        yield
        return self.do_status()

    def do_wait(self, seconds="0"):
        """wait [SECONDS]
        Wait for builds to end, and then some seconds more, up to 100."""
        rest = _number(seconds, 0, LONGEST, "time")
        started = time.monotonic()
        yield from self._until(lambda: self.window._project_action_busy(), LONGEST - rest)
        yield from self._until(lambda: True, min(rest, LONGEST - (time.monotonic() - started)))
        return self.do_status()

    def _button(self, name, push):
        """What moves a button of the map, with ``push``, a key of a keypad, or a button on a board, such as mcu.A on a micro:bit."""
        uid, _, own = name.partition(".")
        if own and own in getattr(board := self._item(uid), "buttons", ()):
            if self.scene.editable:
                raise Refused("The buttons on a board work while the circuit runs. Use `sim play` first.")
            return lambda down: self.scene.hold_board_button(board, own, down)
        if own and isinstance(part := self._part(uid), KeypadPart):
            keys = [key for keys in part.KEYS for key in keys]
            if own not in keys:
                raise Refused(f"{uid} has no key {own}. Its keys are {' '.join(keys)}.")
            if self.scene.editable:
                raise Refused("The keys of a keypad work while the circuit runs. Use `sim play` first.")
            return lambda down: push(uid, down, own)
        if (part := self._part(name)).KIND != "button":
            raise Refused(f"Name a key of it too, such as {name}.{part.KEYS[0][0]}." if isinstance(part, KeypadPart) else
                          f"{name} is a {part.LABEL}, not a button.")
        return lambda down: push(name, down)

    def do_press(self, button, seconds="0.2"):
        """press ID [SECONDS]
        Push a button and let it go. The buttons of a micro:bit are BOARD.A and BOARD.B, and a key of a keypad is KEYPAD.5."""
        push = self._button(button, self.window._interact)
        length = _number(seconds, .02, LONGEST, "time")
        push(True)
        try:
            yield
            yield from self._until(lambda: True, length)
        finally:
            push(False)
        return f"{button} was pressed for {length:g} s."

    def do_hold(self, button):
        """hold ID
        Keep a button down until `sim release`."""
        self._button(button, self.window.engine.hold)(True)
        return f"{button} is held down."

    def do_release(self, button):
        """release ID
        Let a held button come up."""
        self._button(button, self.window.engine.hold)(False)
        return f"{button} is released."

    def do_phone(self, phone, action="", *words):
        """phone ID [open ADDRESS | read UUID | write UUID TEXT | listen UUID | leave]
        Use a Bluetooth phone: see every board with Bluetooth, connect to one, and use the values that it offers."""
        if (part := self._part(phone)).KIND != "ble-phone":
            raise Refused(f"{phone} is a {part.LABEL}, not a phone.")
        values = {one.uuid.casefold(): one for one in part.view.characteristics}
        value = values.get(words[0].casefold()) if words else None
        if action == "open" and words:
            part.ask("open", words[0].upper())
        elif action == "leave":
            part.ask("hang_up")
        elif action in ("read", "write", "listen") and words:
            if value is None:
                raise Refused(f"The phone sees no value {words[0]}. It sees {', '.join(values) or 'none'}.")
            if action == "write":
                part.ask("write", value.handle, typed_value(" ".join(words[1:])))
            else:
                part.ask(*(("read", value.handle) if action == "read" else ("listen_to", value.handle, True)))
        elif action:
            raise Refused("Use: sim phone ID [open ADDRESS | read UUID | write UUID TEXT | listen UUID | leave]")
        busy = "connecting" if action == "open" else ""
        yield from self._until(lambda: True, 1.5)
        yield from self._until(lambda: part.view.state != busy, 8)
        view = part.view
        lines = [f"{phone} {view.state} {view.device}".strip(), *filter(None, (view.message,))]
        if view.state == "connected":
            lines += [f"  {one.uuid} {uuid_name(one.uuid)}: {value_text(one.value) or 'not read yet'}" for one in view.characteristics]
        else:
            lines += [f"  {address or 'cannot be connected to'} {name}, {detail}" for name, detail, address in part.nearby()]
        return "\n".join(lines)

    # ── serial ───────────────────────────────────────────────────────────────
    def do_serial(self, board=None, lines="40"):
        """serial [BOARD] [LINES]
        What a board's Serial Monitor shows, from its last lines."""
        uid, program = self._serial(board)
        text = _tail(program.serial.view.toPlainText(), int(_number(lines, 1, 4000)), 12000)
        note = program.serial._note.text() if not program.serial._note.isHidden() else ""
        return "\n".join(filter(None, (f"{uid} at {program.serial.rate} baud", note, text or "(nothing received)")))

    def do_send(self, board, *text):
        r"""send BOARD TEXT
        Send text to a board's Serial port. \n, \r, \t and a byte such as \x03 (Ctrl+C) in it become those characters."""
        uid, program = self._serial(board)
        if not program.serial.send_button.isEnabled():
            raise Refused(f"{uid} is not running, so it cannot receive anything.")
        marks = {r"\n": "\n", r"\r": "\r", r"\t": "\t", r"\\": "\\"}
        plain = re.sub(r"\\(?:[nrt\\]|x[01][0-9a-fA-F])", lambda mark: marks.get(mark[0]) or chr(int(mark[0][2:], 16)), " ".join(text))
        program.serial.send_requested.emit(plain.encode("utf-8", "replace"))
        yield from self._until(lambda: True, .5)
        return self.do_serial(uid, "10")

    def do_baud(self, board, rate):
        """baud BOARD RATE
        Choose the Serial Monitor's baud rate. It follows Serial.begin() until then."""
        uid, program = self._serial(board)
        if rate not in map(str, MONITOR_BAUD_RATES):
            raise Refused(f"Choose one of {', '.join(map(str, MONITOR_BAUD_RATES))}.")
        program.serial.baud.setCurrentIndex(MONITOR_BAUD_RATES.index(int(rate)))
        program.serial._choose_baud()
        return f"{uid} at {rate} baud"

    # ── pictures ─────────────────────────────────────────────────────────────
    def do_screenshot(self, what="circuit"):
        """screenshot [circuit|schematic|window]
        Save a picture of the whole map, the whole schematic or the window, and print its path."""
        if what != "window" and not self._items():
            raise Refused("The map is empty.")
        if what == "window":
            with self.window.engine_thread.lock:
                self.window.view.draw_picture()  # a change that Qt still has to report would leave the map black here
            image = self.window.grab().toImage()
        elif what == "circuit":
            image = self.window.view.whole_picture()
        elif what == "schematic":
            colors = drawing_theme(theme.Theme.active_theme)
            diagram = self._diagram()
            font = self.window._schematic_canvas.viewport.font()

            def paint(painter, area, target):
                painter.setFont(font)
                painter.scale(target.width() / area.width(), target.height() / area.height())
                painter.translate(-area.topLeft())
                diagram.paint(painter, colors, area)

            image = drawn_picture(diagram.bounds, QColor(colors["paper"]), paint)
        else:
            raise Refused("Use: sim screenshot circuit, schematic or window")
        path = self.folder / "screenshots" / f"{what}.png"
        if not image.save(str(path)):
            raise Refused(f"The picture could not be written to {path}.")
        return str(path)
