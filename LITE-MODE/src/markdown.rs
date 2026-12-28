//! A Markdown file as a page: headings, lists, tables, quotes and colored code. Only what is in view is laid
//! out. Pictures and HTML are named or left out, so a page never loads anything.
use super::code::{CodeView, Language, code_layout};
use super::{Palette, YELLOW, bold};
use eframe::egui::{
    self, Align, FontFamily, FontId, Rect, Sense, Stroke, Ui, Vec2, text::LayoutJob,
    text_selection::LabelSelectionState,
};
use pulldown_cmark::{Alignment, CodeBlockKind, Event, Options, Parser, Tag, TagEnd};

const BODY: f32 = 14.0;
const GAP: f32 = 10.0;

#[derive(Clone, Debug, Default, PartialEq)]
struct Style {
    bold: bool,
    italic: bool,
    code: bool,
    strike: bool,
    link: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq)]
struct Line(Vec<(String, Style)>);

impl Line {
    fn push(&mut self, text: &str, style: &Style) {
        match self.0.last_mut() {
            Some((last, same)) if same == style => last.push_str(text),
            _ => self.0.push((text.into(), style.clone())),
        }
    }

    fn text(&self) -> String {
        self.0.iter().map(|(text, _)| text.as_str()).collect()
    }
}

#[derive(Debug, PartialEq)]
enum Block {
    Heading(usize, Line),
    Text(Line),
    Code(Language, String),
    /// The first number of a numbered list, and each item: a task's tick, and what it holds.
    List(Option<u64>, Vec<(Option<bool>, Vec<Block>)>),
    Quote(Vec<Block>),
    /// The first row is the header.
    Table(Vec<Align>, Vec<Vec<Line>>),
    Rule,
}

/// What is still open while the source is read; each closes into the one below it.
enum Open {
    Blocks(Vec<Block>),
    List(Option<u64>, Vec<(Option<bool>, Vec<Block>)>),
    Item(Option<bool>, Vec<Block>),
    Quote(Vec<Block>),
    Table(Vec<Align>, Vec<Vec<Line>>),
}

/// The words between a piece of HTML's tags.
fn without_tags(html: &str) -> String {
    let (mut text, mut inside) = (String::new(), false);
    for character in html.chars() {
        match character {
            '<' => inside = true,
            '>' if inside => inside = false,
            _ if inside => (),
            _ => text.push(character),
        }
    }
    text.trim().into()
}

#[derive(Default)]
struct Reader {
    open: Vec<Open>,
    line: Line,
    style: Style,
    styles: Vec<Style>,
    code: Option<(Language, String)>,
    html: Option<String>,
}

impl Reader {
    fn add(&mut self, block: Block) {
        if let Some(Open::Blocks(list) | Open::Item(_, list) | Open::Quote(list)) =
            self.open.last_mut()
        {
            list.push(block);
        }
    }

    /// The text so far becomes a paragraph; a tight list's items have no other end.
    fn end_text(&mut self) {
        if !self.line.0.is_empty() {
            let line = std::mem::take(&mut self.line);
            self.add(Block::Text(line));
        }
    }

    fn begin(&mut self, change: impl FnOnce(&mut Style)) {
        self.styles.push(self.style.clone());
        change(&mut self.style);
    }

    fn text(&mut self, text: &str) {
        if let Some((_, code)) = &mut self.code {
            code.push_str(text);
            return;
        }
        let mut at = 0;
        if !self.style.code && self.style.link.is_none() {
            for link in crate::links::find(text) {
                self.line.push(&text[at..link.range.start], &self.style);
                let style = Style {
                    link: Some(link.url),
                    ..self.style.clone()
                };
                self.line.push(&text[link.range.clone()], &style);
                at = link.range.end;
            }
        }
        if at < text.len() {
            self.line.push(&text[at..], &self.style);
        }
    }

