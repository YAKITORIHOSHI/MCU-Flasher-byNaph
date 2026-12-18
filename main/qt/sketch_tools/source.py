"""Read literal HTML from a sketch snapshot without running its firmware."""
from __future__ import annotations

import ast
from bisect import bisect_right
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
import re
import tokenize


MAX_SOURCE_BYTES = 512 * 1024
CPP_EXTENSIONS = {".ino", ".h", ".hpp", ".c", ".cc", ".cpp", ".cxx", ".s"}
SOURCE_EXTENSIONS = CPP_EXTENSIONS | {".py", ".txt"}
# A Web Bundle's pages and the stylesheets and scripts they link: data/index.html, style.css and app.js.
WEB_PAGE_EXTENSIONS = {".html", ".css", ".js"}
MAX_PROJECT_FILES = 64
MAX_PROJECT_BYTES = 4 * 1024 * 1024

_TOKEN = re.compile(
    r'(?P<comment>//[^\n]*|/\*.*?(?:\*/|\Z))'
    r'|(?<!\w)(?:u8|u|U|L)?R"(?P<delimiter>[^\s()\\"]{0,16})'
    r'\((?P<raw>.*?)\)(?P=delimiter)"'
    r'|(?<!\w)(?:u8|u|U|L)?"(?P<string>(?:[^"\\\r\n]|\\(?:\r?\n|.))*)"'
    r"|(?<!\w)'(?:[^'\\\r\n]|\\.)+'",
    re.DOTALL,
)
_MASK_RUN = re.compile(r"[^\r\n]+")
_TAGS = (r"html|head|body|main|section|article|nav|header|footer|div|span|"
         r"h[1-6]|p|button|input|select|option|label|textarea|form|table|ul|ol|li|a|img|svg|"
         r"details|summary|dialog|canvas|video|audio|br|hr|pre|script|style|template|link|meta|"
         r"b|i|em|strong|code|small|picture|source|figure|figcaption|fieldset|legend|progress|meter|output")
_HTML = re.compile(rf"<\s*(?:!doctype\s+html\b|(?:{_TAGS})(?=[\s/>]))", re.IGNORECASE)
_DOCUMENT = re.compile(r"<\s*(?:!doctype\s+html\b|(?:html|head|body)(?=[\s/>]))", re.IGNORECASE)
_OPEN = re.compile(rf"<\s*({_TAGS})(?=[\s/>])", re.IGNORECASE)
_CLOSE = re.compile(rf"</\s*({_TAGS})\s*>", re.IGNORECASE)
_HTML_PREFIX = re.compile(r"(?:\s*<!--.*?-->)*\s*", re.DOTALL)
_ASSIGNMENT = re.compile(r"\b([A-Za-z_]\w*)\s*(?:\[[^\]\n]*\]\s*)?(?:PROGMEM\s*)?=\s*\Z")
_PY_ASSIGNMENT = re.compile(r"\s*([A-Za-z_]\w*)\s*(?::[^=]+)?=\s*\Z")
_ESCAPE = re.compile(r"\\(\r?\n|x[0-9a-fA-F]+|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|[0-7]{1,3}|.)", re.DOTALL)
_ESCAPED = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


@dataclass(frozen=True)
class HtmlPage:
    title: str
    line: int
    markup: str


def _is_page(markup: str) -> bool:
    """A document, or an element closed by its own end tag. Usage text such as
    "ERR usage: RGB <r> <g> <b>" names a tag but closes none."""
    if _DOCUMENT.search(markup):
        return True
    closed = {name.lower() for name in _CLOSE.findall(markup)}
    return any(name.lower() in closed for name in _OPEN.findall(markup))


def _read_source(path: Path) -> str:
    with path.open("rb") as stream:
        data = stream.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError("The source file exceeds 512 KiB.")
    return data.decode("utf-8-sig", errors="replace")


