//! Source code on screen: colors, line numbers, find and the editing keys. The sample viewer only
//! reads it; the code editor writes into it.
use super::{Palette, Tone, action_row, button};
use eframe::egui::{
    self, Color32, RichText, TextBuffer,
    text::{CCursor, CCursorRange, LayoutJob},
};
use serde::Deserialize;
use std::ops::Range;
use std::sync::Arc;

/// Which rules color a file, chosen by its extension.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub(super) enum Language {
    #[default]
    Plain,
    Cpp,
    Python,
    Assembly,
    JavaScript,
    Html,
    Css,
    Json,
    Markdown,
}

impl Language {
    pub fn of(name: &str) -> Self {
        let extension = name.rsplit_once('.').map_or("", |(_, extension)| extension);
        match extension.to_ascii_lowercase().as_str() {
            "ino" | "c" | "cpp" | "h" | "hpp" => Self::Cpp,
            "py" => Self::Python,
            "s" | "asm" => Self::Assembly,
            "js" => Self::JavaScript,
            "html" | "htm" | "svg" | "xml" => Self::Html,
            "css" => Self::Css,
            "json" => Self::Json,
            "md" => Self::Markdown,
            _ => Self::Plain,
        }
    }
}

/// The main editor's Arduino palette (`arduinoLight` and `arduinoDark` in src/editor/index.html).
struct Inks {
    plain: Color32,
    comment: Color32,
    kind: Color32,
    function: Color32,
    literal: Color32,
    control: Color32,
    directive: Color32,
}

impl Inks {
    fn new(palette: Palette) -> Self {
        let rgb = Color32::from_rgb;
        if palette.dark {
            Self {
                plain: palette.ink,
                comment: rgb(0x95, 0x9f, 0xa0),
                kind: rgb(0x22, 0xb0, 0xb5),
                function: rgb(0xf3, 0x9c, 0x12),
                literal: rgb(0x7f, 0xcb, 0xcd),
                control: rgb(0xc6, 0x88, 0xc1),
                directive: rgb(0x65, 0xa2, 0xd8),
            }
        } else {
            Self {
                plain: palette.ink,
                comment: rgb(0x60, 0x6d, 0x6f),
                kind: rgb(0x00, 0x76, 0x7b),
                function: rgb(0xb7, 0x47, 0x00),
                literal: rgb(0x00, 0x5c, 0x5f),
                control: rgb(0x5d, 0x73, 0x00),
                directive: rgb(0x7b, 0x66, 0x54),
            }
        }
    }
}

const C_CONTROL: &[&str] = &[
    "if", "else", "for", "while", "do", "switch", "case", "default", "break", "continue", "return",
    "goto", "try", "catch", "throw",
];
const C_KINDS: &[&str] = &[
    "void",
    "int",
    "char",
    "bool",
    "float",
    "double",
    "long",
    "short",
    "signed",
    "unsigned",
    "auto",
    "const",
    "constexpr",
    "static",
    "volatile",
    "extern",
    "inline",
    "register",
    "struct",
    "class",
    "enum",
    "union",
    "typedef",
    "typename",
    "template",
    "namespace",
    "using",
    "public",
    "private",
    "protected",
    "virtual",
    "override",
    "final",
    "friend",
    "operator",
    "explicit",
    "mutable",
    "new",
    "delete",
    "this",
    "sizeof",
    "static_cast",
    "reinterpret_cast",
    "const_cast",
    "dynamic_cast",
    "noexcept",
    "decltype",
    "asm",
    "String",
    "byte",
    "word",
    "boolean",
];
const JS_CONTROL: &[&str] = &[
    "if", "else", "for", "while", "do", "switch", "case", "default", "break", "continue", "return",
    "try", "catch", "finally", "throw", "await", "async", "yield", "of", "in",
];
const JS_KINDS: &[&str] = &[
    "const",
    "let",
    "var",
    "function",
    "class",
    "extends",
    "new",
    "delete",
    "typeof",
    "instanceof",
    "this",
    "super",
    "void",
    "import",
    "export",
    "from",
    "as",
    "static",
    "get",
    "set",
];
const PYTHON_CONTROL: &[&str] = &[
    "if", "elif", "else", "for", "while", "break", "continue", "return", "try", "except",
    "finally", "raise", "with", "yield", "pass", "assert", "async", "await", "import", "from",
    "as", "del", "match", "case",
];
const PYTHON_KINDS: &[&str] = &[
    "def", "class", "lambda", "global", "nonlocal", "in", "is", "not", "and", "or", "self",
];
const LITERALS: &[&str] = &[
    "true",
    "false",
    "nullptr",
    "null",
    "undefined",
    "NaN",
    "True",
    "False",
    "None",
];

/// How far a string that opens `rest` reaches: its quote, or the end of its line. A JavaScript
/// template may hold several lines.
fn quoted(rest: &str) -> usize {
    let bytes = rest.as_bytes();
    let mut index = 1;
    while index < bytes.len() {
        match bytes[index] {
            b'\\' => index += 2,
            b'\n' if bytes[0] != b'`' => return index,
            byte if byte == bytes[0] => return index + 1,
            _ => index += 1,
        }
    }
    bytes.len()
}

/// Where `end` closes what starts at the beginning of `rest`, searched after its first `skip` bytes.
fn through(rest: &str, skip: usize, end: &str) -> usize {
    rest[skip..]
        .find(end)
        .map_or(rest.len(), |found| skip + found + end.len())
}

type Add<'a> = dyn FnMut(&str, Color32) + 'a;