    fn start(&mut self, tag: Tag<'_>) {
        match tag {
            Tag::Paragraph | Tag::Heading { .. } | Tag::TableCell => (),
            Tag::BlockQuote(_) => {
                self.end_text();
                self.open.push(Open::Quote(Vec::new()));
            }
            Tag::CodeBlock(kind) => {
                self.end_text();
                let name = match &kind {
                    CodeBlockKind::Fenced(name) => name.split([' ', ',']).next().unwrap_or(""),
                    CodeBlockKind::Indented => "",
                };
                let extension = match name.to_ascii_lowercase().as_str() {
                    "c++" | "arduino" => "cpp".into(),
                    "python" | "micropython" => "py".into(),
                    "javascript" => "js".into(),
                    "assembly" => "asm".into(),
                    other => other.to_owned(),
                };
                self.code = Some((Language::of(&format!("code.{extension}")), String::new()));
            }
            Tag::HtmlBlock => self.html = Some(String::new()),
            Tag::List(first) => {
                self.end_text();
                self.open.push(Open::List(first, Vec::new()));
            }
            Tag::Item => self.open.push(Open::Item(None, Vec::new())),
            Tag::Table(sides) => {
                self.end_text();
                let sides = sides.iter().map(|side| match side {
                    Alignment::Center => Align::Center,
                    Alignment::Right => Align::Max,
                    _ => Align::Min,
                });
                self.open.push(Open::Table(sides.collect(), Vec::new()));
            }
            Tag::TableHead | Tag::TableRow => {
                if let Some(Open::Table(_, rows)) = self.open.last_mut() {
                    rows.push(Vec::new());
                }
            }
            Tag::Emphasis => self.begin(|style| style.italic = true),
            Tag::Strong => self.begin(|style| style.bold = true),
            Tag::Strikethrough => self.begin(|style| style.strike = true),
            Tag::Link { dest_url, .. } => self.begin(|style| style.link = Some(dest_url.into())),
            Tag::Image { dest_url, .. } => {
                self.begin(|style| {
                    style.italic = true;
                    style.link.get_or_insert(dest_url.into());
                });
                let style = self.style.clone();
                self.line.push("Picture: ", &style);
            }
            _ => self.begin(|_| ()),
        }
    }

    fn end(&mut self, tag: TagEnd) {
        match tag {
            TagEnd::Paragraph => self.end_text(),
            TagEnd::Heading(level) => {
                let line = std::mem::take(&mut self.line);
                self.add(Block::Heading(level as usize, line));
            }
            TagEnd::CodeBlock => {
                if let Some((language, mut code)) = self.code.take() {
                    code.truncate(code.trim_end_matches(['\r', '\n']).len());
                    self.add(Block::Code(language, code));
                }
            }
            TagEnd::HtmlBlock => {
                let text = without_tags(&self.html.take().unwrap_or_default());
                if !text.is_empty() {
                    self.line.push(&text, &Style::default());
                    self.end_text();
                }
            }
            TagEnd::TableCell => {
                let line = std::mem::take(&mut self.line);
                if let Some(Open::Table(_, rows)) = self.open.last_mut()
                    && let Some(row) = rows.last_mut()
                {
                    row.push(line);
                }
            }
            TagEnd::TableHead | TagEnd::TableRow => (),
            TagEnd::BlockQuote(_) | TagEnd::List(_) | TagEnd::Item | TagEnd::Table => {
                self.end_text();
                let block = match self.open.pop() {
                    Some(Open::Item(tick, blocks)) => {
                        if let Some(Open::List(_, items)) = self.open.last_mut() {
                            items.push((tick, blocks));
                        }
                        return;
                    }
                    Some(Open::List(first, items)) => Block::List(first, items),
                    Some(Open::Quote(blocks)) => Block::Quote(blocks),
                    Some(Open::Table(sides, rows)) => Block::Table(sides, rows),
                    Some(Open::Blocks(_)) | None => return,
                };
                self.add(block);
            }
            _ => self.style = self.styles.pop().unwrap_or_default(),
        }
    }
}

