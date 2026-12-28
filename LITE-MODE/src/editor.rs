//! The Code editor tab: the sketch's files, and the chosen one to read and change. The worker does the
//! reading and writing (`edit_source` in python/worker.py); nothing else in Lite changes a sketch.
use super::code::{CodeView, Language, Mark};
use super::markdown::Page;
use super::resource_browser::file_row;
use super::{LiteApp, Palette, Tone, action_row, ask, bold, button, caption, icon};
use eframe::egui::{self, Align, RichText, Stroke};
use serde_json::{Value, json};
use std::collections::BTreeMap;

pub(super) const UNSAVED_DIALOG: &str = "Unsaved changes";
/// The largest file the editor opens and saves (`MAX_EDIT_BYTES` in python/worker.py).
const MAX_BYTES: usize = 1024 * 1024;

/// What waits until the changed files are on the disk.
type Then = Box<dyn FnOnce(&mut LiteApp, &egui::Context)>;

#[derive(Default)]
struct OpenFile {
    view: CodeView,
    /// The text on the disk, and which bytes it came from; no base until the file has loaded.
    saved: String,
    base: Option<String>,
    /// The text on its way to the disk.
    sending: Option<String>,
    /// What another program left on the disk while this file has unsaved changes: its text (none when
    /// it was deleted) and base.
    outside: Option<(Option<String>, String)>,
    error: String,
    /// A Markdown file shown as a page instead of its text.
    page: Option<Page>,
    /// The revision of the AI edit whose marks the text shows, and that its first change was shown.
    marked: String,
    shown: bool,
    /// Reject was told to drop the unsaved changes here: the disk's next text replaces them.
    drop_changes: bool,
}

impl OpenFile {
    fn new(source: &str, name: &str) -> Self {
        let mut file = Self::default();
        file.view.id = source.into();
        file.view.name = name.into();
        file.view.language = Language::of(name);
        file
    }

    fn unsaved(&self) -> bool {
        self.view.text != self.saved
    }

    fn load(&mut self, text: String, base: String) {
        self.view.text.clone_from(&text);
        self.view.changed();
        self.saved = text;
        self.base = Some(base);
        self.outside = None;
        self.drop_changes = false;
        self.unmark();
    }

    /// The marks belong to another text or edit.
    fn unmark(&mut self) {
        self.view.marks.clear();
        self.marked.clear();
    }
}

#[derive(Default)]
pub(super) struct Editor {
    open: BTreeMap<String, OpenFile>,
    pub current: String,
    pub finding: bool,
    after_save: Option<Then>,
    /// Closing Lite waits for an answer about unsaved changes.
    pub closing: bool,
}

impl Editor {
    pub fn unsaved(&self) -> bool {
        self.open.values().any(OpenFile::unsaved)
    }

    /// The Python tools ended: what was on its way did not arrive.
    pub fn disconnected(&mut self) {
        self.after_save = None;
        for file in self.open.values_mut().filter(|file| file.sending.is_some()) {
            file.sending = None;
            file.error =
                "Not saved: Lite's tools stopped. Copy your changes before closing Lite.".into();
        }
    }

    pub fn is_open(&self, name: &str) -> bool {
        self.open.contains_key(name)
    }

    /// This file has unsaved changes.
    pub fn changed(&self, name: &str) -> bool {
        self.open.get(name).is_some_and(OpenFile::unsaved)
    }

    /// Its unsaved changes were made to an older text than the disk's.
    pub fn conflicts(&self, name: &str) -> bool {
        self.open
            .get(name)
            .is_some_and(|file| file.outside.is_some())
    }

    /// Put the disk's text in place of the unsaved changes that conflict with it.
    pub fn take_outside(&mut self, name: &str) {
        if let Some(file) = self.open.get_mut(name)
            && let Some((text, base)) = file.outside.take()
        {
            match text {
                Some(text) => file.load(text, base),
                None => drop(self.open.remove(name)),
            }
        }
    }

    /// Whether the disk's next text replaces this file's unsaved changes.
    pub fn drop_changes(&mut self, name: &str, drop: bool) {
        if let Some(file) = self.open.get_mut(name) {
            file.drop_changes = drop;
        }
    }