/// Hand every piece of `source` to `add` with its color, in order.
fn scan(source: &str, language: Language, inks: &Inks, add: &mut Add<'_>) {
    use Language::*;
    match language {
        Plain => return add(source, inks.plain),
        Markdown => return scan_markdown(source, inks, add),
        Html => return scan_html(source, inks, add),
        _ => (),
    }
    let (control, kinds): (&[&str], &[&str]) = match language {
        Cpp => (C_CONTROL, C_KINDS),
        JavaScript => (JS_CONTROL, JS_KINDS),
        Python => (PYTHON_CONTROL, PYTHON_KINDS),
        _ => (&[], &[]),
    };
    let bytes = source.as_bytes();
    let mut index = 0;
    // Nothing but blanks since the line began; inside an #include; how many { are open.
    let (mut fresh, mut include, mut depth) = (true, false, 0_usize);
    while index < bytes.len() {
        let rest = &source[index..];
        let first = bytes[index];
        let mut length;
        let mut color = inks.plain;
        if rest.starts_with("/*") && language != Python && language != Json {
            length = through(rest, 2, "*/");
            color = inks.comment;
        } else if match language {
            Cpp | JavaScript => rest.starts_with("//"),
            Assembly => first == b';' || rest.starts_with("//"),
            Python => first == b'#',
            _ => false,
        } {
            length = rest.find('\n').unwrap_or(rest.len());
            color = inks.comment;
        } else if language == Python && (rest.starts_with("\"\"\"") || rest.starts_with("'''")) {
            length = through(rest, 3, &rest[..3]);
            color = inks.literal;
        } else if first == b'"' || first == b'\'' || (first == b'`' && language == JavaScript) {
            length = quoted(rest);
            color = if language == Json && rest[length..].trim_start().starts_with(':') {
                inks.kind
            } else {
                inks.literal
            };
        } else if first == b'#' && fresh && matches!(language, Cpp | Assembly) {
            let word = rest[1..].trim_start_matches([' ', '\t']);
            let name = word.len()
                - word
                    .trim_start_matches(|c: char| c.is_ascii_alphabetic())
                    .len();
            include = word.starts_with("include");
            length = rest.len() - word.len() + name;
            color = inks.directive;
        } else if first == b'<' && include {
            length = rest.find(['>', '\n']).map_or(rest.len(), |end| {
                end + usize::from(rest.as_bytes()[end] == b'>')
            });
            color = inks.literal;
        } else if first.is_ascii_digit() || (first == b'#' && language == Css) {
            let part = |c: char| !(c.is_ascii_alphanumeric() || c == '.' || c == '_' || c == '%');
            length = 1 + rest[1..].find(part).unwrap_or(rest.len() - 1);
            color = inks.literal;
        } else if first.is_ascii_alphabetic()
            || first == b'_'
            || (first == b'$' && language == JavaScript)
            || (matches!(first, b'.' | b'@') && matches!(language, Assembly | Css | Python))
            || (first == b'-' && language == Css)
        {
            let part = |c: char| {
                !(c.is_ascii_alphanumeric()
                    || c == '_'
                    || (c == '$' && language == JavaScript)
                    || (c == '-' && language == Css))
            };
            length = 1 + rest[1..].find(part).unwrap_or(rest.len() - 1);
            let word = &rest[..length];
            let next = rest[length..].trim_start_matches([' ', '\t']);
            let capitals = word.len() > 1
                && word.starts_with(|c: char| c.is_ascii_uppercase())
                && !word.contains(|c: char| c.is_ascii_lowercase());
            color = if language == Cpp && word.ends_with('R') && rest[length..].starts_with('"') {
                // R"name( … )name": a web page in a sketch, quotes and line breaks included.
                let open = rest[length..]
                    .find('(')
                    .map_or(rest.len(), |open| length + open);
                let close = format!("){}\"", rest.get(length + 1..open).unwrap_or(""));
                length = through(rest, open, &close);
                inks.literal
            } else if language == Assembly {
                let branch = ["br", "rjmp", "jmp", "ijmp", "rcall", "call", "icall", "ret"];
                let digits = word.strip_prefix(['r', 'R']).unwrap_or("");
                if first == b'.' {
                    inks.directive
                } else if fresh && next.starts_with(':') {
                    inks.function
                } else if fresh && branch.iter().any(|start| word.starts_with(start)) {
                    inks.control
                } else if fresh {
                    inks.kind
                } else if capitals || (!digits.is_empty() && digits.parse::<u8>().is_ok()) {
                    inks.literal
                } else {
                    inks.plain
                }
            } else if language == Css {
                if first == b'@' {
                    inks.directive
                } else if depth == 0 {
                    inks.function
                } else if next.starts_with(':') {
                    inks.kind
                } else {
                    inks.plain
                }
            } else if first == b'@' {
                inks.directive
            } else if first == b'.' {
                inks.plain
            } else if control.contains(&word) {
                inks.control
            } else if kinds.contains(&word) || (language == Cpp && word.ends_with("_t")) {
                inks.kind
            } else if LITERALS.contains(&word) {
                inks.literal
            } else if next.starts_with('(') {
                inks.function
            } else if capitals {
                inks.literal
            } else {
                inks.plain
            };
        } else {
            let character = rest.chars().next().unwrap_or_default();
            length = character.len_utf8().max(1);
            depth = match character {
                '{' => depth + 1,
                '}' => depth.saturating_sub(1),
                _ => depth,
            };
            if character.is_whitespace() {
                add(&rest[..length], color);
                index += length;
                if character == '\n' {
                    (fresh, include) = (true, false);
                }
                continue;
            }
        }
        fresh = false;
        add(&rest[..length], color);
        index += length;
    }
}

fn scan_html(source: &str, inks: &Inks, add: &mut Add<'_>) {
    let mut index = 0;
    while index < source.len() {
        let rest = &source[index..];
        if rest.starts_with("<!--") {
            let length = through(rest, 4, "-->");
            add(&rest[..length], inks.comment);
            index += length;
        } else if rest.starts_with('<')
            && rest[1..].starts_with(|c: char| c.is_ascii_alphabetic() || c == '/' || c == '!')
        {
            let name = rest
                .find(|c: char| c.is_whitespace() || c == '>')
                .unwrap_or(rest.len());
            let tag = rest[1..name].to_ascii_lowercase();
            add(&rest[..name], inks.kind);
            index += name;
            // Attributes and their quoted values, up to the tag's end.
            while let Some(first) = source[index..].chars().next() {
                let rest = &source[index..];
                let (length, color) = match first {
                    '>' => (1, inks.kind),
                    '"' | '\'' => (through(rest, 1, &rest[..1]), inks.literal),
                    _ => (
                        rest.find(['"', '\'', '>']).unwrap_or(rest.len()),
                        inks.function,
                    ),
                };
                add(&rest[..length], color);
                index += length;
                if first == '>' {
                    break;
                }
            }
            let inner = match tag.as_str() {
                "script" => Language::JavaScript,
                "style" => Language::Css,
                _ => continue,
            };
            let rest = &source[index..];
            let length = rest
                .to_ascii_lowercase()
                .find(&format!("</{tag}"))
                .unwrap_or(rest.len());
            scan(&rest[..length], inner, inks, add);
            index += length;
        } else {
            let first = rest.chars().next().map_or(1, char::len_utf8);
            let length = rest[first..]
                .find('<')
                .map_or(rest.len(), |next| first + next);
            add(&rest[..length], inks.plain);
            index += length;
        }
    }
}

fn scan_markdown(source: &str, inks: &Inks, add: &mut Add<'_>) {
    let mut fenced = false;
    for line in source.split_inclusive('\n') {
        let text = line.trim_start();
        let fence = text.starts_with("```");
        if fence || fenced {
            add(line, inks.literal);
            fenced ^= fence;
        } else if text.starts_with('#') {
            add(line, inks.function);
        } else if text.starts_with('>') {
            add(line, inks.comment);
        } else {
            for (part, piece) in line.split_inclusive('`').enumerate() {
                add(
                    piece,
                    if part % 2 == 1 {
                        inks.literal
                    } else {
                        inks.plain
                    },
                );
            }
        }
    }
}

