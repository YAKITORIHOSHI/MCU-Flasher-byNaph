//! Accept and Reject for what an AI CLI in the terminal changed: one bar under the pane, and the changes in the
//! code editor's own text. The worker finds the edits and decides them (python/review.py); the counting here is
//! Main's (src/editor/index.html), so 1/3 means the same change in both apps.
use super::code::{CodeView, Kind, Mark};
use super::{LiteApp, Palette, Tone, ask, bold, button, icon};
use eframe::egui::{self, Align, Color32, RichText, Sense, Stroke};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::BTreeMap;

pub(super) const REJECT_DIALOG: &str = "Reject AI edit";
const BAR: f32 = 46.0;
const MESSAGE: f32 = 20.0;

/// One file's edit, as the worker sends it.
#[derive(Clone, Default, Deserialize)]
#[serde(default)]
pub(super) struct Edit {
    pub name: String,
    pub revision: String,
    /// Which bytes on the disk the marks belong to, as in `OpenFile::base`.
    pub base: String,
    pub new: bool,
    pub deleted: bool,
    /// Changes already accepted one by one; they still count, so Accept moves 1/3 to 2/3.
    accepted: usize,
    added: usize,
    modified: usize,
    removed: usize,
    changes: Vec<Mark>,
    /// A deleted file's text.
    text: String,
}

impl Edit {
    /// Its marks, each with the change it belongs to: neighbouring lines are one change, as in Main.
    pub fn marks(&self) -> Vec<Mark> {
        let mut marks = self.changes.clone();
        marks.sort_by_key(|mark| mark.first);
        let (mut change, mut last) = (0, 0);
        for (index, mark) in marks.iter_mut().enumerate() {
            if index > 0 && mark.first > last + 1 {
                change += 1;
            }
            last = last.max(mark.last);
            mark.change = change;
        }
        marks
    }
}

#[derive(Default)]
pub(super) struct Review {
    edits: BTreeMap<String, Edit>,
    /// The files that wait, in the order they were changed.
    order: Vec<String>,
    /// A deleted file's text, which the editor cannot open any more.
    pub gone: CodeView,
    /// Why the last decision failed, or what waits for this one.
    message: String,
    /// The file whose decision is on its way.
    deciding: Option<String>,
    /// After one accepted change: the change to show next.
    pub next: Option<usize>,
    /// What the worker last heard about the terminal.
    pub watching: Option<bool>,
    /// Asking before Reject drops unsaved changes in this file.
    asking: Option<String>,
}

impl Review {
    pub fn waiting(&self) -> bool {
        !self.order.is_empty()
    }

    pub fn edit(&self, name: &str) -> Option<&Edit> {
        self.edits.get(name)
    }

    /// The files an AI deleted, which are no longer in the sketch's list.
    pub fn deleted(&self) -> impl Iterator<Item = &String> {
        self.order
            .iter()
            .filter(|name| self.edits.get(*name).is_some_and(|edit| edit.deleted))
    }

    pub fn is_deleted(&self, name: &str) -> bool {
        self.edits.get(name).is_some_and(|edit| edit.deleted)
    }

    pub fn asking(&self) -> bool {
        self.asking.is_some()
    }

    /// The bar's height, or nothing while no edit waits.
    pub fn height(&self) -> f32 {
        if !self.waiting() {
            0.0
        } else if self.message.is_empty() {
            BAR
        } else {
            BAR + MESSAGE
        }
    }
}

/// The change at the cursor's line or above it, and every change's first and last line.
fn place(marks: &[Mark], line: usize) -> (usize, Vec<(usize, usize)>) {
    let mut changes: Vec<(usize, usize)> = Vec::new();
    for mark in marks {
        if let Some(change) = changes.get_mut(mark.change) {
            change.0 = change.0.min(mark.first);
            change.1 = change.1.max(mark.last);
        } else {
            changes.push((mark.first, mark.last));
        }
    }
    let at = changes
        .iter()
        .rposition(|change| change.0 <= line)
        .unwrap_or(0);
    (at, changes)
}