    /// The text on screen.
    pub fn shown(&self) -> Option<&CodeView> {
        self.open.get(&self.current).map(|file| &file.view)
    }

    /// Put the cursor on a line of the file on screen and show it.
    pub fn go(&mut self, line: usize) {
        if let Some(file) = self.open.get_mut(&self.current) {
            file.view.go = Some(line);
        }
    }

    pub fn unmark(&mut self, name: &str) {
        if let Some(file) = self.open.get_mut(name) {
            file.unmark();
        }
    }

    #[cfg(test)]
    pub fn text(&mut self) -> &mut String {
        &mut self
            .open
            .get_mut(&self.current)
            .expect("an open file")
            .view
            .text
    }

    pub fn preview(&mut self, source: &str) {
        for (name, text) in [
            ("Blink.ino", BLINK),
            ("pins.h", "#pragma once\n\n#define LED LED_BUILTIN\n"),
            ("PINOUT.md", PINOUT),
        ] {
            let mut file = OpenFile::new(source, name);
            file.load(text.into(), "preview".into());
            self.open.insert(name.into(), file);
        }
        self.current = "Blink.ino".into();
    }

    /// The sketch's notes as a page.
    pub fn preview_page(&mut self) {
        self.current = "PINOUT.md".into();
        if let Some(file) = self.open.get_mut(&self.current) {
            file.page = Some(Page::default());
        }
    }
}

const PINOUT: &str = "# Blink's pins\n\nThe **board's own LED** and one button, *no other parts*. See [pins.h](pins.h).\n\n| Part | Pin | Mode |\n|:-----|:---:|-----:|\n| LED | `LED_BUILTIN` | Output |\n| Button | `2` | Input with pull-up |\n\n## Wiring\n\n1. Button to **GND**\n2. Button to pin `2`\n   - no resistor needed\n   - 10 cm of wire is enough\n\n- [x] LED blinks\n- [ ] Button read\n\n> Keep the button wire away from the antenna.\n\n```cpp\npinMode(2, INPUT_PULLUP); // reads LOW when pressed\n```\n\n---\n\nMore at https://docs.arduino.cc or <https://www.arduino.cc>.\n";
const BLINK: &str = "#include <Arduino.h>\n#include \"pins.h\"\n\n// Blinks the board's own LED and says so.\nconst unsigned long PAUSE = 500;\n\nvoid setup() {\n  Serial.begin(115200);\n  pinMode(LED, OUTPUT);\n}\n\nvoid loop() {\n  digitalWrite(LED, HIGH);\n  Serial.println(\"LED on\");\n  delay(PAUSE);\n  digitalWrite(LED, LOW);\n  delay(PAUSE);\n}\n";

/// Which part of the file list a file belongs to: `GROUPS`, in their order.
fn group(name: &str, main: &str) -> usize {
    let extension = name.rsplit_once('.').map_or("", |(_, extension)| extension);
    if name == main {
        0
    } else if name.starts_with("data/") {
        2
    } else if matches!(
        extension.to_ascii_lowercase().as_str(),
        "md" | "txt" | "html" | "css" | "js"
    ) {
        3
    } else {
        1
    }
}

/// The sketch file a link in `name` leads to: its path from the sketch's folder, or none outside it.
fn beside(name: &str, link: &str) -> Option<String> {
    let link = link.split(['#', '?']).next().unwrap_or_default();
    if link.is_empty() || link.contains(':') || link.starts_with('/') {
        return None;
    }
    let mut parts: Vec<_> = name.split('/').collect();
    parts.pop();
    let link = link.replace("%20", " ");
    for part in link.split('/') {
        match part {
            "" | "." => (),
            ".." => drop(parts.pop()?),
            part => parts.push(part),
        }
    }
    Some(parts.join("/"))
}

const GROUPS: [&str; 4] = ["Main sketch", "Source files", "Data folder", "Notes"];