pub(super) fn code_layout(source: &str, palette: Palette, language: Language) -> LayoutJob {
    let mut job = LayoutJob::default();
    scan(source, language, &Inks::new(palette), &mut |text, color| {
        // Adjacent pieces with the same ink share one section; whitespace and
        // punctuation must not cost a layout allocation for every character.
        if let Some(last) = job.sections.last_mut()
            && last.format.color == color
        {
            job.text.push_str(text);
            last.byte_range.end = job.text.len();
        } else if !text.is_empty() {
            let format = egui::TextFormat {
                font_id: CODE_FONT,
                color,
                ..Default::default()
            };
            job.append(text, 0.0, format);
        }
    });
    job
}

const CODE_FONT: egui::FontId = egui::FontId::monospace(14.0);
/// Aa, Previous, Next and Copy code beside the find field.
const TOOLS_WIDTH: f32 = 342.0;

pub(super) fn field(text: &mut String) -> egui::TextEdit<'_> {
    egui::TextEdit::singleline(text)
        .margin(egui::vec2(6.0, 6.0))
        .char_limit(200)
}

fn byte_of(text: &str, index: usize) -> usize {
    text.char_indices()
        .nth(index)
        .map_or(text.len(), |(byte, _)| byte)
}

/// The indent a file already uses: its first indented line's, else the main editor's 2 or 4 spaces.
fn indent_unit(text: &str, language: Language) -> String {
    for line in text.lines() {
        let spaces = line.len() - line.trim_start_matches(' ').len();
        if line.starts_with('\t') {
            return "\t".into();
        } else if (2..=8).contains(&spaces)
            && spaces < line.len()
            && !line[spaces..].starts_with('*')
        {
            return " ".repeat(spaces);
        }
    }
    " ".repeat(if language == Language::Python { 4 } else { 2 })
}

/// The text the field edits. Enter keeps the line's indent, Tab types the file's own unit and a
/// closing brace steps back; egui's own field does none of it.
struct Buffer<'a> {
    text: &'a mut String,
    editable: bool,
    indent: &'a str,
    language: Language,
}

impl TextBuffer for Buffer<'_> {
    fn is_mutable(&self) -> bool {
        self.editable
    }

    fn as_str(&self) -> &str {
        self.text
    }

    fn insert_text(&mut self, text: &str, index: usize) -> usize {
        if self.editable {
            self.text.insert_text(text, index)
        } else {
            0
        }
    }

    fn delete_char_range(&mut self, range: Range<usize>) {
        if self.editable {
            self.text.delete_char_range(range);
        }
    }

    fn insert_text_at(&mut self, cursor: &mut CCursor, text: &str, _limit: usize) {
        let before = &self.text[..byte_of(self.text, cursor.index)];
        let line = &before[before.rfind('\n').map_or(0, |end| end + 1)..];
        let blank = &line[..line.len() - line.trim_start_matches([' ', '\t']).len()];
        let mut typed = text.to_owned();
        match text {
            "\n" => {
                typed.push_str(blank);
                let opens: &[char] = match self.language {
                    Language::Plain | Language::Markdown => &[],
                    Language::Python => &['{', '(', '[', ':'],
                    _ => &['{', '(', '['],
                };
                if line.trim_end().ends_with(opens) {
                    typed.push_str(self.indent);
                }
            }
            "\t" if self.indent != "\t" => {
                let unit = self.indent.len();
                typed = " ".repeat(unit - line.chars().count() % unit);
            }
            "}" if blank.len() == line.len() && blank.ends_with(self.indent) => {
                let back = cursor.index - self.indent.len();
                self.delete_char_range(back..cursor.index);
                cursor.index = back;
            }
            _ => (),
        }
        cursor.index += self.insert_text(&typed, cursor.index);
    }

    fn type_id(&self) -> std::any::TypeId {
        std::any::TypeId::of::<Buffer<'static>>()
    }
}

/// What an AI edit did to some lines, named as in Main's `build_ai_line_diff`.
#[derive(Clone, Copy, Debug, PartialEq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub(super) enum Kind {
    Added,
    Modified,
    Removed,
}

/// Lines of the text that an AI edit in review touched.
#[derive(Clone, Debug, Deserialize)]
pub(super) struct Mark {
    pub kind: Kind,
    /// Counted from 1. Removed lines are not in the text: they stood before `first`, or after it at the file's end.
    pub first: usize,
    pub last: usize,
    #[serde(default)]
    at_end: bool,
    /// The lines that were there before the edit, and how many more were left out.
    #[serde(default)]
    before: Vec<String>,
    #[serde(default)]
    more: usize,
    /// Which of the edit's changes this belongs to.
    #[serde(skip)]
    pub change: usize,
}

impl Mark {
    /// For removed lines: the row that follows them, and how many rows they take.
    fn gap(&self) -> Option<(usize, usize)> {
        (self.kind == Kind::Removed).then(|| {
            let row = if self.at_end {
                self.last
            } else {
                self.first - 1
            };
            (row, self.before.len() + usize::from(self.more > 0))
        })
    }
}

/// Move the marks with the text the user changed under them.
fn shift_marks(marks: &mut [Mark], old: &str, new: &str) {
    let (old, new): (Vec<_>, Vec<_>) = (old.split('\n').collect(), new.split('\n').collect());
    let same = |pair: &(&&str, &&str)| pair.0 == pair.1;
    let start = old.iter().zip(&new).take_while(same).count();
    let room = old.len().min(new.len()) - start;
    let tail = old.iter().rev().zip(new.iter().rev());
    let tail = tail.take(room).take_while(same).count();
    let end = old.len() - tail; // The changed lines are `start..end` of the old text.
    let moved = |line: usize| (line + new.len()).saturating_sub(old.len());
    for mark in marks {
        if mark.first > end {
            mark.first = moved(mark.first);
            mark.last = moved(mark.last);
        } else if mark.last > start {
            mark.last = moved(mark.last).max(mark.first);
        }
        mark.last = mark.last.min(new.len());
        mark.first = mark.first.min(mark.last);
    }
}

fn row_height(galley: &egui::Galley) -> f32 {
    galley.rows.first().map_or(0.0, |row| row.size.y)
}

/// Room for the removed lines between the rows of the text.
fn with_gaps(galley: Arc<egui::Galley>, marks: &[Mark]) -> Arc<egui::Galley> {
    let mut gaps = marks.iter().filter_map(Mark::gap).peekable();
    if gaps.peek().is_none() {
        return galley;
    }
    let mut galley = Arc::unwrap_or_clone(galley);
    let height = row_height(&galley);
    let mut room = 0.0;
    for (index, row) in galley.rows.iter_mut().enumerate() {
        while let Some((_, lines)) = gaps.next_if(|gap| gap.0 <= index) {
            room += lines as f32 * height;
        }
        row.pos.y += room;
    }
    room += gaps.map(|gap| gap.1 as f32 * height).sum::<f32>();
    galley.rect.max.y += room;
    galley.mesh_bounds.max.y += room;
    Arc::new(galley)
}