impl LiteApp {
    pub(super) fn review_event(&mut self, event: &str, data: &Value) {
        if event == "review:edit" {
            if let Ok(edit) = serde_json::from_value::<Edit>(data["edit"].clone()) {
                self.review.edits.insert(edit.name.clone(), edit);
            }
            return;
        }
        let first = !self.review.waiting();
        let review = &mut self.review;
        review.order = serde_json::from_value(data["waiting"].clone()).unwrap_or_default();
        review.edits.retain(|name, _| review.order.contains(name));
        review.message = data["error"].as_str().unwrap_or_default().to_owned();
        let decided = review.deciding.take();
        if !review.message.is_empty() {
            review.next = None;
            if let Some(name) = &decided {
                self.editor.drop_changes(name, false);
            }
        }
        let Some(name) = review.order.first().cloned() else {
            return;
        };
        if first {
            // A build's output and a connected serial monitor stay in view; the bar is under them.
            if self.code_tab || !(self.busy || (self.serial_tab && self.connected)) {
                self.show_edit(name);
            }
        } else if decided.is_some_and(|name| !self.review.edits.contains_key(&name)) {
            self.show_edit(name);
        }
    }

    /// Open the code editor on a file that waits. The keyboard stays where it is: the AI is in the terminal.
    pub(super) fn show_edit(&mut self, name: String) {
        (self.code_tab, self.compact_controls) = (true, false);
        self.editor.finding = false;
        if self.review.is_deleted(&name) && !self.editor.is_open(&name) {
            let edit = &self.review.edits[&name];
            if self.review.gone.name != name || self.review.gone.text != edit.text {
                self.review.gone = CodeView::gone(&self.source, &name, &edit.text);
            }
            self.review.next = None;
            self.editor.current = name;
        } else {
            self.open_file(name);
        }
    }

    /// Main's rule: nothing is built or sent from an edit that still waits.
    pub(super) fn review_blocks(&mut self, action: &str) -> bool {
        let Some(name) = self.review.order.first().cloned() else {
            return false;
        };
        let count = self.review.order.len();
        self.review.message = if count == 1 {
            format!("{action} waits: accept or reject this AI edit first.")
        } else {
            format!("{action} waits: accept or reject these {count} AI edits first.")
        };
        if !(self.code_tab && self.review.edits.contains_key(&self.editor.current)) {
            self.show_edit(name);
        }
        true
    }

    /// Tell the worker whether an AI CLI can be at work here.
    pub(super) fn watch_terminal(&mut self) {
        let on = self.terminal.alive();
        if self.ready && !self.source.is_empty() && self.review.watching != Some(on) {
            self.review.watching = Some(on);
            self.send(json!({"cmd": "review_watch", "on": on}));
        }
    }

    /// The changes of the file on screen: the one at the cursor, and each one's lines.
    fn changes_here(&self) -> (usize, Vec<(usize, usize)>) {
        self.editor
            .shown()
            .map_or((0, Vec::new()), |view| place(&view.marks, view.cursor.0))
    }

    /// Previous or next change, then the previous or next file, then around.
    fn step_edit(&mut self, forward: bool) {
        let line = self.editor.shown().map_or(0, |view| view.cursor.0);
        let (_, changes) = self.changes_here();
        let target = if forward {
            changes.iter().position(|change| change.0 > line)
        } else {
            changes.iter().rposition(|change| change.1 < line)
        };
        let end = |count: usize| if forward { 0 } else { count.saturating_sub(1) };
        if let Some(change) = target {
            self.editor.go(changes[change].0);
        } else if self.review.order.len() > 1 {
            let order = &self.review.order;
            let at = order.iter().position(|name| *name == self.editor.current);
            let count = order.len();
            let step = if forward { 1 } else { count - 1 };
            let name = order[at.map_or(0, |at| (at + step) % count)].clone();
            let edit = &self.review.edits[&name];
            // The file may still have to load; its marks take this change when they arrive.
            self.review.next = Some(if forward { 0 } else { edit.changes.len() });
            self.editor.unmark(&name);
            self.show_edit(name);
        } else if !changes.is_empty() {
            self.editor.go(changes[end(changes.len())].0);
        }
    }