impl LiteApp {
    /// The file the sketch starts from: main.py, or the one named like the folder.
    fn main_file(&self) -> String {
        let folder = std::path::Path::new(&self.source)
            .file_name()
            .unwrap_or_default();
        let folder = folder.to_string_lossy();
        let root = || self.files.iter().filter(|name| !name.contains('/'));
        root()
            .find(|name| {
                *name == "main.py"
                    || name.rsplit_once('.').is_some_and(|(stem, extension)| {
                        stem == folder && matches!(extension, "ino" | "c" | "S")
                    })
            })
            .or_else(|| root().find(|name| name.ends_with(".ino")))
            .or_else(|| root().next())
            .or(self.files.first())
            .cloned()
            .unwrap_or_default()
    }

    pub(super) fn open_file(&mut self, name: String) {
        if self
            .editor
            .open
            .get(&name)
            .is_none_or(|file| file.base.is_none())
        {
            self.editor
                .open
                .insert(name.clone(), OpenFile::new(&self.source, &name));
            self.send(json!({"cmd": "source_open", "name": name}));
        }
        self.editor.current = name;
    }

    /// The sketch changed on the disk: ask what each open file holds now.
    pub(super) fn recheck_files(&mut self) {
        let files = &self.files;
        let mut asked = Vec::new();
        self.editor.open.retain(|name, file| {
            if files.contains(name) {
                asked.push(json!({"cmd": "source_open", "name": name, "base": file.base}));
            } else if file.unsaved() {
                file.outside = Some((None, String::new()));
            } else {
                return false;
            }
            true
        });
        for request in asked {
            self.send(request);
        }
    }

    pub(super) fn source_event(&mut self, data: &Value) {
        let Some(file) = data["name"]
            .as_str()
            .and_then(|name| self.editor.open.get_mut(name))
        else {
            return;
        };
        let text = data["text"].as_str().map(str::to_owned);
        let base = data["base"].as_str().unwrap_or_default().to_owned();
        let sent = if data["saving"] == true {
            file.sending.take()
        } else {
            None
        };
        file.error = data["error"].as_str().unwrap_or_default().to_owned();
        if data["saved"] == true {
            file.saved = sent.unwrap_or_default();
            file.base = Some(base);
            file.outside = None;
        } else if text.is_some() || data["conflict"] == true {
            match text {
                _ if file.base.as_ref() == Some(&base) => file.outside = None, // A save got there first.
                Some(text) if !file.unsaved() || file.drop_changes || text == file.view.text => {
                    file.load(text, base)
                }
                text => file.outside = Some((text, base)),
            }
        } else if file.error.is_empty() {
            file.outside = None; // The disk is back to what these changes started from.
        }
    }

    /// Send every changed file to the disk, except one that waits for the user's choice.
    pub(super) fn save_files(&mut self) {
        let mut saves = Vec::new();
        for (name, file) in &mut self.editor.open {
            if !file.unsaved() || file.sending.is_some() || file.outside.is_some() {
                continue;
            }
            file.error.clear();
            if file.view.text.len() > MAX_BYTES {
                file.error = "Not saved: the text is larger than 1 MB.".into();
            } else {
                saves.push((name.clone(), file.base.clone(), file.view.text.clone()));
            }
        }
        for (name, base, text) in saves {
            let sent =
                self.send(json!({"cmd": "source_save", "name": name, "base": base, "text": text}));
            if let Some(file) = self.editor.open.get_mut(&name) {
                if sent {
                    file.sending = Some(text);
                } else {
                    file.error = "Not saved: Lite's tools are not running.".into();
                }
            }
        }
    }

    /// Save every changed file, then run `then`; a file that cannot be saved is shown instead.
    pub(super) fn save_then(&mut self, then: impl FnOnce(&mut Self, &egui::Context) + 'static) {
        self.save_files();
        self.editor.after_save = Some(Box::new(then));
    }

    pub(super) fn finish_saves(&mut self, ctx: &egui::Context) {
        if self.editor.open.values().any(|file| file.sending.is_some()) {
            return;
        }
        let Some(then) = self.editor.after_save.take() else {
            return;
        };
        let failed =
            |file: &&OpenFile| file.outside.is_some() || (file.unsaved() && !file.error.is_empty());
        if let Some(file) = self.editor.open.values().find(failed) {
            self.editor.current = file.view.name.clone();
            (self.code_tab, self.compact_controls) = (true, false);
            self.project_dialog = false;
        } else {
            then(self, ctx);
        }
    }

