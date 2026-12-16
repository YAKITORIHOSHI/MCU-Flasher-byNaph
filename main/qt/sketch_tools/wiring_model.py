"""Collect GPIO references and wiring comments from source."""
from __future__ import annotations

import ast
from bisect import bisect_right
from collections import ChainMap, defaultdict
from dataclasses import dataclass, replace
from io import StringIO
from pathlib import Path
import re
import tokenize

from .pin_comments import parse_pin_comment
from .source import CPP_EXTENSIONS, MAX_SOURCE_BYTES, cpp_code


_INTEGER = r"(?:0[xX][0-9a-fA-F]{1,8}|0[bB][01]{1,32}|[0-9]{1,9})"
_PIN_VALUE = rf"(?:{_INTEGER}|[A-Za-z_]\w*)"
_DEFINITIONS = (
    re.compile(rf"^[ \t]*#[ \t]*define[ \t]+([a-zA-Z_]\w*)[ \t]+\(?[ \t]*({_PIN_VALUE})[ \t]*\)?[ \t]*$", re.MULTILINE),
    re.compile(rf"\b(?:const|constexpr)\s+(?:[a-zA-Z_]\w*\s+)+([a-zA-Z_]\w*)\s*=\s*\(?\s*({_PIN_VALUE})\s*\)?\s*;"),
)
_INCLUDE = re.compile(r'^[ \t]*(#[ \t]*include)[ \t]*(?:"([^"\r\n]+)"|<([^>\r\n]+)>)', re.MULTILINE)
_CPP_ANNOTATION = re.compile(r"//[ \t]*(<start-[^\r\n]*)", re.IGNORECASE)
_CPP_PIN_DECLARATION = re.compile(
    rf"\s*(?:#\s*define\s+(?P<macro>[A-Za-z_]\w*)\s+"
    rf"|(?:static\s+)?(?:const|constexpr)\s+(?:[A-Za-z_]\w*\s+)+(?P<constant>[A-Za-z_]\w*)\s*=\s*)"
    rf"\(?\s*(?P<pin>{_PIN_VALUE})\s*\)?\s*;?\s*\Z"
)
_PY_PIN_DECLARATION = re.compile(rf"\s*([A-Za-z_]\w*)(?:\s*:\s*int)?\s*=\s*({_PIN_VALUE})\s*\Z")
_GPIO_CALL = re.compile(
    r"(?<![\w.])\b(pinMode|digitalWrite|digitalRead|analogWrite|analogRead|ledcAttach|ledcAttachChannel|"
    r"gpio_set_direction|gpio_set_level|gpio_get_level|gpio_reset_pin|attachInterrupt)\s*\("
)
_PIN_CONFIG_CALLS = {"pinMode", "ledcAttach", "ledcAttachChannel", "gpio_set_direction",
                     "gpio_reset_pin", "attachInterrupt"}