fn read(source: &str) -> Vec<Block> {
    let options =
        Options::ENABLE_TABLES | Options::ENABLE_STRIKETHROUGH | Options::ENABLE_TASKLISTS;
    let mut reader = Reader {
        open: vec![Open::Blocks(Vec::new())],
        ..Default::default()
    };
    for event in Parser::new_ext(source, options) {
        match event {
            Event::Start(tag) => reader.start(tag),
            Event::End(tag) => reader.end(tag),
            Event::Text(text) => reader.text(&text),
            Event::Code(text) => {
                let style = Style {
                    code: true,
                    ..reader.style.clone()
                };
                reader.line.push(&text, &style);
            }
            Event::Html(html) => {
                if let Some(whole) = &mut reader.html {
                    whole.push_str(&html);
                }
            }
            Event::InlineHtml(html) => {
                if html.to_ascii_lowercase().starts_with("<br") {
                    reader.text("\n");
                }
            }
            Event::SoftBreak => reader.text(" "),
            Event::HardBreak => reader.text("\n"),
            Event::Rule => reader.add(Block::Rule),
            Event::TaskListMarker(done) => {
                if let Some(Open::Item(tick, _)) = reader.open.last_mut() {
                    *tick = Some(done);
                }
            }
            _ => (),
        }
    }
    match reader.open.into_iter().next() {
        Some(Open::Blocks(blocks)) => blocks,
        _ => Vec::new(),
    }
}

/// The name a `#link` uses for a heading, as GitHub writes it.
fn anchor(heading: &str) -> String {
    heading
        .to_lowercase()
        .chars()
        .filter_map(|c| match c {
            ' ' => Some('-'),
            '-' | '_' => Some(c),
            _ => c.is_alphanumeric().then_some(c),
        })
        .collect()
}

#[derive(Default)]
pub(super) struct Page {
    source: Option<String>,
    blocks: Vec<Block>,
    /// Each block's height at this width: one outside the view keeps its room without being laid out.
    heights: Vec<f32>,
    width: f32,
    /// The heading a link asked for.
    goal: Option<String>,
}

impl Page {
    /// The page in its frame, `height` points of it; a clicked link that leads out of the page.
    pub fn show(&mut self, ui: &mut Ui, file: &CodeView, height: f32) -> Option<String> {
        if self.source.as_ref() != Some(&file.text) {
            self.blocks = read(&file.text);
            self.heights.clear();
            self.source = Some(file.text.clone());
        }
        let palette = Palette::from_context(ui.ctx());
        let mut clicked = None;
        egui::Frame::new()
            .fill(palette.surface)
            .stroke(Stroke::new(2.0_f32, palette.border))
            .inner_margin(8)
            .show(ui, |ui| {
                egui::ScrollArea::vertical()
                    .id_salt((&file.id, &file.name, "page"))
                    .auto_shrink(false)
                    .min_scrolled_height(0.0)
                    .max_height(height)
                    .show(ui, |ui| self.blocks(ui, palette, &mut clicked));
            });
        if let Some(name) = clicked.as_deref().and_then(|link| link.strip_prefix('#')) {
            self.goal = Some(name.to_lowercase());
            ui.ctx().request_repaint();
            return None;
        }
        clicked
    }

    fn blocks(&mut self, ui: &mut Ui, palette: Palette, clicked: &mut Option<String>) {
        // Long lines are hard to read; the page keeps to a comfortable width.
        let width = (ui.available_width() - 12.0).clamp(80.0, 860.0);
        if (width - self.width).abs() > 0.5 {
            self.width = width;
            self.heights.clear();
        }
        ui.spacing_mut().item_spacing.y = GAP;
        if self.blocks.is_empty() {
            ui.label("This file is empty.");
        }
        let view = ui.clip_rect().expand(200.0);
        let goal = self.goal.take();
        for (index, block) in self.blocks.iter().enumerate() {
            let place = Rect::from_min_size(
                ui.cursor().min,
                egui::vec2(width, self.heights.get(index).copied().unwrap_or(0.0)),
            );
            if index < self.heights.len() && !view.intersects(place) {
                ui.allocate_exact_size(place.size(), Sense::hover());
            } else {
                let shown = ui.scope(|ui| {
                    ui.set_width(width);
                    show(ui, palette, block, index == 0, clicked);
                });
                let shown = shown.response.rect.height();
                match self.heights.get_mut(index) {
                    Some(height) => *height = shown,
                    None => self.heights.push(shown),
                }
            }
            if let (Some(goal), Block::Heading(_, line)) = (&goal, block)
                && anchor(&line.text()) == *goal
            {
                ui.scroll_to_rect(place, Some(Align::Min));
            }
        }
    }
}

