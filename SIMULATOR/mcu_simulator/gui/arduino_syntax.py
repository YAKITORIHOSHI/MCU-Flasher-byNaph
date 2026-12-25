"""Arduino/C++ words and colors for the Sketch editor, and the highlighter of its plain text field."""

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QColor, QSyntaxHighlighter

# The Arduino IDE's colors, documented in src/editor/ARDUINO_PALETTE.md. The light ones are darker here, because
# they stand on a grey page and not on a white one.
_LIGHT = dict(text="#24292b", comment="#515b5d", type="#00565a", function="#8f3600",
              literal="#00494b", control="#465700", directive="#5e4c3c")
_DARK = dict(text="#dae3e3", comment="#959fa0", type="#22b0b5", function="#f39c12",
             literal="#7fcbcd", control="#c688c1", directive="#65a2d8")
INKS = {True: _LIGHT, False: _DARK}  # by whether the theme is light

WORDS = {
    **dict.fromkeys("if else for while do switch case default break continue return goto try catch throw".split(),
                    "control"),
    **dict.fromkeys(("alignas alignof asm auto bool char char8_t char16_t char32_t class const "
                     "consteval constexpr constinit decltype delete double enum explicit extern float "
                     "friend inline int long mutable namespace new noexcept operator private protected "
                     "public register short signed sizeof static struct template this typedef typename "
                     "union unsigned using virtual void volatile wchar_t "
                     "byte word boolean String Servo HardwareSerial Stream Print IPAddress size_t ptrdiff_t "
                     "int8_t int16_t int32_t int64_t uint8_t uint16_t uint32_t uint64_t").split(), "type"),
    **dict.fromkeys("true false nullptr NULL EOF".split(), "literal"),
}

# shortcut: matches per line without backslash-newline splicing, extend block state if needed.
_TOKENS = QRegularExpression(r"""
    (?<comment> //.* | /\*.*?(?: \*/ | $) )
  | (?<directive> ^\h*\#\h*(?: include(?:_next)?\b(?:\h*(?<header><[^>]*>))? | [A-Za-z_]\w* ) )
  | (?<raw> (?:u8|[uUL])? R" (?<delimiter>[^()\s\\]{0,16}) \( .*?(?: \)\k<delimiter>" | $ ) )
  | (?:u8|[uUL])? (?: "(?:\\.|[^"\\])*"? | '(?:\\.|[^'\\])*'? )
  | (?: [0-9] | \.[0-9] ) (?: [eEpP][+-] | [A-Za-z_0-9.] | '[A-Za-z_0-9] )*
  | (?<word> [\p{L}_]\w* ) (?<call> (?=\h*\() )?
""", QRegularExpression.PatternOption.ExtendedPatternSyntaxOption
    | QRegularExpression.PatternOption.UseUnicodePropertiesOption)


class ArduinoSyntax(QSyntaxHighlighter):
    def __init__(self, document, *, light: bool):
        super().__init__(document)
        self._terminators = ["*/"]
        self.set_theme(light=light)

    def set_theme(self, *, light: bool) -> None:
        self._inks = {role: QColor(color) for role, color in INKS[light].items()}
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        inks = self._inks
        length = self.currentBlock().length() - 1
        self.setFormat(0, length, inks["text"])
        self.setCurrentBlockState(0)
        offset = 0
        previous = self.previousBlockState()
        if previous > 0:
            terminator = self._terminators[previous - 1]
            end = text.find(terminator)
            # Qt counts UTF-16 code units, including any emoji in comments or strings.
            offset = length if end < 0 else len(text[:end + len(terminator)].encode("utf-16-le")) // 2
            self.setFormat(0, offset, inks["comment" if previous == 1 else "literal"])
            if end < 0:
                self.setCurrentBlockState(previous)
                return

        matches = _TOKENS.globalMatch(text, offset)
        while matches.hasNext():
            match = matches.next()
            token = match.captured()
            if match.capturedStart("comment") >= 0:
                role = "comment"
                if token.startswith("/*") and not token.endswith("*/", 2):
                    self.setCurrentBlockState(1)
            elif match.capturedStart("directive") >= 0:
                self.setFormat(match.capturedStart(), match.capturedLength(), inks["directive"])
                if match.capturedStart("header") >= 0:
                    self.setFormat(match.capturedStart("header"), match.capturedLength("header"), inks["literal"])
                continue
            elif match.capturedStart("word") >= 0:
                role = WORDS.get(token)
                if role is None and match.capturedStart("call") >= 0:
                    role = "function"
                if role is None and len(token) > 1 and token.isupper():
                    role = "literal"
                if role is None:
                    continue
            else:
                role = "literal"
                if match.capturedStart("raw") >= 0:
                    terminator = ')' + match.captured("delimiter") + '"'
                    if not token.endswith(terminator):
                        if terminator not in self._terminators:
                            self._terminators.append(terminator)
                        self.setCurrentBlockState(self._terminators.index(terminator) + 1)
            self.setFormat(match.capturedStart(), match.capturedLength(), inks[role])