def scan_project(directory: Path, buffers: dict[str, str], preferred: str):
    """Read one bounded set of root sources, preferring current editor buffers."""
    from main.core.constants import is_application_codebase_dir
    from main.core.file_utils import get_project_root_source_files

    if is_application_codebase_dir(directory):
        return {}, ""
    from main.core.file_utils import WEB_FOLDER
    web = directory / WEB_FOLDER
    # .html, .css and .js count only in the Web Bundle's data/.
    paths = [path for path in get_project_root_source_files(directory, SOURCE_EXTENSIONS | WEB_PAGE_EXTENSIONS)
             if not path.name.startswith(".") and (path.suffix.lower() not in WEB_PAGE_EXTENSIONS or path.parent == web)]
    priority = {directory / name: index for index, name in enumerate((directory.name + ".ino", "main.ino", "main.py"))}
    paths.sort(key=lambda path: (priority.get(path, 3), path.name.casefold()))
    buffered = {Path(path): text for path, text in buffers.items()}
    # The editor keys its buffers by resolved path. Keep the workspace's path
    # spelling for page labels and editor navigation, including directory aliases.
    resolved_root = directory.resolve() if buffered else directory
    read_order = paths
    if preferred:
        preferred_path = Path(preferred)
        read_order = sorted(paths, key=lambda path: path != preferred_path)
    snapshots: dict[Path, str] = {}
    size = 0
    skipped = len(paths) > MAX_PROJECT_FILES
    for path in read_order[:MAX_PROJECT_FILES]:
        try:
            text = buffered.get(path, buffered.get(resolved_root / path.relative_to(directory)))
            if text is None:
                text = _read_source(path)
            if len(text) > MAX_SOURCE_BYTES:
                skipped = True
                continue
            length = len(text) if text.isascii() else len(text.encode("utf-8"))
        except (ValueError, OSError):
            skipped = True
            continue
        if length > MAX_SOURCE_BYTES or size + length > MAX_PROJECT_BYTES:
            skipped = True
            continue
        size += length
        snapshots[path] = text
    # Keep display order independent of scan priority.
    ordered = {path: snapshots[path] for path in paths if path in snapshots}
    return ordered, "Some source files were too large or could not be read." if skipped else ""


def _string_bytes(text: str) -> bytes:
    parts = []
    end = 0
    for match in _ESCAPE.finditer(text):
        parts.append(text[end:match.start()].encode("utf-8"))
        end = match.end()
        escape = match[1]
        if escape in {"\n", "\r\n"}:
            continue
        if escape[0] == "x" and len(escape) > 1:
            # An ordinary C++ string stores a byte for a numeric escape.
            digits = escape[1:]
            parts.append(bytes((int(digits[-2:], 16),)))
        elif escape[0] in "01234567":
            parts.append(bytes((int(escape, 8) & 0xff,)))
        elif escape[0] in "uU" and len(escape) > 1:
            code = int(escape[1:], 16)
            if code > 0x10ffff or 0xd800 <= code <= 0xdfff:
                code = 0xfffd
            parts.append(chr(code).encode("utf-8"))
        else:
            parts.append(_ESCAPED.get(escape, escape).encode("utf-8"))
    parts.append(text[end:].encode("utf-8"))
    return b"".join(parts)


def _python_markup(node):
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return value if isinstance(value, str) else ""
    parts = []
    for component in node.values:
        if isinstance(component, ast.Constant):
            parts.append(component.value)
        else:
            expression = ast.unparse(component.value)
            conversion = f"!{chr(component.conversion)}" if component.conversion != -1 else ""
            spec = f":{_python_markup(component.format_spec)}" if component.format_spec else ""
            parts.append("{" + expression + conversion + spec + "}")
    return "".join(parts)


def _completed_python_strings(text):
    """Keep completed strings available while an editor buffer is incomplete."""
    try:
        for token in tokenize.generate_tokens(StringIO(text).readline):
            if token.type != tokenize.STRING:
                continue
            try:
                node = ast.parse(token.string, mode="eval").body
            except SyntaxError:
                continue
            if isinstance(node, (ast.Constant, ast.JoinedStr)):
                name = _PY_ASSIGNMENT.fullmatch(token.line[:token.start[1]])
                yield node, name[1] if name else "HTML", token.start
    except (SyntaxError, tokenize.TokenError):
        pass


def _python_strings(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, RecursionError):
        yield from _completed_python_strings(text)
        return

    pending = [(tree, "HTML")]
    while pending:
        node, name = pending.pop()
        if isinstance(node, (ast.Constant, ast.JoinedStr)):
            yield node, name, (node.lineno, node.col_offset)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            pending.append((node.value, target.id if isinstance(target, ast.Name) else "HTML"))
        else:
            pending.extend((child, "HTML") for child in ast.iter_child_nodes(node))