fn job(line: &Line, palette: Palette, size: f32, strong: bool, width: f32) -> LayoutJob {
    let mut job = LayoutJob::default();
    job.wrap.max_width = width;
    for (text, style) in &line.0 {
        let font_id = if style.code {
            FontId::monospace(size)
        } else if strong || style.bold {
            bold(size)
        } else {
            FontId::new(size, FontFamily::Proportional)
        };
        let color = if style.link.is_some() {
            palette.link_color()
        } else {
            palette.ink
        };
        let line = |shown: bool| Stroke::new(if shown { 1.0_f32 } else { 0.0 }, color);
        let format = egui::TextFormat {
            font_id,
            color,
            background: if style.code {
                palette.track
            } else {
                egui::Color32::TRANSPARENT
            },
            italics: style.italic,
            underline: line(style.link.is_some()),
            strikethrough: line(style.strike),
            line_height: Some(size * 1.5),
            valign: Align::Max,
            ..Default::default()
        };
        job.append(text, 0.0, format);
    }
    job
}

/// Selectable text whose links answer a click.
fn words(ui: &mut Ui, line: &Line, job: LayoutJob, palette: Palette, clicked: &mut Option<String>) {
    let galley = ui.fonts_mut(|fonts| fonts.layout_job(job));
    let (rect, response) = ui.allocate_exact_size(galley.size(), Sense::click_and_drag());
    let link = response.hover_pos().and_then(|pointer| {
        let inside = pointer - rect.min;
        let hit = galley.cursor_from_pos(inside);
        // The nearest letter may be far from a pointer past the end of its line.
        if !galley
            .pos_from_cursor(hit)
            .expand(size_of_letter())
            .contains(inside.to_pos2())
        {
            return None;
        }
        let mut end = 0;
        line.0.iter().find_map(|(text, style)| {
            end += text.chars().count();
            (hit.index < end).then(|| style.link.clone())
        })?
    });
    if ui.is_rect_visible(rect) {
        LabelSelectionState::label_text_selection(
            ui,
            &response,
            rect.min,
            galley,
            palette.ink,
            Stroke::NONE,
        );
    }
    if let Some(link) = link {
        ui.ctx().set_cursor_icon(egui::CursorIcon::PointingHand);
        if response.clicked() {
            *clicked = Some(link.clone());
        }
        response.on_hover_text(link);
    }
}

fn size_of_letter() -> f32 {
    BODY * 0.8
}

fn show(ui: &mut Ui, palette: Palette, block: &Block, first: bool, clicked: &mut Option<String>) {
    let width = ui.available_width();
    match block {
        Block::Heading(level, line) => {
            let size = [25.0, 20.0, 17.0, 15.0, 14.0, 13.0][level.saturating_sub(1).min(5)];
            if !first {
                ui.add_space(if *level < 3 { 8.0 } else { 4.0 });
            }
            ui.spacing_mut().item_spacing.y = 4.0;
            words(
                ui,
                line,
                job(line, palette, size, true, width),
                palette,
                clicked,
            );
            if *level < 3 {
                let (rect, _) = ui.allocate_exact_size(egui::vec2(width, 3.0), Sense::hover());
                let (color, bar) = if *level == 1 {
                    (YELLOW, Vec2::new(56.0_f32.min(width), 5.0))
                } else {
                    (palette.track, Vec2::new(width, 2.0))
                };
                ui.painter()
                    .rect_filled(Rect::from_min_size(rect.min, bar), 0, color);
            }
        }
        Block::Text(line) => {
            words(
                ui,
                line,
                job(line, palette, BODY, false, width),
                palette,
                clicked,
            );
        }
        Block::Code(language, code) => {
            egui::Frame::new()
                .fill(palette.paper)
                .stroke(Stroke::new(1.5_f32, palette.border))
                .inner_margin(8)
                .show(ui, |ui| {
                    ui.set_width(width - 19.0);
                    egui::ScrollArea::horizontal()
                        .id_salt(("code", ui.cursor().top().to_bits()))
                        .auto_shrink([false, true])
                        .show(ui, |ui| {
                            ui.add(
                                egui::Label::new(code_layout(code, palette, *language)).extend(),
                            );
                        });
                });
        }
        Block::List(number, items) => {
            ui.spacing_mut().item_spacing.y = 5.0;
            let last = number.unwrap_or(0) + items.len() as u64;
            let indent = if number.is_some() {
                16.0 + 9.0 * last.to_string().len() as f32
            } else {
                22.0
            };
            for (index, (tick, blocks)) in items.iter().enumerate() {
                ui.horizontal_top(|ui| {
                    ui.spacing_mut().item_spacing.x = 0.0;
                    let size = egui::vec2(indent, BODY * 1.5);
                    let (rect, _) = ui.allocate_exact_size(size, Sense::hover());
                    mark(
                        ui,
                        palette,
                        rect,
                        *tick,
                        number.map(|first| first + index as u64),
                    );
                    ui.vertical(|ui| {
                        ui.spacing_mut().item_spacing.y = 5.0;
                        ui.set_width((width - indent).max(40.0));
                        for block in blocks {
                            show(ui, palette, block, true, clicked);
                        }
                    });
                });
            }
        }
        Block::Quote(blocks) => {
            let shown = ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = 0.0;
                ui.add_space(16.0);
                ui.vertical(|ui| {
                    ui.spacing_mut().item_spacing.y = 6.0;
                    ui.set_width((width - 16.0).max(40.0));
                    for block in blocks {
                        show(ui, palette, block, true, clicked);
                    }
                });
            });
            let mut bar = shown.response.rect;
            bar.set_width(5.0);
            ui.painter().rect_filled(bar, 0, YELLOW);
        }
        Block::Table(sides, rows) => {
            egui::ScrollArea::horizontal()
                .id_salt(("table", ui.cursor().top().to_bits()))
                .auto_shrink([false, true])
                .show(ui, |ui| table(ui, palette, sides, rows, width, clicked));
        }
        Block::Rule => {
            let (rect, _) = ui.allocate_exact_size(egui::vec2(width, 8.0), Sense::hover());
            ui.painter().hline(
                rect.x_range(),
                rect.center().y,
                Stroke::new(2.0_f32, palette.border),
            );
        }
    }
}