    /// The tab's own part of the pane, `height` points of it.
    pub(super) fn code_editor(&mut self, ui: &mut egui::Ui, height: f32) {
        if self.files.is_empty() {
            ui.label("Open a sketch to see and edit its files here.");
            return;
        }
        let current = &self.editor.current;
        if !self.editor.open.contains_key(current) && !self.review.is_deleted(current) {
            self.open_file(self.main_file());
        }
        let size = egui::vec2(ui.available_width(), height);
        if size.x < 620.0 {
            self.code_column(ui, height, true);
            return;
        }
        ui.horizontal_top(|ui| {
            ui.allocate_ui_with_layout(
                egui::vec2(196.0, height),
                egui::Layout::top_down(Align::Min),
                |ui| self.file_list(ui, height, false),
            );
            ui.allocate_ui_with_layout(
                egui::vec2(ui.available_width(), height),
                egui::Layout::top_down(Align::Min),
                |ui| self.code_column(ui, height, false),
            );
        });
    }

    /// The sketch's files in their groups, `height` points of them or fewer, and the way to their folder.
    fn file_list(&mut self, ui: &mut egui::Ui, height: f32, shrink: bool) {
        let palette = Palette::from_context(ui.ctx());
        let main = self.main_file();
        let mut chosen = None;
        egui::ScrollArea::vertical()
            .id_salt("sketch-files")
            .auto_shrink([false, shrink])
            .max_height((height - 42.0).max(40.0))
            .show(ui, |ui| {
                ui.spacing_mut().item_spacing.y = 2.0;
                let gone = self
                    .editor
                    .open
                    .keys()
                    .chain(self.review.deleted())
                    .filter(|name| !self.files.contains(name));
                let mut files: Vec<_> = self.files.iter().chain(gone).collect();
                files.sort_by_key(|name| (group(name, &main), *name));
                files.dedup();
                let mut last = GROUPS.len();
                for name in files {
                    let part = group(name, &main);
                    if part != last {
                        ui.add_space(if last == GROUPS.len() { 0.0 } else { 6.0 });
                        caption(ui, GROUPS[part]);
                        last = part;
                    }
                    let label = name.strip_prefix("data/").unwrap_or(name);
                    let row = file_row(ui, label, *name == self.editor.current);
                    if self.editor.open.get(name).is_some_and(OpenFile::unsaved) {
                        let place = row.rect.right_center() - egui::vec2(9.0, 0.0);
                        ui.painter().circle_filled(place, 3.5, palette.ink);
                    } else if self.review.edit(name).is_some() {
                        let place = row.rect.right_center() - egui::vec2(11.0, 0.0);
                        let place = egui::Rect::from_center_size(place, egui::Vec2::splat(15.0));
                        egui::Image::new(icon("ai"))
                            .tint(palette.ink)
                            .paint_at(ui, place);
                        row.clone().on_hover_text("An AI edit waits here");
                    }
                    if row.clicked() {
                        chosen = Some(name.clone());
                    }
                }
            });
        let size = egui::vec2(ui.available_width(), 34.0);
        if button(ui, "Show in folder", "folder", Tone::Secondary, size).clicked() {
            self.open_sketch_directory(ui.ctx());
        }
        if let Some(name) = chosen {
            if self.review.is_deleted(&name) {
                self.show_edit(name);
            } else {
                self.open_file(name);
            }
        }
    }