    /// Send the decision on the file on screen. Accept takes the change at the cursor while there are several.
    fn decide_edit(&mut self, accept: bool, sure: bool) {
        let name = self.editor.current.clone();
        let Some(edit) = self.review.edits.get(&name).cloned() else {
            return;
        };
        let conflict = self.editor.conflicts(&name);
        if !accept && !conflict && !sure && self.editor.changed(&name) {
            self.review.asking = Some(name);
            return;
        }
        let (at, changes) = self.changes_here();
        let mut request = json!({"cmd": if accept { "review_accept" } else { "review_reject" },
            "name": name, "revision": edit.revision});
        if accept && conflict {
            // As in Main, Accept puts the AI's text in place of unsaved changes that conflict with it.
            self.editor.take_outside(&name);
        } else if accept && changes.len() > 1 {
            // Named by its first line in the AI's text, wherever typing has moved it since.
            let marks = edit.marks();
            let mark = marks.iter().find(|mark| mark.change == at);
            request["change"] = json!(mark.map(|mark| mark.first));
            self.review.next = Some(at);
        }
        if !accept && !conflict {
            self.editor.drop_changes(&name, true);
        }
        if self.send(request) {
            self.review.deciding = Some(name);
            self.review.message.clear();
        } else {
            self.review.next = None;
            self.review.message = "Not decided: Lite's tools are not running.".into();
        }
    }

    pub(super) fn reject_question(&mut self, ctx: &egui::Context) {
        let Some(name) = self.review.asking.clone() else {
            return;
        };
        let answers = [("Reject", Tone::Primary), ("Cancel", Tone::Secondary)];
        let question = "Reject the AI edit and drop your unsaved changes?";
        let Some(answer) = ask(ctx, REJECT_DIALOG, question, &name, &answers) else {
            return;
        };
        self.review.asking = None;
        if answer == 0 && self.editor.current == name {
            self.decide_edit(false, true);
        }
    }