/// A list item's own mark: its number, its tick box or a square.
fn mark(ui: &Ui, palette: Palette, rect: Rect, tick: Option<bool>, number: Option<u64>) {
    let painter = ui.painter();
    if let Some(done) = tick {
        let place = egui::pos2(rect.left() + 8.0, rect.center().y);
        let square = Rect::from_center_size(place, Vec2::splat(13.0));
        painter.rect(
            square,
            0,
            if done { YELLOW } else { palette.surface },
            Stroke::new(1.5_f32, palette.border),
            egui::StrokeKind::Inside,
        );
        if done {
            painter.line(
                vec![
                    place + egui::vec2(-3.5, 0.0),
                    place + egui::vec2(-1.0, 2.8),
                    place + egui::vec2(3.5, -2.8),
                ],
                Stroke::new(1.8_f32, super::INK),
            );
        }
    } else if let Some(number) = number {
        painter.text(
            egui::pos2(rect.right() - 7.0, rect.center().y),
            egui::Align2::RIGHT_CENTER,
            format!("{number}."),
            bold(BODY),
            palette.ink,
        );
    } else {
        let place = egui::pos2(rect.left() + 9.0, rect.center().y);
        painter.rect_filled(
            Rect::from_center_size(place, Vec2::splat(6.0)),
            0,
            palette.ink,
        );
    }
}