#[derive(Default)]
pub(super) struct CodeView {
    /// Keeps each file's cursor, undo history and scroll position apart.
    pub id: String,
    pub name: String,
    pub text: String,
    pub language: Language,
    /// The cursor's line and column, counted from 1.
    pub cursor: (usize, usize),
    find: String,
    case_sensitive: bool,
    matches: Vec<(usize, usize)>,
    current: usize,
    reveal: bool,
    /// The find field takes the keyboard on the next frame.
    pub focus_find: bool,
    find_id: Option<egui::Id>,
    layout: Option<(bool, LayoutJob)>,
    search_text: String,
    search_offsets: Vec<usize>,
    search_case: Option<bool>,
    /// The AI edit in review, in this text's lines and their order.
    pub marks: Vec<Mark>,
    /// The AI deleted this file: every line is a removed one.
    gone: bool,
    /// Put the cursor on this line and show it, on the next frame.
    pub go: Option<usize>,
}

impl CodeView {
    /// The text of a file the AI deleted.
    pub fn gone(id: &str, name: &str, text: &str) -> Self {
        Self {
            id: id.into(),
            name: name.into(),
            text: text.into(),
            language: Language::of(name),
            gone: true,
            ..Default::default()
        }
    }

    /// The marks belong to `old`; the text here has changed since.
    pub fn shift_marks(&mut self, old: &str) {
        shift_marks(&mut self.marks, old, &self.text);
    }

    /// Another text took this one's place.
    pub fn changed(&mut self) {
        self.search_case = None;
        self.search();
    }

    fn search(&mut self) {
        self.matches.clear();
        self.current = 0;
        if !self.find.is_empty() {
            // Character offsets belong to the original source, even when a
            // Unicode lowercase conversion changes a character's byte length.
            if self.search_case != Some(self.case_sensitive) {
                self.search_text.clear();
                self.search_offsets.clear();
                for (index, character) in self.text.chars().enumerate() {
                    if self.case_sensitive {
                        self.search_text.push(character);
                        self.search_offsets
                            .extend(std::iter::repeat_n(index, character.len_utf8()));
                    } else {
                        for lower in character.to_lowercase() {
                            self.search_text.push(lower);
                            self.search_offsets
                                .extend(std::iter::repeat_n(index, lower.len_utf8()));
                        }
                    }
                }
                self.search_case = Some(self.case_sensitive);
            }
            let query = if self.case_sensitive {
                self.find.clone()
            } else {
                self.find.to_lowercase()
            };
            for (byte, value) in self.search_text.match_indices(&query) {
                self.matches.push((
                    self.search_offsets[byte],
                    self.search_offsets[byte + value.len() - 1] + 1,
                ));
            }
        }
        self.reveal = true;
    }

    /// "2 / 5 matches", or nothing while nothing is searched.
    pub fn count(&self) -> String {
        if self.find.is_empty() {
            String::new()
        } else if self.matches.is_empty() {
            "No matches".into()
        } else {
            format!("{} / {} matches", self.current + 1, self.matches.len())
        }
    }

    pub fn close_find(&mut self) {
        self.find.clear();
        self.search();
    }

    pub fn escape_find(&mut self, ctx: &egui::Context) -> bool {
        if let Some(id) = self.find_id
            // egui drops the focus as the frame with the Escape key begins.
            && ctx.memory(|memory| memory.has_focus(id) || memory.had_focus_last_frame(id))
        {
            ctx.memory_mut(|memory| memory.surrender_focus(id));
            self.close_find();
            return true;
        }
        false
    }

    /// The find row and, unless a dialog has the `keys`, Ctrl+F, Enter, F3 and Shift+F3.
    pub fn tools(&mut self, ui: &mut egui::Ui, keys: bool) {
        let pressed =
            |modifiers, key| keys && ui.input_mut(|input| input.consume_key(modifiers, key));
        self.focus_find |= pressed(egui::Modifiers::CTRL, egui::Key::F);
        let mut step = 0;
        if pressed(egui::Modifiers::SHIFT, egui::Key::F3) {
            step = -1;
        }
        if pressed(egui::Modifiers::NONE, egui::Key::F3) {
            step = 1;
        }
        let wide = ui.available_width() >= 560.0;
        let tools = if wide { TOOLS_WIDTH } else { 0.0 };
        action_row(ui, !wide, 32.0, |ui| {
            let width = (ui.available_width() - tools).max(80.0);
            let response = ui.add(
                field(&mut self.find)
                    .hint_text("Find in code (Ctrl+F)")
                    .desired_width(width),
            );
            self.find_id = Some(response.id);
            if self.focus_find {
                response.request_focus();
                self.focus_find = false;
            }
            if response.changed() {
                self.search();
            }
            if (response.has_focus() || response.lost_focus())
                && ui.input(|input| input.key_pressed(egui::Key::Enter))
            {
                step = if ui.input(|input| input.modifiers.shift) {
                    -1
                } else {
                    1
                };
            }
            ui.horizontal_wrapped(|ui| {
                if ui
                    .checkbox(&mut self.case_sensitive, "Aa")
                    .on_hover_text("Match case")
                    .changed()
                {
                    self.search();
                }
                let tool = |ui: &mut egui::Ui, label: &str, width: f32| {
                    button(ui, label, "", Tone::Secondary, egui::vec2(width, 32.0)).clicked()
                };
                if tool(ui, "Previous", 88.0) {
                    step = -1;
                }
                if tool(ui, "Next", 62.0) {
                    step = 1;
                }
                if tool(ui, "Copy code", 100.0) {
                    ui.ctx().copy_text(self.text.clone());
                }
            });
        });
        if !self.matches.is_empty() && step != 0 {
            self.current =
                (self.current as isize + step).rem_euclid(self.matches.len() as isize) as usize;
            self.reveal = true;
        }
    }

    /// Tab and Shift+Tab move the selected lines; the field would replace the selection with a tab.
    fn shift_lines(&mut self, ui: &egui::Ui, id: egui::Id, indent: &str) {
        let Some(mut state) = egui::TextEdit::load_state(ui.ctx(), id) else {
            return;
        };
        let Some(range) = state.cursor.char_range() else {
            return;
        };
        let [from, to] = range.sorted_cursors().map(|cursor| cursor.index);
        let (first, last) = (byte_of(&self.text, from), byte_of(&self.text, to));
        let several = self.text[first..last].contains('\n');
        let back = ui.input_mut(|input| input.consume_key(egui::Modifiers::SHIFT, egui::Key::Tab));
        if !back
            && !(several
                && ui.input_mut(|input| input.consume_key(egui::Modifiers::NONE, egui::Key::Tab)))
        {
            return;
        }
        let start = self.text[..first].rfind('\n').map_or(0, |end| end + 1);
        // A selection that ends where a line starts leaves that line alone.
        let end = if several && self.text[..last].ends_with('\n') {
            last
        } else {
            last + self.text[last..]
                .find('\n')
                .unwrap_or(self.text.len() - last)
        };
        let mut moved = String::new();
        for line in self.text[start..end].split_inclusive('\n') {
            if !back {
                moved.push_str(if line.trim().is_empty() { "" } else { indent });
                moved.push_str(line);
            } else if let Some(line) = line.strip_prefix(indent).or(line.strip_prefix('\t')) {
                moved.push_str(line);
            } else {
                moved.push_str(line.trim_start_matches(' ')); // Less than one unit.
            }
        }
        let line = from - self.text[start..first].chars().count();
        let selection = if from == to {
            let removed = end - start - moved.len(); // Blanks: one byte each.
            CCursorRange::one(CCursor::new(from.saturating_sub(removed).max(line)))
        } else {
            CCursorRange::two(
                CCursor::new(line),
                CCursor::new(line + moved.chars().count()),
            )
        };
        self.text.replace_range(start..end, &moved);
        state.cursor.set_char_range(Some(selection));
        state.store(ui.ctx(), id);
    }