def _python_pages(text):
    pages = []
    for node, name, position in _python_strings(text):
        try:
            markup = _python_markup(node)
        except RecursionError:
            continue
        if _is_page(markup):
            markup = markup.encode("utf-8", errors="replace").decode("utf-8")
            pages.append((position, HtmlPage(name, position[0], markup)))
    return [page for _, page in sorted(pages, key=lambda entry: entry[0])]


def cpp_code(text):
    """Mask comments and literals while preserving source positions."""
    return _TOKEN.sub(lambda match: _MASK_RUN.sub(lambda run: " " * len(run[0]), match[0]), text)


def _cpp_pages(text):
    breaks = None
    pages = []
    parts = []
    start = end = 0

    def finish_literal_group():
        nonlocal breaks
        if not parts:
            return
        markup = b"".join(parts).decode("utf-8", errors="replace")
        parts.clear()
        if _is_page(markup):
            if breaks is None:
                breaks = [match.start() for match in re.finditer("\n", text)]
            line = bisect_right(breaks, start) + 1
            name = _ASSIGNMENT.search(text[max(0, start - 256):start])
            pages.append(HtmlPage(name[1] if name else "HTML", line, markup))

    for token in _TOKEN.finditer(text):
        if text[end:token.start()].strip():
            finish_literal_group()
        end = token.end()
        if token["comment"] is not None:
            continue
        raw, ordinary = token["raw"], token["string"]
        if raw is None and ordinary is None:
            finish_literal_group()
            continue
        if not parts:
            start = token.start()
        parts.append(raw.encode("utf-8") if raw is not None else _string_bytes(ordinary))
    finish_literal_group()
    return pages


def extract_pages(text: str, filename: str) -> list[HtmlPage]:
    if len(text.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError("The source file exceeds 512 KiB.")
    suffix = Path(filename).suffix.lower()
    if suffix == ".html":
        return [HtmlPage(filename, 1, text)] if text.strip() else []
    if suffix == ".txt" and _HTML.match(text, _HTML_PREFIX.match(text).end()):
        return [HtmlPage(filename, 1, text)] if text.strip() else []
    if suffix == ".py":
        return _python_pages(text)
    if suffix == ".txt":
        return _python_pages(text) or _cpp_pages(text)
    return _cpp_pages(text) if suffix in CPP_EXTENSIONS else []


_LINK = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_STYLESHEET = re.compile(r"\brel\s*=\s*[\"']?stylesheet\b", re.IGNORECASE)
_HREF = re.compile(r"\bhref\s*=\s*([\"'])(.*?)\1", re.IGNORECASE | re.DOTALL)
_SCRIPT_FILE = re.compile(r"<script\b([^>]*?)\s+src\s*=\s*([\"'])(.*?)\2([^>]*)>\s*</script\s*>",
                          re.IGNORECASE | re.DOTALL)
_SCRIPT_END = re.compile(r"</(script)", re.IGNORECASE)
_DEFER = re.compile(r"\bdefer\b", re.IGNORECASE)
_BODY_END = re.compile(r"</body\s*>", re.IGNORECASE)


def bundle_page(page: HtmlPage, path: Path, sources: dict[Path, str]) -> HtmlPage:
    """A Web Bundle page with the stylesheets and scripts it links from its own folder put inline:
    Preview loads no files. Other links stay as written and load nothing there."""
    deferred = []

    def text(url):
        name = re.sub(r"^\.?/", "", url.split("#")[0].split("?")[0].strip())
        return None if not name or "/" in name or "\\" in name else sources.get(path.parent / name)

    def style(match):
        href = _HREF.search(match.group(0))
        css = text(href.group(2)) if href and _STYLESHEET.search(match.group(0)) else None
        return match.group(0) if css is None else "<style>" + css + "</style>"

    def script(match):
        code = text(match.group(3))
        if code is None:
            return match.group(0)
        attributes = match.group(1) + match.group(4)
        # "</script" would end the inline script; "<\/script" means the same in JavaScript.
        inline = "<script" + attributes + ">" + _SCRIPT_END.sub(r"<\\/\1", code) + "</script>"
        if _DEFER.search(attributes):
            deferred.append(inline)  # Inline scripts ignore defer: it runs where the page ends instead.
            return ""
        return inline

    markup = _SCRIPT_FILE.sub(script, _LINK.sub(style, page.markup))
    if deferred:
        ends = list(_BODY_END.finditer(markup))
        at = ends[-1].start() if ends else len(markup)
        markup = markup[:at] + "".join(deferred) + markup[at:]
    return page if markup == page.markup else HtmlPage(page.title, page.line, markup)