_OBJECT_TYPES = (
    "Servo", "DHT", "Adafruit_NeoPixel", "LiquidCrystal", "OneWire", "SoftwareSerial",
    "Stepper", "MFRC522", "TwoWire", "SPIClass", "HardwareSerial", "Adafruit_SSD1306",
)
_DECLARATION = re.compile(r"\b(" + "|".join(_OBJECT_TYPES) + r")\s+([A-Za-z_]\w*)\s*([({;=])")
_METHOD_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*(?:\.|->)\s*(attach|begin|setPin|setPins)\s*\(")
_GPIO_ENUM = re.compile(r"GPIO_NUM_([0-9]{1,3})\Z")
# The ESP32 core's own NeoPixel writes: rgbLedWrite(pin, r, g, b) and its older name neopixelWrite.
_RGB_CALL = re.compile(r"(?<![\w.])\b(rgbLedWrite|neopixelWrite)\s*\(")
_INTERRUPT_PIN = re.compile(r"digitalPinToInterrupt\s*\(\s*(.+?)\s*\)\Z")


@dataclass(frozen=True)
class Reference:
    name: str
    detail: str
    line: int
    number: int | None
    argument: str
    operation: str
    configured: bool = False
    part: PartUse | None = None
    path: Path | None = None
    declaration: str = ""
    pin_alias: str = ""


@dataclass(frozen=True)
class PartUse:
    instance: str
    kind: str
    name: str
    terminal: str
    group: str = ""
    ground: str | None = "GND"
    resistance: float | None = None


@dataclass(frozen=True)
class PinIssue:
    path: Path
    line: int
    message: str


@dataclass(frozen=True)
class WiringAnalysis:
    references: tuple[Reference, ...]
    issues: tuple[PinIssue, ...]


@dataclass(frozen=True)
class _CppSource:
    text: str
    code: str
    symbols: tuple[dict[str, set[str]], dict[str, set[str]]]
    includes: tuple[Path, ...]
    references: tuple[Reference, ...] = ()
    issues: tuple[PinIssue, ...] = ()


def _number(text):
    return int(text, 0 if text.startswith(("0x", "0X", "0b", "0B")) else 10)


def _pin_value(argument, definitions):
    """Follow literal pin aliases, leaving terminal board names for pinout lookup."""
    seen = set()
    while argument not in seen and len(seen) < 16:
        if type(argument) is int or argument is None:
            return argument
        if re.fullmatch(_INTEGER, argument):
            return _number(argument)
        if match := _GPIO_ENUM.fullmatch(argument):
            return int(match[1])
        seen.add(argument)
        values = definitions.get(argument)
        if values is None:
            return argument if re.fullmatch(r"[A-Za-z_]\w*", argument) else None
        argument = next(iter(values)) if len(values) == 1 else None
    return None


def _reference(argument, pin, operation, detail, line, *, configured=False, part=None):
    number = pin if type(pin) is int else None
    name = f"GPIO {number}" if number is not None else f"{argument} (unresolved)"
    return Reference(name, detail, line, number, argument, operation, configured, part,
                     pin_alias=pin if isinstance(pin, str) else "")


def _arguments(code, opener):
    """Split one bounded call or initializer in code with comments/literals masked."""
    pairs = {"(": ")", "{": "}", "[": "]"}
    expected = [pairs[code[opener]]]
    result = []
    start = opener + 1
    for index in range(start, min(len(code), opener + 4096)):
        char = code[index]
        if char in pairs:
            expected.append(pairs[char])
        elif char == expected[-1]:
            expected.pop()
            if not expected:
                argument = " ".join(code[start:index].split())
                return (*result, argument) if result or argument else ()
        elif char == "," and len(expected) == 1:
            result.append(" ".join(code[start:index].split()))
            start = index + 1
        elif char in ")]}":
            break
    return ()


def _cpp_symbols(code):
    definitions, objects = {}, {}
    for pattern in _DEFINITIONS:
        for name, number in pattern.findall(code):
            definitions.setdefault(name, set()).add(number)
    for match in _DECLARATION.finditer(code):
        objects.setdefault(match[2], set()).add(match[1])
    return definitions, objects


def _merge_cpp_symbols(symbols):
    definitions, objects = {}, {}
    for file_definitions, file_objects in symbols:
        for name, values in file_definitions.items():
            definitions.setdefault(name, set()).update(values)
        for name, values in file_objects.items():
            objects.setdefault(name, set()).update(values)
    return definitions, objects


def _project_includes(path, text, code):
    for match in _INCLUDE.finditer(text):
        if code[match.start(1):match.end(1)] == match[1]:
            yield path.parent / (match[2] or match[3])


def _included_sources(roots, includes):
    pending = list(roots)
    visited = set()
    while pending:
        path = pending.pop()
        if path not in visited:
            visited.add(path)
            pending.extend(includes[path])
    return visited


def _pin_argument(argument):
    if re.fullmatch(r"(?:-+\s*\d+|nullptr|null|false|true|GPIO_NUM_NC|NOT_A_PIN)", argument):
        return False
    # Exclude prototypes such as pinMode(int pin, int direction).
    return bool(argument and not re.match(r"^\w+(?:\s+\w+)+$", argument))


def _signal_references(operation, instance, kind, title, signals, definitions, line):
    for terminal, argument in signals:
        if _pin_argument(argument):
            use = PartUse(instance, kind, title, terminal)
            yield _reference(argument[:100], _pin_value(argument, definitions), operation,
                             f"{operation} · {terminal}", line, configured=True, part=use)


def _constructor_signals(kind, args):
    count = len(args)
    if kind == "DHT" and count in (2, 3):
        if args[1] in {"DHT11", "11"}:
            return "DHT11", "DHT11 sensor", (("DATA", args[0]),)
        if args[1] in {"DHT22", "22", "AM2302"}:
            return "DHT22", "DHT22 sensor", (("DATA", args[0]),)
        return "chip-dht", "DHT sensor", (("DATA", args[0]),)
    if kind == "LiquidCrystal" and count in (6, 7, 10, 11):
        roles = ("RS", "RW", "E") if count in (7, 11) else ("RS", "E")
        roles += tuple(f"D{pin}" for pin in range(4 if count in (6, 7) else 0, 8))
        return "wokwi-lcd1602", "Parallel LCD", tuple(zip(roles, args))
    if kind == "Adafruit_NeoPixel" and count in (2, 3):
        return "wokwi-neopixel", "NeoPixel data", (("DIN", args[1]),)
    if kind == "OneWire" and count == 1:
        return "chip-onewire", "OneWire bus", (("DQ", args[0]),)
    if kind == "SoftwareSerial" and count in (2, 3):
        return "chip-uart", "Software serial", (("RX", args[0]), ("TX", args[1]))
    if kind == "Stepper" and count in (3, 5):
        return "chip-stepper-driver", "Stepper driver", tuple((f"IN{i}", value) for i, value in enumerate(args[1:], 1))
    if kind == "MFRC522" and count == 2:
        return "chip-mfrc522", "MFRC522 module", (("SS", args[0]), ("RST", args[1]))
    if kind == "Adafruit_SSD1306" and count in (4, 5, 6) and args[2].startswith("&"):
        return "chip-ssd1306", "SSD1306 display", (("RST", args[3]),)
    return None


def _method_signals(kind, method, args):
    count = len(args)
    if kind == "Servo" and method == "attach" and count in (1, 3):
        return "wokwi-servo", "Servo signal", (("PWM", args[0]),)
    if kind == "Adafruit_NeoPixel" and method == "setPin" and count == 1:
        return "wokwi-neopixel", "NeoPixel data", (("DIN", args[0]),)
    if kind == "TwoWire":
        if (method == "setPins" and count == 2) or (method == "begin" and count in (2, 3)):
            return "chip-i2c", "I²C bus", (("SDA", args[0]), ("SCL", args[1]))
        if method == "begin" and count == 4:
            return "chip-i2c", "I²C bus", (("SDA", args[1]), ("SCL", args[2]))
    if kind == "SPIClass" and method == "begin" and count in (3, 4):
        return "chip-spi", "SPI bus", tuple(zip(("SCK", "MISO", "MOSI", "SS"), args))
    if kind == "HardwareSerial" and method == "begin" and count >= 4:
        return "chip-uart", "Hardware serial", (("RX", args[2]), ("TX", args[3]))
    return None


def _cpp_pins(code, definitions, objects):
    breaks = [match.start() for match in re.finditer("\n", code)]
    for match in _GPIO_CALL.finditer(code):
        operation = match[1]
        args = _arguments(code, match.end() - 1)
        if not args:
            continue
        pin = args[0]
        if operation == "attachInterrupt":
            explicit_pin = _INTERRUPT_PIN.fullmatch(pin)
            if not explicit_pin or len(args) != 3:
                continue
            pin = explicit_pin[1]
        if not _pin_argument(pin):
            continue
        if operation in {"pinMode", "gpio_set_direction"} and len(args) != 2:
            continue
        detail = f"{operation} · {args[1]}" if len(args) > 1 and re.fullmatch("[A-Z][A-Z0-9_]*", args[1]) else operation
        yield _reference(pin[:100], _pin_value(pin, definitions), operation, detail,
                         bisect_right(breaks, match.start()) + 1, configured=operation in _PIN_CONFIG_CALLS)

    for match in _DECLARATION.finditer(code):
        kind, instance, form = match.groups()
        if form not in "({":
            continue
        component = _constructor_signals(kind, _arguments(code, match.end() - 1))
        if component:
            yield from _signal_references(kind, instance, *component, definitions,
                                          bisect_right(breaks, match.start()) + 1)

    for match in _RGB_CALL.finditer(code):
        args = _arguments(code, match.end() - 1)
        if len(args) == 4:
            yield from _signal_references(match[1], match[1], "wokwi-neopixel", "NeoPixel data",
                                          (("DIN", args[0]),), definitions, bisect_right(breaks, match.start()) + 1)

    builtins = {"Wire": "TwoWire", "Wire1": "TwoWire", "Wire2": "TwoWire",
                "SPI": "SPIClass", **{f"Serial{i}": "HardwareSerial" for i in range(1, 4)}}
    for match in _METHOD_CALL.finditer(code):
        instance, method = match.groups()
        types = objects.get(instance)
        kind = next(iter(types)) if types and len(types) == 1 else builtins.get(instance) if not types else None
        if kind:
            component = _method_signals(kind, method, _arguments(code, match.end() - 1))
            if component:
                yield from _signal_references(f"{kind}.{method}", instance, *component, definitions,
                                              bisect_right(breaks, match.start()) + 1)


def _attribute_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return f"{node.value.id}.{node.attr}"
    return ""


def _python_pins(text):
    try:
        nodes = list(ast.walk(ast.parse(text)))
    except (SyntaxError, RecursionError):
        return
    definitions = defaultdict(set)
    for node in nodes:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    is_number = isinstance(node.value, ast.Constant) and type(node.value.value) is int
                    definitions[target.id].add(node.value.value if is_number else None)

    # neopixel.NeoPixel(Pin(48), 1): that Pin is a NeoPixel's data line.
    neopixel_pins = {id(node.args[0]): node for node in nodes
                     if isinstance(node, ast.Call) and _attribute_name(node.func) in {"NeoPixel", "neopixel.NeoPixel"}
                     and node.args}
    for node in nodes:
        if not isinstance(node, ast.Call) or _attribute_name(node.func) not in {"Pin", "machine.Pin"}:
            continue
        arguments = {item.arg: item.value for item in node.keywords}
        pin = node.args[0] if node.args else arguments.get("id")
        if pin is None:
            continue
        if isinstance(pin, ast.Constant) and type(pin.value) is int:
            argument, value = str(pin.value), pin.value
        elif isinstance(pin, ast.Name):
            argument, value = pin.id, _pin_value(pin.id, definitions)
        else:
            argument, value = "Pin expression", None
        mode = _attribute_name(node.args[1] if len(node.args) > 1 else arguments.get("mode"))
        if id(node) in neopixel_pins:
            use = PartUse("NeoPixel", "wokwi-neopixel", "NeoPixel data", "DIN")
            yield _reference(argument, value, "NeoPixel", "NeoPixel · DIN", node.lineno, configured=True, part=use)
            continue
        yield _reference(argument, value, "Pin", f"Pin · {mode}" if mode else "Pin", node.lineno, configured=True)


def gpio_references(text, filename):
    if len(text.encode("utf-8")) > MAX_SOURCE_BYTES:
        return ()
    suffix = Path(filename).suffix.lower()
    if suffix in CPP_EXTENSIONS:
        code = cpp_code(text)
        return tuple(sorted(_cpp_pins(code, *_cpp_symbols(code)), key=lambda ref: ref.line))
    if suffix in {".py", ".txt"}:
        return tuple(sorted(_python_pins(text), key=lambda ref: ref.line))
    return ()


def _cpp_tag_lines(source, code):
    breaks = [match.start() for match in re.finditer("\\n", source)]
    for match in _CPP_ANNOTATION.finditer(source):
        line = bisect_right(breaks, match.start())
        start = breaks[line - 1] + 1 if line else 0
        declaration = _CPP_PIN_DECLARATION.fullmatch(code[start:match.start()])
        if declaration:
            yield declaration["macro"] or declaration["constant"], declaration["pin"], match[1], line + 1


def _python_tag_lines(source):
    lines = source.splitlines()
    try:
        for token in tokenize.generate_tokens(StringIO(source).readline):
            comment = token.string[1:].strip()
            if token.type != tokenize.COMMENT or not comment.lower().startswith("<start-"):
                continue
            line, column = token.start
            declaration = _PY_PIN_DECLARATION.fullmatch(lines[line - 1][:column])
            if declaration:
                yield *declaration.groups(), comment, line
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return


def _tagged_references(path, lines, definitions, issues):
    for name, pin, text, line in lines:
        try:
            tag = parse_pin_comment(text, name)
        except ValueError as error:
            issues.append(PinIssue(path, line, str(error)))
            continue
        value = _pin_value(pin, definitions)
        use = PartUse(tag.instance, tag.kind, tag.label, tag.terminal, tag.group, tag.ground, tag.resistance)
        detail = f"{name} · {tag.label} · {tag.mode.replace('_', ' ')}"
        record = _reference(pin, value, "Pin comment", detail, line, configured=True, part=use)
        yield replace(record, path=path, declaration=name)


def analyze_project_gpio(snapshots, *, cpp_cache=None):
    bounded = {path: text for path, text in snapshots.items()
               if (len(text) if text.isascii() else len(text.encode("utf-8"))) <= MAX_SOURCE_BYTES}
    previous = cpp_cache if cpp_cache is not None else {}
    cpp = {}
    for path, text in bounded.items():
        if path.suffix.lower() in CPP_EXTENSIONS:
            cached = previous.get(path)
            if cached is not None and cached.text == text:
                cpp[path] = cached
            else:
                code = cpp_code(text)
                cpp[path] = _CppSource(text, code, _cpp_symbols(code), tuple(_project_includes(path, text, code)))
    # A changed header can alter pins in any source that includes it. Even
    # independent sources may resolve an extern through the project fallback.
    same_context = cpp.keys() == previous.keys() and all(
        source.symbols == previous[path].symbols and source.includes == previous[path].includes
        for path, source in cpp.items()
    )
    includes = {path: tuple(target for target in source.includes if target in cpp) for path, source in cpp.items()}
    project_definitions, project_objects = _merge_cpp_symbols(source.symbols for source in cpp.values())
    ino_files = tuple(path for path in cpp if path.suffix.lower() == ".ino")
    refs, issues = [], []
    for path, text in bounded.items():
        tags = ()
        file_issues = []
        if path in cpp:
            source = cpp[path]
            if same_context and source is previous[path]:
                refs.extend(source.references)
                issues.extend(source.issues)
                continue
            # Arduino builds its .ino tabs together. Each C/C++ file also
            # sees its own includes, with unique project declarations as a
            # fallback for definitions provided through extern.
            visible = _included_sources(ino_files if path in ino_files else (path,), includes)
            file_definitions, file_objects = _merge_cpp_symbols(cpp[other].symbols for other in visible)
            definitions = ChainMap(file_definitions, project_definitions)
            objects = ChainMap(file_objects, project_objects)
            records = _cpp_pins(source.code, definitions, objects)
            if "<start-" in text.casefold():
                tags = _tagged_references(path, _cpp_tag_lines(text, source.code), definitions, file_issues)
        elif path.suffix.lower() == ".py":
            records = _python_pins(text)
            if "<start-" in text.casefold():
                tags = _tagged_references(path, _python_tag_lines(text), {}, file_issues)
        else:
            continue
        file_refs = tuple(sorted((*tags, *(replace(ref, path=path) for ref in records)), key=lambda ref: ref.line))
        refs.extend(file_refs)
        issues.extend(file_issues)
        if path in cpp:
            cpp[path] = replace(cpp[path], references=file_refs, issues=tuple(file_issues))
    if cpp_cache is not None:
        cpp_cache.clear()
        cpp_cache.update(cpp)
    tagged = [ref for ref in refs if ref.declaration]
    tagged_names = {ref.declaration for ref in tagged} | {ref.argument for ref in tagged}
    tagged_aliases = {ref.pin_alias for ref in tagged if ref.pin_alias}
    tagged_numbers = {ref.number for ref in tagged if ref.number is not None}
    # A matching name in an unrelated source can refer to a different pin.
    def already_tagged(ref):
        if ref.number is not None:
            return ref.number in tagged_numbers
        return ref.argument in tagged_names or ref.pin_alias in tagged_aliases

    return WiringAnalysis(tuple(
        replace(ref, part=None) if ref.part and not ref.declaration and already_tagged(ref) else ref for ref in refs
    ), tuple(issues))