    /// The chosen file under its name, Find and Save; a narrow pane has the file list behind the name.
    fn code_column(&mut self, ui: &mut egui::Ui, height: f32, narrow: bool) {
        let palette = Palette::from_context(ui.ctx());
        let top = ui.cursor().top();
        let name = self.editor.current.clone();
        let modal = ui.ctx().memory(|memory| memory.top_modal_layer().is_some());
        let mut find = !modal
            && ui.input_mut(|input| input.consume_key(egui::Modifiers::COMMAND, egui::Key::F));
        self.editor.finding |= find;
        let row = egui::vec2(ui.available_width(), 34.0);
        ui.allocate_ui_with_layout(row, egui::Layout::right_to_left(Align::Center), |ui| {
            let unsaved = self.editor.unsaved();
            ui.add_enabled_ui(unsaved, |ui| {
                let save = button(ui, "Save", "", Tone::Primary, egui::vec2(68.0, 34.0))
                    .on_hover_text("Save every changed file (Ctrl+S)")
                    .on_disabled_hover_text("Everything is saved");
                if save.clicked() {
                    self.save_files();
                }
            });
            if let Some(file) = self.editor.open.get_mut(&name)
                && file.view.language == Language::Markdown
                && file.base.is_some()
            {
                let (label, hint) = if file.page.is_some() {
                    ("Edit", "Back to the text")
                } else {
                    ("Preview", "Show this file as a page")
                };
                if button(ui, label, "", Tone::Secondary, egui::vec2(82.0, 34.0))
                    .on_hover_text(hint)
                    .clicked()
                {
                    file.page = match file.page {
                        Some(_) => None,
                        None => Some(Page::default()),
                    };
                    self.editor.finding = false;
                }
            }
            if button(ui, "Find", "", Tone::Secondary, egui::vec2(64.0, 34.0))
                .on_hover_text("Find in this file (Ctrl+F)")
                .clicked()
            {
                self.editor.finding = !self.editor.finding;
                find = self.editor.finding;
            }
            if self.editor.finding
                && let Some(file) = self.editor.open.get(&name)
            {
                ui.label(RichText::new(file.view.count()).color(palette.muted));
            }
            if narrow {
                let list = 420.0_f32.min(ui.ctx().content_rect().height() * 0.6);
                egui::ComboBox::from_id_salt("sketch-file")
                    .width(ui.available_width())
                    .height(list + 40.0)
                    .truncate()
                    .selected_text(RichText::new(&name).strong())
                    .show_ui(ui, |ui| self.file_list(ui, list, true));
            } else {
                ui.with_layout(egui::Layout::left_to_right(Align::Center), |ui| {
                    ui.add(egui::Label::new(RichText::new(&name).font(bold(14.0))).truncate());
                });
            }
        });
        // The bar below asks about a file in review.
        if self.review.edit(&name).is_none() {
            self.file_notice(ui, &name);
        }
        self.mark_edit(&name);
        let chrome = 20.0; // The frame's margins and rim.
        let reading = |ui: &egui::Ui| {
            let used = ui.cursor().top() - top;
            (height - used - chrome).max(32.0).floor()
        };
        let Some(file) = self.editor.open.get_mut(&name) else {
            if self.review.is_deleted(&name) {
                let height = reading(ui);
                self.review.gone.code(ui, height, false, false);
            }
            return;
        };
        if self.editor.finding {
            // Find works in the text.
            file.page = None;
            file.view.focus_find |= find;
            file.view.tools(ui, !modal);
            if !modal && ui.input(|input| input.key_pressed(egui::Key::Escape)) {
                file.view.close_find();
                self.editor.finding = false;
            }
        }
        if file.base.is_none() {
            if file.error.is_empty() {
                ui.label(RichText::new("Opening…").color(palette.muted));
            }
            return;
        }
        let reading = reading(ui);
        let Some(page) = &mut file.page else {
            file.view.code(ui, reading, false, true);
            return;
        };
        let Some(target) = page.show(ui, &file.view, reading) else {
            return;
        };
        if let Some(path) = beside(&name, &target)
            && self.files.contains(&path)
        {
            self.open_file(path);
        } else if target.starts_with("https://") || target.starts_with("http://") {
            if let Err(error) = crate::desktop::open_url(&target) {
                self.error = error;
            }
        } else {
            self.error = format!("{target} is not one of this sketch's files.");
        }
    }

    /// Show the AI edit in review in the file's own text, starting at its first change.
    fn mark_edit(&mut self, name: &str) {
        let Some(file) = self.editor.open.get_mut(name) else {
            return;
        };
        let Some(edit) = self.review.edit(name) else {
            if !file.marked.is_empty() {
                file.unmark();
            }
            file.shown = false;
            return;
        };
        // The text may still be on its way: marks belong to exactly one.
        if file.base.as_ref() != Some(&edit.base) || file.marked == edit.revision {
            return;
        }
        file.view.marks = edit.marks();
        file.marked.clone_from(&edit.revision);
        if file.unsaved() {
            file.view.shift_marks(&file.saved);
        }
        let next = self.review.next.take();
        let change = next.or((!file.shown).then_some(0));
        file.shown = true;
        if let Some(change) = change {
            file.page = None;
            let last = file.view.marks.last().map_or(0, |mark| mark.change);
            let mark = |mark: &&Mark| mark.change == change.min(last);
            file.view.go = file.view.marks.iter().find(mark).map(|mark| mark.first);
        }
    }