    /// The code in its frame, `height` points with its scrollbars, and line numbers beside it.
    /// True when the user changed the text.
    pub fn code(&mut self, ui: &mut egui::Ui, height: f32, shrink: bool, editable: bool) -> bool {
        let palette = Palette::from_context(ui.ctx());
        let id = egui::Id::new((&self.id, &self.name, "code"));
        let language = self.language;
        let mut edited = false;
        let indent = if editable {
            indent_unit(&self.text, language)
        } else {
            String::new()
        };
        let unmarked = (editable && !self.marks.is_empty()).then(|| self.text.clone());
        if editable && ui.memory(|memory| memory.has_focus(id)) {
            let before = self.text.len();
            self.shift_lines(ui, id, &indent);
            edited = before != self.text.len();
        }
        let (layout, marks) = (&mut self.layout, &self.marks);
        let mut layouter = |ui: &egui::Ui, text: &dyn TextBuffer, _width: f32| {
            let text = text.as_str();
            if layout
                .as_ref()
                .is_none_or(|(dark, job)| *dark != palette.dark || job.text != text)
            {
                *layout = Some((palette.dark, code_layout(text, palette, language)));
            }
            let job = layout
                .as_ref()
                .map(|(_, job)| job.clone())
                .unwrap_or_default();
            with_gaps(ui.fonts_mut(|fonts| fonts.layout_job(job)), marks)
        };
        let mut buffer = Buffer {
            text: &mut self.text,
            editable,
            indent: &indent,
            language,
        };
        let lines = buffer.text.matches('\n').count() + 1;
        let digit = ui.fonts_mut(|fonts| fonts.glyph_width(&CODE_FONT, '0'));
        let numbers = lines.to_string().len().max(2) as f32 * digit + 12.0;
        // A changed line's sign stands before its number.
        let marked = self.gone || !marks.is_empty();
        let gutter = numbers + if marked { digit + 4.0 } else { 0.0 };
        let (gone, go) = (self.gone, self.go.take());
        let (reveal, found) = (self.reveal, self.matches.get(self.current).copied());
        self.reveal = false;
        egui::Frame::new()
            .fill(palette.surface)
            .stroke(egui::Stroke::new(2.0_f32, palette.border))
            .inner_margin(8)
            .show(ui, |ui| {
                ui.horizontal_top(|ui| {
                    let left = ui.cursor().left();
                    ui.add_space(gutter);
                    let output = egui::ScrollArea::both()
                        .id_salt((&self.id, &self.name, "source-code"))
                        .auto_shrink([false, shrink])
                        .min_scrolled_height(0.0)
                        .max_height(height)
                        .show(ui, |ui| {
                            let under = ui.painter().add(egui::Shape::Noop);
                            let mut output = egui::TextEdit::multiline(&mut buffer)
                                .id(id)
                                .code_editor()
                                .frame(false)
                                .layouter(&mut layouter)
                                .desired_rows(12)
                                .desired_width(ui.available_width().max(240.0))
                                // A click below the last line belongs to the text as well.
                                .min_size(egui::vec2(
                                    0.0,
                                    if shrink { 0.0 } else { ui.available_height() },
                                ))
                                .show(ui);
                            let origin = output.galley_pos.to_vec2();
                            if let Some(line) = go {
                                let row = (line - 1).min(output.galley.rows.len() - 1);
                                let start = output.galley.job.text.split_inclusive('\n').take(row);
                                let start =
                                    CCursor::new(start.map(|line| line.chars().count()).sum());
                                let range = CCursorRange::one(start);
                                output.state.cursor.set_char_range(Some(range));
                                output.state.clone().store(ui.ctx(), id);
                                let place = output.galley.rows[row].rect().translate(origin);
                                ui.scroll_to_rect(
                                    place.with_max_x(place.left()),
                                    Some(egui::Align::Center),
                                );
                            }
                            if marked {
                                let changes = Changes {
                                    marks,
                                    gone,
                                    galley: &output.galley,
                                    dark: palette.dark,
                                };
                                let behind = changes.paint(ui, output.galley_pos);
                                ui.painter().set(under, behind);
                            }
                            if let Some((start, end)) = found {
                                let start = CCursor::new(start);
                                let end = CCursor::new(end);
                                let place = output.galley.pos_from_cursor(start).translate(origin);
                                let edge = output.galley.pos_from_cursor(end).translate(origin);
                                ui.painter().rect_stroke(
                                    place.union(edge),
                                    0,
                                    egui::Stroke::new(1.5_f32, palette.ink),
                                    egui::StrokeKind::Outside,
                                );
                                if reveal {
                                    let range = CCursorRange::two(start, end);
                                    output.state.cursor.set_char_range(Some(range));
                                    output.state.clone().store(ui.ctx(), id);
                                    ui.scroll_to_rect(place, Some(egui::Align::Center));
                                }
                            }
                            output
                        });
                    let code = output.inner;
                    edited |= code.response.changed();
                    let place = code.state.cursor.char_range().map(|range| {
                        let place = code.galley.layout_from_cursor(range.primary);
                        (place.row + 1, place.column + 1)
                    });
                    self.cursor = place.unwrap_or((1, 1));
                    let view = output.inner_rect;
                    let painter = ui.painter().with_clip_rect(egui::Rect::from_x_y_ranges(
                        left..=left + gutter,
                        view.y_range(),
                    ));
                    let top = code.galley_pos.y;
                    let rows = &code.galley.rows;
                    let hidden = rows.partition_point(|row| top + row.rect().bottom() < view.top());
                    for (number, row) in rows.iter().enumerate().skip(hidden) {
                        let y = top + row.pos.y;
                        if y > view.bottom() {
                            break;
                        }
                        let here = editable && number + 1 == self.cursor.0;
                        painter.text(
                            egui::pos2(left + gutter - 10.0, y),
                            egui::Align2::RIGHT_TOP,
                            number + 1,
                            CODE_FONT,
                            if here { palette.ink } else { palette.muted },
                        );
                    }
                    if marked {
                        let changes = Changes {
                            marks,
                            gone,
                            galley: &code.galley,
                            dark: palette.dark,
                        };
                        changes.signs(&painter, left, left + gutter - 5.0, top);
                    }
                });
            });
        if edited && let Some(old) = unmarked {
            self.shift_marks(&old);
        }
        if edited && !self.find.is_empty() {
            let current = self.current;
            self.changed();
            self.current = current.min(self.matches.len().saturating_sub(1));
            self.reveal = false; // Typing must not jump to a match.
        }
        edited
    }
}