fn table(
    ui: &mut Ui,
    palette: Palette,
    sides: &[Align],
    rows: &[Vec<Line>],
    width: f32,
    clicked: &mut Option<String>,
) {
    const PAD: Vec2 = egui::vec2(8.0, 5.0);
    let columns = sides.len().max(1);
    // Every column as wide as its longest cell; too many share the room, none below a readable width.
    let mut widths = vec![24.0_f32; columns];
    for (index, row) in rows.iter().enumerate() {
        for (column, cell) in row.iter().enumerate().take(columns) {
            let whole = job(cell, palette, BODY, index == 0, f32::INFINITY);
            let whole = ui.fonts_mut(|fonts| fonts.layout_job(whole)).size().x;
            widths[column] = widths[column].max(whole.ceil() + 1.0);
        }
    }
    let room = width - columns as f32 * PAD.x * 2.0;
    let total: f32 = widths.iter().sum();
    if total > room {
        let fair = room / columns as f32;
        let small: f32 = widths.iter().filter(|width| **width <= fair).sum();
        let large: f32 = widths.iter().filter(|width| **width > fair).sum();
        for width in widths.iter_mut().filter(|width| **width > fair) {
            *width = (*width * (room - small).max(0.0) / large).max(72.0).floor();
        }
    }
    ui.spacing_mut().item_spacing = Vec2::ZERO;
    ui.vertical(|ui| {
        for (index, row) in rows.iter().enumerate() {
            let cells: Vec<_> = (0..columns)
                .map(|column| {
                    let line = row.get(column).cloned().unwrap_or_default();
                    let job = job(&line, palette, BODY, index == 0, widths[column]);
                    let size = ui.fonts_mut(|fonts| fonts.layout_job(job.clone())).size();
                    (line, job, size)
                })
                .collect();
            let tall = cells
                .iter()
                .fold(BODY * 1.5, |tall, cell| tall.max(cell.2.y));
            ui.horizontal_top(|ui| {
                for (column, (line, job, size)) in cells.into_iter().enumerate() {
                    let whole = egui::vec2(widths[column], tall) + PAD * 2.0;
                    let (rect, _) = ui.allocate_exact_size(whole, Sense::hover());
                    ui.painter().rect(
                        rect.expand(0.5),
                        0,
                        if index == 0 {
                            palette.track
                        } else {
                            palette.surface
                        },
                        Stroke::new(1.0_f32, palette.border),
                        egui::StrokeKind::Middle,
                    );
                    let inside = rect.shrink2(PAD);
                    let spare = (inside.width() - size.x).max(0.0);
                    let left = match sides.get(column) {
                        Some(Align::Center) => spare / 2.0,
                        Some(Align::Max) => spare,
                        _ => 0.0,
                    };
                    let place = Rect::from_min_size(inside.min + egui::vec2(left, 0.0), size);
                    let mut cell = ui.new_child(egui::UiBuilder::new().max_rect(place));
                    words(&mut cell, &line, job, palette, clicked);
                }
            });
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn words_of(block: &Block) -> String {
        match block {
            Block::Heading(_, line) | Block::Text(line) => line.text(),
            _ => panic!("no words: {block:?}"),
        }
    }

    #[test]
    fn a_readme_becomes_its_parts() {
        let blocks = read(
            "# Title\n\nSome **bold** and `code`, see https://example.com/a.\nSame line.\n\n\
             1. one\n2. two\n   - [x] inner\n\n> quote\n\n```cpp\nint x;\n```\n\n\
             | a | b |\n|--:|:-:|\n| 1 | [two](PINOUT.md) |\n\n---\n<p align=\"center\"><b>From HTML</b></p>\n",
        );
        assert!(matches!(&blocks[0], Block::Heading(1, _)));
        assert_eq!(
            words_of(&blocks[1]),
            "Some bold and code, see https://example.com/a. Same line."
        );
        let Block::Text(line) = &blocks[1] else {
            panic!("a paragraph")
        };
        assert!(
            line.0
                .iter()
                .any(|(text, style)| text == "bold" && style.bold)
        );
        assert!(
            line.0
                .iter()
                .any(|(text, style)| text == "code" && style.code)
        );
        let link = line.0.iter().find(|(_, style)| style.link.is_some());
        assert_eq!(
            link.map(|(text, _)| text.as_str()),
            Some("https://example.com/a")
        );
        let Block::List(Some(1), items) = &blocks[2] else {
            panic!("a numbered list: {:?}", blocks[2])
        };
        assert_eq!(words_of(&items[1].1[0]), "two");
        let Block::List(None, inner) = &items[1].1[1] else {
            panic!("the list inside")
        };
        assert_eq!(inner[0].0, Some(true));
        assert!(matches!(&blocks[3], Block::Quote(inside) if words_of(&inside[0]) == "quote"));
        assert_eq!(blocks[4], Block::Code(Language::Cpp, "int x;".into()));
        let Block::Table(sides, rows) = &blocks[5] else {
            panic!("a table")
        };
        assert_eq!(sides[..], [Align::Max, Align::Center]);
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[1][1].0[0].1.link.as_deref(), Some("PINOUT.md"));
        assert_eq!(blocks[6], Block::Rule);
        assert_eq!(words_of(&blocks[7]), "From HTML");
    }

    #[test]
    fn a_link_finds_its_heading() {
        assert_eq!(anchor("How to wire: LED & D13"), "how-to-wire-led--d13");
    }
}