    /// Why the file could not be read or saved, or the choice between two versions of it.
    fn file_notice(&mut self, ui: &mut egui::Ui, name: &str) {
        let Some(file) = self.editor.open.get_mut(name) else {
            return;
        };
        let text = match &file.outside {
            Some((Some(_), _)) => {
                format!("{name} changed outside Lite, and it has unsaved changes here.")
            }
            Some((None, _)) => {
                format!("{name} was deleted outside Lite, and it has unsaved changes here.")
            }
            None if file.error.is_empty() => return,
            None => file.error.clone(),
        };
        let palette = Palette::from_context(ui.ctx());
        let (mut keep, mut take) = (false, false);
        egui::Frame::new()
            .fill(palette.surface)
            .stroke(Stroke::new(2.0_f32, palette.border))
            .inner_margin(8)
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.add(egui::Label::new(text).wrap());
                if let Some((outside, _)) = &file.outside {
                    let (label, hint) = if outside.is_some() {
                        (
                            "Load the new one",
                            "Show the version on the disk. Ctrl+Z brings your changes back.",
                        )
                    } else {
                        ("Close it", "Drop the unsaved changes")
                    };
                    action_row(ui, ui.available_width() < 260.0, 34.0, |ui| {
                        keep = button(ui, "Keep mine", "", Tone::Primary, egui::vec2(104.0, 34.0))
                            .on_hover_text("Save your version over the one on the disk")
                            .clicked();
                        take = button(ui, label, "", Tone::Secondary, egui::vec2(148.0, 34.0))
                            .on_hover_text(hint)
                            .clicked();
                    });
                }
            });
        if keep && let Some((_, base)) = file.outside.take() {
            file.base = Some(base);
            self.save_files();
        } else if take && let Some((text, base)) = file.outside.take() {
            match text {
                Some(text) => file.load(text, base),
                None => drop(self.editor.open.remove(name)),
            }
        }
    }

    /// Where the cursor is, in the row under the code.
    pub(super) fn code_status(&self, ui: &mut egui::Ui) {
        if let Some(file) = self.editor.open.get(&self.editor.current)
            && file.base.is_some()
            && file.page.is_none()
        {
            let (line, column) = file.view.cursor;
            ui.label(format!("Line {line}, column {column}"));
        }
    }

    /// Closing Lite with unsaved changes: save them, drop them or stay.
    pub(super) fn unsaved_question(&mut self, ctx: &egui::Context) {
        if !self.editor.closing {
            return;
        }
        let changed = self.editor.open.iter().filter(|(_, file)| file.unsaved());
        let names: Vec<_> = changed.map(|(name, _)| name.as_str()).collect();
        let answers = [
            ("Save", Tone::Primary),
            ("Don't save", Tone::Secondary),
            ("Cancel", Tone::Secondary),
        ];
        let question = "Save your changes before closing?";
        let Some(answer) = ask(ctx, UNSAVED_DIALOG, question, &names.join(", "), &answers) else {
            return;
        };
        self.editor.closing = false;
        match answer {
            0 => self.save_then(|_, ctx| ctx.send_viewport_cmd(egui::ViewportCommand::Close)),
            1 => {
                self.editor = Editor::default();
                ctx.send_viewport_cmd(egui::ViewportCommand::Close);
            }
            _ => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::{Event, verification::frame_of};
    use super::*;

    const SIZE: egui::Vec2 = egui::vec2(900.0, 500.0);

    fn send(app: &mut LiteApp, event: &str, mut data: Value) {
        data["path"] = json!("/s/Blink");
        app.event(Event {
            event: event.into(),
            data,
        });
    }

    fn answer(app: &mut LiteApp, base: &str, text: Value) {
        send(
            app,
            "source",
            json!({"name": "Blink.ino", "saving": false, "base": base, "text": text}),
        );
    }

    fn opened(ctx: &egui::Context) -> LiteApp {
        let mut app = LiteApp::with_context(ctx, true);
        send(
            &mut app,
            "project",
            json!({"files": ["pins.h", "data/index.html", "Blink.ino", "README.md"]}),
        );
        assert_eq!(app.main_file(), "Blink.ino");
        app.open_file("Blink.ino".into());
        assert_eq!(
            app.requests,
            [json!({"cmd": "source_open", "name": "Blink.ino"})]
        );
        answer(&mut app, "1", json!("void setup() {}\n"));
        assert_eq!(app.editor.text(), "void setup() {}\n");
        app.requests.clear();
        app
    }

    /// Show the editor and click what says `label`.
    fn click(ctx: &egui::Context, app: &mut LiteApp, label: &str) {
        let mut show = |place| {
            frame_of(ctx, SIZE, place, |ctx| {
                egui::CentralPanel::default().show(ctx, |ui| app.code_editor(ui, 460.0));
            })
        };
        let texts = show(None);
        let place = texts.iter().find(|(text, _)| text == label);
        let place = place
            .unwrap_or_else(|| panic!("{label} in {texts:?}"))
            .1
            .center();
        show(Some(place));
    }

    #[test]
    fn a_markdown_file_shows_as_a_page_and_its_links_open() {
        let ctx = egui::Context::default();
        let mut app = opened(&ctx);
        let texts = |app: &mut LiteApp| {
            let shown = frame_of(&ctx, SIZE, None, |ctx| {
                egui::CentralPanel::default().show(ctx, |ui| app.code_editor(ui, 460.0));
            });
            shown.into_iter().map(|(text, _)| text).collect::<Vec<_>>()
        };
        assert!(
            !texts(&mut app).contains(&"Preview".into()),
            "a sketch has no page"
        );
        app.open_file("README.md".into());
        let source = "# Pins\n\n[pins.h](./pins.h)\n\n[out](../secret.h)\n";
        send(
            &mut app,
            "source",
            json!({"name": "README.md", "base": "1", "text": source}),
        );
        click(&ctx, &mut app, "Preview");
        assert!(app.editor.open["README.md"].page.is_some());
        let shown = texts(&mut app);
        assert!(
            shown.contains(&"Pins".into()) && shown.contains(&"Edit".into()),
            "{shown:?}"
        );
        assert!(!app.editor.unsaved(), "looking changes nothing");
        app.requests.clear();
        click(&ctx, &mut app, "out");
        assert!(app.requests.is_empty() && app.error.contains("not one of this sketch's files"));
        click(&ctx, &mut app, "pins.h"); // The file list's own row comes first.
        assert_eq!(app.editor.current, "pins.h");
        app.open_file("README.md".into());
        click(&ctx, &mut app, "Edit");
        assert_eq!(app.editor.text(), source);
        assert_eq!(beside("docs/a.md", "../pins.h#x"), Some("pins.h".into()));
        assert_eq!(beside("a.md", "../pins.h"), None);
        assert_eq!(beside("a.md", "https://example.com"), None);
    }

    #[test]
    fn a_build_waits_until_the_changed_files_are_saved() {
        let ctx = egui::Context::default();
        let mut app = opened(&ctx);
        app.editor.text().push_str("// more\n");
        let sent = app.next_id;
        app.action("compile");
        app.finish_saves(&ctx);
        let save = |base: &str, text: &str| json!({"cmd": "source_save", "name": "Blink.ino", "base": base, "text": text});
        assert_eq!(app.requests, [save("1", "void setup() {}\n// more\n")]);
        app.editor.text().push('\n'); // Typed while the first save was on its way.
        send(
            &mut app,
            "source",
            json!({"name": "Blink.ino", "saving": true, "saved": true, "base": "2"}),
        );
        assert!(app.editor.unsaved());
        app.finish_saves(&ctx);
        assert_eq!(
            app.requests[1..],
            [save("2", "void setup() {}\n// more\n\n")]
        );
        assert_eq!(app.next_id, sent, "the build waits for what is on its way");
        send(
            &mut app,
            "source",
            json!({"name": "Blink.ino", "saving": true, "saved": true, "base": "3"}),
        );
        app.finish_saves(&ctx);
        assert!(!app.editor.unsaved());
        assert_eq!(app.next_id, sent + 1, "and starts once");
        app.finish_saves(&ctx);
        assert_eq!(app.next_id, sent + 1);
    }

    #[test]
    fn a_version_from_outside_never_replaces_unsaved_changes() {
        let ctx = egui::Context::default();
        let mut app = opened(&ctx);
        send(&mut app, "project:files", json!({"files": ["Blink.ino"]}));
        assert_eq!(
            app.requests,
            [json!({"cmd": "source_open", "name": "Blink.ino", "base": "1"})]
        );
        answer(&mut app, "2", json!("// theirs\n"));
        assert_eq!(
            app.editor.text(),
            "// theirs\n",
            "an unedited file follows the disk"
        );
        *app.editor.text() = "// mine\n".into();
        answer(&mut app, "2", json!("// theirs\n"));
        assert!(
            app.editor.open["Blink.ino"].outside.is_none(),
            "the version the changes started from"
        );
        answer(&mut app, "3", json!("// newer\n"));
        assert_eq!(app.editor.text(), "// mine\n");
        app.requests.clear();
        // A build stops at the choice instead of leaving the changes out.
        let sent = app.next_id;
        app.action("upload");
        app.finish_saves(&ctx);
        assert!(app.code_tab && app.requests.is_empty() && app.next_id == sent);
        click(&ctx, &mut app, "Keep mine");
        assert_eq!(
            app.requests,
            [json!({"cmd": "source_save", "name": "Blink.ino", "base": "3", "text": "// mine\n"})]
        );
        // Deleted before that save arrived.
        send(
            &mut app,
            "source",
            json!({"name": "Blink.ino", "saving": true, "conflict": true, "base": ""}),
        );
        assert_eq!(app.editor.text(), "// mine\n");
        click(&ctx, &mut app, "Close it");
        assert!(!app.editor.unsaved());
    }

    #[test]
    fn a_failed_save_keeps_the_changes_and_says_why() {
        let ctx = egui::Context::default();
        let mut app = opened(&ctx);
        app.editor.text().push('x');
        app.save_files();
        send(
            &mut app,
            "source",
            json!({"name": "Blink.ino", "saving": true, "error": "The disk is full."}),
        );
        assert!(app.editor.unsaved() && app.editor.open["Blink.ino"].error == "The disk is full.");
        app.save_files();
        app.event(Event {
            event: "fatal".into(),
            data: json!({"message": "gone"}),
        });
        assert!(
            app.editor.unsaved() && app.editor.open["Blink.ino"].error.starts_with("Not saved")
        );
        app.editor.text().push_str(&"x".repeat(MAX_BYTES));
        app.requests.clear();
        app.save_files();
        assert!(app.requests.is_empty() && app.editor.open["Blink.ino"].error.contains("1 MB"));
    }

    #[test]
    fn closing_lite_asks_about_unsaved_changes() {
        let ctx = egui::Context::default();
        let mut app = opened(&ctx);
        let close = |app: &mut LiteApp| {
            let mut raw = egui::RawInput::default();
            let window = raw.viewports.get_mut(&egui::ViewportId::ROOT).unwrap();
            window.events.push(egui::ViewportEvent::Close);
            let output = ctx.run(raw, |ctx| app.update_ui(ctx, None));
            let commands = &output.viewport_output[&egui::ViewportId::ROOT].commands;
            !commands.contains(&egui::ViewportCommand::CancelClose)
        };
        assert!(close(&mut app));
        app.editor.text().push('x');
        assert!(!close(&mut app) && app.editor.closing);
        let mut show = |place| frame_of(&ctx, SIZE, place, |ctx| app.unsaved_question(ctx));
        let texts = show(None);
        assert!(
            texts.iter().any(|(text, _)| text == "Blink.ino"),
            "{texts:?}"
        );
        let discard = texts
            .iter()
            .find(|(text, _)| text == "Don't save")
            .unwrap()
            .1
            .center();
        show(Some(discard));
        assert!(close(&mut app), "nothing is left to ask about");
    }
}