/// An AI edit's lines in the text on screen.
struct Changes<'a> {
    marks: &'a [Mark],
    gone: bool,
    galley: &'a egui::Galley,
    dark: bool,
}

impl Changes<'_> {
    /// Each mark's kind and rows, from the galley's top; without marks, a deleted file's text.
    fn bands(&self) -> impl Iterator<Item = (Kind, egui::Rangef, Option<&Mark>)> {
        let rows = &self.galley.rows;
        let height = row_height(self.galley);
        let bottom = |row: usize| rows.get(row).map_or(0.0, |row| row.rect().bottom());
        let whole = self.gone.then(|| {
            let range = egui::Rangef::new(0.0, bottom(rows.len() - 1));
            (Kind::Removed, range, None)
        });
        whole.into_iter().chain(self.marks.iter().map(move |mark| {
            let range = if let Some((row, lines)) = mark.gap() {
                let room = lines as f32 * height;
                let top = rows
                    .get(row)
                    .map_or(bottom(rows.len() - 1), |row| row.pos.y - room);
                egui::Rangef::new(top, top + room)
            } else {
                let last = mark.last.min(rows.len()) - 1;
                egui::Rangef::new(rows[(mark.first - 1).min(last)].pos.y, bottom(last))
            };
            (mark.kind, range, Some(mark))
        }))
    }

    /// The removed lines' text in its room, and the colors that belong behind all of it.
    fn paint(&self, ui: &egui::Ui, origin: egui::Pos2) -> egui::Shape {
        let clip = ui.clip_rect();
        let height = row_height(self.galley);
        let mut behind = Vec::new();
        for (kind, range, mark) in self.bands() {
            let band = egui::Rect::from_x_y_ranges(
                clip.x_range(),
                origin.y + range.min..=origin.y + range.max,
            );
            if !band.intersects(clip) {
                continue;
            }
            let color = kind.color(self.dark);
            behind.push(egui::Shape::rect_filled(
                band,
                0,
                color.gamma_multiply(0.16),
            ));
            let Some(mark) = mark else { continue };
            if kind != Kind::Removed {
                // What stood here before, as Main shows it on the changed lines.
                if kind == Kind::Modified
                    && !mark.before.is_empty()
                    && ui.rect_contains_pointer(band)
                {
                    egui::Tooltip::always_open(
                        ui.ctx().clone(),
                        ui.layer_id(),
                        ui.id().with(("before", mark.first)),
                        egui::PopupAnchor::Pointer,
                    )
                    .gap(12.0)
                    .show(|ui| {
                        ui.label(RichText::new("Before").strong());
                        for line in mark.before.iter().take(12) {
                            let line = RichText::new(line).font(CODE_FONT).color(color);
                            ui.add(egui::Label::new(line).truncate());
                        }
                    });
                }
                continue;
            }
            let format = egui::TextFormat {
                font_id: CODE_FONT,
                color: if self.dark {
                    Color32::from_rgb(255, 220, 215)
                } else {
                    Color32::from_rgb(164, 14, 38)
                },
                strikethrough: egui::Stroke::new(1.0_f32, color.gamma_multiply(0.7)),
                ..Default::default()
            };
            for (index, line) in mark.before.iter().enumerate() {
                let y = band.top() + index as f32 * height;
                if y > clip.bottom() || y + height < clip.top() {
                    continue;
                }
                let mut job = LayoutJob::default();
                job.append(line, 0.0, format.clone());
                let text = ui.fonts_mut(|fonts| fonts.layout_job(job));
                ui.painter()
                    .galley(egui::pos2(origin.x, y), text, format.color);
            }
            if mark.more > 0 {
                let text = format!(
                    "{} more removed line{}",
                    mark.more,
                    if mark.more == 1 { "" } else { "s" }
                );
                ui.painter().text(
                    egui::pos2(origin.x, band.bottom() - height),
                    egui::Align2::LEFT_TOP,
                    text,
                    egui::FontId::proportional(13.0),
                    format.color,
                );
            }
        }
        egui::Shape::Vec(behind)
    }

    /// A sign and a rim beside each changed line, so that color alone never says it.
    fn signs(&self, painter: &egui::Painter, left: f32, rim: f32, top: f32) {
        let height = row_height(self.galley);
        let clip = painter.clip_rect();
        for (kind, range, _) in self.bands() {
            let color = kind.color(self.dark);
            let (from, to) = (top + range.min, top + range.max);
            let bar = egui::Rect::from_x_y_ranges(rim..=rim + 3.0, from..=to);
            painter.rect_filled(bar, 0, color);
            let sign = match kind {
                Kind::Added => "+",
                Kind::Modified => "~",
                Kind::Removed => "-",
            };
            let mut y = from + ((clip.top() - from) / height).floor().max(0.0) * height;
            while y < to - 1.0 && y < clip.bottom() {
                painter.text(
                    egui::pos2(left, y),
                    egui::Align2::LEFT_TOP,
                    sign,
                    CODE_FONT,
                    color,
                );
                y += height;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn color(source: &str, language: Language, text: &str) -> Color32 {
        let job = code_layout(source, Palette::new(false), language);
        assert_eq!(job.text, source, "highlighting never changes the text");
        let start = source.find(text).unwrap_or_else(|| panic!("{text}"));
        job.sections
            .iter()
            .find(|section| section.byte_range.contains(&start))
            .expect("every byte has a color")
            .format
            .color
    }

    #[test]
    fn every_language_of_a_sketch_is_colored() {
        let inks = Inks::new(Palette::new(false));
        let cpp = "#include <Wire.h>\n// a \"note\"\nvoid setup() {\n  if (x) digitalWrite(LED, 0x1F);\n}\n\
                   const char page[] = R\"raw(<p class=\"a\">// text</p>\n)raw\"; uint8_t n;\n";
        for (text, expected) in [
            ("#include", inks.directive),
            ("<Wire.h>", inks.literal),
            ("// a", inks.comment),
            ("void", inks.kind),
            ("setup", inks.function),
            ("if", inks.control),
            ("LED", inks.literal),
            ("0x1F", inks.literal),
            ("// text", inks.literal),
            ("uint8_t", inks.kind),
            ("n;", inks.plain),
        ] {
            assert!(
                color(cpp, Language::of("a/Blink.ino"), text) == expected,
                "{text}"
            );
        }
        let python = "# note\ndef f():\n    \"\"\"Doc # inside\"\"\"\n    return 'x'  # end\n";
        for (text, expected) in [
            ("# note", inks.comment),
            ("def", inks.kind),
            ("f()", inks.function),
            ("Doc", inks.literal),
            ("return", inks.control),
            ("# end", inks.comment),
        ] {
            assert!(
                color(python, Language::of("main.py"), text) == expected,
                "{text}"
            );
        }
        let assembly = "#define F 1\n.global main\nmain: ; start\n  sbi PORTB, 5\n  ldi r16, 0x0F\n  rjmp main\n";
        for (text, expected) in [
            ("#define", inks.directive),
            (".global", inks.directive),
            ("main:", inks.function),
            ("; start", inks.comment),
            ("sbi", inks.kind),
            ("PORTB", inks.literal),
            ("r16", inks.literal),
            ("rjmp", inks.control),
        ] {
            assert!(
                color(assembly, Language::of("Blink.S"), text) == expected,
                "{text}"
            );
        }
        let html = "<!-- a -->\n<p id=\"b\">text</p><script>\nlet go = `x\n${1}`;\n</script><style>p { color: #fff; }</style>";
        for (text, expected) in [
            ("<!--", inks.comment),
            ("<p", inks.kind),
            ("id", inks.function),
            ("\"b\"", inks.literal),
            ("text", inks.plain),
            ("let", inks.kind),
            ("${1}", inks.literal),
            ("</script", inks.kind),
            ("color", inks.kind),
            ("#fff", inks.literal),
        ] {
            assert!(
                color(html, Language::of("data/index.HTML"), text) == expected,
                "{text}"
            );
        }
        let json = "{\"key\": \"value\", \"on\": true}";
        assert!(color(json, Language::Json, "\"key\"") == inks.kind);
        assert!(color(json, Language::Json, "\"value\"") == inks.literal);
        let notes = "# Title\nUse `code` here\n```\nplain\n```\nend\n";
        assert!(color(notes, Language::of("README.md"), "# Title") == inks.function);
        assert!(color(notes, Language::Markdown, "code") == inks.literal);
        assert!(color(notes, Language::Markdown, "plain") == inks.literal);
        assert!(color(notes, Language::Markdown, "end") == inks.plain);
        assert!(color("if // x", Language::of("notes.txt"), "if") == inks.plain);
        // Unfinished code, as it is while typing, in every language.
        for source in [
            "\"", "'\\", "/*", "R\"", "R\"(", "#", "<", "<a", "<a b=\"", "`", "é\\", "<script",
            "@", "0",
        ] {
            for language in [
                Language::Cpp,
                Language::Python,
                Language::Assembly,
                Language::JavaScript,
                Language::Html,
                Language::Css,
                Language::Json,
                Language::Markdown,
            ] {
                assert_eq!(
                    code_layout(source, Palette::new(true), language).text,
                    source
                );
            }
        }
    }

    fn typed(before: &str, keys: &str, name: &str) -> String {
        let language = Language::of(name);
        let mut text = before.replace('|', "");
        let mut cursor = CCursor::new(
            before[..before.find('|').expect("a cursor")]
                .chars()
                .count(),
        );
        for key in keys.chars() {
            let indent = indent_unit(&text, language);
            Buffer {
                text: &mut text,
                editable: true,
                indent: &indent,
                language,
            }
            .insert_text_at(&mut cursor, &key.to_string(), usize::MAX);
        }
        text.insert(byte_of(&text, cursor.index), '|');
        text
    }

    #[test]
    fn enter_tab_and_a_closing_brace_follow_the_files_indent() {
        assert_eq!(
            typed("void é() {|", "\nx\n}", "a.ino"),
            "void é() {\n  x\n}|"
        );
        assert_eq!(typed("if a:|", "\nb", "main.py"), "if a:\n    b|");
        assert_eq!(typed("{\n\ta;|\n}", "\nb", "a.c"), "{\n\ta;\n\tb|\n}");
        assert_eq!(typed("{\n   a\n b|", "\t", "a.cpp"), "{\n   a\n b |");
        assert_eq!(typed("{\n    a\n    |", "}", "a.cpp"), "{\n    a\n}|");
        assert_eq!(typed("  - a (|", "\n", "README.md"), "  - a (\n  |");
        let mut text = "keep".to_owned();
        let mut reader = Buffer {
            text: &mut text,
            editable: false,
            indent: "",
            language: Language::Cpp,
        };
        reader.insert_text_at(&mut CCursor::new(0), "x", usize::MAX);
        reader.delete_char_range(0..2);
        assert_eq!(text, "keep", "the sample viewer stays read-only");
    }

    #[test]
    fn a_click_below_the_last_line_types_at_the_end() {
        let ctx = egui::Context::default();
        super::super::configure(&ctx);
        let mut view = CodeView {
            name: "a.ino".into(),
            text: "a\nb".into(),
            ..Default::default()
        };
        let mut frame = |events: Vec<egui::Event>| {
            let _ = ctx.run(
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(700.0, 500.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ctx| {
                    egui::CentralPanel::default().show(ctx, |ui| {
                        view.code(ui, 400.0, false, true);
                    });
                },
            );
        };
        let pos = egui::pos2(300.0, 380.0);
        let button = |pressed| egui::Event::PointerButton {
            pos,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers: Default::default(),
        };
        frame(vec![egui::Event::PointerMoved(pos)]);
        frame(vec![button(true)]);
        frame(vec![button(false)]);
        frame(vec![egui::Event::Text("!".into())]);
        assert_eq!(view.text, "a\nb!");
    }

    #[test]
    fn tab_moves_the_selected_lines_and_undo_brings_them_back() {
        let ctx = egui::Context::default();
        super::super::configure(&ctx);
        let mut view = CodeView {
            name: "a.ino".into(),
            text: "a\nb\n\nc\n".into(),
            ..Default::default()
        };
        let id = egui::Id::new((&view.id, &view.name, "code"));
        let mut time = 0.0;
        let mut frame = |view: &mut CodeView,
                         select: Option<(usize, usize)>,
                         key: Option<(egui::Key, egui::Modifiers)>| {
            time += 2.0; // Undo groups what follows within a second.
            let events = key.map(|(key, modifiers)| egui::Event::Key {
                key,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers,
            });
            let mut changed = false;
            let _ = ctx.run(
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(700.0, 500.0),
                    )),
                    time: Some(time),
                    events: events.into_iter().collect(),
                    modifiers: key.map_or_else(Default::default, |key| key.1),
                    ..Default::default()
                },
                |ctx| {
                    if let Some((from, to)) = select {
                        let mut state = egui::TextEdit::load_state(ctx, id).unwrap_or_default();
                        state.cursor.set_char_range(Some(CCursorRange::two(
                            CCursor::new(from),
                            CCursor::new(to),
                        )));
                        state.store(ctx, id);
                        ctx.memory_mut(|memory| memory.request_focus(id));
                    }
                    egui::CentralPanel::default()
                        .show(ctx, |ui| changed = view.code(ui, 300.0, false, true));
                },
            );
            changed
        };
        let (none, shift) = (egui::Modifiers::NONE, egui::Modifiers::SHIFT);
        frame(&mut view, Some((0, 5)), None);
        frame(&mut view, None, None);
        assert!(
            frame(&mut view, None, Some((egui::Key::Tab, none))),
            "moving lines counts as an edit"
        );
        assert_eq!(
            view.text, "  a\n  b\n\nc\n",
            "blank lines and the line after the selection stay"
        );
        frame(&mut view, None, Some((egui::Key::Tab, shift)));
        assert_eq!(view.text, "a\nb\n\nc\n");
        frame(&mut view, None, Some((egui::Key::Tab, none)));
        frame(&mut view, None, None);
        frame(
            &mut view,
            None,
            Some((egui::Key::Z, egui::Modifiers::COMMAND)),
        );
        assert_eq!(view.text, "a\nb\n\nc\n", "Ctrl+Z undoes it");
        assert!(
            !frame(&mut view, Some((2, 2)), None),
            "looking at the code is no edit"
        );
        assert_eq!(view.cursor, (2, 1));
    }

    #[test]
    fn marks_move_with_the_text_typed_around_them() {
        let mark = |kind, first, last| Mark {
            kind,
            first,
            last,
            at_end: false,
            before: Vec::new(),
            more: 0,
            change: 0,
        };
        let old = "a\nb\nc\nd\ne\n";
        for (new, expected) in [
            ("new\na\nb\nc\nd\ne\n", [(3, 4), (6, 6)]), // above
            ("a\nb\nin\nc\nd\ne\n", [(2, 4), (6, 6)]),  // between two marked lines
            ("a\nb\nC\nd\ne\n", [(2, 3), (5, 5)]),      // on a marked line
            ("a\nb\nc\ne\n", [(2, 3), (4, 4)]),         // a line between the marks goes
            ("a\nb\nc\nd\ne\nf\n", [(2, 3), (5, 5)]),   // below
            ("", [(1, 1), (1, 1)]),
        ] {
            let mut marks = [mark(Kind::Added, 2, 3), mark(Kind::Removed, 5, 5)];
            shift_marks(&mut marks, old, new);
            let lines = marks.map(|mark| (mark.first, mark.last));
            assert_eq!(lines, expected, "{new:?}");
        }
    }

    #[test]
    fn removed_lines_get_room_between_the_rows() {
        let ctx = egui::Context::default();
        let _ = ctx.run(egui::RawInput::default(), |ctx| {
            let job = code_layout("a\nb\nc", Palette::new(false), Language::Plain);
            let plain = ctx.fonts_mut(|fonts| fonts.layout_job(job));
            let height = plain.rows[0].size.y;
            let removed = |first, at_end, lines: usize| Mark {
                kind: Kind::Removed,
                first,
                last: first,
                at_end,
                before: vec!["gone".into(); lines],
                more: 0,
                change: 0,
            };
            let marks = [removed(2, false, 2), removed(3, true, 1)];
            let spaced = with_gaps(plain.clone(), &marks);
            let tops: Vec<_> = spaced.rows.iter().map(|row| row.pos.y).collect();
            let was: Vec<_> = plain.rows.iter().map(|row| row.pos.y).collect();
            assert_eq!(tops, [was[0], was[1] + 2.0 * height, was[2] + 2.0 * height]);
            assert_eq!(spaced.size().y, plain.size().y + 3.0 * height);
            let changes = Changes {
                marks: &marks,
                gone: false,
                galley: &spaced,
                dark: false,
            };
            let bands: Vec<_> = changes.bands().map(|band| band.1).collect();
            assert_eq!(bands[0], egui::Rangef::new(was[1], was[1] + 2.0 * height));
            assert_eq!(bands[1].max, spaced.size().y);
        });
    }

    #[test]
    fn find_keys_select_matches_without_editing_a_sample() {
        let ctx = egui::Context::default();
        super::super::configure(&ctx);
        let original = "void loop() {\n  delay(500);\n  delay(500);\n}\n";
        let mut view = CodeView {
            text: original.into(),
            ..Default::default()
        };
        fn frame(ctx: &egui::Context, view: &mut CodeView, events: Vec<egui::Event>) {
            let _ = ctx.run(
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(700.0, 800.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ctx| {
                    egui::CentralPanel::default().show(ctx, |ui| {
                        view.tools(ui, true);
                        view.code(ui, 300.0, true, false);
                    });
                },
            );
        }
        fn key(key: egui::Key, modifiers: egui::Modifiers) -> egui::Event {
            egui::Event::Key {
                key,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers,
            }
        }
        frame(&ctx, &mut view, vec![]);
        frame(
            &ctx,
            &mut view,
            vec![key(egui::Key::F, egui::Modifiers::CTRL)],
        );
        frame(&ctx, &mut view, vec![egui::Event::Text("delay".into())]);
        assert_eq!((view.find.as_str(), view.matches.len()), ("delay", 2));
        frame(
            &ctx,
            &mut view,
            vec![key(egui::Key::F3, egui::Modifiers::NONE)],
        );
        assert_eq!((view.current, view.cursor.0), (1, 3));
        frame(
            &ctx,
            &mut view,
            vec![key(egui::Key::F3, egui::Modifiers::SHIFT)],
        );
        assert_eq!((view.current, view.cursor.0), (0, 2));
        frame(
            &ctx,
            &mut view,
            vec![key(egui::Key::Escape, egui::Modifiers::NONE)],
        );
        assert!(view.escape_find(&ctx) && view.find.is_empty());
        assert_eq!(view.text, original);
    }

    #[test]
    fn find_keeps_unicode_offsets_and_the_case_choice() {
        let mut view = CodeView {
            text: "İ blink\nBLINK".into(),
            find: "blink".into(),
            ..Default::default()
        };
        view.changed();
        assert_eq!(
            (view.matches.clone(), view.count().as_str()),
            (vec![(2, 7), (8, 13)], "1 / 2 matches")
        );
        view.case_sensitive = true;
        view.search();
        assert_eq!(view.matches, vec![(2, 7)]);
    }

    #[test]
    #[ignore = "a timing, run it alone in a release build"]
    fn a_large_file_types_smoothly() {
        let ctx = egui::Context::default();
        super::super::configure(&ctx);
        let line = "  if (digitalRead(BUTTON) == HIGH) { Serial.println(\"pressed\"); } // note\n";
        for size in [64 * 1024, 1024 * 1024] {
            let mut view = CodeView {
                language: Language::Cpp,
                text: line.repeat(size / line.len()),
                ..Default::default()
            };
            let id = egui::Id::new((&view.id, &view.name, "code"));
            let mut slowest = std::time::Duration::ZERO;
            for index in 0..30 {
                let events = if index > 4 {
                    vec![egui::Event::Text("x".into())]
                } else {
                    vec![]
                };
                let started = std::time::Instant::now();
                let _ = ctx.run(
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(900.0, 700.0),
                        )),
                        time: Some(index as f64 / 60.0),
                        events,
                        ..Default::default()
                    },
                    |ctx| {
                        ctx.memory_mut(|memory| memory.request_focus(id));
                        egui::CentralPanel::default().show(ctx, |ui| {
                            view.code(ui, 600.0, false, true);
                        });
                    },
                );
                if index > 5 {
                    slowest = slowest.max(started.elapsed());
                }
            }
            println!("{} KiB: slowest typed frame {slowest:?}", size / 1024);
        }
    }
}