    /// The bar: which file and change, what changed, and the decision. Other tabs only lead to the change.
    pub(super) fn review_bar(&mut self, ui: &mut egui::Ui) {
        let height = self.review.height();
        if height == 0.0 {
            return;
        }
        let palette = Palette::from_context(ui.ctx());
        let current = self.editor.current.clone();
        let here = self.code_tab && self.review.edits.contains_key(&current);
        let name = if here {
            current
        } else {
            self.review.order[0].clone()
        };
        let Some(edit) = self.review.edits.get(&name).cloned() else {
            return;
        };
        let conflict = here && self.editor.conflicts(&name);
        let area = ui
            .allocate_space(egui::vec2(ui.available_width(), height))
            .1;
        let card = egui::Rect::from_min_max(area.min, area.max - egui::vec2(3.0, 4.0));
        ui.painter()
            .rect_filled(card.translate(egui::vec2(3.0, 3.0)), 0, palette.shadow);
        ui.painter().rect(
            card,
            0,
            palette.surface,
            Stroke::new(2.0_f32, palette.border),
            egui::StrokeKind::Inside,
        );
        let mut inside = card.shrink2(egui::vec2(8.0, 3.0));
        let message = if conflict {
            "Your unsaved changes conflict with this edit. Accept replaces them; Reject keeps them."
        } else {
            self.review.message.as_str()
        };
        if !message.is_empty() {
            let row = egui::Rect::from_min_size(
                inside.min + egui::vec2(2.0, 0.0),
                egui::vec2(inside.width(), MESSAGE),
            );
            let mut line = ui.new_child(egui::UiBuilder::new().max_rect(row));
            line.add(egui::Label::new(RichText::new(message).strong()).truncate());
        }
        inside.min.y = inside.max.y - 36.0;
        let wide = inside.width();
        let free = self.review.deciding.is_none();
        let (at, changes) = if here {
            self.changes_here()
        } else {
            (0, Vec::new())
        };
        let (mut decision, mut step, mut show) = (None, None, false);
        let mut row = ui.new_child(
            egui::UiBuilder::new()
                .max_rect(inside)
                .layout(egui::Layout::right_to_left(Align::Center)),
        );
        let ui = &mut row;
        ui.spacing_mut().item_spacing.x = 6.0;
        if here {
            ui.add_enabled_ui(free, |ui| {
                let accept = button(ui, "Accept", "", Tone::Primary, egui::vec2(82.0, 34.0));
                let accept = accept.on_hover_text(if changes.len() > 1 {
                    "Accept this change; the others stay in review"
                } else {
                    "Accept the AI edit"
                });
                let reject = button(ui, "Reject", "", Tone::Secondary, egui::vec2(76.0, 34.0));
                let reject = reject.on_hover_text(if edit.new {
                    "Delete the new file"
                } else if edit.deleted {
                    "Bring the file back"
                } else if edit.accepted > 0 {
                    "Undo the changes that are not accepted yet"
                } else {
                    "Put the file back as it was before the AI edit"
                });
                if accept.clicked() {
                    decision = Some(true);
                } else if reject.clicked() {
                    decision = Some(false);
                }
            });
        } else {
            show = button(ui, "Review", "", Tone::Primary, egui::vec2(82.0, 34.0))
                .on_hover_text("Show the change in the Code editor")
                .clicked();
        }
        if wide >= 520.0 {
            for (count, sign, kind, what) in [
                (edit.removed, "-", Kind::Removed, "removed"),
                (edit.modified, "~", Kind::Modified, "changed"),
                (edit.added, "+", Kind::Added, "added"),
            ] {
                let color = if count > 0 {
                    kind.color(palette.dark)
                } else {
                    palette.muted
                };
                let text = RichText::new(format!("{sign}{count}"));
                ui.label(text.font(bold(13.0)).color(color))
                    .on_hover_text(format!("{count} {what}"));
            }
            ui.add_space(4.0);
        }
        let files = self.review.order.len();
        ui.with_layout(egui::Layout::left_to_right(Align::Center), |ui| {
            ui.spacing_mut().item_spacing.x = 6.0;
            let mark = ui.allocate_exact_size(egui::Vec2::splat(18.0), Sense::hover());
            egui::Image::new(icon("ai"))
                .tint(palette.ink)
                .paint_at(ui, mark.0);
            if wide >= 640.0 {
                let title = match (edit.new, edit.deleted) {
                    (true, _) => "AI added a file",
                    (_, true) => "AI deleted a file",
                    _ => "AI edit",
                };
                ui.label(RichText::new(title).font(bold(14.0)));
            }
            if here && (!changes.is_empty() || files > 1) {
                let mut arrow = |ui: &mut egui::Ui, forward: bool| {
                    ui.add_enabled_ui(free, |ui| {
                        let (label, hint) = if forward {
                            ("\u{203a}", "Next change")
                        } else {
                            ("\u{2039}", "Previous change")
                        };
                        if button(ui, label, "", Tone::Secondary, egui::vec2(32.0, 34.0))
                            .on_hover_text(hint)
                            .clicked()
                        {
                            step = Some(forward);
                        }
                    });
                };
                arrow(ui, false);
                let file = self.review.order.iter().position(|entry| *entry == name);
                let file = format!("file {} of {files}", file.map_or(1, |at| at + 1));
                let count = format!(
                    "{}/{}",
                    edit.accepted + at + 1,
                    edit.accepted + changes.len()
                );
                let text = match (changes.is_empty(), files > 1) {
                    (true, _) => file,
                    (false, true) if wide >= 760.0 => format!("{count} · {file}"),
                    _ => count,
                };
                ui.label(RichText::new(text).font(bold(14.0)));
                arrow(ui, true);
            } else if !here && files > 1 {
                ui.label(RichText::new(format!("{files} files")).font(bold(14.0)));
            }
            if wide >= 400.0 {
                ui.add(egui::Label::new(RichText::new(&name).color(palette.muted)).truncate())
                    .on_hover_text(&name);
            }
        });
        if let Some(accept) = decision {
            self.decide_edit(accept, false);
        } else if let Some(forward) = step {
            self.step_edit(forward);
        } else if show {
            self.show_edit(name);
        }
    }

    /// Sample edits for `--preview-review`, without a worker.
    pub(super) fn preview_review(&mut self) {
        let edit = |name: &str, changes: Value| {
            json!({"edit": {"name": name, "revision": "1", "base": "preview", "added": 1, "modified": 1,
                "removed": 2, "changes": changes}})
        };
        let blink = json!([
            {"kind": "modified", "first": 5, "last": 5, "before": ["const unsigned long PAUSE = 1000;"]},
            {"kind": "removed", "first": 12, "last": 12, "before": ["// The LED stays on for one second,", "// then off for one."]},
            {"kind": "added", "first": 14, "last": 14}
        ]);
        self.review_event("review:edit", &edit("Blink.ino", blink));
        let pins = json!([{"kind": "added", "first": 3, "last": 3}]);
        self.review_event("review:edit", &edit("pins.h", pins));
        self.review_event("review", &json!({"waiting": ["Blink.ino", "pins.h"]}));
    }
}

impl Kind {
    /// Main's colors for a change: its sign and rim, and thinly behind the lines.
    pub fn color(self, dark: bool) -> Color32 {
        match (self, dark) {
            (Self::Added, true) => Color32::from_rgb(126, 231, 135),
            (Self::Modified, true) => Color32::from_rgb(121, 192, 255),
            (Self::Removed, true) => Color32::from_rgb(255, 123, 114),
            (Self::Added, false) => Color32::from_rgb(26, 127, 55),
            (Self::Modified, false) => Color32::from_rgb(9, 105, 218),
            (Self::Removed, false) => Color32::from_rgb(207, 34, 46),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::{Event, verification::frame_of};
    use super::*;

    const SIZE: egui::Vec2 = egui::vec2(900.0, 560.0);
    const TEXT: &str = "one\nTWO\nthree\nfour\nseven\nadded\neight\n";

    fn send(app: &mut LiteApp, event: &str, mut data: Value) {
        data["path"] = json!("/s/Blink");
        app.event(Event {
            event: event.into(),
            data,
        });
    }

    /// The worker's answer to `source_open`.
    fn source(app: &mut LiteApp, name: &str, base: &str, text: &str) {
        send(
            app,
            "source",
            json!({"name": name, "saving": false, "base": base, "text": text}),
        );
    }

    fn edit(app: &mut LiteApp, name: &str, revision: &str, base: &str, more: Value) {
        let mut edit = json!({"name": name, "revision": revision, "base": base});
        edit.as_object_mut()
            .unwrap()
            .extend(more.as_object().unwrap().clone());
        send(app, "review:edit", json!({"edit": edit}));
    }

    fn waiting(app: &mut LiteApp, names: &[&str], error: &str) {
        send(app, "review", json!({"waiting": names, "error": error}));
    }

    fn three() -> Value {
        json!({"added": 1, "modified": 1, "removed": 2, "changes": [
            {"kind": "modified", "first": 2, "last": 2, "before": ["two"]},
            {"kind": "removed", "first": 5, "last": 5, "before": ["five", "six"]},
            {"kind": "added", "first": 7, "last": 7}]})
    }

    /// The pane as the window shows it; clicks what says `label`.
    fn show(ctx: &egui::Context, app: &mut LiteApp, label: Option<&str>) -> Vec<String> {
        let mut frame = |place| {
            frame_of(ctx, SIZE, place, |ctx| {
                egui::CentralPanel::default().show(ctx, |ui| app.monitor(ui));
                app.reject_question(ctx);
            })
        };
        let mut texts = frame(None);
        if let Some(label) = label {
            let place = texts.iter().rfind(|(text, _)| text == label);
            let place = place.unwrap_or_else(|| panic!("{label} in {texts:?}")).1;
            texts = frame(Some(place.center()));
        }
        texts.into_iter().map(|(text, _)| text).collect()
    }

    fn opened(ctx: &egui::Context) -> LiteApp {
        let mut app = LiteApp::with_context(ctx, true);
        send(
            &mut app,
            "project",
            json!({"files": ["Blink.ino", "pins.h", "extra.cpp"]}),
        );
        app.requests.clear();
        app
    }

    #[test]
    fn accept_takes_one_change_after_another() {
        let ctx = egui::Context::default();
        let mut app = opened(&ctx);
        assert_eq!(app.review.height(), 0.0);
        edit(&mut app, "Blink.ino", "1", "b", three());
        waiting(&mut app, &["Blink.ino"], "");
        assert!(app.code_tab, "the edit comes into view");
        source(&mut app, "Blink.ino", "b", TEXT);
        app.requests.clear();
        let texts = show(&ctx, &mut app, None);
        for text in ["AI edit", "1/3", "+1", "~1", "-2", "Accept", "Reject"] {
            assert!(texts.contains(&text.to_owned()), "{text} in {texts:?}");
        }
        assert!(texts.contains(&"five".into()) && texts.contains(&"six".into()));
        assert_eq!(app.editor.shown().unwrap().cursor.0, 2, "the first change");
        assert!(show(&ctx, &mut app, Some("\u{203a}")).contains(&"2/3".into()));
        assert!(show(&ctx, &mut app, Some("\u{203a}")).contains(&"3/3".into()));
        assert!(show(&ctx, &mut app, Some("\u{203a}")).contains(&"1/3".into()));
        assert!(show(&ctx, &mut app, Some("\u{2039}")).contains(&"3/3".into()));
        assert!(show(&ctx, &mut app, Some("\u{2039}")).contains(&"2/3".into()));
        show(&ctx, &mut app, Some("Accept"));
        let accept =
            json!({"cmd": "review_accept", "name": "Blink.ino", "revision": "1", "change": 5});
        assert_eq!(app.requests, [accept]);
        show(&ctx, &mut app, Some("Accept"));
        assert_eq!(app.requests.len(), 1, "one decision at a time");
        // The others stay in review, and the next one is on screen.
        let rest = json!({"accepted": 1, "added": 1, "modified": 1, "changes": [
            {"kind": "modified", "first": 2, "last": 2, "before": ["two"]},
            {"kind": "added", "first": 7, "last": 7}]});
        edit(&mut app, "Blink.ino", "2", "b", rest);
        waiting(&mut app, &["Blink.ino"], "");
        let texts = show(&ctx, &mut app, None);
        assert!(texts.contains(&"3/3".into()) && !texts.contains(&"five".into()));
        assert_eq!(app.editor.shown().unwrap().cursor.0, 7);
        show(&ctx, &mut app, Some("Reject"));
        assert_eq!(
            app.requests[1],
            json!({"cmd": "review_reject", "name": "Blink.ino", "revision": "2"})
        );
        source(
            &mut app,
            "Blink.ino",
            "c",
            "one\ntwo\nthree\nfour\nseven\neight\n",
        );
        waiting(&mut app, &[], "");
        let texts = show(&ctx, &mut app, None);
        assert!(!texts.contains(&"Accept".into()), "the bar is gone");
        assert!(app.editor.shown().unwrap().marks.is_empty());
    }

    #[test]
    fn every_file_gets_its_turn_and_builds_wait() {
        let ctx = egui::Context::default();
        let mut app = opened(&ctx);
        app.busy = true;
        edit(
            &mut app,
            "extra.cpp",
            "1",
            "x",
            json!({"new": true, "added": 1,
            "changes": [{"kind": "added", "first": 1, "last": 1}]}),
        );
        edit(
            &mut app,
            "old.h",
            "2",
            "",
            json!({"deleted": true, "removed": 1, "text": "#define OLD\n"}),
        );
        waiting(&mut app, &["extra.cpp", "old.h"], "");
        assert!(!app.code_tab, "a build's output stays in view");
        let texts = show(&ctx, &mut app, None);
        assert!(texts.contains(&"2 files".into()) && !texts.contains(&"Accept".into()));
        show(&ctx, &mut app, Some("Review"));
        assert!(app.code_tab && app.editor.current == "extra.cpp");
        source(&mut app, "extra.cpp", "x", "int extra;\n");
        app.busy = false;
        app.code_tab = false;
        app.requests.clear();
        let sent = app.next_id;
        app.action("compile");
        assert!(app.code_tab && app.next_id == sent && app.requests.is_empty());
        let texts = show(&ctx, &mut app, None);
        let waits = "Compile waits: accept or reject these 2 AI edits first.";
        assert!(texts.contains(&waits.into()), "{texts:?}");
        assert!(texts.contains(&"AI added a file".into()));
        assert!(texts.contains(&"1/1 · file 1 of 2".into()), "{texts:?}");
        let texts = show(&ctx, &mut app, Some("\u{203a}"));
        assert_eq!(app.editor.current, "old.h");
        assert!(texts.contains(&"AI deleted a file".into()));
        assert!(texts.contains(&"file 2 of 2".into()), "{texts:?}");
        assert!(texts.iter().any(|text| text.contains("#define OLD")));
        show(&ctx, &mut app, Some("Accept"));
        assert_eq!(
            app.requests,
            [json!({"cmd": "review_accept", "name": "old.h", "revision": "2"})]
        );
        waiting(&mut app, &["extra.cpp"], "");
        show(&ctx, &mut app, None);
        assert_eq!(app.editor.current, "extra.cpp", "the next file");
        waiting(&mut app, &["extra.cpp"], "extra.cpp just changed again.");
        assert!(show(&ctx, &mut app, None).contains(&"extra.cpp just changed again.".into()));
    }

    #[test]
    fn the_users_own_typing_is_never_lost_without_a_question() {
        let ctx = egui::Context::default();
        let mut app = opened(&ctx);
        app.code_tab = true;
        app.open_file("Blink.ino".into());
        source(&mut app, "Blink.ino", "a", "one\n");
        // Typed before the AI's edit arrived.
        *app.editor.text() = "one\nmine\n".into();
        source(&mut app, "Blink.ino", "b", TEXT);
        edit(&mut app, "Blink.ino", "1", "b", three());
        waiting(&mut app, &["Blink.ino"], "");
        app.requests.clear();
        let texts = show(&ctx, &mut app, None);
        assert!(
            texts
                .iter()
                .any(|text| text.contains("unsaved changes conflict"))
        );
        show(&ctx, &mut app, Some("Reject"));
        source(&mut app, "Blink.ino", "a", "one\n");
        waiting(&mut app, &[], "");
        assert_eq!(app.editor.text(), "one\nmine\n", "Reject keeps them");
        source(&mut app, "Blink.ino", "b", TEXT);
        edit(&mut app, "Blink.ino", "2", "b", three());
        waiting(&mut app, &["Blink.ino"], "");
        app.requests.clear();
        show(&ctx, &mut app, Some("Accept"));
        assert_eq!(app.editor.text(), TEXT, "Accept replaces them");
        assert_eq!(
            app.requests[0]["change"],
            Value::Null,
            "with the whole edit"
        );
        waiting(&mut app, &[], "");

        // Typed during the review: the marks move along, and Accept still names the AI's line.
        edit(&mut app, "Blink.ino", "3", "b", three());
        waiting(&mut app, &["Blink.ino"], "");
        show(&ctx, &mut app, None);
        let typed = format!("// mine\n{TEXT}");
        app.editor.text().clone_from(&typed);
        app.editor.unmark("Blink.ino"); // The field moves them itself; this text came from outside it.
        show(&ctx, &mut app, None);
        let lines: Vec<_> = app
            .editor
            .shown()
            .unwrap()
            .marks
            .iter()
            .map(|mark| mark.first)
            .collect();
        assert_eq!(lines, [3, 6, 8]);
        app.requests.clear();
        app.editor.go(8);
        show(&ctx, &mut app, None);
        show(&ctx, &mut app, Some("Accept"));
        assert_eq!(app.requests[0]["change"], 7);
        assert_eq!(app.editor.text(), &typed);
        waiting(&mut app, &["Blink.ino"], "");
        app.requests.clear();
        show(&ctx, &mut app, Some("Reject"));
        assert!(app.review.asking() && app.requests.is_empty());
        show(&ctx, &mut app, Some("Cancel"));
        assert!(!app.review.asking() && app.requests.is_empty());
        app.review.asking = Some("Blink.ino".into());
        show(&ctx, &mut app, None);
        app.review.asking = None;
        app.decide_edit(false, true);
        assert_eq!(app.requests[0]["cmd"], "review_reject");
        source(&mut app, "Blink.ino", "a", "one\n");
        assert_eq!(app.editor.text(), "one\n", "the answer was yes to both");
    }

    #[test]
    fn the_bar_fits_every_pane_and_theme() {
        for (width, height) in [(900.0, 560.0), (560.0, 420.0), (360.0, 240.0)] {
            for dark in [false, true] {
                let ctx = egui::Context::default();
                let mut app = opened(&ctx);
                super::super::apply_theme(&ctx, dark);
                edit(&mut app, "Blink.ino", "1", "b", three());
                waiting(&mut app, &["Blink.ino", "pins.h"], "");
                source(&mut app, "Blink.ino", "b", TEXT);
                app.review.message =
                    "Upload waits: accept or reject these 2 AI edits first.".into();
                let size = egui::vec2(width, height);
                let texts = frame_of(&ctx, size, None, |ctx| {
                    egui::CentralPanel::default().show(ctx, |ui| app.monitor(ui));
                });
                let of = |label: &str| {
                    let text = texts.iter().find(|(text, _)| text.starts_with(label));
                    text.unwrap_or_else(|| panic!("{label} at {size:?}: {texts:?}"))
                        .1
                };
                let (reject, accept, count) = (of("Reject"), of("Accept"), of("1/3"));
                assert!(count.right() < reject.left() && reject.right() < accept.left());
                assert!(
                    accept.right() < width && accept.bottom() < height,
                    "{size:?}"
                );
                assert!(of("Upload waits").bottom() <= accept.top() + 8.0);
            }
        }
    }
}
