use crate::bridge::{Bridge, Event};
use crate::preferences::{self, Preferences};
use eframe::egui::{
    self, Align, Align2, Color32, FontFamily, FontId, RichText, Sense, Stroke, Vec2,
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{HashSet, VecDeque};
use std::path::PathBuf;
use std::sync::mpsc;
use std::time::{Duration, Instant};
use unicode_width::UnicodeWidthStr;
#[path = "code.rs"]
mod code;
#[path = "editor.rs"]
mod editor;
#[path = "frame.rs"]
mod frame;
#[path = "markdown.rs"]
mod markdown;
#[path = "resources.rs"]
mod resource_browser;
#[path = "review.rs"]
mod review;
#[path = "terminal.rs"]
mod terminal;

const INK: Color32 = Color32::from_rgb(23, 25, 24);
const PAPER: Color32 = Color32::from_rgb(246, 243, 232);
const WHITE: Color32 = Color32::from_rgb(255, 253, 246);
const YELLOW: Color32 = Color32::from_rgb(245, 220, 72);
const GREEN: Color32 = Color32::from_rgb(179, 231, 172);
const CORAL: Color32 = Color32::from_rgb(255, 174, 151);
const MUTED: Color32 = Color32::from_rgb(89, 94, 88);
const TERMINAL: Color32 = Color32::from_rgb(26, 30, 28);
const LIMIT: usize = 4000;

/// Byte offset of a character index in a row's text.
fn job_byte(text: &str, chars: usize) -> usize {
    text.char_indices()
        .nth(chars)
        .map_or(text.len(), |(byte, _)| byte)
}

fn log_columns(text: &str) -> usize {
    let text = crate::ansi::strip(text);
    text.split('\t').map(UnicodeWidthStr::width).sum::<usize>() + text.matches('\t').count() * 4
}

/// One role per color: yellow marks the primary action or the selected item,
/// coral marks stopping or an error, everything else is the paper surface.
#[derive(Clone, Copy, PartialEq)]
enum Tone {
    Primary,
    Secondary,
    Danger,
}

#[derive(Clone, Copy)]
struct Palette {
    paper: Color32,
    surface: Color32,
    ink: Color32,
    muted: Color32,
    border: Color32,
    shadow: Color32,
    terminal: Color32,
    track: Color32,
    handle: Color32,
    highlight: Color32,
    disabled: Color32,
    dark: bool,
}

impl Palette {
    fn from_context(ctx: &egui::Context) -> Self {
        Self::new(ctx.style().visuals.dark_mode)
    }

    fn new(dark: bool) -> Self {
        if dark {
            Self {
                paper: Color32::from_rgb(28, 32, 30),
                surface: Color32::from_rgb(40, 46, 42),
                ink: Color32::from_rgb(239, 242, 234),
                muted: Color32::from_rgb(180, 190, 182),
                border: Color32::from_rgb(108, 118, 110),
                shadow: Color32::from_rgb(8, 10, 9),
                terminal: TERMINAL,
                track: Color32::from_rgb(46, 52, 48),
                handle: Color32::from_rgb(94, 102, 96),
                highlight: Color32::from_rgb(87, 75, 26),
                disabled: Color32::from_rgb(50, 56, 52),
                dark,
            }
        } else {
            Self {
                paper: PAPER,
                surface: WHITE,
                ink: INK,
                muted: MUTED,
                border: INK,
                shadow: INK,
                terminal: WHITE,
                track: Color32::from_rgb(234, 231, 219),
                handle: Color32::from_rgb(178, 175, 160),
                highlight: Color32::from_rgb(251, 237, 166),
                disabled: Color32::from_rgb(229, 227, 216),
                dark,
            }
        }
    }

    /// Fill, ink and outline for a button of this tone.
    fn tone(self, tone: Tone) -> (Color32, Color32, Color32) {
        match tone {
            Tone::Primary => (YELLOW, INK, INK),
            Tone::Danger => (CORAL, INK, INK),
            Tone::Secondary => (self.surface, self.ink, self.border),
        }
    }

    /// Web and IP addresses in the Serial monitor.
    fn link_color(self) -> Color32 {
        if self.dark {
            Color32::from_rgb(122, 184, 255)
        } else {
            Color32::from_rgb(18, 92, 196)
        }
    }

    fn log_color(self, tone: LogTone) -> Color32 {
        match (self.dark, tone) {
            (false, LogTone::Error) => Color32::from_rgb(153, 44, 30),
            (false, LogTone::Success) => Color32::from_rgb(33, 100, 43),
            (false, LogTone::Warning) => Color32::from_rgb(113, 79, 0),
            (true, LogTone::Error) => CORAL,
            (true, LogTone::Success) => GREEN,
            (true, LogTone::Warning) => YELLOW,
            (_, LogTone::Dim) => self.muted,
            _ => self.ink,
        }
    }

    /// The 16 ANSI system colors a device's escape sequences pick, in this theme's tones.
    fn ansi_colors(self) -> crate::ansi::Colors {
        let (blue, magenta, cyan) = if self.dark {
            (
                Color32::from_rgb(130, 170, 255),
                Color32::from_rgb(220, 150, 230),
                Color32::from_rgb(110, 210, 210),
            )
        } else {
            (
                Color32::from_rgb(30, 70, 170),
                Color32::from_rgb(130, 40, 130),
                Color32::from_rgb(0, 110, 120),
            )
        };
        let normal = [
            self.muted,
            self.log_color(LogTone::Error),
            self.log_color(LogTone::Success),
            self.log_color(LogTone::Warning),
            blue,
            magenta,
            cyan,
            self.ink,
        ];
        // The bright eight lean toward the ink, so they stand out from the normal eight.
        let toward = if self.dark {
            Color32::WHITE
        } else {
            Color32::BLACK
        };
        let lean = |color: Color32| {
            let blend = |a: u8, b: u8| ((a as u16 * 3 + b as u16) / 4) as u8;
            Color32::from_rgb(
                blend(color.r(), toward.r()),
                blend(color.g(), toward.g()),
                blend(color.b(), toward.b()),
            )
        };
        let mut system = [self.ink; 16];
        for (index, color) in normal.into_iter().enumerate() {
            system[index] = color;
            system[index + 8] = if index == 0 || index == 7 {
                color
            } else {
                lean(color)
            };
        }
        crate::ansi::Colors {
            ink: self.ink,
            background: self.terminal,
            system,
            contrast: 3.0,
            assistant: false,
        }
    }
}

fn bold(size: f32) -> FontId {
    FontId::new(size, FontFamily::Name("bold".into()))
}

fn heading(ui: &mut egui::Ui, text: &str) {
    ui.label(RichText::new(text).font(bold(18.0)));
}

/// Small uppercase caption shared by Connection fields and the status boxes.
/// Tall enough for "No port" and every listed port, so an open port list grows when
/// ports appear instead of scrolling. egui keeps the menu on screen.
fn port_list_height(ui: &egui::Ui, ports: usize) -> f32 {
    let spacing = ui.spacing();
    let row = spacing.interact_size.y + spacing.item_spacing.y;
    ((ports + 1) as f32 * row + 24.0).max(200.0)
}

/// How tall the monitor's options row is at `width`: the build monitor's three options (the
/// serial monitor's two are among them), wrapped as `horizontal_wrapped` wraps them.
fn monitor_options_height(ui: &egui::Ui, width: f32) -> f32 {
    let spacing = ui.spacing();
    let font = egui::TextStyle::Body.resolve(ui.style());
    let mut rows = 1.0_f32;
    let mut used = 0.0_f32;
    for label in ["Follow", "Clear on action", "Serial on success"] {
        let text = ui
            .painter()
            .layout_no_wrap(label.to_owned(), font.clone(), Color32::WHITE)
            .size()
            .x;
        let item = (spacing.icon_width + spacing.icon_spacing + text).max(spacing.interact_size.x);
        if used > 0.0 && used + spacing.item_spacing.x + item > width {
            rows += 1.0;
            used = item;
        } else if used > 0.0 {
            used += spacing.item_spacing.x + item;
        } else {
            used = item;
        }
    }
    let row = spacing
        .interact_size
        .y
        .max(ui.text_style_height(&egui::TextStyle::Body));
    rows * row + (rows - 1.0) * spacing.item_spacing.y
}

/// The mark beside the Serial port caption, in the same colors as the main app on every system:
/// green connected; blinking green while an action runs (compile, upload, clean, reload);
/// red not connected; blinking red while Lite pulses DTR/RTS to reset the board; yellow
/// connecting or reconnecting; blinking yellow when the board is reachable but something is
/// wrong (a Wi-Fi board that Upload reaches while its monitor port refuses or does not answer).
/// Returns the color, the words for hovering, and whether the mark blinks.
fn port_status(state: &str, wifi: bool) -> (Color32, &'static str, bool) {
    let (green, yellow, red) = (
        Color32::from_rgb(38, 162, 72),
        Color32::from_rgb(222, 160, 10),
        Color32::from_rgb(214, 64, 56),
    );
    match (state, wifi) {
        ("resetting", _) => (red, "Resetting the board (DTR/RTS)", true),
        ("busy", _) => (green, "Busy with the current action", true),
        ("connected", false) => (green, "Connected", false),
        ("connected", true) => (green, "Connected over Wi-Fi", false),
        ("connecting", false) => (yellow, "Connecting...", false),
        ("connecting", true) => (yellow, "Connecting over Wi-Fi...", false),
        ("reconnecting", false) => (yellow, "Reconnecting...", false),
        ("reconnecting", true) => (yellow, "Reconnecting over Wi-Fi...", false),
        ("no_server", _) => (
            yellow,
            "Reachable over Wi-Fi; uploads reach it, but its sketch serves no Serial Monitor",
            true,
        ),
        ("no_answer", _) => (
            yellow,
            "Reachable over Wi-Fi; uploads reach it, but its monitor port does not answer yet",
            true,
        ),
        (_, false) => (red, "Not connected", false),
        (_, true) => (red, "Not connected over Wi-Fi", false),
    }
}

/// How long the mark blinks red after a DTR/RTS pulse, which itself takes a fraction of a second.
const RESET_BLINK: Duration = Duration::from_millis(1600);
/// Half a blink: on, then faint.
const BLINK_HALF: Duration = Duration::from_millis(500);

/// A Wi-Fi mark for a Wi-Fi (OTA) port, a dot for a USB port, colored by `port_status`.
fn port_mark(ui: &mut egui::Ui, state: &str, wifi: bool, port: &str) -> egui::Response {
    let (color, status, blink) = port_status(state, wifi);
    let color = if blink {
        ui.ctx().request_repaint_after(BLINK_HALF);
        let half = (ui.input(|input| input.time) / BLINK_HALF.as_secs_f64()) as u64;
        if half % 2 == 1 {
            color.gamma_multiply(0.25) // The off half: faint, so the mark keeps its place.
        } else {
            color
        }
    } else {
        color
    };
    let (rect, response) = ui.allocate_exact_size(egui::vec2(14.0, 14.0), Sense::hover());
    let painter = ui.painter();
    if wifi {
        let base = egui::pos2(rect.center().x, rect.bottom() - 1.5);
        painter.circle_filled(base, 1.6, color);
        for radius in [3.5_f32, 6.5, 9.5] {
            let arc = (0..=12)
                .map(|step| {
                    let angle = -3.0 * std::f32::consts::FRAC_PI_4
                        + std::f32::consts::FRAC_PI_2 * step as f32 / 12.0;
                    base + radius * egui::vec2(angle.cos(), angle.sin())
                })
                .collect();
            painter.add(egui::Shape::line(arc, Stroke::new(1.6_f32, color)));
        }
    } else {
        painter.circle_filled(rect.center(), 4.0, color);
    }
    response.on_hover_text(format!("{port}: {status}"))
}

fn caption(ui: &mut egui::Ui, text: &str) {
    let palette = Palette::from_context(ui.ctx());
    ui.label(
        RichText::new(text.to_uppercase())
            .font(bold(10.5))
            .color(palette.muted),
    );
}

fn scroll_style() -> egui::style::ScrollStyle {
    egui::style::ScrollStyle {
        foreground_color: true,
        ..egui::style::ScrollStyle::solid()
    }
}

#[derive(Default)]
struct LogoGesture {
    count: usize,
    last: Option<Instant>,
    pointer_armed: bool,
    pointer_frame: Option<u64>,
}

impl LogoGesture {
    fn click(&mut self, now: Instant) {
        if self
            .last
            .is_none_or(|last| now.duration_since(last) >= Duration::from_millis(800))
        {
            self.count = 0;
        }
        self.count = self.count.saturating_add(1);
        self.last = Some(now);
    }
    /// The clicks of a finished gesture (1 opens About, 5 Developer Access); 0 while it goes on.
    fn take_clicks(&mut self, now: Instant) -> usize {
        if self
            .last
            .is_some_and(|last| now.duration_since(last) >= Duration::from_millis(800))
        {
            self.last = None;
            return std::mem::take(&mut self.count);
        }
        0
    }
}

fn icon(name: &str) -> egui::ImageSource<'static> {
    match name {
        "compile" => egui::include_image!("../assets/compile.svg"),
        "upload" => egui::include_image!("../assets/upload.svg"),
        "clean" => egui::include_image!("../assets/clean.svg"),
        "resources" => egui::include_image!("../assets/resources.svg"),
        "folder" => egui::include_image!("../assets/folder.svg"),
        "key" => egui::include_image!("../assets/key.svg"),
        "serial" => egui::include_image!("../assets/serial.svg"),
        "refresh" => egui::include_image!("../assets/refresh.svg"),
        "stop" => egui::include_image!("../assets/stop.svg"),
        "board" => egui::include_image!("../assets/board.svg"),
        "sun" => egui::include_image!("../assets/sun.svg"),
        "moon" => egui::include_image!("../assets/moon.svg"),
        "ai" => egui::include_image!("../assets/ai.svg"),
        _ => egui::include_image!("../assets/lite.svg"),
    }
}

fn logo_button(ui: &mut egui::Ui, gesture: &mut LogoGesture, now: Instant) -> egui::Response {
    let response = ui
        .add(
            egui::Image::new(icon("lite"))
                .fit_to_exact_size(egui::vec2(38.0, 38.0))
                .sense(Sense::click()),
        )
        .on_hover_cursor(egui::CursorIcon::PointingHand)
        .on_hover_text("About MCU Lite");
    // Native hosts may deliver several releases in one rendered frame.
    // Response::clicked is only a boolean, and a layout retry sees the same
    // input again. Process the ordered pointer events once per frame instead.
    let frame = ui.ctx().cumulative_frame_nr();
    if gesture.pointer_frame != Some(frame) {
        gesture.pointer_frame = Some(frame);
        let events = ui.input(|input| input.events.clone());
        {
            for event in &events {
                match event {
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed,
                        ..
                    } => {
                        let inside = ui.is_enabled()
                            && response.rect.contains(*pos)
                            && ui.ctx().layer_id_at(*pos) == Some(ui.layer_id());
                        if *pressed {
                            gesture.pointer_armed = inside;
                        } else {
                            if gesture.pointer_armed && inside {
                                gesture.click(now);
                            }
                            gesture.pointer_armed = false;
                        }
                    }
                    egui::Event::PointerGone => gesture.pointer_armed = false,
                    _ => {}
                }
            }
        }
    }
    response
}

const PICKER_ROW_HEIGHT: f32 = 48.0;

/// `tag`, when not empty, is shown beside the name: a MicroPython board's firmware ID.
fn picker_row(
    ui: &mut egui::Ui,
    name: &str,
    detail: &str,
    tag: &str,
    selected: bool,
) -> egui::Response {
    let palette = Palette::from_context(ui.ctx());
    let (rect, response) = ui.allocate_exact_size(
        egui::vec2(ui.available_width(), PICKER_ROW_HEIGHT),
        Sense::click(),
    );
    let mut cut = false; // The hover repeats the row only when its text does not fit.
    if ui.is_rect_visible(rect) {
        let fill = if selected {
            ui.visuals().selection.bg_fill
        } else if response.hovered() {
            palette.highlight
        } else {
            palette.surface
        };
        ui.painter().rect_filled(rect, 0, fill);
        ui.painter().rect_stroke(
            rect.shrink(1.0),
            0,
            Stroke::new(if selected { 2.0_f32 } else { 1.0_f32 }, palette.border),
            egui::StrokeKind::Inside,
        );
        let width = (rect.width() - 20.0).max(1.0);
        let mut name_width = width;
        if !tag.is_empty() {
            let galley = ui.painter().layout_no_wrap(tag.to_owned(), bold(11.0), INK);
            let size = galley.size() + egui::vec2(14.0, 6.0);
            let pill = egui::Rect::from_min_size(
                egui::pos2(rect.right() - 10.0 - size.x, rect.top() + 5.0),
                size,
            );
            let painter = ui.painter().with_clip_rect(rect.intersect(ui.clip_rect()));
            painter.rect(
                pill,
                0,
                YELLOW,
                Stroke::new(1.5_f32, INK),
                egui::StrokeKind::Inside,
            );
            painter.galley(pill.center() - galley.size() / 2.0, galley, INK);
            name_width = (pill.left() - rect.left() - 18.0).max(1.0);
        }
        for (text, font, color, top, width) in [
            (name, bold(14.0), palette.ink, 6.0, name_width),
            (
                detail,
                FontId::proportional(11.0),
                palette.muted,
                28.0,
                width,
            ),
        ] {
            let galley = egui::WidgetText::from(RichText::new(text).font(font).color(color))
                .into_galley(
                    ui,
                    Some(egui::TextWrapMode::Truncate),
                    width,
                    egui::TextStyle::Body,
                );
            cut |= galley.elided;
            ui.painter()
                .with_clip_rect(rect.intersect(ui.clip_rect()))
                .galley(rect.min + egui::vec2(10.0, top), galley, color);
        }
    }
    response.widget_info(|| {
        egui::WidgetInfo::selected(
            egui::WidgetType::SelectableLabel,
            ui.is_enabled(),
            selected,
            name,
        )
    });
    let named = if tag.is_empty() {
        name.to_owned()
    } else {
        format!("{name} ({tag})")
    };
    let response = response.on_hover_cursor(egui::CursorIcon::PointingHand);
    if cut {
        response.on_hover_text(format!("{named}\n{detail}"))
    } else {
        response
    }
}

pub fn app_icon() -> egui::IconData {
    let options = resvg::usvg::Options::default();
    if let Ok(tree) = resvg::usvg::Tree::from_data(include_bytes!("../assets/lite.svg"), &options)
        && let Some(mut pixmap) = resvg::tiny_skia::Pixmap::new(128, 128)
    {
        resvg::render(
            &tree,
            resvg::tiny_skia::Transform::identity(),
            &mut pixmap.as_mut(),
        );
        return egui::IconData {
            rgba: pixmap.take(),
            width: 128,
            height: 128,
        };
    }
    egui::IconData::default()
}

const PROJECT_DIALOG: &str = "Open sketch";
const RESOURCES_DIALOG: &str = "Resources";
const BOARD_DIALOG: &str = "Choose your board";
const SPEED_DIALOG: &str = "Upload speed";
const QUESTION_DIALOG: &str = "Wi-Fi upload";
const LOGS_GUIDE_DIALOG: &str = "How to use logs";
const ABOUT_DIALOG: &str = "About MCU Lite";
const SECRET_KEYS_DIALOG: &str = "Secret Keys";
/// Add from Cloud: the account's Cloud Keys in a window of their own, over Secret Keys.
const CLOUD_KEYS_DIALOG: &str = "Add from Cloud";
/// Secret Keys asks for its password in a small window, which grows to the keys once it opens.
const KEYS_SIZE: Vec2 = egui::vec2(660.0, 540.0);
const KEYS_GATE_SIZE: Vec2 = egui::vec2(420.0, 240.0);
const KEYS_GROW_SECONDS: f64 = 0.24;

/// The Secret Keys window as python/keys.py describes it: its password gate while locked, else one list.
#[derive(Clone, Default, Deserialize)]
#[serde(default)]
struct KeysView {
    unlocked: bool,
    scope: String,
    status: String,
    problem: bool,
    scopes: Vec<KeyChoice>,
    gate: Option<KeyGate>,
    hint: String,
    usage: String,
    signed_in: bool,
    usable: bool,
    rows: Vec<KeyRow>,
    types: Vec<KeyChoice>,
    default_type: String,
    /// A taken name the save stopped at: Replace or Keep.
    confirm: Option<String>,
    /// The key was saved or deleted: the entry row empties and Variable takes the cursor.
    saved: bool,
    /// The question is about these keys from Cloud Keys: both answers add them, Keep it only the new ones.
    confirm_from_cloud: Vec<String>,
    /// The list that wins a name both have, "local" or "global"; empty without a sketch and on Cloud Keys.
    priority: String,
    /// Signed in, but the account did not answer at this opening: only the Cloud tab waits for it.
    cloud_problem: String,
    cloud_problem_title: String,
    /// Local and Global Keys, with the account's Cloud Keys open: "Add from Cloud" and its keys.
    cloud_add: bool,
    cloud_keys: Vec<CloudKey>,
}

#[derive(Clone, Default, Deserialize)]
#[serde(default)]
struct CloudKey {
    name: String,
    label: String,
}

#[derive(Clone, Default, Deserialize)]
struct KeyChoice {
    id: String,
    label: String,
}

#[derive(Clone, Default, Deserialize)]
#[serde(default)]
struct KeyGate {
    mode: String,
    title: String,
    text: String,
    fields: u8,
    button: String,
    skip: bool,
}

#[derive(Clone, Default, Deserialize)]
#[serde(default)]
struct KeyRow {
    name: String,
    #[serde(rename = "type")]
    kind: String,
    label: String,
    /// None: saved on another computer, so its value must be entered again.
    value: Option<String>,
}
const PROJECT_PATH: &str = "lite-project-path";
const STARTING_TOOLS: &str = "Starting Python tools";
const FINISHING_START: &str = "Finishing start";
/// Open sketch and Resources share one roomy size, bounded by the workspace.
const DIALOG_SIZE: Vec2 = egui::vec2(1040.0, 640.0);
/// The round corners of every window without a title bar, as main/qt/frameless.py has them.
pub const FRAMELESS_RADIUS: u8 = 22;

/// Same sketch folder, ignoring trailing separators (and case on Windows).
fn same_folder(a: &str, b: &str) -> bool {
    let trim = |path: &str| path.trim().trim_end_matches(['/', '\\']).to_owned();
    let (a, b) = (trim(a), trim(b));
    if cfg!(windows) {
        a.eq_ignore_ascii_case(&b)
    } else {
        a == b
    }
}

/// A recent sketch row; a sketch open in another Lite window stays listed
/// but cannot be chosen until that window closes it.
fn recent_sketch(ui: &mut egui::Ui, path: &str, open_elsewhere: &[String]) -> bool {
    let name = std::path::Path::new(path)
        .file_name()
        .map(|name| name.to_string_lossy())
        .unwrap_or_default();
    let elsewhere = open_elsewhere.iter().any(|open| same_folder(open, path));
    let detail = if elsewhere {
        format!("Open in another window · {path}")
    } else {
        path.to_owned()
    };
    ui.add_enabled_ui(!elsewhere, |ui| picker_row(ui, &name, &detail, "", false))
        .inner
        .on_disabled_hover_text(&detail)
        .clicked()
}

/// A dialog action row: horizontal rows get exactly their controls' height,
/// stacked rows grow downward. A centered layout given the rest of a
/// scrolling window would center its buttons in that whole height.
fn action_row<R>(
    ui: &mut egui::Ui,
    stacked: bool,
    height: f32,
    add: impl FnOnce(&mut egui::Ui) -> R,
) -> egui::InnerResponse<R> {
    let (size, layout) = if stacked {
        (
            egui::vec2(ui.available_width(), 0.0),
            egui::Layout::top_down(Align::Min),
        )
    } else {
        (
            egui::vec2(ui.available_width(), height),
            egui::Layout::left_to_right(Align::Center),
        )
    };
    ui.allocate_ui_with_layout(size, layout, add)
}

/// A turning arc for work without a known end. egui's own spinner asks for every picture that the computer
/// can draw: without a graphics card that took several cores from the work it waited for.
pub(crate) fn spinner(ui: &mut egui::Ui, size: f32, color: Color32) {
    let (rect, response) = ui.allocate_exact_size(Vec2::splat(size), Sense::hover());
    response.widget_info(|| egui::WidgetInfo::new(egui::WidgetType::ProgressIndicator));
    if ui.is_rect_visible(rect) {
        ui.ctx().request_repaint_after(Duration::from_millis(80));
        let start = ui.input(|input| input.time % 1.0) as f32 * std::f32::consts::TAU;
        let point =
            |step| rect.center() + (size / 2.0 - 2.0) * Vec2::angled(start + step as f32 * 0.3);
        let arc = (0..16).map(point).collect();
        ui.painter().line(arc, Stroke::new(3.0_f32, color));
    }
}

/// The room a raised button keeps around its frame, for its shadow.
const BUTTON_INSET: Vec2 = egui::vec2(2.0, 3.0);
/// The options row's right end, kept for the Terminal button.
const TERMINAL_BUTTON: f32 = 104.0;

fn button(ui: &mut egui::Ui, label: &str, image: &str, tone: Tone, size: Vec2) -> egui::Response {
    let palette = Palette::from_context(ui.ctx());
    let (rect, mut response) = ui.allocate_exact_size(size, Sense::click());
    response = response.on_hover_cursor(egui::CursorIcon::PointingHand);
    response.widget_info(|| {
        egui::WidgetInfo::labeled(egui::WidgetType::Button, ui.is_enabled(), label)
    });
    let enabled = ui.is_enabled();
    let rect = rect.shrink2(BUTTON_INSET);
    let (fill, ink, outline) = if enabled {
        palette.tone(tone)
    } else {
        (palette.disabled, palette.muted, palette.border)
    };
    // Raised buttons sit on a hard shadow and press into it; disabled ones lie flat.
    let rect = if enabled {
        ui.painter()
            .rect_filled(rect.translate(egui::vec2(3.0, 3.0)), 0, palette.shadow);
        if response.is_pointer_button_down_on() {
            rect.translate(egui::vec2(3.0, 3.0))
        } else {
            rect
        }
    } else {
        rect
    };
    let fill = if enabled && response.hovered() {
        if tone == Tone::Secondary {
            palette.highlight
        } else {
            fill.lerp_to_gamma(INK, 0.07)
        }
    } else {
        fill
    };
    ui.painter().rect(
        rect,
        0,
        fill,
        Stroke::new(2.0_f32, outline),
        egui::StrokeKind::Inside,
    );
    let font = bold(if size.y < 36.0 { 13.0 } else { 15.0 });
    let icon_size = if image.is_empty() {
        0.0
    } else if size.y < 36.0 {
        16.0
    } else {
        20.0
    };
    let text_width = if label.is_empty() {
        0.0
    } else {
        ui.painter()
            .layout_no_wrap(label.to_owned(), font.clone(), ink)
            .size()
            .x
    };
    let gap = if icon_size > 0.0 && !label.is_empty() {
        8.0
    } else {
        0.0
    };
    let left = rect.center().x - (icon_size + gap + text_width) * 0.5;
    if icon_size > 0.0 {
        egui::Image::new(icon(image)).tint(ink).paint_at(
            ui,
            egui::Rect::from_center_size(
                egui::pos2(left + icon_size * 0.5, rect.center().y),
                egui::vec2(icon_size, icon_size),
            ),
        );
    }
    if !label.is_empty() {
        ui.painter().text(
            egui::pos2(left + icon_size + gap, rect.center().y),
            Align2::LEFT_CENTER,
            label,
            font,
            ink,
        );
    }
    response
}

/// One Flavour option row as the worker sends it: (id, label, supported).
fn flavour_options(menu: &Value) -> Vec<(String, String, bool)> {
    menu["options"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|option| {
            (
                option["id"].as_str().unwrap_or("").to_owned(),
                option["label"].as_str().unwrap_or("").to_owned(),
                option["supported"].as_bool().unwrap_or(true),
            )
        })
        .collect()
}

/// A secondary button that opens a menu below itself, edge to edge with the button's frame.
/// A small button's menu keeps room for its controls instead.
fn menu_button(ui: &mut egui::Ui, label: &str, size: Vec2, contents: impl FnOnce(&mut egui::Ui)) {
    let response = button(ui, label, "", Tone::Secondary, size);
    let frame = response.rect.shrink2(BUTTON_INSET);
    let width = if size.x < 200.0 { 240.0 } else { frame.width() };
    let margin = egui::Frame::popup(ui.style()).total_margin().sum().x;
    egui::Popup::menu(&response)
        .anchor(egui::Rect::from_x_y_ranges(
            frame.x_range(),
            response.rect.y_range(),
        ))
        .width(width)
        .show(|ui| {
            ui.set_width(width - margin);
            ui.spacing_mut().button_padding = egui::vec2(8.0, 5.0);
            contents(ui);
        });
}

/// Monitor and Resources tabs: equal boxes, the selected one filled yellow.
fn tab(ui: &mut egui::Ui, selected: bool, label: &str) -> egui::Response {
    let palette = Palette::from_context(ui.ctx());
    let font = bold(14.0);
    let width = ui
        .painter()
        .layout_no_wrap(label.to_owned(), font.clone(), palette.ink)
        .size()
        .x;
    let (rect, response) = ui.allocate_exact_size(egui::vec2(width + 26.0, 32.0), Sense::click());
    let response = response.on_hover_cursor(egui::CursorIcon::PointingHand);
    response.widget_info(|| {
        egui::WidgetInfo::selected(
            egui::WidgetType::SelectableLabel,
            ui.is_enabled(),
            selected,
            label,
        )
    });
    let (fill, ink, outline) = if selected {
        (YELLOW, INK, INK)
    } else if response.hovered() {
        (palette.highlight, palette.ink, palette.border)
    } else {
        (palette.surface, palette.ink, palette.border)
    };
    ui.painter().rect(
        rect,
        0,
        fill,
        Stroke::new(2.0_f32, outline),
        egui::StrokeKind::Inside,
    );
    ui.painter()
        .text(rect.center(), Align2::CENTER_CENTER, label, font, ink);
    response
}

/// A small filled label, such as the open sketch's language.
fn tag(ui: &mut egui::Ui, text: &str, fill: Color32) -> egui::Response {
    let galley = ui
        .painter()
        .layout_no_wrap(text.to_owned(), bold(11.0), INK);
    let (rect, response) =
        ui.allocate_exact_size(galley.size() + egui::vec2(14.0, 6.0), Sense::hover());
    ui.painter().rect(
        rect,
        0,
        fill,
        Stroke::new(1.5_f32, INK),
        egui::StrokeKind::Inside,
    );
    ui.painter()
        .galley(rect.center() - galley.size() / 2.0, galley, INK);
    response.widget_info(|| egui::WidgetInfo::labeled(egui::WidgetType::Label, true, text));
    response
}

fn hard_shadow(palette: Palette, offset: i8) -> egui::epaint::Shadow {
    egui::epaint::Shadow {
        offset: [offset, offset],
        blur: 0,
        spread: 0,
        color: palette.shadow,
    }
}

/// Workspace cards are surface sheets; dialogs sit on paper.
fn card(ctx: &egui::Context, fill: Color32) -> egui::Frame {
    let palette = Palette::from_context(ctx);
    egui::Frame::new()
        .fill(if fill == PAPER {
            palette.paper
        } else {
            palette.surface
        })
        .stroke(Stroke::new(2.0_f32, palette.border))
        .inner_margin(12)
        .shadow(hard_shadow(palette, 4))
}

fn picker_window(
    ctx: &egui::Context,
    title: &'static str,
    preferred: Vec2,
    minimum_height: f32,
) -> egui::Window<'static> {
    fitted_picker_window(ctx, title, preferred, minimum_height).0
}

/// A question with its answers as buttons, the harmless one last: Escape or closing the window picks it.
fn ask(
    ctx: &egui::Context,
    title: &'static str,
    question: &str,
    detail: &str,
    answers: &[(&str, Tone)],
) -> Option<usize> {
    let (mut answer, mut open) = (None, true);
    picker_window(ctx, title, egui::vec2(400.0, 150.0), 130.0)
        .resizable(false)
        .open(&mut open)
        .show(ctx, |ui| {
            ui.label(RichText::new(question).strong());
            ui.add_space(4.0);
            ui.add(egui::Label::new(detail).truncate());
            ui.add_space(10.0);
            action_row(ui, ui.available_width() < 300.0, 36.0, |ui| {
                ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                    for (index, (label, tone)) in answers.iter().enumerate() {
                        let width = if label.len() > 6 { 112.0 } else { 88.0 };
                        if button(ui, label, "", *tone, egui::vec2(width, 36.0)).clicked() {
                            answer = Some(index);
                        }
                    }
                });
            });
            if ui.input(|input| input.key_pressed(egui::Key::Escape)) {
                answer = Some(answers.len() - 1);
            }
        });
    if open {
        answer
    } else {
        Some(answers.len() - 1)
    }
}

fn fitted_picker_window(
    ctx: &egui::Context,
    title: &'static str,
    preferred: Vec2,
    minimum_height: f32,
) -> (egui::Window<'static>, Vec2, Vec2) {
    let frame = card(ctx, PAPER).inner_margin(8);
    let style = ctx.style();
    let title_font = egui::TextStyle::Heading.resolve(&style);
    let title_height = ctx
        .fonts_mut(|fonts| fonts.row_height(&title_font))
        .max(style.spacing.interact_size.y);
    let title_bar = title_height + frame.inner_margin.sum().y + frame.stroke.width;
    framed_picker_window(ctx, title, preferred, minimum_height, frame, title_bar)
}

/// A picker that looks like the setup windows: no title bar and round corners. Any empty part drags it.
fn frameless_picker_window(
    ctx: &egui::Context,
    title: &'static str,
    preferred: Vec2,
    minimum_height: f32,
) -> egui::Window<'static> {
    let frame = card(ctx, PAPER)
        .corner_radius(FRAMELESS_RADIUS)
        .inner_margin(14);
    framed_picker_window(ctx, title, preferred, minimum_height, frame, 0.0)
        .0
        .title_bar(false)
}

fn framed_picker_window(
    ctx: &egui::Context,
    title: &'static str,
    preferred: Vec2,
    minimum_height: f32,
    frame: egui::Frame,
    title_bar: f32,
) -> (egui::Window<'static>, Vec2, Vec2) {
    let bounds = frame::dialog_bounds(ctx);
    // Window sizes refer to its body. Reserve the frame, title bar and
    // separator before laying out the body, leaving the shadow in the inset.
    let chrome = frame.total_margin().sum() + egui::vec2(0.0, title_bar);
    let body = (bounds.size() - chrome).max(Vec2::ZERO).floor();
    let window = egui::Window::new(title)
        .order(egui::Order::Foreground)
        .collapsible(false)
        .constrain_to(bounds)
        .pivot(Align2::CENTER_CENTER)
        .default_pos(bounds.center())
        .default_size(preferred.min(body))
        .min_size(egui::vec2(268.0, minimum_height).min(body))
        .max_size(body)
        .frame(frame);
    (window, body, chrome)
}

fn status_box(ui: &mut egui::Ui, label: &str, value: &str, width: f32) -> egui::Response {
    let palette = Palette::from_context(ui.ctx());
    egui::Frame::new()
        .fill(palette.surface)
        .stroke(Stroke::new(2.0_f32, palette.border))
        .inner_margin(6)
        .show(ui, |ui| {
            ui.set_width((width - 16.0).max(50.0));
            ui.spacing_mut().item_spacing.y = 2.0;
            caption(ui, label);
            ui.add(egui::Label::new(RichText::new(value).size(12.0)).truncate());
        })
        .response
}

/// Board, firmware ID and step, its firmware's source and percent, and a bar.
fn firmware_header(ui: &mut egui::Ui, board: &FirmwareBoard) {
    let palette = Palette::from_context(ui.ctx());
    egui::Frame::new()
        .fill(palette.surface)
        .stroke(Stroke::new(2.0_f32, palette.border))
        .inner_margin(8)
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.spacing_mut().item_spacing.y = 4.0;
            // Rows stay one line high: a layout placed directly in the frame would fill the monitor.
            ui.horizontal(|ui| {
                ui.label(RichText::new(&board.name).font(bold(15.0)));
                tag(ui, &board.tag, YELLOW);
                ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                    caption(ui, &board.step)
                });
            });
            ui.add(
                egui::Label::new(RichText::new(&board.detail).size(12.0).color(palette.muted))
                    .truncate(),
            );
            ui.horizontal(|ui| {
                ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                    let percent = board.percent.map(|value| format!("{value}%"));
                    ui.label(RichText::new(percent.unwrap_or_default()).font(bold(12.0)));
                    let (bar, _) = ui
                        .allocate_exact_size(egui::vec2(ui.available_width(), 6.0), Sense::hover());
                    let done = f32::from(board.percent.unwrap_or(0).min(100)) / 100.0;
                    ui.painter().rect_filled(bar, 0, palette.track);
                    ui.painter().rect_filled(
                        egui::Rect::from_min_size(
                            bar.min,
                            egui::vec2(bar.width() * done, bar.height()),
                        ),
                        0,
                        YELLOW,
                    );
                    ui.painter().rect_stroke(
                        bar,
                        0,
                        Stroke::new(1.0_f32, palette.border),
                        egui::StrokeKind::Inside,
                    );
                });
            });
        });
}

#[derive(Clone, Default, Deserialize)]
struct Board {
    name: String,
    #[serde(default)]
    platform: String,
    #[serde(default)]
    mcu: String,
    /// The exact target, which tells two boards of one name apart.
    #[serde(default)]
    id: String,
    /// A MicroPython board's firmware ID, shown beside its name.
    #[serde(default)]
    tag: String,
}

/// The board whose MicroPython firmware ESP-IDF setup is preparing; its build log is below.
#[derive(Clone, Default, Deserialize)]
#[serde(default)]
struct FirmwareBoard {
    name: String,
    tag: String,
    step: String,
    detail: String,
    percent: Option<u8>,
}

impl Board {
    fn detail(&self) -> String {
        [&self.platform, &self.mcu, &self.id]
            .into_iter()
            .filter(|part| !part.is_empty())
            .map(String::as_str)
            .collect::<Vec<_>>()
            .join(" / ")
    }
}

#[derive(Clone, Default, Deserialize)]
struct Port {
    device: String,
    #[serde(default)]
    description: String,
    /// Selected in another MCU Flasher or Lite window.
    #[serde(default)]
    occupied: bool,
    /// A Wi-Fi (OTA) board found over mDNS: its IP address is the port.
    #[serde(default)]
    network: bool,
}

/// A Wi-Fi upload's question: send a sketch that changes the board's Wi-Fi or OTA
/// settings, or the board's OTA password.
#[derive(Clone, Default, Deserialize)]
struct Question {
    id: u64,
    kind: String,
    #[serde(default)]
    title: String,
    #[serde(default)]
    message: String,
    /// The accepting button's label; empty for an upload's own.
    #[serde(default)]
    accept: String,
    #[serde(default)]
    failed: bool,
}

#[derive(Clone, Default, Deserialize)]
struct Library {
    name: String,
    owner: String,
    version: String,
    description: String,
    spec: String,
}

#[derive(Default, Deserialize)]
#[serde(default)]
struct MicroPythonTools {
    idf_version: String,
    idf_ready: bool,
    compile_board: bool,
    upload_board: bool,
    firmware_board: String,
}

/// A Cloud sketch in the Open sketch dialog's Cloud tab.
#[derive(Clone, Default, Deserialize)]
#[serde(default)]
struct CloudSketch {
    id: String,
    name: String,
    revision: u64,
    detail: String,
    language: String,
}

/// What the Open sketch dialog lists under its path field.
#[derive(Clone, Copy, Default, PartialEq)]
enum PickerTab {
    #[default]
    Recent,
    Cloud,
    Shared,
}

/// An ID of a shared sketch and what it gives. Empty until the worker found one.
#[derive(Clone, Default, Deserialize)]
#[serde(default)]
struct ShareId {
    id: String,
    detail: String,
}

/// The IDs of one Cloud sketch of this account.
#[derive(Clone, Default, Deserialize)]
#[serde(default)]
struct CloudShares {
    sketch: String,
    ids: Vec<ShareId>,
}

/// The whole ID in what a person typed or pasted, as main/core/shared_sketches.py reads it.
fn share_id(text: &str) -> Option<String> {
    let lower = text.to_ascii_lowercase();
    lower.match_indices("mc-flshr-").find_map(|(start, head)| {
        let end = start + head.len();
        let kind = ["sktch-", "simul-"]
            .into_iter()
            .find(|kind| lower[end..].starts_with(kind))?;
        let code = text.get(end + kind.len()..end + kind.len() + 8)?;
        let alone = |found: Option<char>| !found.is_some_and(|c| c.is_ascii_alphanumeric());
        (code.bytes().all(|byte| byte.is_ascii_alphanumeric())
            && alone(text[..start].chars().next_back())
            && alone(text[end + kind.len() + 8..].chars().next()))
        .then(|| format!("mc-flshr-{kind}{code}"))
    })
}

/// Save to Cloud found Cloud sketches with the open sketch's name.
#[derive(Clone, Default, Deserialize)]
#[serde(default)]
struct CloudConflict {
    name: String,
    matches: Vec<CloudSketch>,
}

/// The Cloud tab as the worker last reported it (python/cloud.py).
#[derive(Default, Deserialize)]
#[serde(default)]
struct CloudState {
    configured: bool,
    signed_in: bool,
    email: String,
    /// The OS keeps saved sessions: "Keep me signed in" is offered.
    secure: bool,
    sketches: Vec<CloudSketch>,
    message: String,
    failed: bool,
    busy: bool,
    conflict: Option<CloudConflict>,
    shared: ShareId,
    shares: CloudShares,
    /// The ID that was just generated.
    made: String,
}

#[derive(Clone, Copy, PartialEq)]
enum LogTone {
    Info,
    Error,
    Warning,
    Success,
    Dim,
}

impl LogTone {
    fn from_tag(tag: &str) -> Self {
        match tag {
            "error" => Self::Error,
            "warning" => Self::Warning,
            "success" => Self::Success,
            "dim" => Self::Dim,
            _ => Self::Info,
        }
    }
    fn diagnostic(self) -> bool {
        matches!(self, Self::Error | Self::Warning)
    }
}

struct LogLine {
    text: String,
    tone: LogTone,
    progress_key: Option<String>,
    /// A device row's `<LOGS#Name>` log ("" outside messages), its text then starting `[Name] `;
    /// None for the app's own lines, which every log shows.
    channel: Option<String>,
    /// A global log's (`<LOGS#!Name!>`) row, which every log shows with its name.
    shared: bool,
}

impl LogLine {
    /// A finished line's rows: the app's own line whole; a device line one row per
    /// `<LOGS#Name>` message, starting `[Name] `, and one per text between messages.
    fn rows(text: String, tone: LogTone, progress_key: Option<String>, device: bool) -> Vec<Self> {
        if !device {
            return vec![Self {
                text,
                tone,
                progress_key,
                channel: None,
                shared: false,
            }];
        }
        log_messages(&text)
            .into_iter()
            .map(|(log, part)| Self {
                text: log.map_or_else(|| part.to_owned(), |(name, _)| format!("[{name}] {part}")),
                tone,
                progress_key: progress_key.clone(),
                channel: Some(log.map_or("", |(name, _)| name).to_owned()),
                shared: log.is_some_and(|(_, global)| global),
            })
            .collect()
    }

    /// The line as one log's view shows it: that log's lines without their name, the global
    /// logs' lines with theirs, and the app's own lines.
    fn in_channel(&self, name: &str) -> Option<&str> {
        match self.channel.as_deref() {
            None => Some(&self.text),
            Some(channel) if channel == name => Some(&self.text[name.len() + 3..]),
            _ if self.shared => Some(&self.text),
            _ => None,
        }
    }
}

/// `<LOGS#Name>`, or `<LOGS#!Name!>` for a global log (`<LOGS@9600#Name>` also works, its number
/// ignored), at the start of `text`: the name, 1-24 letters, digits, `_` or `-`, whether it is
/// global, and the tag's length.
fn log_tag(text: &str) -> Option<(&str, bool, usize)> {
    let rest = text.strip_prefix("<LOGS")?;
    let rest = match rest.strip_prefix('@') {
        Some(number) => {
            let digits = number.bytes().take_while(u8::is_ascii_digit).count();
            if !(1..=7).contains(&digits) {
                return None;
            }
            &number[digits..]
        }
        None => rest,
    };
    let rest = rest.strip_prefix('#')?;
    let (inner, _) = rest.split_once('>')?;
    let (name, global) = match inner
        .strip_prefix('!')
        .and_then(|name| name.strip_suffix('!'))
    {
        Some(name) => (name, true),
        None => (inner, false),
    };
    ((1..=24).contains(&name.len())
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-')))
    .then(|| (name, global, text.len() - rest.len() + inner.len() + 1))
}

/// A message's log: its name, and whether it is global (`<LOGS#!Name!>`).
type MessageLog<'a> = Option<(&'a str, bool)>;

/// A device line's parts, as the main app splits them: each message runs from `<LOGS#Name>` to
/// the same name's tag, another log's tag or the line's end, without the spaces after its tag;
/// the text between messages has no log (None). Empty parts drop out; a line with none keeps one.
fn log_messages(line: &str) -> Vec<(MessageLog<'_>, &str)> {
    fn keep<'a>(parts: &mut Vec<(MessageLog<'a>, &'a str)>, log: MessageLog<'a>, text: &'a str) {
        let text = match log {
            Some(_) => text.trim_start_matches([' ', '\t']),
            None => text,
        };
        if !text.is_empty() {
            parts.push((log, text));
        }
    }
    let mut parts = Vec::new();
    let (mut open, mut start, mut search): (MessageLog, usize, usize) = (None, 0, 0);
    while let Some(offset) = line[search..].find('<') {
        let at = search + offset;
        match log_tag(&line[at..]) {
            Some((name, global, length)) => {
                keep(&mut parts, open, &line[start..at]);
                open = (open.map(|(open, _)| open) != Some(name)).then_some((name, global));
                start = at + length;
                search = start;
            }
            None => search = at + 1,
        }
    }
    keep(&mut parts, open, &line[start..]);
    if parts.is_empty() {
        parts.push((None, ""));
    }
    parts
}

#[derive(Default)]
struct Log {
    lines: VecDeque<LogLine>,
    partial: String,
    max_columns: usize,
}

impl Log {
    fn push(&mut self, text: &str, tag: &str, newline: bool) {
        self.push_progress(text, tag, newline, None);
    }

    fn push_progress(&mut self, text: &str, tag: &str, newline: bool, progress_key: Option<&str>) {
        self.append(text, tag, newline, progress_key, false);
    }

    /// Serial output: the device's own lines (`device`) may hold `<LOGS#Name>` messages.
    fn push_serial(&mut self, text: &str, tag: &str, newline: bool, device: bool) {
        // A device that clears its screen (ESC[2J and the like) starts the view over.
        let text = match crate::ansi::after_clear(text).filter(|_| device) {
            Some(rest) => {
                self.lines.clear();
                self.partial.clear();
                self.max_columns = 0;
                rest
            }
            None => text,
        };
        if !device && !self.partial.is_empty() {
            // The app's own line starts a new row after the device's unfinished one.
            self.append("", "", true, None, true);
        }
        self.append(text, tag, newline, None, device);
    }

    fn append(
        &mut self,
        text: &str,
        tag: &str,
        newline: bool,
        progress_key: Option<&str>,
        device: bool,
    ) {
        let tone = LogTone::from_tag(tag);
        let progress_key = progress_key.filter(|key| {
            !key.is_empty() && newline && !text.contains(['\n', '\r']) && !tone.diagnostic()
        });
        if let Some(key) = progress_key {
            self.max_columns = self.max_columns.max(log_columns(text));
            if let Some(line) =
                self.lines.iter_mut().rev().find(|line| {
                    line.progress_key.as_deref() == Some(key) && !line.tone.diagnostic()
                })
            {
                line.text = text.to_owned();
                line.tone = tone;
                return;
            }
        }
        if text.is_empty() && newline && self.partial.is_empty() {
            self.lines
                .extend(LogLine::rows(String::new(), tone, None, device));
        }
        // Decode split serial lines without turning every incoming chunk into a
        // newline. Bound a device that transmits indefinitely without line ends.
        for part in text.split_inclusive('\n') {
            let cleaned = part.replace('\r', "");
            self.partial.push_str(&cleaned);
            self.max_columns = self.max_columns.max(log_columns(&self.partial));
            if part.ends_with('\n') || self.partial.len() > 8192 {
                let text = std::mem::take(&mut self.partial)
                    .trim_end_matches('\n')
                    .to_owned();
                self.lines.extend(LogLine::rows(
                    text,
                    tone,
                    progress_key.map(str::to_owned),
                    device,
                ));
            }
        }
        if newline && !self.partial.is_empty() {
            let text = std::mem::take(&mut self.partial);
            self.lines.extend(LogLine::rows(
                text,
                tone,
                progress_key.map(str::to_owned),
                device,
            ));
        }
        while self.lines.len() > LIMIT {
            self.lines.pop_front();
        }
    }

    fn text(&self) -> String {
        let text = self
            .lines
            .iter()
            .map(|line| line.text.as_str())
            .chain(std::iter::once(self.partial.as_str()))
            .collect::<Vec<_>>()
            .join("\n");
        crate::ansi::strip(&text).into_owned()
    }

    /// One log's lines, as its view shows them.
    fn channel_text(&self, name: &str) -> String {
        let text = self
            .lines
            .iter()
            .filter_map(|line| line.in_channel(name))
            .map(str::to_owned)
            .chain(self.partial_view(Some(name)))
            .collect::<Vec<_>>()
            .join("\n");
        crate::ansi::strip(&text).into_owned()
    }

    /// The unfinished last line as a serial view shows it: its messages marked `[Name]`, or
    /// `channel`'s messages unmarked and the global logs' messages marked.
    fn partial_view(&self, channel: Option<&str>) -> Option<String> {
        if self.partial.is_empty() {
            return None;
        }
        let parts: Vec<String> = log_messages(&self.partial)
            .into_iter()
            .filter_map(|(log, text)| match (channel, log) {
                (Some(channel), Some((name, _))) if name == channel => Some(text.to_owned()),
                (None, Some((name, _))) | (Some(_), Some((name, true))) => {
                    Some(format!("[{name}] {text}"))
                }
                (None, None) => Some(text.to_owned()),
                (Some(_), _) => None,
            })
            .collect();
        (!parts.is_empty()).then(|| parts.join("  "))
    }
}

pub struct LiteApp {
    bridge: Option<Bridge>,
    ready: bool,
    offline_preview: bool,
    busy: bool,
    pending: bool,
    next_id: u64,
    awaiting: HashSet<u64>,
    resource_busy: bool,
    stop_enabled: bool,
    stop_reason: String,
    /// Lite's own start-up work, which closing may end but Stop does not.
    starting: bool,
    preferences: Preferences,
    preferences_folder: Option<PathBuf>,
    preferences_changed: Option<Instant>,
    compact_controls: bool,
    last_monitor: Option<(Vec2, f32)>,
    /// The window was left maximized; the first frame checks that it is.
    start_maximized: bool,
    phase: String,
    error: String,
    source: String,
    micropython_project: bool,
    micropython: MicroPythonTools,
    firmware: Option<FirmwareBoard>,
    recent_projects: Vec<String>,
    recent_boards: Vec<String>,
    files: Vec<String>,
    project_input: String,
    project_dialog: bool,
    /// `--project <path>`: the sketch this window was opened for.
    startup_project: Option<String>,
    startup_board: Option<String>,
    sketch_offered: bool,
    project_focus: bool,
    /// Sketch folders open in other Lite windows.
    open_elsewhere: Vec<String>,
    picker_tab: PickerTab,
    cloud: CloudState,
    /// The worker was asked for the account and its Cloud sketches.
    cloud_asked: bool,
    cloud_email: String,
    cloud_password: String,
    cloud_remember: bool,
    /// Shared Sketch: the typed ID, and the one that the worker looked up last.
    shared_input: String,
    shared_asked: String,
    share_uses: u32,
    share_permanent: bool,
    /// The ID whose Stop sharing waits for a second press.
    share_stop: String,
    /// The open sketch is a Cloud sketch's own copy.
    source_in_cloud: bool,
    board: String,
    platform: String,
    board_dialog: bool,
    board_candidate: String,
    board_focus_search: bool,
    board_query: String,
    board_query_at: Instant,
    board_sent: Option<String>,
    boards: Vec<Board>,
    board_total: usize,
    board_fuzzy: bool,
    board_loading: bool,
    framework: String,
    ports: Vec<Port>,
    port: String,
    baud: u32,
    speed: u32,
    /// The board's own upload speed when it is not chosen here (0: its USB or
    /// programmer recipe); None for ESP serial boards and before a board is chosen.
    fixed_speed: Option<u32>,
    /// Asking before the uncommon upload speed: the speed kept if the answer is no.
    speed_question: Option<u32>,
    connected: bool,
    /// The monitor's last state: "connecting" and "reconnecting" mean a Wi-Fi monitor is still trying.
    monitor_state: String,
    /// A Wi-Fi board that Upload reaches while its monitor port refuses ("no_server") or does not
    /// answer ("no_answer"); empty otherwise.
    monitor_issue: String,
    /// Lite pulsed DTR/RTS on the selected port: the mark blinks red until then.
    reset_until: Option<Instant>,
    question: Option<Question>,
    question_password: String,
    /// The Logs list's guide is open.
    logs_guide: bool,
    about_open: bool,
    /// Flavour: the selected board's Arduino IDE options for the open sketch, as the worker
    /// last described them, and whether a fresh description is on its way.
    flavour: Value,
    flavour_waiting: bool,
    /// Secret Keys: the window, the worker's view of it, and its entry row and password fields.
    keys_open: bool,
    keys: KeysView,
    keys_waiting: bool,
    key_type: String,
    key_name: String,
    key_value: String,
    /// The key picked from the list: saving it again does not ask to replace it.
    key_editing: String,
    key_password: String,
    key_again: String,
    /// Variable (or the password, while locked) takes the cursor on the next frame.
    key_focus: bool,
    key_shown: HashSet<String>,
    /// Add from Cloud's window is open, with its search text.
    keys_cloud_picker: bool,
    keys_cloud_find: String,
    keys_cloud_ticked: HashSet<String>,
    /// What the window asked of the worker, which no check starts.
    #[cfg(test)]
    requests: Vec<Value>,
    /// When the unlocked keys began growing from the password's small window, and whether they reached full size.
    keys_grow: Option<f64>,
    keys_grown: bool,
    /// The password window's last size, where the keys grow from.
    keys_gate_size: Vec2,
    /// The Code editor covers the monitors; `serial_tab` keeps which of them is behind it.
    code_tab: bool,
    editor: editor::Editor,
    review: review::Review,
    terminal: terminal::Terminal,
    serial_tab: bool,
    build_log: Log,
    serial_log: Log,
    /// `<LOGS#Name>` channels found in the sketch's sources, and the one a Wi-Fi monitor shows.
    sketch_channels: Vec<String>,
    log_channel: String,
    autoscroll: bool,
    /// The main window's two "Clear on Action" choices, one per monitor.
    clear_build: bool,
    clear_serial: bool,
    /// The main window's "Serial on Success": show the serial monitor after a successful upload.
    serial_on_success: bool,
    send_text: String,
    line_ending: String,
    resources_open: bool,
    installed: resource_browser::ResourceBrowser,
    micropython_samples: resource_browser::ResourceBrowser,
    resource_tab: bool,
    find_more: bool,
    micropython_tab: bool,
    library_query: String,
    libraries: Vec<Library>,
    state_path: String,
    last_poll: Instant,
    started: Instant,
    folder_picker: Option<mpsc::Receiver<Option<PathBuf>>>,
    desktop_tx: mpsc::Sender<String>,
    desktop_rx: mpsc::Receiver<String>,
    capture: Option<std::path::PathBuf>,
    frames: usize,
    logo_gesture: LogoGesture,
    frame: frame::Frame,
    developer_open: bool,
    #[cfg(test)]
    monitor_geometry: Option<(egui::Rect, Vec2)>,
    #[cfg(test)]
    monitor_rows: Vec<egui::Rect>,
    #[cfg(test)]
    monitor_text_origins: Vec<f32>,
    #[cfg(test)]
    monitor_offset: Vec2,
    #[cfg(test)]
    board_geometry: Option<egui::Rect>,
    #[cfg(test)]
    board_rows: Vec<(String, egui::Rect)>,
    #[cfg(test)]
    board_viewport: Option<egui::Rect>,
    #[cfg(test)]
    stop_geometry: Option<(egui::Rect, bool)>,
    #[cfg(test)]
    controls_viewport: Option<egui::Rect>,
    #[cfg(test)]
    control_cards: Vec<egui::Rect>,
    #[cfg(test)]
    project_geometry: Option<egui::Rect>,
    #[cfg(test)]
    resource_geometry: Option<egui::Rect>,
    #[cfg(test)]
    picker_actions: Option<(egui::Rect, egui::Rect)>,
    #[cfg(test)]
    monitor_frame: Option<egui::Rect>,
    #[cfg(test)]
    tab_geometry: egui::Rect,
    #[cfg(test)]
    tool_geometry: Option<egui::Rect>,
    #[cfg(test)]
    options_geometry: Option<egui::Rect>,
    #[cfg(test)]
    baud_geometry: Option<egui::Rect>,
    #[cfg(test)]
    logs_geometry: Option<egui::Rect>,
    #[cfg(test)]
    speed_geometry: Option<egui::Rect>,
    #[cfg(test)]
    speed_dialog_geometry: Option<(egui::Rect, egui::Rect)>,
    #[cfg(test)]
    resource_columns: Option<(egui::Rect, egui::Rect)>,
}

impl LiteApp {
    pub fn new(cc: &eframe::CreationContext<'_>, startup_error: Option<String>) -> Self {
        let args: Vec<String> = std::env::args().collect();
        let offline_preview = args.iter().any(|arg| arg == "--preview");
        let mut app = Self::with_context(&cc.egui_ctx, offline_preview || startup_error.is_some());
        app.startup_project = crate::desktop::startup_project(&args);
        if !offline_preview {
            app.restore(&cc.egui_ctx, preferences::directory());
        }
        if !offline_preview && startup_error.is_none() {
            app.project_dialog = app.startup_project.is_none();
        }
        if let Some(error) = startup_error {
            app.ready = false;
            app.offline_preview = false;
            app.phase = "Tools unavailable".into();
            app.build_log = Log::default();
            app.build_log.push(&error, "error", true);
            app.error = error;
        }
        app
    }

    /// Open as this window was left, before its first frame is painted.
    fn restore(&mut self, ctx: &egui::Context, folder: Option<PathBuf>) {
        let Some(folder) = folder else { return };
        self.preferences = preferences::load(&folder);
        self.preferences_folder = Some(folder);
        let left = &self.preferences;
        self.start_maximized = left.maximized;
        self.code_tab = left.code_tab;
        self.terminal.open = left.terminal;
        self.terminal.height = left.terminal_height;
        self.terminal.tabs = left.terminal_tabs;
        self.serial_tab = left.serial_tab;
        self.compact_controls = left.compact_controls;
        self.autoscroll = left.follow;
        self.clear_build = left.clear_build;
        self.clear_serial = left.clear_serial;
        self.serial_on_success = left.serial_on_success;
        self.line_ending = left.line_ending.clone();
        self.baud = left.baud;
        self.speed = left.upload_speed;
        // Another sketch's window, opened with --project, starts without a board.
        if self.startup_project.is_none() && !left.board.is_empty() {
            self.startup_board = Some(left.board.clone());
        }
        apply_theme(ctx, left.dark);
    }

    /// Note what is on screen; the file is written once it has settled.
    fn remember(&mut self, ctx: &egui::Context) {
        if self.preferences_folder.is_none() {
            return;
        }
        let mut now = self.preferences.clone();
        now.dark = Palette::from_context(ctx).dark;
        now.code_tab = self.code_tab;
        now.terminal = self.terminal.open;
        now.terminal_height = self.terminal.height.round();
        now.terminal_tabs = self.terminal.tabs;
        now.serial_tab = self.serial_tab;
        now.compact_controls = self.compact_controls;
        now.follow = self.autoscroll;
        now.clear_build = self.clear_build;
        now.clear_serial = self.clear_serial;
        now.serial_on_success = self.serial_on_success;
        now.line_ending = self.line_ending.clone();
        now.baud = self.baud;
        now.upload_speed = self.speed;
        if !self.board.is_empty() {
            now.board.clone_from(&self.board);
        }
        // Wayland reports no window position, so take the size from the content.
        let size = ctx.content_rect().size() * ctx.zoom_factor();
        ctx.input(|input| {
            let viewport = input.viewport();
            // A minimized window reports no useful size; keep the last real one.
            if viewport.minimized == Some(true) || viewport.fullscreen == Some(true) {
                return;
            }
            match viewport.maximized {
                Some(true) => now.maximized = true,
                Some(false) => {
                    now.maximized = false;
                    if size.x >= 360.0 && size.y >= 240.0 {
                        now.width = size.x.round();
                        now.height = size.y.round();
                    }
                }
                None => {}
            }
        });
        if now != self.preferences {
            self.preferences = now;
            self.preferences_changed = Some(Instant::now());
        }
        if self
            .preferences_changed
            .is_some_and(|changed| changed.elapsed() >= Duration::from_millis(800))
        {
            self.save_preferences();
        }
    }

    fn save_preferences(&mut self) {
        if self.preferences_changed.take().is_some()
            && let Some(folder) = &self.preferences_folder
            && let Err(error) = preferences::save(folder, &self.preferences)
        {
            eprintln!("Window state was not saved: {error}");
        }
    }

    fn with_context(ctx: &egui::Context, offline_preview: bool) -> Self {
        configure(ctx);
        let (desktop_tx, desktop_rx) = mpsc::channel();
        let mut app = Self {
            bridge: if offline_preview {
                None
            } else {
                Some(Bridge::start(ctx.clone()))
            },
            ready: false,
            offline_preview,
            busy: false,
            pending: false,
            next_id: 0,
            awaiting: HashSet::new(),
            resource_busy: false,
            stop_enabled: false,
            stop_reason: "No cancellable operation is running".into(),
            starting: false,
            preferences: Preferences::default(),
            preferences_folder: None,
            preferences_changed: None,
            compact_controls: false,
            last_monitor: None,
            start_maximized: false,
            phase: STARTING_TOOLS.into(),
            error: String::new(),
            source: String::new(),
            micropython_project: false,
            micropython: MicroPythonTools::default(),
            firmware: None,
            recent_projects: vec![],
            recent_boards: vec![],
            files: vec![],
            project_input: String::new(),
            project_dialog: false,
            startup_project: None,
            startup_board: None,
            sketch_offered: false,
            project_focus: false,
            open_elsewhere: Vec::new(),
            picker_tab: PickerTab::Recent,
            cloud: CloudState::default(),
            cloud_asked: false,
            cloud_email: String::new(),
            cloud_password: String::new(),
            cloud_remember: false,
            shared_input: String::new(),
            shared_asked: String::new(),
            share_uses: 1,
            share_permanent: false,
            share_stop: String::new(),
            source_in_cloud: false,
            board: String::new(),
            platform: String::new(),
            board_dialog: false,
            board_candidate: String::new(),
            board_focus_search: false,
            board_query: String::new(),
            board_query_at: Instant::now(),
            board_sent: None,
            boards: vec![],
            board_total: 0,
            board_fuzzy: false,
            board_loading: false,
            framework: String::new(),
            ports: vec![],
            port: String::new(),
            baud: 115200,
            speed: 460800,
            fixed_speed: None,
            speed_question: None,
            connected: false,
            monitor_state: String::new(),
            monitor_issue: String::new(),
            reset_until: None,
            question: None,
            question_password: String::new(),
            logs_guide: false,
            about_open: false,
            flavour: Value::Null,
            flavour_waiting: false,
            keys_open: false,
            keys: KeysView::default(),
            keys_waiting: false,
            key_type: String::new(),
            key_name: String::new(),
            key_value: String::new(),
            key_editing: String::new(),
            key_password: String::new(),
            key_again: String::new(),
            key_focus: false,
            key_shown: HashSet::new(),
            keys_cloud_picker: false,
            keys_cloud_find: String::new(),
            keys_cloud_ticked: HashSet::new(),
            #[cfg(test)]
            requests: Vec::new(),
            keys_grow: None,
            keys_grown: false,
            keys_gate_size: KEYS_GATE_SIZE,
            code_tab: false,
            editor: Default::default(),
            review: Default::default(),
            terminal: terminal::Terminal::new(false, Preferences::default().terminal_height),
            serial_tab: false,
            build_log: Log::default(),
            serial_log: Log::default(),
            sketch_channels: Vec::new(),
            log_channel: String::new(),
            autoscroll: true,
            clear_build: true,
            clear_serial: true,
            serial_on_success: true,
            send_text: String::new(),
            line_ending: "both".into(),
            resources_open: false,
            installed: resource_browser::ResourceBrowser::default(),
            micropython_samples: resource_browser::ResourceBrowser::micropython(),
            resource_tab: false,
            find_more: false,
            micropython_tab: false,
            library_query: String::new(),
            libraries: vec![],
            state_path: String::new(),
            last_poll: Instant::now(),
            started: Instant::now(),
            folder_picker: None,
            desktop_tx,
            desktop_rx,
            capture: std::env::args()
                .collect::<Vec<_>>()
                .windows(2)
                .find(|args| args[0] == "--capture")
                .map(|args| args[1].clone().into()),
            frames: 0,
            logo_gesture: LogoGesture::default(),
            frame: frame::Frame::default(),
            developer_open: false,
            #[cfg(test)]
            monitor_geometry: None,
            #[cfg(test)]
            monitor_rows: vec![],
            #[cfg(test)]
            monitor_text_origins: vec![],
            #[cfg(test)]
            monitor_offset: Vec2::ZERO,
            #[cfg(test)]
            board_geometry: None,
            #[cfg(test)]
            board_rows: Vec::new(),
            #[cfg(test)]
            board_viewport: None,
            #[cfg(test)]
            stop_geometry: None,
            #[cfg(test)]
            controls_viewport: None,
            #[cfg(test)]
            control_cards: Vec::new(),
            #[cfg(test)]
            project_geometry: None,
            #[cfg(test)]
            resource_geometry: None,
            #[cfg(test)]
            picker_actions: None,
            #[cfg(test)]
            monitor_frame: None,
            #[cfg(test)]
            tab_geometry: egui::Rect::NOTHING,
            #[cfg(test)]
            tool_geometry: None,
            #[cfg(test)]
            options_geometry: None,
            #[cfg(test)]
            baud_geometry: None,
            #[cfg(test)]
            logs_geometry: None,
            #[cfg(test)]
            speed_geometry: None,
            #[cfg(test)]
            speed_dialog_geometry: None,
            #[cfg(test)]
            resource_columns: None,
        };
        app.build_log.push(
            "MCU Lite\nOpen an Arduino or MicroPython sketch. Select its board and port to upload.",
            "info",
            true,
        );
        if offline_preview {
            if std::env::args().any(|arg| arg == "--preview-target") {
                app.event(Event {
                    event: "target".into(),
                    data: json!({"name": "ESP32 Development Board [espressif32:esp32dev]",
                        "platform": "espressif32", "framework": "arduino"}),
                });
            }
            if std::env::args().any(|arg| arg == "--preview-sketch") {
                app.source = if cfg!(windows) {
                    "C:\\Preview\\Blink"
                } else {
                    "/preview/Blink"
                }
                .into();
                app.project_input = app.source.clone();
                app.files = vec!["Blink.ino".into(), "pins.h".into(), "PINOUT.md".into()];
            }
            if std::env::args().any(|arg| arg == "--preview-dark") {
                apply_theme(ctx, true);
            }
            app.ready = true;
            app.compact_controls = std::env::args().any(|arg| arg == "--preview-controls");
            app.serial_tab = std::env::args().any(|arg| arg == "--preview-serial");
            if std::env::args().any(|arg| arg == "--preview-code") {
                app.code_tab = true;
                app.editor.preview(&app.source);
                if std::env::args().any(|arg| arg == "--preview-page") {
                    app.editor.preview_page();
                }
                if std::env::args().any(|arg| arg == "--preview-review") {
                    app.preview_review();
                }
            }
            if std::env::args().any(|arg| arg == "--preview-terminal") {
                app.terminal.open = true;
                app.terminal.preview(ctx);
            }
            app.resources_open = std::env::args().any(|arg| arg == "--preview-resources");
            app.installed
                .preview(std::env::args().any(|arg| arg == "--preview-samples"));
            if std::env::args().any(|arg| arg == "--preview-samples") {
                app.resources_open = true;
            }
            if std::env::args().any(|arg| arg == "--preview-resource-boards") {
                app.resources_open = true;
                app.resource_tab = true;
            }
            if std::env::args().any(|arg| arg == "--preview-micropython") {
                app.resources_open = true;
                app.micropython_tab = true;
                app.micropython.idf_version = "v5.5.2".into();
                app.micropython_samples
                    .show_sample(&resource_browser::MICROPYTHON_SAMPLES[0]);
                if !app.board.is_empty() {
                    app.micropython_project = true;
                    app.files = vec!["main.py".into(), "boot.py".into()];
                    app.fixed_speed = Some(115200);
                    app.micropython.idf_ready = true;
                    app.micropython.compile_board = true;
                    app.micropython.upload_board = true;
                    app.micropython.firmware_board = "ESP32_GENERIC".into();
                }
            }
            if std::env::args().any(|arg| arg == "--preview-firmware") {
                // ESP-IDF setup preparing one board's MicroPython firmware.
                app.micropython_project = true;
                app.files = vec!["main.py".into(), "boot.py".into()];
                app.firmware = Some(FirmwareBoard {
                    name: "ESP32-S3".into(),
                    tag: "ESP32_GENERIC_S3".into(),
                    step: "Board 3 of 10".into(),
                    detail: "MicroPython 1.29.0 · building with ESP-IDF v5.5.2".into(),
                    percent: Some(42),
                });
                for step in 430..=454 {
                    let line = format!(
                        "[{step}/1047] Building C object esp-idf/main/CMakeFiles/__idf_main.dir/main.c.obj"
                    );
                    app.build_log.push(&line, "dim", true);
                }
            }
            if std::env::args().any(|arg| arg == "--preview-keys") {
                app.keys_open = true;
                app.keys = serde_json::from_value(json!({
                    "unlocked": true, "scope": "local", "signed_in": true, "usable": true,
                    "hint": "Sketch Blink. Only this sketch can use these keys. They are encrypted in its \
                             hidden build folder and work only on this computer.",
                    "usage": "Use a key by its name. C++: WiFi.begin(WIFI_SSID, WIFI_PASSWORD); with no \
                              #include. MicroPython: from secret_keys import WIFI_SSID.",
                    "status": "Saved PORT in Local Keys.", "default_type": "const char*",
                    "priority": "local", "cloud_add": true,
                    "cloud_keys": [{"name": "API_HOST", "label": "const char*"}, {"name": "API_PORT", "label": "int"},
                                   {"name": "API_TOKEN", "label": "const char*"}],
                    "scopes": [{"id": "local", "label": "Local Keys"}, {"id": "global", "label": "Global Keys"},
                               {"id": "cloud", "label": "Cloud Keys"}],
                    "types": [{"id": "const char*", "label": "const char*"}, {"id": "int", "label": "int"}],
                    "rows": [{"name": "WIFI_SSID", "type": "const char*", "label": "const char*", "value": "Workshop"},
                             {"name": "WIFI_PASSWORD", "type": "const char*", "label": "const char*", "value": null},
                             {"name": "PORT", "type": "int", "label": "int", "value": "8080"}]}))
                .unwrap_or_default();
                app.key_type = app.keys.default_type.clone();
                app.key_shown.insert("WIFI_SSID".into());
                app.keys_cloud_picker = std::env::args().any(|arg| arg == "--preview-cloud-keys");
                app.keys_cloud_ticked = ["API_HOST".into(), "API_TOKEN".into()].into();
            }
            app.project_dialog = std::env::args().any(|arg| arg == "--preview-projects");
            app.board_dialog = std::env::args().any(|arg| arg == "--preview-boards");
            if app.board_dialog && app.micropython_project {
                app.boards = [
                    ("ESP32 / WROOM", "espressif32", "esp32", "ESP32_GENERIC"),
                    ("ESP32-S3", "espressif32", "esp32s3", "ESP32_GENERIC_S3"),
                    ("ESP32-C3", "espressif32", "esp32c3", "ESP32_GENERIC_C3"),
                    ("ESP8266", "espressif8266", "esp8266", "ESP8266_GENERIC"),
                ]
                .map(|(name, platform, mcu, tag)| Board {
                    name: name.into(),
                    platform: platform.into(),
                    mcu: mcu.into(),
                    tag: tag.into(),
                    ..Default::default()
                })
                .to_vec();
                app.board_total = app.boards.len();
                app.open_board_picker();
            } else if app.board_dialog {
                app.boards = [
                    ("Arduino Uno [atmelavr:uno]", "atmelavr", "ATmega328P"),
                    ("Arduino Nano ATmega328 [atmelavr:nanoatmega328]", "atmelavr", "ATmega328P"),
                    ("ESP32 Development Board [espressif32:esp32dev]", "espressif32", "ESP32"),
                    ("Long vendor and product name to demonstrate stable board rows [ststm32:example]", "ststm32", "STM32"),
                ].map(|(name, platform, mcu)| Board {
                    name: name.into(), platform: platform.into(), mcu: mcu.into(),
                    id: name.rsplit_once(':').map(|(_, id)| id.trim_end_matches(']').to_owned()).unwrap_or_default(),
                    ..Default::default()
                }).to_vec();
                app.board_total = app.boards.len();
                app.open_board_picker();
            }
            if std::env::args().any(|arg| arg == "--preview-recents") {
                app.recent_projects =
                    vec!["/preview/WeatherStation".into(), "/preview/MySketch".into()];
                app.recent_boards = vec![
                    "Arduino Uno [atmelavr:uno]".into(),
                    "Arduino Nano ATmega328 [atmelavr:nanoatmega328]".into(),
                ];
            }
            app.about_open = std::env::args().any(|arg| arg == "--preview-about");
            let logs = std::env::args().any(|arg| arg == "--preview-logs");
            if logs || std::env::args().any(|arg| arg == "--preview-wifi") {
                // A Wi-Fi (OTA) board's monitor, and the question before a risky Wi-Fi upload
                // or, with --preview-logs, the guide its Logs list opens.
                app.ports = vec![Port {
                    device: "192.168.1.50".into(),
                    description: "ESP32-S3 (Wi-Fi OTA)".into(),
                    network: true,
                    ..Default::default()
                }];
                app.port = "192.168.1.50".into();
                (app.connected, app.monitor_state) = (true, "connected".into());
                app.serial_log.push("pong", "", true);
                app.serial_log.push_serial(
                    "<LOGS#Setup>Wi-Fi up<LOGS#Setup>\n<LOGS#Sensors>T=24.1 C<LOGS#Sensors>\n",
                    "",
                    false,
                    true,
                );
                app.question = Some(Question {
                    id: 1,
                    kind: "confirm".into(),
                    title: "Check your sketch — Wi-Fi upload".into(),
                    message: "Check your sketch before sending it to 192.168.1.50 over Wi-Fi:\n\n\
                        • The Wi-Fi network changed from HomeNet to Workshop. If the board \
                        cannot join it, it drops off this network.\n\n\
                        • The OTA password changed. The next Wi-Fi upload will need the new \
                        password.\n\nUpload anyway?"
                        .into(),
                    ..Default::default()
                });
                if logs {
                    (app.question, app.logs_guide) = (None, true);
                }
            }
            app.phase = "Preview / no devices or tools".into();
            if std::env::args().any(|arg| arg == "--preview-error") {
                app.error = "Preview diagnostic: a long file path or tool failure remains in the Build monitor and is available in this notice's tooltip.".into();
            }
            app.build_log.push("This visual preview never starts Python, enumerates ports, writes settings or accesses hardware.", "warning", true);
        }
        app
    }

    /// Queue a command for the worker; false when it cannot take one.
    fn send(&mut self, mut request: Value) -> bool {
        #[cfg(test)]
        if request["cmd"]
            .as_str()
            .is_some_and(|cmd| cmd.starts_with("source_") || cmd.starts_with("review_"))
        {
            self.requests.push(request);
            return true;
        }
        let tracked = !matches!(
            request["cmd"].as_str(),
            Some(
                "status"
                    | "ports"
                    | "boards"
                    | "history"
                    | "flavour"
                    | "source_open"
                    | "source_save"
                    | "review_watch"
                    | "review_accept"
                    | "review_reject"
            )
        );
        if self.bridge.is_none() && !tracked {
            return false;
        }
        if tracked {
            self.next_id += 1;
            request["id"] = json!(self.next_id);
            self.awaiting.insert(self.next_id);
            self.pending = true;
        }
        let result = self
            .bridge
            .as_ref()
            .ok_or_else(|| "Visual preview: Python tools are disabled".to_owned())
            .and_then(|bridge| bridge.send(request));
        let sent = result.is_ok();
        if let Err(error) = result {
            if tracked {
                self.awaiting.remove(&self.next_id);
            }
            self.pending = !self.awaiting.is_empty();
            self.error = error;
        }
        sent
    }

    fn action(&mut self, cmd: &str) {
        let title = match cmd {
            "compile" => "Compile",
            "upload" => "Upload",
            _ => "",
        };
        if !title.is_empty() && self.review_blocks(title) {
            return;
        }
        // A build reads the disk, so the code editor's changes go there first.
        if matches!(cmd, "compile" | "upload") && self.editor.unsaved() {
            let cmd = cmd.to_owned();
            return self.save_then(move |app, _| app.action(&cmd));
        }
        self.pending = true;
        self.error.clear();
        // Compile and Upload report in the Build monitor: show it while they run.
        if matches!(cmd, "compile" | "upload") {
            self.show_build_monitor();
        }
        self.send(
            json!({"cmd": cmd, "clear_build": self.clear_build, "clear_serial": self.clear_serial}),
        );
    }

    fn idle(&self) -> bool {
        self.ready && !self.busy && !self.pending && !self.resource_busy
    }

    /// An action (compile, upload, clean, flash, a Resources job) is running: the project
    /// selector, Cloud and Resources stay closed until it ends. Lite's own start is not one,
    /// so a sketch can still be chosen while it starts.
    fn action_running(&self) -> bool {
        self.ready && !self.idle() && !self.starting_up()
    }

    /// Lite's own start, before it can open a sketch: Python tools launching, then the
    /// worker's catalog refresh or package cleanup. A failed start is not one.
    fn starting_up(&self) -> bool {
        if self.ready {
            self.starting || (self.busy && self.phase == FINISHING_START)
        } else {
            self.phase == STARTING_TOOLS
        }
    }

    /// The controls wait for Lite's start; show that it is loading, not broken.
    fn starting_banner(&self, ui: &mut egui::Ui) {
        let palette = Palette::from_context(ui.ctx());
        let detail = if self.ready {
            "Preparing boards and shared tools. The controls unlock when this finishes."
        } else {
            "Starting Python tools. The controls unlock when Lite is ready."
        };
        egui::Frame::new()
            .fill(YELLOW)
            .stroke(Stroke::new(2.0_f32, INK))
            .shadow(hard_shadow(palette, 3))
            .inner_margin(8)
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal(|ui| {
                    spinner(ui, 18.0, INK);
                    ui.label(RichText::new("Loading Lite").font(bold(14.0)).color(INK));
                    ui.add(egui::Label::new(RichText::new(detail).color(INK)).truncate());
                });
            });
        ui.add_space(6.0);
    }

    /// The opening dialog offers the last sketch no other window has open.
    fn offer_last_sketch(&mut self) {
        if self.sketch_offered || !self.project_dialog || !self.source.is_empty() {
            return;
        }
        let last = self.recent_projects.iter().find(|path| {
            !self
                .open_elsewhere
                .iter()
                .any(|open| same_folder(open, path))
        });
        if let Some(last) = last {
            self.sketch_offered = true;
            if self.project_input.is_empty() {
                self.project_input.clone_from(last);
                self.project_focus = true;
            }
        }
    }

    /// One click on the logo opens About at once; five wait until the Python tools are ready.
    fn take_logo_clicks(&mut self, now: Instant) -> usize {
        if self.logo_gesture.count == 5 && (!self.ready || self.offline_preview) {
            return 0;
        }
        self.logo_gesture.take_clicks(now)
    }

    fn action_problem(&self, upload: bool) -> Option<&'static str> {
        if !self.ready {
            Some("Wait for Python tools to start")
        } else if !self.idle() {
            Some("Wait for the current operation to finish")
        } else if self.resources_open {
            // Resources changes the boards and libraries a build uses.
            Some("Close Resources to compile or upload")
        } else if self.source.is_empty() {
            Some("Open a sketch folder first")
        } else if self.board.is_empty() {
            Some("Choose a board first")
        } else if self.micropython_project && !self.micropython.idf_ready {
            Some("Install ESP-IDF in Resources → MicroPython")
        } else if self.micropython_project
            && !(if upload {
                self.micropython.upload_board
            } else {
                self.micropython.compile_board
            })
        {
            Some("Choose a MicroPython board")
        } else if !self.micropython_project && self.framework.is_empty() {
            Some("Choose a supported board first")
        } else if upload
            && (self.port.is_empty() || !self.ports.iter().any(|port| port.device == self.port))
        {
            Some("Select a connected serial port before Upload")
        } else if upload
            && self.network_port()
            // A MicroPython board on Wi-Fi takes uploads through its WebREPL.
            && !self.micropython_project
            && (!matches!(self.platform.as_str(), "espressif32" | "espressif8266")
                || self.framework != "arduino")
        {
            Some("Wi-Fi uploads work with ESP32 and ESP8266 Arduino sketches")
        } else {
            None
        }
    }

    /// The selected port is a Wi-Fi (OTA) board: its monitor has no baud rate.
    fn network_port(&self) -> bool {
        self.ports
            .iter()
            .any(|port| port.network && port.device == self.port)
    }

    /// Connected, or a Wi-Fi monitor still trying to reach its board.
    fn monitor_active(&self) -> bool {
        self.connected || matches!(self.monitor_state.as_str(), "connecting" | "reconnecting")
    }

    fn open_project(&mut self, path: String) {
        let path = path.trim();
        if path.is_empty() || self.folder_picker.is_some() {
            return;
        }
        if !self.idle() {
            // Chosen while Lite starts: open it as soon as Lite can, instead of dropping the click.
            if self.starting_up() && self.source.is_empty() {
                self.error.clear();
                self.project_input = path.to_owned();
                self.startup_project = Some(path.to_owned());
            }
            return;
        }
        self.error.clear();
        if self.project_dialog {
            self.project_input = path.to_owned();
        }
        // Let the worker resolve file paths, check ownership and validate sources
        // before it opens this sketch or asks us for an independent window.
        self.send(json!({"cmd": "project", "path": path, "open_in_new_window": true}));
    }

    fn open_project_window(&mut self, path: &str) {
        if self.offline_preview {
            return;
        }
        match crate::desktop::open_window(path) {
            Ok(()) => {
                self.project_dialog = false;
                let name = std::path::Path::new(path)
                    .file_name()
                    .map(|name| name.to_string_lossy())
                    .unwrap_or_else(|| path.into());
                self.build_log.push(
                    &format!("Opening {name} in a new Lite window."),
                    "info",
                    true,
                );
            }
            Err(error) => self.error = error,
        }
    }

    fn browse_folder(&mut self, ctx: &egui::Context, frame: &eframe::Frame) {
        if self.offline_preview || self.folder_picker.is_some() {
            return;
        }
        let path = self.project_input.trim();
        let start = if path.is_empty() {
            self.recent_projects.first().map(PathBuf::from)
        } else {
            Some(PathBuf::from(path))
        };
        // Like the main app, show the sketch files themselves; the worker opens the chosen file's folder.
        let dialog = rfd::FileDialog::new()
            .set_title("Select a sketch file")
            .add_filter(
                "Project Files & Sketches",
                &["ino", "py", "cpp", "c", "h", "hpp", "S", "s", "txt", "md"],
            )
            .add_filter("Standard Arduino Sketches", &["ino", "c"])
            .add_filter("MicroPython Sources", &["py"])
            .add_filter(
                "C/C++ & Assembly Sources and Headers",
                &["cpp", "c", "h", "hpp", "S", "s"],
            )
            .add_filter("Text & Markdown Files", &["txt", "md"])
            .add_filter("All Files", &["*"])
            .set_parent(frame);
        let (tx, rx) = mpsc::channel();
        let repaint = ctx.clone();
        match std::thread::Builder::new()
            .name("lite-folder-picker".into())
            .spawn(move || {
                let start = start.as_deref().and_then(|path| {
                    if path.is_dir() {
                        Some(path)
                    } else {
                        path.parent().filter(|parent| parent.is_dir())
                    }
                });
                let dialog = match start {
                    Some(path) => dialog.set_directory(path),
                    None => dialog,
                };
                let _ = tx.send(dialog.pick_file());
                repaint.request_repaint();
            }) {
            Ok(_) => self.folder_picker = Some(rx),
            Err(error) => self.error = format!("Could not open the file chooser: {error}"),
        }
    }

    fn open_sketch_directory(&mut self, ctx: &egui::Context) {
        if self.offline_preview {
            return;
        }
        let directory = std::path::PathBuf::from(&self.source);
        let tx = self.desktop_tx.clone();
        let ctx = ctx.clone();
        if let Err(error) = std::thread::Builder::new()
            .name("lite-open-folder".into())
            .spawn(move || {
                if let Err(error) = crate::desktop::open_directory(&directory) {
                    let _ = tx.send(error);
                    ctx.request_repaint();
                }
            })
        {
            self.error = format!("Could not start the file manager: {error}");
        }
    }

    fn choose_board(&mut self, name: String) {
        self.error.clear();
        self.send(json!({"cmd": "board", "name": name}));
        self.board_dialog = false;
    }

    /// Dialogs are modal, like the main app's project selector: while one is
    /// open the workspace behind it takes no clicks, keyboard focus or popups.
    /// The board picker opens from Resources and stays above it.
    fn modal_dialogs(&mut self, ctx: &egui::Context) {
        let open = [
            (self.project_dialog, PROJECT_DIALOG),
            (self.resources_open, RESOURCES_DIALOG),
            (self.board_dialog, BOARD_DIALOG),
            (self.speed_question.is_some(), SPEED_DIALOG),
            (self.question.is_some(), QUESTION_DIALOG),
            (self.logs_guide, LOGS_GUIDE_DIALOG),
            (self.keys_open, SECRET_KEYS_DIALOG),
            (self.keys_open && self.keys_cloud_picker, CLOUD_KEYS_DIALOG),
            (self.about_open, ABOUT_DIALOG),
            (self.editor.closing, editor::UNSAVED_DIALOG),
            (self.terminal.closing, terminal::CLOSE_DIALOG),
            (self.review.asking(), review::REJECT_DIALOG),
        ];
        let Some(top) = open
            .iter()
            .rev()
            .find(|(open, _)| *open)
            .map(|(_, title)| *title)
        else {
            return;
        };
        let palette = Palette::from_context(ctx);
        ctx.layer_painter(egui::LayerId::new(
            egui::Order::Middle,
            egui::Id::new("lite-modal-backdrop"),
        ))
        .rect_filled(
            ctx.content_rect(),
            frame::round(ctx),
            Color32::from_black_alpha(if palette.dark { 120 } else { 45 }),
        );
        let layer = egui::LayerId::new(egui::Order::Foreground, egui::Id::new(top));
        ctx.move_to_top(layer);
        ctx.memory_mut(|memory| memory.set_modal_layer(layer));
        // The board picker and confirmations handle their own Escape and Enter keys.
        if top != BOARD_DIALOG
            && top != SPEED_DIALOG
            && top != QUESTION_DIALOG
            && top != editor::UNSAVED_DIALOG
            && top != terminal::CLOSE_DIALOG
            && ctx.input(|i| i.key_pressed(egui::Key::Escape))
        {
            if top == RESOURCES_DIALOG
                && (self.installed.escape_find(ctx) || self.micropython_samples.escape_find(ctx))
            {
                return;
            }
            match top {
                PROJECT_DIALOG if self.folder_picker.is_none() => self.project_dialog = false,
                PROJECT_DIALOG => (),
                LOGS_GUIDE_DIALOG => self.logs_guide = false,
                SECRET_KEYS_DIALOG => self.close_keys(),
                CLOUD_KEYS_DIALOG => self.keys_cloud_picker = false,
                ABOUT_DIALOG => self.about_open = false,
                _ => self.resources_open = false,
            }
        }
    }

    fn open_board_picker(&mut self) {
        if !self.board_query.is_empty() {
            self.board_query.clear();
            self.reset_board_search();
        }
        self.board_candidate = self.board.clone();
        self.board_focus_search = true;
        self.board_dialog = true;
    }

    /// A PLC sketch: a Standard Arduino sketch whose root main is a .S (AVR assembly), with no root .ino.
    fn plc_project(&self) -> bool {
        let root = self.files.iter().filter(|name| !name.contains('/'));
        let mut assembly = false;
        for name in root {
            if name.to_ascii_lowercase().ends_with(".ino") {
                return false;
            }
            assembly |= name.ends_with(".S");
        }
        assembly
    }

    fn reset_board_search(&mut self) {
        self.board_query_at = Instant::now();
        self.board_sent = None;
        self.boards.clear();
        self.board_total = 0;
        self.board_fuzzy = false;
        self.board_loading = true;
        self.board_candidate.clear();
    }

    fn event(&mut self, event: Event) {
        let data = event.data;
        self.installed.event(&event.event, &data);
        let text = |key: &str| data[key].as_str().unwrap_or("").to_owned();
        match event.event.as_str() {
            "ack" => {
                if let Some(id) = data["id"].as_u64() {
                    self.awaiting.remove(&id);
                }
                self.pending = !self.awaiting.is_empty();
            }
            "ready" => {
                self.ready = true;
                // The worker's first state follows at once and says whether its
                // start is still running; nothing may be sent before that.
                self.busy = true;
                self.phase = FINISHING_START.into();
                self.stop_reason = "Lite is finishing its start. This step ends by itself".into();
                self.state_path = text("state_path");
                self.send(json!({"cmd": "boards", "query": ""}));
                self.send(json!({"cmd": "history"}));
            }
            "flavour" => {
                self.flavour = data.clone();
                self.flavour_waiting = false;
            }
            "history" => {
                self.recent_projects =
                    serde_json::from_value(data["projects"].clone()).unwrap_or_default();
                self.recent_boards =
                    serde_json::from_value(data["boards"].clone()).unwrap_or_default();
            }
            "state" => {
                self.busy = data["busy"].as_bool().unwrap_or(false);
                self.stop_enabled = data["stop"]["enabled"].as_bool().unwrap_or(false);
                self.stop_reason = data["stop"]["reason"]
                    .as_str()
                    .unwrap_or("Wait for operation status")
                    .to_owned();
                self.board = text("board");
                self.platform = text("platform");
                self.framework = text("framework");
                self.port = text("port");
                self.connected = data["monitor"].as_bool().unwrap_or(false);
                self.developer_open = data["developer_access"].as_bool().unwrap_or(false);
                self.baud = data["baud"].as_u64().unwrap_or(self.baud as u64) as u32;
                self.speed = data["upload_speed"].as_u64().unwrap_or(self.speed as u64) as u32;
                self.fixed_speed = data["fixed_upload_speed"]
                    .as_u64()
                    .map(|speed| speed as u32);
                self.micropython =
                    serde_json::from_value(data["micropython"].clone()).unwrap_or_default();
                self.starting = data["starting"].as_bool().unwrap_or(false);
                if !self.busy {
                    self.phase = "Ready".into();
                }
            }
            "ports" => self.ports = serde_json::from_value(data).unwrap_or_default(),
            "secret_keys" => self.keys_event(data),
            "sketches" => {
                self.open_elsewhere =
                    serde_json::from_value(data["open_elsewhere"].clone()).unwrap_or_default();
                self.offer_last_sketch();
            }
            "boards" => {
                if text("query") == self.board_query {
                    self.boards = serde_json::from_value(data["items"].clone()).unwrap_or_default();
                    self.board_total =
                        data["total"].as_u64().unwrap_or(self.boards.len() as u64) as usize;
                    self.board_fuzzy = data["fuzzy"].as_bool().unwrap_or(false);
                    self.board_loading = false;
                    if self.board_dialog
                        && !self.board_query.trim().is_empty()
                        && !self.board_fuzzy
                        && self.board_candidate.is_empty()
                        && let Some(first) = self.boards.first()
                    {
                        self.board_candidate = first.name.clone();
                    }
                }
            }
            "project" => {
                if self.source != text("path") {
                    self.editor = Default::default();
                    self.review = Default::default();
                }
                self.source = text("path");
                let micropython = data["language"].as_str() == Some("micropython");
                if micropython != self.micropython_project {
                    // MicroPython sketches pick from MicroPython's own boards.
                    self.reset_board_search();
                }
                self.micropython_project = micropython;
                self.project_input = self.source.clone();
                self.files = serde_json::from_value(data["files"].clone()).unwrap_or_default();
                self.sketch_channels =
                    serde_json::from_value(data["channels"].clone()).unwrap_or_default();
                self.log_channel.clear();
                self.source_in_cloud = data["cloud"].as_bool().unwrap_or(false);
                self.project_dialog = false;
                self.recheck_files();
            }
            "source" if data["path"].as_str() == Some(self.source.as_str()) => {
                self.source_event(&data)
            }
            "review" | "review:edit" if data["path"].as_str() == Some(self.source.as_str()) => {
                self.review_event(&event.event, &data)
            }
            "cloud" => {
                self.cloud = serde_json::from_value(data).unwrap_or_default();
                if self.cloud.signed_in {
                    self.cloud_password.clear();
                }
            }
            // A Cloud sketch is on this computer: it opens as a recent sketch would. Busy, it waits in the path field.
            "cloud:open" => {
                let path = text("path");
                self.shared_input.clear();
                self.project_input = path.clone();
                self.open_project(path);
            }
            "project:files" if data["path"].as_str() == Some(self.source.as_str()) => {
                if let Ok(files) = serde_json::from_value(data["files"].clone()) {
                    self.files = files;
                }
                if let Ok(channels) = serde_json::from_value(data["channels"].clone()) {
                    self.sketch_channels = channels;
                }
                self.recheck_files();
            }
            "project:window" => self.open_project_window(&text("path")),
            "target" => {
                self.board = text("name");
                self.platform = text("platform");
                self.framework = text("framework");
            }
            "console:log" => self.build_log.push_progress(
                &text("text"),
                &text("tag"),
                data["newline"].as_bool().unwrap_or(true),
                data["progress_key"].as_str(),
            ),
            "diagnostic" => self.build_log.push(&text("text"), "dim", true),
            "serial:log" => self.serial_log.push_serial(
                &text("text"),
                &text("tag"),
                data["newline"].as_bool().unwrap_or(false),
                data["stream"].as_bool().unwrap_or(false),
            ),
            "console:clear" => self.build_log = Log::default(),
            "firmware" => self.firmware = serde_json::from_value(data).ok(),
            "serial:clear" => self.serial_log = Log::default(),
            "port:reset" => {
                let port = text("port");
                if !self.port.is_empty() && (port.is_empty() || port == self.port) {
                    self.reset_until = Some(Instant::now() + RESET_BLINK);
                }
            }
            "serial:status" => {
                self.connected = data["connected"].as_bool().unwrap_or(false);
                self.monitor_state = text("state");
                self.monitor_issue = if self.connected || data["online"].as_bool() != Some(true) {
                    String::new()
                } else if data["issue"].as_str() == Some("no_answer") {
                    "no_answer".into()
                } else {
                    "no_server".into()
                };
                if let Some(baud) = data["baud"].as_u64() {
                    self.baud = baud as u32;
                }
            }
            "operation:phase" => {
                self.busy = data["is_busy"].as_bool().unwrap_or(false);
                self.phase = text("phase");
                if !self.busy {
                    self.question = None; // Stopped or timed out: nobody waits for the answer.
                }
                // Only a reported success counts: a build that fails inside Upload reports none.
                if !self.busy
                    && self.serial_on_success
                    && data["success"].as_bool() == Some(true)
                    && matches!(data["op"].as_str(), Some("upload" | "flash"))
                {
                    self.show_serial_monitor();
                }
                if !self.busy
                    || matches!(
                        self.phase.as_str(),
                        "flashing" | "writing" | "erasing" | "resetting" | "cleaning"
                    )
                {
                    // A log burst can split phase and policy across UI batches.
                    // Close the old cancellation affordance immediately; only
                    // the worker's authority may enable it again.
                    self.stop_enabled = false;
                    self.stop_reason = if self.busy {
                        "Wait for the protected operation to finish"
                    } else {
                        "No cancellable operation is running"
                    }
                    .into();
                }
            }
            "console:progress" => {
                let action = text("action");
                if !action.is_empty() {
                    self.phase = action;
                }
            }
            "question" => {
                self.question = serde_json::from_value(data).ok();
                self.question_password.clear();
            }
            "resource:busy" => {
                self.resource_busy = data.as_bool().unwrap_or(false);
            }
            "stop:state" => {
                self.stop_enabled = data["enabled"].as_bool().unwrap_or(false);
                self.stop_reason = text("reason");
            }
            "libraries" => {
                if text("query") == self.library_query {
                    self.libraries =
                        serde_json::from_value(data["items"].clone()).unwrap_or_default();
                }
            }
            "resource:installed" => {
                self.phase = format!("Installed {}", text("spec"));
                self.installed.open = false;
            }
            "developer:status" => self.developer_open = data.as_bool().unwrap_or(false),
            "developer:ready" => {
                if let Some(pid) = data["pid"].as_u64().and_then(|pid| u32::try_from(pid).ok())
                    && crate::desktop::allow_portal_activation(pid)
                {
                    self.send(json!({"cmd": "developer_activate"}));
                }
            }
            "error" | "fatal" => {
                self.error = text("message");
                if event.event == "fatal" {
                    self.pending = false;
                    self.awaiting.clear();
                    self.ready = false;
                    self.developer_open = false;
                    self.busy = false;
                    self.starting = false;
                    self.resource_busy = false;
                    self.stop_enabled = false;
                    self.stop_reason = "Python tools are unavailable".into();
                    self.phase = "Tools unavailable".into();
                    self.cloud.busy = false;
                    self.editor.disconnected();
                    self.review = Default::default();
                }
                self.build_log.push(&self.error, "error", true);
            }
            "notification" if data["type"].as_str() == Some("error") => {
                self.error = text("message")
            }
            _ => {}
        }
    }

    fn project_picker(&mut self, ctx: &egui::Context) -> bool {
        let palette = Palette::from_context(ctx);
        let (mut browse, mut close) = (false, false);
        let window = frameless_picker_window(ctx, PROJECT_DIALOG, DIALOG_SIZE, 340.0)
            .enabled(self.folder_picker.is_none() && !self.action_running())
            .show(ctx, |ui| {
                let help = "Open an Arduino sketch or a MicroPython folder with main.py.";
                if ui.available_height() >= 270.0 {
                    let heading = RichText::new(PROJECT_DIALOG).heading();
                    ui.add(egui::Label::new(heading).selectable(false));
                    ui.add(egui::Label::new(help).selectable(false).truncate());
                }
                let path = ui
                    .add(
                        egui::TextEdit::singleline(&mut self.project_input)
                            .id(egui::Id::new(PROJECT_PATH))
                            .hint_text("Sketch folder or source file")
                            .margin(egui::vec2(6.0, 6.0))
                            .desired_width(f32::INFINITY),
                    )
                    .on_hover_text(help);
                if std::mem::take(&mut self.project_focus) {
                    path.request_focus();
                }
                let starting = self.starting_up();
                let ready = (self.idle() || starting) && self.folder_picker.is_none();
                let can_open = ready && !self.project_input.trim().is_empty();
                if starting {
                    let waiting = self.startup_project.as_deref().map(|path| {
                        let name = std::path::Path::new(path)
                            .file_name()
                            .map_or_else(|| path.into(), |name| name.to_string_lossy());
                        format!("Opening {name} when Lite is ready…")
                    });
                    ui.horizontal(|ui| {
                        spinner(ui, 14.0, Palette::from_context(ui.ctx()).ink);
                        ui.add(
                            egui::Label::new(waiting.unwrap_or_else(|| {
                                "Lite is still loading. Choose a sketch; it opens when Lite is ready."
                                    .into()
                            }))
                            .truncate(),
                        );
                    });
                }
                let mut submit =
                    can_open && path.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                let tab_width = |label: &str| {
                    ui.painter()
                        .layout_no_wrap(label.to_owned(), bold(14.0), palette.ink)
                        .size()
                        .x
                        + 26.0
                };
                let gap = ui.spacing().item_spacing.x;
                let mut tabs = [
                    (PickerTab::Recent, "Recently opened"),
                    (PickerTab::Cloud, "Cloud"),
                    (PickerTab::Shared, "Shared Sketch"),
                ];
                let tabs_width: f32 = tabs.iter().map(|(_, label)| tab_width(label) + gap).sum();
                // Browse, Open sketch and the tabs share one row when it fits.
                let one_row = ui.available_width() >= 116.0 + 144.0 + tabs_width + 2.0 * gap;
                if ui.available_width() < tabs_width {
                    (tabs[0].1, tabs[2].1) = ("Recent", "Shared");
                }
                let actions = action_row(ui, false, 36.0, |ui| {
                    browse = button(
                        ui,
                        "Browse",
                        "folder",
                        Tone::Secondary,
                        egui::vec2(116.0, 36.0),
                    )
                    .clicked();
                    ui.add_enabled_ui(can_open, |ui| {
                        submit |= button(
                            ui,
                            "Open sketch",
                            "",
                            Tone::Primary,
                            egui::vec2(144.0, 36.0),
                        )
                        .clicked();
                    });
                    if one_row {
                        ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                            for (kind, label) in tabs.into_iter().rev() {
                                if tab(ui, self.picker_tab == kind, label).clicked() {
                                    self.picker_tab = kind;
                                }
                            }
                        });
                    }
                });
                #[cfg(test)]
                {
                    self.picker_actions = Some((actions.response.rect, ui.clip_rect()));
                }
                #[cfg(not(test))]
                let _ = actions;
                if !self.error.is_empty() {
                    ui.add(
                        egui::Label::new(
                            RichText::new(&self.error).color(palette.log_color(LogTone::Error)),
                        )
                        .truncate(),
                    );
                }
                let mut selected = None;
                let footer = 36.0 + ui.spacing().item_spacing.y;
                if ui.available_height() >= footer + 36.0 {
                    if !one_row {
                        ui.horizontal(|ui| {
                            for (kind, label) in tabs {
                                if tab(ui, self.picker_tab == kind, label).clicked() {
                                    self.picker_tab = kind;
                                }
                            }
                        });
                    }
                    let height = (ui.available_height() - footer - 2.0).max(1.0);
                    if self.picker_tab != PickerTab::Recent {
                        self.cloud_section(ui, height);
                    } else {
                        egui::ScrollArea::vertical()
                            .id_salt("recent-projects-picker")
                            .auto_shrink([false, false])
                            .min_scrolled_height(height)
                            .max_height(height)
                            .show(ui, |ui| {
                                if self.recent_projects.is_empty() {
                                    ui.label("Opened sketches will appear here.");
                                }
                                ui.add_enabled_ui(ready, |ui| {
                                    for path in &self.recent_projects {
                                        if recent_sketch(ui, path, &self.open_elsewhere) {
                                            selected = Some(path.clone());
                                        }
                                    }
                                });
                            });
                    }
                }
                ui.with_layout(egui::Layout::bottom_up(Align::Max), |ui| {
                    close = button(
                        ui,
                        "Close",
                        "",
                        Tone::Secondary,
                        egui::vec2(88.0, 36.0),
                    )
                    .clicked();
                });
                if let Some(path) = selected.or_else(|| submit.then(|| self.project_input.clone()))
                {
                    self.open_project(path);
                }
            });
        #[cfg(test)]
        {
            self.project_geometry = window.map(|window| window.response.rect);
        }
        #[cfg(not(test))]
        let _ = window;
        self.project_dialog = !close;
        browse
    }

    /// Sends one Cloud request; the worker answers each with one "cloud" event.
    fn cloud_request(&mut self, mut request: Value, working: &str) {
        if self.cloud.busy || self.bridge.is_none() {
            return;
        }
        if request["action"] == "upload" && self.review_blocks("Save to Cloud") {
            return;
        }
        if request["action"] == "upload" && self.editor.unsaved() {
            let working = working.to_owned();
            return self.save_then(move |app, _| app.cloud_request(request, &working));
        }
        request["cmd"] = json!("cloud");
        self.cloud.busy = true;
        self.cloud.failed = false;
        self.cloud.conflict = None;
        self.cloud.message = working.to_owned();
        self.send(request);
        if !self.awaiting.contains(&self.next_id) {
            // It never reached the worker; send() said why in the dialog's error line.
            self.cloud.busy = false;
            self.cloud.message.clear();
        }
    }

    /// The Open sketch dialog's Cloud tab (python/cloud.py): sign in, open a Cloud sketch to compile and upload,
    /// or save the open sketch to Cloud. Creating accounts and editing sketches stay in the main app.
    /// Its Shared Sketch tab uses the same account.
    fn cloud_section(&mut self, ui: &mut egui::Ui, height: f32) {
        let palette = Palette::from_context(ui.ctx());
        let ready = self.ready && !self.starting_up();
        if !self.cloud_asked && ready && self.bridge.is_some() {
            self.cloud_asked = true;
            self.cloud_request(json!({"action": "state"}), "Checking your Cloud account…");
        }
        let status = if !self.cloud.message.is_empty() {
            self.cloud.message.clone()
        } else if self.cloud.signed_in || self.cloud.busy {
            String::new()
        } else if self.bridge.is_none() {
            "Cloud needs Lite's Python tools.".into()
        } else if !self.cloud_asked {
            "Cloud opens once Lite is ready.".into()
        } else if !self.cloud.configured {
            "The built-in Cloud connection is unavailable.".into()
        } else if self.picker_tab == PickerTab::Shared {
            "Sign in to open a shared sketch, or to share one of yours.".into()
        } else {
            "Sign in to open your Cloud sketches here.".into()
        };
        egui::ScrollArea::vertical()
            .id_salt((
                "cloud-sketches-picker",
                self.picker_tab == PickerTab::Shared,
            ))
            .auto_shrink([false, false])
            .min_scrolled_height(height)
            .max_height(height)
            .show(ui, |ui| {
                if !status.is_empty() {
                    ui.horizontal(|ui| {
                        if self.cloud.busy {
                            spinner(ui, 14.0, Palette::from_context(ui.ctx()).ink);
                        }
                        let color = if self.cloud.failed {
                            palette.log_color(LogTone::Error)
                        } else {
                            palette.muted
                        };
                        ui.add(egui::Label::new(RichText::new(&status).color(color)).wrap());
                    });
                }
                if self.cloud.signed_in && self.picker_tab == PickerTab::Shared {
                    self.shared_open(ui, ready);
                    ui.add_space(6.0);
                    self.shared_own(ui, ready);
                } else if self.cloud.signed_in {
                    self.cloud_account(ui);
                    self.cloud_conflict(ui);
                    self.cloud_list(ui, ready);
                } else if self.cloud_asked && self.cloud.configured && !self.cloud.busy {
                    self.cloud_sign_in(ui);
                }
            });
    }

    fn cloud_sign_in(&mut self, ui: &mut egui::Ui) {
        ui.add(
            egui::TextEdit::singleline(&mut self.cloud_email)
                .hint_text("Email address")
                .margin(egui::vec2(6.0, 6.0))
                .desired_width(f32::INFINITY),
        );
        let password = ui.add(
            egui::TextEdit::singleline(&mut self.cloud_password)
                .password(true)
                .hint_text("Password")
                .margin(egui::vec2(6.0, 6.0))
                .desired_width(f32::INFINITY),
        );
        if self.cloud.secure {
            ui.checkbox(&mut self.cloud_remember, "Keep me signed in")
                .on_hover_text(
                    "Your system keeps the session, so Lite and MCU Flasher sign in by themselves.",
                );
        }
        let filled = !self.cloud_email.trim().is_empty() && !self.cloud_password.is_empty();
        let mut submit =
            filled && password.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
        action_row(ui, false, 36.0, |ui| {
            ui.add_enabled_ui(filled, |ui| {
                submit |=
                    button(ui, "Sign in", "", Tone::Primary, egui::vec2(116.0, 36.0)).clicked();
            });
        });
        ui.add(
            egui::Label::new(
                RichText::new(
                    "No account yet? Create one in MCU Flasher's Cloud tab or in the Android app.",
                )
                .color(Palette::from_context(ui.ctx()).muted),
            )
            .wrap(),
        );
        if submit {
            let request = json!({
                "action": "sign_in",
                "email": self.cloud_email.trim(),
                "password": self.cloud_password,
                "remember": self.cloud_remember && self.cloud.secure,
            });
            self.cloud_request(request, "Signing in…");
        }
    }

    /// The account row: who is signed in, Refresh, Sign out and Save to Cloud.
    fn cloud_account(&mut self, ui: &mut egui::Ui) {
        let idle = !self.cloud.busy;
        let can_save = idle && !self.source.is_empty() && !self.source_in_cloud;
        let hint = if self.source.is_empty() {
            "Open a sketch first: Save to Cloud copies the open sketch to your Cloud."
        } else if self.source_in_cloud {
            "The open sketch is a Cloud sketch already: MCU Flasher pushes its changes."
        } else {
            "Copy the open sketch to your Cloud as a new Cloud sketch."
        };
        let narrow = ui.available_width() < 430.0;
        let (mut refresh, mut sign_out, mut save) = (false, false, false);
        let save_button = |ui: &mut egui::Ui| {
            ui.add_enabled_ui(can_save, |ui| {
                button(
                    ui,
                    "Save to Cloud",
                    "upload",
                    Tone::Secondary,
                    egui::vec2(150.0, 36.0),
                )
            })
            .inner
            .on_hover_text(hint)
            .on_disabled_hover_text(hint)
            .clicked()
        };
        ui.allocate_ui_with_layout(
            egui::vec2(ui.available_width(), 36.0),
            egui::Layout::right_to_left(Align::Center),
            |ui| {
                ui.add_enabled_ui(idle, |ui| {
                    sign_out = button(ui, "Sign out", "", Tone::Secondary, egui::vec2(104.0, 36.0))
                        .clicked();
                    refresh = button(
                        ui,
                        "Refresh",
                        "refresh",
                        Tone::Secondary,
                        egui::vec2(120.0, 36.0),
                    )
                    .clicked();
                });
                if !narrow {
                    save = save_button(ui);
                }
                ui.add(egui::Label::new(RichText::new(&self.cloud.email).strong()).truncate());
            },
        );
        if narrow {
            action_row(ui, false, 36.0, |ui| save = save_button(ui));
        }
        if sign_out {
            self.cloud_request(json!({"action": "sign_out"}), "Signing out…");
        } else if refresh {
            self.cloud_request(json!({"action": "list"}), "Loading your Cloud sketches…");
        } else if save {
            self.cloud_request(json!({"action": "upload"}), "Saving to Cloud…");
        }
    }

    /// Save to Cloud met Cloud sketches of the same name: replace the one, or save a numbered copy.
    fn cloud_conflict(&mut self, ui: &mut egui::Ui) {
        let Some(conflict) = self.cloud.conflict.clone() else {
            return;
        };
        let palette = Palette::from_context(ui.ctx());
        let only = (conflict.matches.len() == 1).then(|| conflict.matches[0].clone());
        let text = if only.is_some() {
            format!(
                "A Cloud sketch named “{}” already exists. Replace adds the open sketch as its newest revision and \
                 keeps its history; Save a copy makes a new Cloud sketch with a numbered name.",
                conflict.name
            )
        } else {
            format!(
                "Cloud sketches named “{}” already exist. Save a copy makes a new Cloud sketch with a numbered name.",
                conflict.name
            )
        };
        let mut choice = None;
        let mut cancel = false;
        egui::Frame::new()
            .fill(palette.surface)
            .stroke(Stroke::new(2.0_f32, palette.border))
            .inner_margin(8)
            .show(ui, |ui| {
                ui.add(egui::Label::new(text).wrap());
                let stacked = ui.available_width() < 350.0;
                action_row(ui, stacked, 36.0, |ui| {
                    if let Some(row) = &only
                        && button(ui, "Replace", "", Tone::Secondary, egui::vec2(110.0, 36.0)).clicked()
                    {
                        choice = Some(json!({"action": "upload", "replace": row.id, "revision": row.revision}));
                    }
                    if button(ui, "Save a copy", "", Tone::Primary, egui::vec2(130.0, 36.0)).clicked() {
                        choice = Some(json!({"action": "upload", "copy": true}));
                    }
                    cancel = button(ui, "Cancel", "", Tone::Secondary, egui::vec2(96.0, 36.0)).clicked();
                });
            });
        if let Some(request) = choice {
            self.cloud_request(request, "Saving to Cloud…");
        } else if cancel {
            self.cloud.conflict = None;
            self.cloud.failed = false;
            self.cloud.message = "Nothing was saved to Cloud.".into();
        }
    }

    fn cloud_list(&mut self, ui: &mut egui::Ui, ready: bool) {
        if self.cloud.sketches.is_empty() {
            if !self.cloud.busy {
                ui.label("No Cloud sketches yet. Save to Cloud copies the open sketch there.");
            }
            return;
        }
        let mut chosen = None;
        ui.add_enabled_ui(ready && !self.cloud.busy, |ui| {
            for sketch in &self.cloud.sketches {
                if picker_row(ui, &sketch.name, &sketch.detail, &sketch.language, false).clicked() {
                    chosen = Some((sketch.id.clone(), sketch.name.clone()));
                }
            }
        });
        if let Some((id, name)) = chosen {
            self.cloud_request(
                // "id" is the protocol's own request number (send()): the sketch goes as "sketch".
                json!({"action": "open", "sketch": id}),
                &format!("Opening {name}…"),
            );
        }
    }

    /// An ID from someone else: what it gives shows first, and opening it saves a copy in the SHARED folder.
    fn shared_open(&mut self, ui: &mut egui::Ui, ready: bool) {
        let palette = Palette::from_context(ui.ctx());
        ui.label(RichText::new("Open a shared sketch").strong());
        let field = ui.add(
            egui::TextEdit::singleline(&mut self.shared_input)
                .hint_text("The ID that you got, such as mc-flshr-sktch-AbCd2345")
                .margin(egui::vec2(6.0, 6.0))
                .desired_width(f32::INFINITY),
        );
        let id = share_id(&self.shared_input).unwrap_or_default();
        let found = !id.is_empty() && self.cloud.shared.id == id;
        if found {
            ui.label(&self.cloud.shared.detail);
        } else if id.is_empty() {
            ui.label(
                RichText::new("You get your own copy, in your SHARED folder.").color(palette.muted),
            );
        }
        let can_ask = ready && !id.is_empty() && !self.cloud.busy;
        let mut submit =
            can_ask && field.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
        action_row(ui, false, 36.0, |ui| {
            ui.add_enabled_ui(can_ask, |ui| {
                let label = if found {
                    "Open shared sketch"
                } else {
                    "Look it up"
                };
                submit |= button(ui, label, "", Tone::Primary, egui::vec2(190.0, 36.0)).clicked();
            });
        });
        if submit && found {
            self.cloud_request(
                json!({"action": "shared_open", "share": id}),
                "Saving the shared sketch…",
            );
        } else if submit || (can_ask && self.shared_asked != id) {
            self.shared_asked = id.clone();
            self.cloud_request(
                json!({"action": "shared_look", "share": id}),
                "Looking for it…",
            );
        }
    }

    /// The account's Cloud sketches; the chosen one shows its IDs and makes new ones.
    fn shared_own(&mut self, ui: &mut egui::Ui, ready: bool) {
        ui.label(RichText::new("Share one of your Cloud sketches").strong());
        if self.cloud.sketches.is_empty() {
            if !self.cloud.busy {
                ui.label("No Cloud sketches yet. Save to Cloud in the Cloud tab copies the open sketch there.");
            }
            return;
        }
        let mut request = None;
        ui.add_enabled_ui(ready && !self.cloud.busy, |ui| {
            for sketch in self.cloud.sketches.clone() {
                let open = self.cloud.shares.sketch == sketch.id;
                if picker_row(ui, &sketch.name, &sketch.detail, &sketch.language, open).clicked() {
                    self.share_stop.clear();
                    if open {
                        self.cloud.shares = Default::default();
                    } else {
                        request = Some((
                            json!({"action": "shares_of", "sketch": sketch.id}),
                            "Loading its IDs…",
                        ));
                    }
                } else if open {
                    request = self.share_ids(ui, &sketch.id).or(request.take());
                }
            }
        });
        if let Some((request, working)) = request {
            self.cloud_request(request, working);
        }
    }

    fn share_ids(&mut self, ui: &mut egui::Ui, sketch: &str) -> Option<(Value, &'static str)> {
        let palette = Palette::from_context(ui.ctx());
        let mut request = None;
        egui::Frame::new()
            .fill(palette.surface)
            .stroke(Stroke::new(2.0_f32, palette.border))
            .inner_margin(8)
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                let uses = self.share_uses;
                ui.horizontal_wrapped(|ui| {
                    ui.add_enabled(
                        !self.share_permanent,
                        egui::DragValue::new(&mut self.share_uses)
                            .range(1..=100_000)
                            .prefix("Works ")
                            .suffix(if uses == 1 { " time" } else { " times" }),
                    )
                    .on_hover_text("Click to type a number, or drag.");
                    ui.checkbox(&mut self.share_permanent, "Permanent")
                        .on_hover_text("The ID works until you stop sharing it.");
                });
                action_row(ui, false, 36.0, |ui| {
                    if button(ui, "Generate ID", "", Tone::Primary, egui::vec2(130.0, 36.0)).clicked() {
                        let uses = if self.share_permanent { 0 } else { self.share_uses };
                        request = Some((
                            json!({"action": "share", "sketch": sketch, "uses": uses}),
                            "Generating the ID…",
                        ));
                    }
                });
                let note = "Your Secret Keys stay with you. Anything typed in the sketch itself goes along.";
                ui.add(egui::Label::new(RichText::new(note).color(palette.muted)).wrap());
                for share in self.cloud.shares.ids.clone() {
                    ui.separator();
                    ui.add(egui::Label::new(RichText::new(&share.id).strong()).wrap());
                    ui.add(egui::Label::new(RichText::new(&share.detail).color(palette.muted)).wrap());
                    let small = egui::vec2(116.0, 32.0);
                    action_row(ui, false, 32.0, |ui| {
                        if self.share_stop != share.id {
                            if button(ui, "Copy", "", Tone::Secondary, egui::vec2(72.0, 32.0)).clicked() {
                                ui.ctx().copy_text(share.id.clone());
                                self.cloud.message = format!("Copied {}.", share.id);
                            }
                            if button(ui, "Stop sharing", "", Tone::Secondary, small).clicked() {
                                self.share_stop = share.id.clone();
                            }
                            return;
                        }
                        ui.label("It opens nothing then.");
                        if button(ui, "Stop it", "", Tone::Secondary, egui::vec2(84.0, 32.0)).clicked() {
                            request = Some((
                                json!({"action": "unshare", "sketch": sketch, "share": share.id}),
                                "Stopping the ID…",
                            ));
                        }
                        if button(ui, "Keep", "", Tone::Primary, egui::vec2(72.0, 32.0)).clicked() {
                            self.share_stop.clear();
                        }
                    });
                }
            });
        request
    }

    fn board_picker(&mut self, ctx: &egui::Context) {
        #[cfg(test)]
        self.board_rows.clear();
        let palette = Palette::from_context(ctx);
        let mut open = self.board_dialog;
        let mut confirm = false;
        let mut cancel = false;
        let names: Vec<String> = self.boards.iter().map(|board| board.name.clone()).collect();
        let mut moved = false;
        if ctx.input(|i| i.key_pressed(egui::Key::ArrowDown) || i.key_pressed(egui::Key::ArrowUp))
            && !names.is_empty()
        {
            let index = names.iter().position(|name| name == &self.board_candidate);
            let down = ctx.input(|i| i.key_pressed(egui::Key::ArrowDown));
            let next = match (index, down) {
                (Some(index), true) => (index + 1).min(names.len() - 1),
                (Some(index), false) => index.saturating_sub(1),
                (None, true) => 0,
                (None, false) => names.len() - 1,
            };
            self.board_candidate = names[next].clone();
            moved = true;
        }
        let window = picker_window(ctx, BOARD_DIALOG, egui::vec2(680.0, 430.0), 204.0)
            .open(&mut open)
            .show(ctx, |ui| {
                let search = ui
                    .add(
                        egui::TextEdit::singleline(&mut self.board_query)
                            .hint_text("Search boards by name or ID")
                            .margin(egui::vec2(6.0, 6.0))
                            .desired_width(f32::INFINITY)
                            .char_limit(200),
                    )
                    .on_hover_text("Search by name, board ID, MCU, vendor or framework");
                let first_view = self.board_focus_search && ui.is_visible();
                if first_view {
                    search.request_focus();
                    self.board_focus_search = false;
                    moved |= !self.board_candidate.is_empty();
                }
                if search.changed() {
                    self.reset_board_search();
                }
                let spacing = ui.spacing().item_spacing;
                let buttons_width = 92.0 + 154.0 + spacing.x;
                let stacked = ui.available_width() < buttons_width + spacing.x + 132.0;
                let summary_height = if stacked {
                    ui.text_style_height(&egui::TextStyle::Small) + spacing.y
                } else {
                    0.0
                };
                let footer_height = 36.0;
                // Scroll the results only. The search field, count and actions
                // keep their space even while the window is being resized.
                let height =
                    (ui.available_height() - footer_height - summary_height - spacing.y).max(1.0);
                let mut results = egui::ScrollArea::vertical()
                    .id_salt("board-results")
                    .animated(false)
                    .max_height(height)
                    .min_scrolled_height(height)
                    .auto_shrink([false, false]);
                if first_view || search.changed() {
                    results = results.vertical_scroll_offset(0.0);
                }
                let results = results.show(ui, |ui| {
                    ui.spacing_mut().item_spacing.y = 3.0;
                    for board in &self.boards {
                        let detail = board.detail();
                        let response = picker_row(
                            ui,
                            &board.name,
                            &detail,
                            &board.tag,
                            self.board_candidate == board.name,
                        );
                        #[cfg(test)]
                        self.board_rows.push((board.name.clone(), response.rect));
                        if response.clicked() {
                            self.board_candidate = board.name.clone();
                        }
                        if response.double_clicked() {
                            confirm = true;
                        }
                        if moved && self.board_candidate == board.name {
                            response.scroll_to_me(Some(Align::Center));
                        }
                    }
                    if !self.board_loading && self.boards.is_empty() {
                        ui.label("No matching boards. Try a board ID, MCU, or a shorter name.");
                    }
                });
                #[cfg(test)]
                {
                    self.board_viewport = Some(results.inner_rect);
                }
                #[cfg(not(test))]
                let _ = results;
                let summary = if self.board_loading {
                    "Searching boards…".into()
                } else if self.board_fuzzy {
                    format!("{} closest matches", self.board_total)
                } else if self.board_total > self.boards.len() {
                    format!("{} of {} matches", self.boards.len(), self.board_total)
                } else {
                    format!("{} matches", self.board_total)
                };
                let count = || {
                    egui::Label::new(RichText::new(&summary).small().color(palette.muted))
                        .truncate()
                };
                if stacked {
                    ui.add(count());
                }
                let actions = action_row(ui, false, footer_height, |ui| {
                    if !stacked {
                        let width = ui.available_width() - buttons_width - spacing.x;
                        ui.allocate_ui_with_layout(
                            egui::vec2(width, footer_height),
                            egui::Layout::left_to_right(Align::Center),
                            |ui| ui.add(count()),
                        );
                    }
                    ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                        ui.add_enabled_ui(!self.board_candidate.is_empty() && self.idle(), |ui| {
                            confirm |= button(
                                ui,
                                "Select Board",
                                "board",
                                Tone::Primary,
                                egui::vec2(154.0, footer_height),
                            )
                            .clicked();
                        });
                        cancel |= button(
                            ui,
                            "Cancel",
                            "",
                            Tone::Secondary,
                            egui::vec2(92.0, footer_height),
                        )
                        .clicked();
                    });
                });
                #[cfg(test)]
                {
                    self.picker_actions = Some((actions.response.rect, ui.clip_rect()));
                }
                #[cfg(not(test))]
                let _ = actions;
                if ui.input(|i| i.key_pressed(egui::Key::Enter)) {
                    confirm = true;
                }
                if ui.input(|i| i.key_pressed(egui::Key::Escape)) {
                    cancel = true;
                }
            });
        #[cfg(test)]
        {
            self.board_geometry = window.map(|window| window.response.rect);
        }
        #[cfg(not(test))]
        let _ = window;
        self.board_dialog = open && !cancel;
        if confirm && !cancel && open && self.idle() && !self.board_candidate.is_empty() {
            self.choose_board(self.board_candidate.clone());
        }
    }

    fn resources(&mut self, ctx: &egui::Context) {
        if !self.installed.open && self.ready && !self.offline_preview {
            self.installed.open = true;
            let request = self.installed.refresh();
            self.send(request);
        }
        #[cfg(test)]
        {
            self.resource_columns = None;
        }
        let content = ctx.content_rect();
        // Two columns need room for a readable list and a readable source.
        let wide = content.width() >= 760.0 && content.height() >= 430.0;
        self.micropython_tab |= self.micropython_project;
        let mut open = self.resources_open;
        let showing_source = if self.micropython_tab {
            self.micropython_samples.showing_source()
        } else {
            self.installed.showing_source()
        };
        let minimum = if wide {
            300.0
        } else if showing_source {
            (content.height() - 180.0).clamp(80.0, 620.0)
        } else {
            0.0
        };
        let window = picker_window(ctx, RESOURCES_DIALOG, DIALOG_SIZE, minimum)
            .open(&mut open)
            .vscroll(!wide)
            .show(ctx, |ui| {
                ui.horizontal_wrapped(|ui| {
                    let find = if ui.available_width() < 300.0 {
                        "Find"
                    } else {
                        "Find more"
                    };
                    // Libraries and PlatformIO boards are not a MicroPython sketch's.
                    let tabs: &[(bool, bool, &str)] = if self.micropython_project {
                        &[]
                    } else {
                        &[
                            (false, false, "Libraries"),
                            (false, true, find),
                            (true, false, "Boards"),
                        ]
                    };
                    for &(boards, more, label) in tabs {
                        let selected = !self.micropython_tab
                            && self.resource_tab == boards
                            && (boards || self.find_more == more);
                        if tab(ui, selected, label).clicked() {
                            self.resource_tab = boards;
                            self.find_more = more;
                            self.micropython_tab = false;
                        }
                    }
                    if tab(ui, self.micropython_tab, "MicroPython").clicked() {
                        self.micropython_tab = true;
                    }
                });
                if self.micropython_tab {
                    ui.add_space(8.0);
                    self.micropython_tools(ui);
                    ui.add_space(4.0);
                    if wide {
                        self.micropython_columns(ui);
                    } else {
                        self.micropython_samples
                            .bundled(ui, resource_browser::Fit::Stacked);
                    }
                } else if wide {
                    ui.add_space(6.0);
                    self.resource_columns(ui);
                } else {
                    ui.add_space(14.0);
                    self.resource_stack(ui);
                }
            });
        #[cfg(test)]
        {
            self.resource_geometry = window.map(|window| window.response.rect);
        }
        #[cfg(not(test))]
        let _ = window;
        self.resources_open = open;
        if !open {
            self.installed.open = false;
        }
    }

    /// ESP-IDF setup, above the MicroPython samples.
    fn micropython_tools(&mut self, ui: &mut egui::Ui) {
        if self.micropython.idf_version.is_empty() {
            ui.label("Close the other Lite windows and reopen Lite to update MicroPython support.");
            return;
        }
        if !self.micropython.idf_ready {
            ui.label("Install ESP-IDF to open and build MicroPython sketches.");
            ui.add_enabled_ui(self.idle(), |ui| {
                if button(
                    ui,
                    "Install ESP-IDF",
                    "",
                    Tone::Primary,
                    egui::vec2(ui.available_width().min(180.0), 36.0),
                )
                .clicked()
                {
                    self.show_build_monitor();
                    self.action("micropython_install");
                }
            });
            return;
        }
        ui.label(format!(
            "ESP-IDF {} is ready.",
            self.micropython.idf_version
        ));
    }

    /// What the port mark shows now, in `port_status`'s words.
    fn port_light(&self, now: Instant) -> &str {
        let resetting = self.busy
            && matches!(
                self.phase.as_str(),
                "reset" | "resetting" | "hard_reset" | "soft_reset"
            );
        if resetting || self.reset_until.is_some_and(|until| now < until) {
            "resetting"
        } else if self.busy {
            "busy"
        } else if self.connected {
            "connected"
        } else if !self.monitor_issue.is_empty() {
            self.monitor_issue.as_str()
        } else {
            self.monitor_state.as_str()
        }
    }

    fn show_build_monitor(&mut self) {
        self.resources_open = false;
        self.code_tab = false;
        self.serial_tab = false;
        self.compact_controls = false;
    }

    fn show_serial_monitor(&mut self) {
        self.code_tab = false;
        self.serial_tab = true;
    }

    /// Short and narrow windows: one scrolling column, code below its list.
    fn resource_stack(&mut self, ui: &mut egui::Ui) {
        if self.find_more && !self.resource_tab {
            self.library_finder(ui, 320.0);
        } else {
            let commands = self.installed.show(
                ui,
                self.resource_tab,
                self.idle(),
                resource_browser::Fit::Stacked,
            );
            for request in commands {
                self.send(request);
            }
        }
        self.resource_footer(ui);
    }

    /// Roomy windows: the list on the left, the sample code beside it.
    fn resource_columns(&mut self, ui: &mut egui::Ui) {
        // Whole points: a fraction would leave a scrollbar with nothing to scroll.
        let size = (ui.available_size() - egui::vec2(0.0, 2.0))
            .max(Vec2::splat(1.0))
            .floor();
        if self.resource_tab || self.find_more {
            // Boards and the registry have no code to show beside them.
            ui.allocate_ui_with_layout(size, egui::Layout::top_down(Align::Min), |ui| {
                ui.set_min_size(size);
                let height = (size.y - self.resource_footer_height(ui)).max(1.0);
                if self.resource_tab {
                    let commands = self.installed.show(
                        ui,
                        true,
                        self.idle(),
                        resource_browser::Fit::Column(height),
                    );
                    for request in commands {
                        self.send(request);
                    }
                } else {
                    ui.add_space(8.0);
                    self.library_finder(ui, height - 58.0);
                }
                self.resource_footer(ui);
            });
            return;
        }
        self.side_by_side(
            ui,
            size,
            |app, ui| {
                let height = (ui.available_height() - app.resource_footer_height(ui)).max(1.0);
                let commands = app.installed.show(
                    ui,
                    false,
                    app.idle(),
                    resource_browser::Fit::Column(height),
                );
                for request in commands {
                    app.send(request);
                }
                app.resource_footer(ui);
            },
            |app, ui| app.installed.code_pane(ui),
        );
    }

    /// Roomy windows: the MicroPython samples on the left, the chosen code beside them.
    fn micropython_columns(&mut self, ui: &mut egui::Ui) {
        let size = (ui.available_size() - egui::vec2(0.0, 2.0))
            .max(Vec2::splat(1.0))
            .floor();
        self.side_by_side(
            ui,
            size,
            |app, ui| {
                let height = ui.available_height();
                app.micropython_samples
                    .bundled(ui, resource_browser::Fit::Column(height));
            },
            |app, ui| app.micropython_samples.code_pane(ui),
        );
    }

    /// A list column, a rule, and the code column filling `size`.
    fn side_by_side(
        &mut self,
        ui: &mut egui::Ui,
        size: Vec2,
        draw_list: impl FnOnce(&mut Self, &mut egui::Ui),
        draw_code: impl FnOnce(&mut Self, &mut egui::Ui),
    ) {
        let palette = Palette::from_context(ui.ctx());
        let gap = 16.0;
        let left = (size.x * 0.38).clamp(260.0, 400.0).floor();
        let right = (size.x - left - gap).max(1.0);
        ui.horizontal_top(|ui| {
            ui.spacing_mut().item_spacing.x = 0.0;
            let list = ui.allocate_ui_with_layout(
                egui::vec2(left, size.y),
                egui::Layout::top_down(Align::Min),
                |ui| {
                    ui.spacing_mut().item_spacing.x = 8.0;
                    ui.set_width(left);
                    ui.set_min_height(size.y);
                    draw_list(self, ui);
                },
            );
            ui.add_space(gap * 0.5);
            let line = ui.cursor().left_top();
            ui.painter().vline(
                line.x,
                line.y..=line.y + size.y,
                Stroke::new(2.0_f32, palette.border),
            );
            ui.add_space(gap * 0.5);
            let code = ui.allocate_ui_with_layout(
                egui::vec2(right, size.y),
                egui::Layout::top_down(Align::Min),
                |ui| {
                    ui.spacing_mut().item_spacing.x = 8.0;
                    ui.set_width(right);
                    ui.set_min_height(size.y);
                    draw_code(self, ui);
                },
            );
            #[cfg(test)]
            {
                self.resource_columns = Some((list.response.rect, code.response.rect));
            }
            #[cfg(not(test))]
            let _ = (list, code);
        });
    }

    fn library_finder(&mut self, ui: &mut egui::Ui, height: f32) {
        let palette = Palette::from_context(ui.ctx());
        ui.add_enabled_ui(self.idle(), |ui| {
            let stacked = ui.available_width() < 264.0;
            action_row(ui, stacked, 36.0, |ui| {
                let width = ui.available_width() - if stacked { 0.0 } else { 112.0 };
                let enter = ui.add(
                    egui::TextEdit::singleline(&mut self.library_query)
                        .hint_text("Search PlatformIO libraries")
                        .margin(egui::vec2(6.0, 6.0))
                        .desired_width(width.max(1.0)),
                );
                if button(ui, "Search", "", Tone::Primary, egui::vec2(104.0, 36.0)).clicked()
                    || (enter.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter)))
                {
                    self.pending = true;
                    self.send(json!({"cmd": "library_search", "query": self.library_query}));
                }
            });
            ui.add_space(6.0);
            let mut install = None;
            egui::ScrollArea::vertical()
                .id_salt("library-results")
                .auto_shrink([false, true])
                .max_height(height.max(60.0))
                .show(ui, |ui| {
                    if self.libraries.is_empty() {
                        ui.label(
                            "Search for a library to see its publisher, description and latest version.",
                        );
                    }
                    for library in &self.libraries {
                        egui::Frame::new()
                            .stroke(Stroke::new(2.0_f32, palette.border))
                            .fill(palette.surface)
                            .inner_margin(12)
                            .show(ui, |ui| {
                                ui.set_width(ui.available_width());
                                ui.label(
                                    RichText::new(&library.name)
                                        .family(FontFamily::Name("bold".into()))
                                        .size(17.0),
                                );
                                ui.label(
                                    RichText::new(format!("{} / {}", library.owner, library.version))
                                        .small()
                                        .color(palette.muted),
                                );
                                ui.label(&library.description);
                                ui.add_space(6.0);
                                if button(
                                    ui,
                                    "Install",
                                    "resources",
                                    Tone::Primary,
                                    egui::vec2(115.0, 36.0),
                                )
                                .clicked()
                                {
                                    install = Some(library.spec.clone());
                                }
                            });
                        ui.add_space(8.0);
                    }
                });
            if let Some(spec) = install {
                self.pending = true;
                self.send(json!({"cmd": "library_install", "spec": spec}));
            }
        });
    }

    /// Room the footer takes below a list that fills the rest of its column.
    fn resource_footer_height(&self, ui: &egui::Ui) -> f32 {
        let note = ui.text_style_height(&egui::TextStyle::Small) * 2.0;
        let gap = ui.spacing().item_spacing.y;
        note + gap * 2.0
            + 4.0
            + if self.resource_busy {
                36.0 + ui.text_style_height(&egui::TextStyle::Body) * 2.0 + gap * 3.0
            } else {
                0.0
            }
    }

    fn resource_footer(&mut self, ui: &mut egui::Ui) {
        let palette = Palette::from_context(ui.ctx());
        if self.resource_busy {
            ui.label("Working. Download and install output appears in the Build monitor.");
            ui.add_enabled_ui(self.stop_enabled, |ui| {
                let width = ui.available_width().min(250.0);
                let label = if width < 250.0 {
                    "Stop operation"
                } else {
                    "Cancel resource operation"
                };
                if button(ui, label, "stop", Tone::Danger, egui::vec2(width, 36.0))
                    .on_disabled_hover_text(&self.stop_reason)
                    .clicked()
                {
                    self.send(json!({"cmd": "stop"}));
                }
            });
        }
        ui.add_space(4.0);
        ui.label(
            RichText::new(
                "Prepared resources from MCU Flasher and Lite are available here. Compile checks the selected board automatically.",
            )
            .small()
            .color(palette.muted),
        );
    }

    fn controls(&mut self, ui: &mut egui::Ui) {
        let palette = Palette::from_context(ui.ctx());
        #[cfg(test)]
        self.control_cards.clear();
        ui.add_enabled_ui(self.idle(), |ui| {
            let sketch_card = card(ui.ctx(), WHITE).show(ui, |ui| {
                ui.set_width(ui.available_width());
                heading(ui, "Sketch");
                ui.add_space(4.0);
                if !self.source.is_empty() {
                    if self.micropython_project {
                        tag(ui, "MicroPython", YELLOW);
                    } else if self.plc_project() {
                        tag(ui, "PLC", GREEN);
                    } else {
                        tag(ui, "Standard Arduino", GREEN);
                    }
                    ui.add_space(2.0);
                }
                let name = std::path::Path::new(&self.source)
                    .file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_else(|| "No sketch open".into());
                ui.add(egui::Label::new(RichText::new(name).font(bold(17.0))).truncate())
                    .on_hover_text(&self.source);
                ui.add_space(8.0);
                let running = self.action_running();
                let open_sketch = ui
                    .add_enabled_ui(!running, |ui| {
                        button(
                            ui,
                            "Open sketch",
                            "folder",
                            Tone::Primary,
                            egui::vec2(ui.available_width(), 40.0),
                        )
                        .on_disabled_hover_text("Wait for the current operation to finish")
                        .clicked()
                    })
                    .inner;
                if open_sketch {
                    self.project_dialog = true;
                }
                let mut recent = None;
                ui.add_enabled_ui(!running && !self.recent_projects.is_empty(), |ui| {
                    menu_button(
                        ui,
                        "Recent sketches",
                        egui::vec2(ui.available_width(), 36.0),
                        |ui| {
                            for path in &self.recent_projects {
                                if recent_sketch(ui, path, &self.open_elsewhere) {
                                    recent = Some(path.clone());
                                    ui.close();
                                }
                            }
                        },
                    );
                });
                if let Some(path) = recent {
                    self.open_project(path);
                }
                ui.add_space(4.0);
                if !self.files.is_empty() {
                    let files = format!("View files ({})", self.files.len());
                    let size = egui::vec2(ui.available_width(), 36.0);
                    if button(ui, &files, "", Tone::Secondary, size).clicked() {
                        (self.code_tab, self.compact_controls) = (true, false);
                    }
                    ui.add_space(4.0);
                }
                if button(
                    ui,
                    "Secret Keys",
                    "key",
                    Tone::Danger,
                    egui::vec2(ui.available_width(), 36.0),
                )
                .on_hover_text("Wi-Fi passwords, API tokens and other values a sketch uses by name")
                .clicked()
                {
                    self.open_keys();
                }
            });
            #[cfg(test)]
            self.control_cards.push(sketch_card.response.rect);
            #[cfg(not(test))]
            let _ = sketch_card;
            ui.add_space(10.0);
            let connection_card = card(ui.ctx(), WHITE).show(ui, |ui| {
                ui.set_width(ui.available_width());
                heading(ui, "Connection");
                ui.add_space(6.0);
                caption(ui, "Board");
                let board_label = if self.board.is_empty() {
                    RichText::new("Choose board").color(palette.muted)
                } else {
                    RichText::new(&self.board)
                };
                if ui
                    .add(
                        egui::Button::new(board_label)
                            .wrap()
                            .min_size(egui::vec2(ui.available_width(), 32.0)),
                    )
                    .clicked()
                {
                    self.open_board_picker();
                }
                let mut recent = None;
                ui.add_enabled_ui(!self.recent_boards.is_empty(), |ui| {
                    menu_button(
                        ui,
                        "Recent boards",
                        egui::vec2(ui.available_width(), 36.0),
                        |ui| {
                            for name in &self.recent_boards {
                                let row = ui.add(egui::Button::new(name).truncate());
                                // Only a name that the menu cuts shows in full on hover.
                                let cut = row
                                    .intrinsic_size
                                    .is_some_and(|size| size.x > row.rect.width());
                                let row = if cut { row.on_hover_text(name) } else { row };
                                if row.clicked() {
                                    recent = Some(name.clone());
                                    ui.close();
                                }
                            }
                        },
                    );
                });
                if let Some(name) = recent {
                    self.choose_board(name);
                }
                ui.add_space(6.0);
                ui.horizontal(|ui| {
                    caption(ui, "Serial port");
                    if !self.port.is_empty() {
                        let state = self.port_light(Instant::now());
                        port_mark(ui, state, self.network_port(), &self.port);
                    }
                });
                let previous = self.port.clone();
                let list = egui::ComboBox::from_id_salt("port")
                    .width(ui.available_width())
                    // Ports found while the list is open make it taller in place instead of
                    // turning it into a scrolling list.
                    .height(port_list_height(ui, self.ports.len()))
                    .selected_text(if self.port.is_empty() {
                        RichText::new("Select port").color(palette.muted)
                    } else {
                        RichText::new(&self.port)
                    })
                    .show_ui(ui, |ui| {
                        ui.selectable_value(&mut self.port, String::new(), "No port");
                        for port in &self.ports {
                            // A port selected in another MCU Flasher or Lite window stays listed
                            // but cannot be chosen here until that window releases it.
                            let free = !port.occupied || self.port == port.device;
                            let name = if port.network {
                                format!("{}  (Wi-Fi)", port.device)
                            } else {
                                port.device.clone()
                            };
                            let label = if free {
                                name
                            } else {
                                format!("{name}  (in use)")
                            };
                            ui.add_enabled_ui(free, |ui| {
                                ui.selectable_value(&mut self.port, port.device.clone(), label)
                                    .on_hover_text(&port.description)
                                    .on_disabled_hover_text(
                                        "Selected in another MCU Flasher or Lite window",
                                    );
                            });
                        }
                    });
                // The worker keeps this list current; opening it also looks for Wi-Fi boards at once.
                if list.response.clicked() && list.inner.is_some() {
                    self.send(json!({"cmd": "ports", "scan": true}));
                }
                if previous != self.port {
                    self.pending = true;
                    self.send(json!({"cmd": "port", "value": self.port}));
                }
                ui.add_space(6.0);
                // MicroPython firmware always flashes at 460800, and a Wi-Fi (OTA) upload has
                // no serial speed: no speed to choose.
                if !self.micropython_project && !self.network_port() {
                    caption(ui, "Upload speed");
                    let old = self.speed;
                    let fixed = self.fixed_speed;
                    // Only ESP boards upload at a chosen speed; every other board keeps its
                    // own bootloader's rate (Arduino UNO: 115200), shown here but not offered.
                    let shown = match fixed {
                        Some(0) => "Auto".to_owned(),
                        Some(speed) => speed.to_string(),
                        None => self.speed.to_string(),
                    };
                    let hover = match fixed {
                        Some(0) => {
                            "Uses this board's USB or programmer recipe; no upload speed to choose"
                                .to_owned()
                        }
                        Some(speed) => format!("Fixed by this board's bootloader: {speed} baud"),
                        None => "Serial speed used to upload firmware to this ESP board".to_owned(),
                    };
                    let speed = ui
                        .add_enabled_ui(fixed.is_none(), |ui| {
                            egui::ComboBox::from_id_salt("speed")
                                .width(ui.available_width())
                                .selected_text(shown)
                                .show_ui(ui, |ui| {
                                    for rate in preferences::UPLOAD_SPEEDS {
                                        ui.selectable_value(
                                            &mut self.speed,
                                            rate,
                                            rate.to_string(),
                                        );
                                    }
                                })
                        })
                        .inner;
                    #[cfg(test)]
                    {
                        self.speed_geometry = Some(speed.response.rect);
                    }
                    speed
                        .response
                        .on_hover_text(&hover)
                        .on_disabled_hover_text(&hover);
                    if self.speed != old {
                        if self.speed == preferences::UNCOMMON_UPLOAD_SPEED {
                            // Ask first; the speed in use stays until the answer is yes.
                            self.speed_question = Some(old);
                            self.speed = old;
                        } else {
                            self.send(json!({"cmd": "upload_speed", "value": self.speed}));
                        }
                    }
                }
                ui.add_space(10.0);
                ui.add_enabled_ui(!self.port.is_empty(), |ui| {
                    let active = self.monitor_active();
                    let (label, tone) = if active {
                        ("Disconnect", Tone::Danger)
                    } else {
                        ("Connect", Tone::Primary)
                    };
                    let size = egui::vec2(ui.available_width(), 40.0);
                    if button(ui, label, "serial", tone, size).clicked() {
                        self.send(json!({"cmd": "monitor", "connect": !active}));
                    }
                });
                self.serial_input(ui);
            });
            #[cfg(test)]
            self.control_cards.push(connection_card.response.rect);
            #[cfg(not(test))]
            let _ = connection_card;
        });
    }

    fn controls_panel(&mut self, ui: &mut egui::Ui) {
        // A solid, reserved gutter keeps the scrollbar outside both cards and
        // prevents widths from changing when source rows or fields appear.
        ui.spacing_mut().scroll = scroll_style();
        let output = egui::ScrollArea::vertical()
            .id_salt("controls")
            .scroll_bar_visibility(egui::scroll_area::ScrollBarVisibility::AlwaysVisible)
            .auto_shrink([false, false])
            .show(ui, |ui| {
                ui.set_width((ui.available_width() - 8.0).max(1.0));
                self.controls(ui);
                ui.add_space(6.0);
            });
        #[cfg(test)]
        {
            self.controls_viewport = Some(output.inner_rect);
        }
        #[cfg(not(test))]
        let _ = output;
    }

    fn stop_button(&mut self, ui: &mut egui::Ui, width: f32) {
        ui.add_enabled_ui(self.ready && self.stop_enabled, |ui| {
            let response = button(ui, "Stop", "stop", Tone::Danger, egui::vec2(width, 40.0))
                .on_hover_text(&self.stop_reason)
                .on_disabled_hover_text(&self.stop_reason);
            #[cfg(test)]
            {
                self.stop_geometry = Some((response.rect, ui.is_enabled()));
            }
            if response.clicked() {
                self.send(json!({"cmd": "stop"}));
                self.stop_enabled = false;
                self.stop_reason = "Requesting cancellation".into();
            }
        });
    }

    fn primary_actions(&mut self, ui: &mut egui::Ui) {
        let widths = if ui.available_width() < 650.0 {
            [112.0, 108.0, 90.0, 132.0, 96.0]
        } else {
            [136.0, 136.0, 104.0, 146.0, 104.0]
        };
        let available = ui.available_width();
        let mut start = 0;
        // Pack whole enabled scopes before drawing them. egui's wrapped
        // horizontal layout cannot retroactively move custom-painted children
        // when a scope turns out wider than the remaining row.
        while start < widths.len() {
            let mut end = start + 1;
            let mut used = widths[start];
            while end < widths.len()
                && used + ui.spacing().item_spacing.x + widths[end] <= available
            {
                used += ui.spacing().item_spacing.x + widths[end];
                end += 1;
            }
            ui.horizontal(|ui| {
                for (index, width) in widths.iter().enumerate().take(end).skip(start) {
                    if index == 4 {
                        self.stop_button(ui, *width);
                        continue;
                    }
                    let (label, icon, tone, problem) = match index {
                        0 => (
                            "Compile",
                            "compile",
                            Tone::Primary,
                            self.action_problem(false),
                        ),
                        1 => ("Upload", "upload", Tone::Primary, self.action_problem(true)),
                        2 => (
                            "Clean",
                            "clean",
                            Tone::Secondary,
                            if !self.idle() {
                                Some("Wait for the current operation")
                            } else if self.source.is_empty() {
                                Some("Open a sketch folder first")
                            } else {
                                None
                            },
                        ),
                        _ => (
                            "Resources",
                            "resources",
                            Tone::Secondary,
                            if self.idle() {
                                None
                            } else {
                                Some("Wait for the current operation")
                            },
                        ),
                    };
                    ui.add_enabled_ui(problem.is_none(), |ui| {
                        if button(ui, label, icon, tone, egui::vec2(*width, 40.0))
                            .on_disabled_hover_text(problem.unwrap_or(""))
                            .clicked()
                        {
                            match index {
                                0 => self.action("compile"),
                                1 => self.action("upload"),
                                2 => self.action("clean"),
                                _ => self.resources_open = true,
                            }
                        }
                    });
                }
            });
            start = end;
        }
    }

    fn monitor_panel(&mut self, ui: &mut egui::Ui) {
        let height = ui.available_height();
        if height >= 170.0 {
            self.monitor(ui);
        } else {
            // Keep complete reading/control heights on very short desktops;
            // the layout itself scrolls instead of pushing controls offscreen.
            ui.spacing_mut().scroll = scroll_style();
            egui::ScrollArea::vertical()
                .id_salt("short-monitor-layout")
                .stick_to_bottom(true)
                .auto_shrink([false, false])
                .show(ui, |ui| {
                    ui.allocate_ui_with_layout(
                        egui::vec2(ui.available_width(), 170.0),
                        egui::Layout::top_down(Align::Min),
                        |ui| self.monitor(ui),
                    );
                });
        }
    }

    fn workspace(&mut self, ui: &mut egui::Ui) {
        if ui.available_width() < 650.0 {
            ui.horizontal(|ui| {
                if tab(ui, !self.compact_controls, "Code & Monitor").clicked() {
                    self.compact_controls = false;
                }
                if tab(ui, self.compact_controls, "Sketch & Connection").clicked() {
                    self.compact_controls = true;
                }
            });
            ui.add_space(4.0);
            if self.compact_controls {
                self.controls_panel(ui);
            } else {
                self.monitor_panel(ui);
            }
        } else {
            let available = ui.available_size();
            let left_width = if available.x < 850.0 { 248.0 } else { 276.0 };
            ui.horizontal_top(|ui| {
                ui.allocate_ui_with_layout(
                    egui::vec2(left_width, available.y),
                    egui::Layout::top_down(Align::Min),
                    |ui| self.controls_panel(ui),
                );
                ui.add_space(4.0);
                ui.allocate_ui_with_layout(
                    egui::vec2(ui.available_width(), available.y),
                    egui::Layout::top_down(Align::Min),
                    |ui| self.monitor_panel(ui),
                );
            });
        }
    }

    fn fit_viewport(&mut self, ctx: &egui::Context) {
        // X11 drops a maximized state asked for before the window shows, so ask once more after its first frame.
        if std::mem::take(&mut self.start_maximized)
            && ctx.input(|input| input.viewport().maximized != Some(true))
        {
            ctx.send_viewport_cmd(egui::ViewportCommand::Maximized(true));
        }
        // A maximized window already fits, and any size command makes it smaller than its screen on
        // Windows (winit counts no frame for it). The fit waits until the window is restored.
        if self.offline_preview || ctx.input(|input| input.viewport().maximized.unwrap_or(false)) {
            return;
        }
        let screen = ctx.input(|input| {
            input.viewport().monitor_size.map(|size| {
                (
                    size,
                    input.viewport().native_pixels_per_point.unwrap_or(1.0),
                )
            })
        });
        if screen != self.last_monitor {
            self.last_monitor = screen;
            if let Some((monitor, _)) = screen {
                // egui already supplies logical points. Leave native borders,
                // title and desktop panels room without applying DPI twice.
                let maximum = (monitor - egui::vec2(32.0, 96.0)).max(egui::vec2(320.0, 200.0));
                let current = ctx.content_rect().size();
                let fitted = current.min(maximum);
                ctx.send_viewport_cmd(egui::ViewportCommand::MinInnerSize(
                    egui::vec2(360.0, 240.0).min(maximum),
                ));
                if fitted != current {
                    ctx.send_viewport_cmd(egui::ViewportCommand::InnerSize(fitted));
                }
            }
        }
    }

    fn serial_input(&mut self, ui: &mut egui::Ui) {
        ui.add_space(8.0);
        caption(ui, "Send to device");
        ui.add_enabled_ui(self.connected, |ui| {
            let response = ui.add(
                egui::TextEdit::singleline(&mut self.send_text)
                    .hint_text("Serial message")
                    .margin(egui::vec2(6.0, 6.0))
                    .desired_width(ui.available_width()),
            );
            let enter =
                response.lost_focus() && ui.input(|input| input.key_pressed(egui::Key::Enter));
            ui.add_space(2.0);
            ui.horizontal(|ui| {
                let send_width = 76.0;
                egui::ComboBox::from_id_salt("line-ending")
                    .width(
                        (ui.available_width() - send_width - ui.spacing().item_spacing.x).max(90.0),
                    )
                    .selected_text(match self.line_ending.as_str() {
                        "both" => "CR + LF",
                        "nl" => "LF",
                        "cr" => "CR",
                        _ => "No ending",
                    })
                    .show_ui(ui, |ui| {
                        for (value, label) in [
                            ("both", "CR + LF"),
                            ("nl", "LF"),
                            ("cr", "CR"),
                            ("none", "No ending"),
                        ] {
                            ui.selectable_value(&mut self.line_ending, value.into(), label);
                        }
                    });
                if button(
                    ui,
                    "Send",
                    "",
                    Tone::Secondary,
                    egui::vec2(send_width, 36.0),
                )
                .clicked()
                    || enter
                {
                    self.send(
                        json!({"cmd": "send", "text": self.send_text, "ending": self.line_ending}),
                    );
                    self.send_text.clear();
                    self.show_serial_monitor();
                    response.request_focus();
                }
            });
        });
    }

    /// The serial monitor's own speed, as tall as the status boxes beside it.
    fn baud_selector(&mut self, ui: &mut egui::Ui, width: f32, height: f32) {
        ui.add_enabled_ui(self.idle(), |ui| {
            ui.spacing_mut().interact_size.y = height;
            let old = self.baud;
            let text = if width >= 132.0 {
                format!("{} baud", self.baud)
            } else {
                self.baud.to_string()
            };
            let selector = egui::ComboBox::from_id_salt("baud")
                .width(width)
                .selected_text(text)
                .show_ui(ui, |ui| {
                    ui.spacing_mut().interact_size.y = 32.0;
                    for rate in preferences::BAUD_RATES {
                        ui.selectable_value(&mut self.baud, rate, rate.to_string());
                    }
                });
            #[cfg(test)]
            {
                self.baud_geometry = Some(selector.response.rect);
            }
            selector
                .response
                .on_hover_text("Serial monitor baud rate")
                .on_disabled_hover_text("Wait for the current operation to finish");
            if self.baud != old {
                self.send(json!({"cmd": "baud", "value": self.baud}));
            }
        });
    }

    /// The serial monitor shows one `<LOGS#Name>` log at a time, or all of them, on every port
    /// (beside the baud rate on USB); the list ends with the guide to naming logs.
    fn log_selector(&mut self, ui: &mut egui::Ui, width: f32, height: f32) {
        let shown = if self.log_channel.is_empty() {
            "ALL"
        } else {
            self.log_channel.as_str()
        };
        let font = egui::TextStyle::Button.resolve(ui.style());
        let text_width = |text: &str| {
            ui.painter()
                .layout_no_wrap(text.to_owned(), font.clone(), Color32::WHITE)
                .size()
                .x
        };
        // "Logs: " only when the whole label fits beside the arrow; a long name is cut at
        // its end here, and its hover text and the list show it whole.
        let labelled = format!("Logs: {shown}");
        let selected = if text_width(&labelled) <= width - 32.0 {
            labelled
        } else {
            shown.to_owned()
        };
        let mut choice = self.log_channel.clone();
        let mut guide = false;
        let names = self.log_channels();
        let list_width = names
            .iter()
            .map(|name| text_width(name))
            .fold(text_width("How to use logs"), f32::max);
        ui.scope(|ui| {
            ui.spacing_mut().interact_size.y = height;
            let selector = egui::ComboBox::from_id_salt("logs")
                .width(width)
                .truncate()
                .selected_text(selected)
                .show_ui(ui, |ui| {
                    ui.set_min_width(list_width + 24.0);
                    ui.spacing_mut().interact_size.y = 32.0;
                    ui.selectable_value(&mut choice, String::new(), "ALL");
                    for name in names {
                        ui.selectable_value(&mut choice, name.clone(), name);
                    }
                    ui.separator();
                    guide = ui.selectable_label(false, "How to use logs").clicked();
                });
            #[cfg(test)]
            {
                self.logs_geometry = Some(selector.response.rect);
            }
            selector.response.on_hover_text(format!(
                "{shown}\nShow ALL logs, or one: the messages the sketch puts between <LOGS#Name> tags"
            ));
        });
        self.log_channel = choice;
        self.logs_guide |= guide;
    }

    /// The sketch's `<LOGS#Name>` logs, then any others the board has printed.
    fn log_channels(&self) -> Vec<String> {
        let mut names = self.sketch_channels.clone();
        for line in &self.serial_log.lines {
            if let Some(name) = line.channel.as_deref().filter(|name| !name.is_empty())
                && names.len() < 32
                && !names.iter().any(|known| known == name)
            {
                names.push(name.to_owned());
            }
        }
        names
    }

    /// The `<LOGS#Name>` log the serial tab shows, or None for every line.
    fn channel_filter(&self) -> Option<String> {
        (self.serial_tab && !self.log_channel.is_empty()).then(|| self.log_channel.clone())
    }

    fn monitor_tools(&mut self, ui: &mut egui::Ui) {
        if button(ui, "Clear", "", Tone::Secondary, egui::vec2(70.0, 34.0)).clicked() {
            if self.serial_tab {
                self.serial_log = Log::default();
            } else {
                self.build_log = Log::default();
            }
        }
        if button(ui, "Copy", "", Tone::Secondary, egui::vec2(70.0, 34.0)).clicked() {
            ui.ctx()
                .copy_text(match (self.serial_tab, self.channel_filter()) {
                    (true, Some(name)) => self.serial_log.channel_text(&name),
                    (true, None) => self.serial_log.text(),
                    _ => self.build_log.text(),
                });
        }
    }

    /// Follow and the monitor's options: one row at the monitor's bottom-left, at every size.
    fn monitor_options(&mut self, ui: &mut egui::Ui) {
        if self.code_tab {
            return self.code_status(ui);
        }
        ui.checkbox(&mut self.autoscroll, "Follow");
        let (clear, what) = if self.serial_tab {
            (
                &mut self.clear_serial,
                "Clear the serial monitor before each compile or upload",
            )
        } else {
            (
                &mut self.clear_build,
                "Clear the build monitor before each compile, upload or clean",
            )
        };
        ui.checkbox(clear, "Clear on action").on_hover_text(what);
        if !self.serial_tab {
            ui.checkbox(&mut self.serial_on_success, "Serial on success")
                .on_hover_text(
                    "Switch to the serial monitor after a successful upload or firmware flash. \
                     A failed build or upload stays here.",
                );
        }
    }

    fn monitor(&mut self, ui: &mut egui::Ui) {
        #[cfg(test)]
        {
            self.monitor_rows.clear();
            self.monitor_text_origins.clear();
            self.tab_geometry = egui::Rect::NOTHING;
            self.tool_geometry = None;
            self.options_geometry = None;
        }
        // The build monitor's five tools need about 770 points beside the two tabs.
        let narrow = ui.available_width() < 780.0;
        let short = ui.available_height() < 240.0;
        ui.horizontal(|ui| {
            let labels = if short || ui.available_width() < 430.0 {
                ["Code", "Build", "Serial"]
            } else {
                ["Code editor", "Build monitor", "Serial monitor"]
            };
            let shown = if self.code_tab {
                0
            } else {
                1 + usize::from(self.serial_tab)
            };
            for (index, label) in labels.into_iter().enumerate() {
                let response = tab(ui, shown == index, label);
                #[cfg(test)]
                {
                    self.tab_geometry = self.tab_geometry.union(response.rect);
                }
                if index == 0 && self.editor.unsaved() {
                    let ink = if shown == 0 {
                        INK
                    } else {
                        Palette::from_context(ui.ctx()).ink
                    };
                    let place = response.rect.right_top() + egui::vec2(-7.0, 8.0);
                    ui.painter().circle_filled(place, 3.0, ink);
                }
                if response.clicked() {
                    self.code_tab = index == 0;
                    if index > 0 {
                        self.serial_tab = index == 2;
                    }
                }
            }
            if short {
                menu_button(ui, "Options", egui::vec2(88.0, 32.0), |ui| {
                    ui.horizontal_wrapped(|ui| {
                        if !self.code_tab {
                            self.monitor_tools(ui);
                        }
                        self.monitor_options(ui);
                        self.terminal_toggle(ui);
                    });
                });
            } else if !narrow && !self.code_tab {
                let tools = ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                    self.monitor_tools(ui)
                });
                #[cfg(test)]
                {
                    self.tool_geometry = Some(tools.response.rect);
                }
                #[cfg(not(test))]
                let _ = tools;
            }
        });
        ui.add_space(4.0);
        // A short pane keeps its options in the Options menu; otherwise they take one
        // row under the tab's own part, with the Terminal button at its right end.
        let gap = ui.spacing().item_spacing.y;
        let options_width = ui.available_width() - TERMINAL_BUTTON;
        let options_height = monitor_options_height(ui, options_width);
        let row_height = options_height.max(32.0);
        let footer = if short { 0.0 } else { row_height + gap + 2.0 };
        let review = self.review.height();
        let review = if review > 0.0 { review + gap } else { 0.0 };
        let space = ui.available_height() - footer - review;
        let terminal = self.terminal_height(space);
        if terminal < space {
            let taken = if terminal > 0.0 { terminal + gap } else { 0.0 };
            if self.code_tab {
                // A short message keeps the tab's height too, so that the row below never moves.
                let height = space - taken;
                ui.allocate_ui(egui::vec2(ui.available_width(), height), |ui| {
                    ui.set_min_height(height);
                    self.code_editor(ui, height);
                });
            } else {
                self.monitor_view(ui, narrow, short, footer + taken + review);
            }
        }
        self.review_bar(ui);
        if terminal > 0.0 {
            self.terminal_pane(ui, terminal);
        }
        if !short {
            ui.add_space(2.0);
            let row = ui
                .allocate_space(egui::vec2(ui.available_width(), row_height))
                .1;
            let options = egui::Align2::LEFT_CENTER
                .align_size_within_rect(egui::vec2(options_width, options_height), row);
            ui.new_child(egui::UiBuilder::new().max_rect(options))
                .horizontal_wrapped(|ui| self.monitor_options(ui));
            let corner = egui::Layout::right_to_left(Align::Center);
            self.terminal_toggle(
                &mut ui.new_child(egui::UiBuilder::new().max_rect(row).layout(corner)),
            );
            #[cfg(test)]
            {
                self.options_geometry = Some(options);
            }
        }
    }

    /// The chosen monitor's status boxes and output, down to `footer` points above the pane's end.
    fn monitor_view(&mut self, ui: &mut egui::Ui, narrow: bool, short: bool, footer: f32) {
        let palette = Palette::from_context(ui.ctx());
        let channel_view = self.channel_filter();
        let network = self.network_port();
        // The mark beside the Serial port caption shows whether the monitor is connected.
        let port = if self.port.is_empty() {
            "No port selected".to_owned()
        } else if self.serial_tab || network {
            self.port.clone()
        } else {
            format!("{} / {} baud", self.port, self.baud)
        };
        let gap = ui.spacing().item_spacing.x;
        let available = ui.available_width();
        // The serial monitor lists logs on every port; USB adds its baud rate, Wi-Fi has none.
        let selectors = match (self.serial_tab, network) {
            (false, _) => 0.0,
            (true, true) => 1.0,
            (true, false) => 2.0,
        };
        let selector_width = if selectors > 1.0 {
            (available * 0.19).clamp(90.0, 150.0)
        } else {
            (available * 0.26).clamp(96.0, 168.0)
        };
        let lists = selectors * (selector_width + gap);
        // One row in both tabs, so the monitor never moves: when the two lists leave the status
        // boxes too little room, the serial tab keeps only its port's connection box.
        let both = selectors < 2.0 || (available - gap - lists) * 0.5 >= 140.0;
        let status_width = if both {
            (available - gap - lists) * 0.5
        } else {
            available - lists
        };
        let port_label = if network { "WI-FI PORT" } else { "USB PORT" };
        ui.horizontal(|ui| {
            let status = if both {
                status_box(ui, "STATUS", &self.phase, status_width)
            } else {
                status_box(ui, port_label, &port, status_width)
            };
            if both {
                status_box(ui, port_label, &port, status_width);
            }
            if self.serial_tab {
                let height = status.rect.height();
                if !network {
                    self.baud_selector(ui, selector_width, height);
                }
                self.log_selector(ui, selector_width, height);
            }
        });
        if narrow && !short {
            ui.horizontal(|ui| {
                let tools = ui.with_layout(
                    egui::Layout::right_to_left(Align::Center).with_main_wrap(true),
                    |ui| self.monitor_tools(ui),
                );
                #[cfg(test)]
                {
                    self.tool_geometry = Some(tools.response.rect);
                }
                #[cfg(not(test))]
                let _ = tools;
            });
        }
        if !self.serial_tab
            && let Some(board) = &self.firmware
        {
            ui.add_space(4.0);
            firmware_header(ui, board);
        }
        ui.add_space(4.0);
        // min_scrolled_height describes the reading area, excluding the
        // reserved horizontal scrollbar as well as the frame's padding/rim.
        let height =
            (ui.available_height() - 24.0 - ui.spacing().scroll.allocated_width() - footer)
                .max(32.0);
        let monitor_frame = egui::Frame::new()
            .fill(palette.terminal)
            .stroke(Stroke::new(2.0_f32, palette.border))
            .inner_margin(10)
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                // Quiet scrollbars: a muted handle on a tinted track, ink on hover.
                let visuals = ui.visuals_mut();
                visuals.extreme_bg_color = palette.track;
                visuals.widgets.inactive.fg_stroke.color = palette.handle;
                visuals.widgets.hovered.fg_stroke.color = palette.ink;
                visuals.widgets.active.fg_stroke.color = palette.ink;
                ui.spacing_mut().item_spacing.y = 0.0;
                ui.spacing_mut().scroll.floating = false;
                let row_height = ui.text_style_height(&egui::TextStyle::Monospace).ceil() + 2.0;
                let cell_width = ui
                    .painter()
                    .layout_no_wrap("M".into(), FontId::monospace(13.0), INK)
                    .size()
                    .x;
                let log = if self.serial_tab {
                    &self.serial_log
                } else {
                    &self.build_log
                };
                // A Wi-Fi monitor may show one `<LOGS#Name>` log's messages.
                let shown: Option<Vec<(&str, LogTone)>> = channel_view.as_deref().map(|name| {
                    log.lines
                        .iter()
                        .filter_map(|line| line.in_channel(name).map(|text| (text, line.tone)))
                        .collect()
                });
                let partial: Option<std::borrow::Cow<str>> = if log.partial.is_empty() {
                    None
                } else if self.serial_tab {
                    log.partial_view(channel_view.as_deref()).map(Into::into)
                } else {
                    Some(log.partial.as_str().into())
                };
                let count = shown.as_ref().map_or(log.lines.len(), Vec::len);
                let content_width = (log.max_columns.max(1) as f32 * cell_width + 8.0)
                    .max(ui.available_width() - 18.0);
                let empty = count == 0 && partial.is_none();
                let rows = if empty {
                    2
                } else {
                    count + usize::from(partial.is_some())
                };
                let mut clicked_link: Option<String> = None;
                let output = egui::ScrollArea::both()
                    .max_width(ui.available_width())
                    .scroll_bar_visibility(egui::scroll_area::ScrollBarVisibility::AlwaysVisible)
                    .animated(false)
                    .id_salt(if self.serial_tab {
                        "serial-output"
                    } else {
                        "build-output"
                    })
                    .stick_to_bottom(self.autoscroll)
                    .auto_shrink([false, false])
                    .max_height(height)
                    .min_scrolled_height(height)
                    .show_rows(ui, row_height, rows, |ui, range| {
                        ui.set_min_width(content_width);
                        let link_color = palette.link_color();
                        let serial = self.serial_tab;
                        for row in range {
                            let line = match &shown {
                                Some(shown) => shown.get(row).copied(),
                                None => log
                                    .lines
                                    .get(row)
                                    .map(|line| (line.text.as_str(), line.tone)),
                            };
                            let (text, color) = if empty {
                                (
                                    if row == 0 {
                                        if channel_view.is_some() {
                                            "Nothing in this log yet."
                                        } else if self.serial_tab {
                                            "Serial output will appear here."
                                        } else {
                                            "Build output will appear here."
                                        }
                                    } else if self.serial_tab && channel_view.is_none() {
                                        "Choose a port and press Connect."
                                    } else {
                                        ""
                                    },
                                    palette.muted,
                                )
                            } else if let Some((text, tone)) = line {
                                (text, palette.log_color(tone))
                            } else {
                                (partial.as_deref().unwrap_or_default(), palette.ink)
                            };
                            let row = ui.allocate_ui_with_layout(
                                egui::vec2(content_width, row_height),
                                egui::Layout::left_to_right(Align::Center),
                                |ui| {
                                    // A device's ANSI colors and styles paint the row; other
                                    // escape sequences stay hidden.
                                    let mut job = if text.contains('\x1b') {
                                        crate::ansi::layout(
                                            text,
                                            FontId::monospace(13.0),
                                            color,
                                            &palette.ansi_colors(),
                                        )
                                    } else {
                                        egui::text::LayoutJob::simple_singleline(
                                            text.to_owned(),
                                            FontId::monospace(13.0),
                                            color,
                                        )
                                    };
                                    // Serial rows: web and IP addresses open in the browser.
                                    let links = if serial && !empty {
                                        crate::links::find(&job.text)
                                    } else {
                                        Vec::new()
                                    };
                                    crate::links::style(&mut job, &links, link_color);
                                    let galley = (!links.is_empty())
                                        .then(|| ui.painter().layout_job(job.clone()));
                                    let response = ui.add(
                                        egui::Label::new(job)
                                            .selectable(true)
                                            .extend()
                                            .sense(egui::Sense::click()),
                                    );
                                    if let (Some(galley), Some(pointer)) =
                                        (galley, response.hover_pos())
                                    {
                                        let cursor = galley
                                            .cursor_from_pos(pointer - response.rect.left_top());
                                        let byte = job_byte(&galley.job.text, cursor.index);
                                        if let Some(link) = crate::links::at(&links, byte) {
                                            ui.ctx()
                                                .set_cursor_icon(egui::CursorIcon::PointingHand);
                                            if response.clicked() {
                                                clicked_link = Some(link.url.clone());
                                            }
                                            response.clone().on_hover_text(format!(
                                                "Open {} in your browser",
                                                link.url
                                            ));
                                        }
                                    }
                                    response
                                },
                            );
                            #[cfg(test)]
                            {
                                self.monitor_rows.push(row.response.rect);
                                self.monitor_text_origins.push(row.inner.rect.left());
                            }
                            #[cfg(not(test))]
                            let _ = row;
                        }
                    });
                if let Some(url) = clicked_link
                    && let Err(error) = crate::desktop::open_url(&url)
                {
                    self.error = error;
                }
                #[cfg(test)]
                {
                    self.monitor_geometry = Some((
                        output.inner_rect.intersect(ui.clip_rect()),
                        output.content_size,
                    ));
                    self.monitor_offset = output.state.offset;
                }
                #[cfg(not(test))]
                let _ = output;
            });
        #[cfg(test)]
        {
            self.monitor_frame = Some(monitor_frame.response.rect);
        }
        #[cfg(not(test))]
        let _ = monitor_frame;
    }
}

impl LiteApp {
    fn update_ui(&mut self, ctx: &egui::Context, frame: Option<&eframe::Frame>) {
        self.fit_viewport(ctx);
        self.frames += 1;
        if self.offline_preview && self.frames == 8 && self.capture.is_some() {
            ctx.send_viewport_cmd(egui::ViewportCommand::Screenshot(egui::UserData::default()));
        }
        for event in ctx.input(|input| input.events.clone()) {
            if let egui::Event::Screenshot { image, .. } = event
                && let Some(path) = self.capture.take()
            {
                let pixels: Vec<u8> = image
                    .pixels
                    .iter()
                    .flat_map(|color| color.to_array())
                    .collect();
                if let Err(error) = image::save_buffer(
                    &path,
                    &pixels,
                    image.width() as u32,
                    image.height() as u32,
                    image::ColorType::Rgba8,
                ) {
                    eprintln!("Capture: {error}");
                }
                ctx.send_viewport_cmd(egui::ViewportCommand::Close);
            }
        }
        let events: Vec<_> = self
            .bridge
            .as_ref()
            .map(|b| b.events.try_iter().take(256).collect())
            .unwrap_or_default();
        for event in events {
            self.event(event);
        }
        if !self.cloud.made.is_empty() {
            ctx.copy_text(std::mem::take(&mut self.cloud.made));
        }
        // Catalog refresh and first-upgrade cleanup may still own startup.
        // Keep the requested sketch until the worker can accept it once.
        if self.idle() {
            if let Some(path) = self.startup_project.take() {
                self.send(json!({"cmd": "project", "path": path}));
            } else if let Some(name) = self.startup_board.take() {
                // The worker leaves a board it no longer knows unselected.
                self.send(json!({"cmd": "board", "name": name, "restore": true}));
            }
        }
        if let Some(picker) = &self.folder_picker {
            match picker.try_recv() {
                Ok(path) => {
                    self.folder_picker = None;
                    if self.project_dialog
                        && let Some(path) = path
                    {
                        self.project_input = path.to_string_lossy().into_owned();
                        self.error.clear();
                        ctx.memory_mut(|memory| memory.request_focus(egui::Id::new(PROJECT_PATH)));
                    }
                }
                Err(mpsc::TryRecvError::Disconnected) => {
                    self.folder_picker = None;
                    self.error = "The file chooser closed unexpectedly.".into();
                }
                Err(mpsc::TryRecvError::Empty) => {}
            }
        }
        while let Ok(error) = self.desktop_rx.try_recv() {
            self.error = error;
        }
        if self.ready && self.last_poll.elapsed() > Duration::from_secs(2) {
            self.send(json!({"cmd": "status"}));
            self.last_poll = Instant::now();
        }
        if self.ready
            && !self.offline_preview
            && self.board_dialog
            && self.board_sent.as_deref() != Some(self.board_query.as_str())
            && self.board_query_at.elapsed() >= Duration::from_millis(200)
        {
            self.send(json!({"cmd": "boards", "query": self.board_query}));
            self.board_sent = Some(self.board_query.clone());
            self.board_loading = true;
        }
        ctx.request_repaint_after(Duration::from_millis(if self.ready { 250 } else { 1000 }));
        self.remember(ctx);
        self.finish_saves(ctx);
        self.terminal.update(ctx);
        self.watch_terminal();
        if ctx.memory(|memory| memory.top_modal_layer().is_none()) {
            let pressed =
                |key| ctx.input_mut(|input| input.consume_key(egui::Modifiers::COMMAND, key));
            if pressed(egui::Key::S) {
                self.save_files();
            }
            if pressed(egui::Key::Backtick) {
                self.toggle_terminal();
            }
        }
        let working = self.busy || self.pending || self.resource_busy;
        if ctx.input(|i| i.viewport().close_requested())
            && ((working && !self.starting) || self.developer_open || self.folder_picker.is_some())
        {
            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
            self.error = if self.folder_picker.is_some() {
                "Close the file chooser before closing Lite."
            } else if self.developer_open {
                "Close Developer Access before closing Lite."
            } else {
                "Wait for the current operation to finish before closing Lite."
            }
            .into();
        } else if self.editor.unsaved() && ctx.input(|i| i.viewport().close_requested()) {
            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
            self.editor.closing = true;
        } else if ctx.input(|i| i.viewport().close_requested()) && self.terminal.running() {
            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
            self.terminal.closing = true;
        }
        if !self.ready
            && !self.offline_preview
            && self.started.elapsed() > Duration::from_secs(30)
            && self.error.is_empty()
        {
            self.error =
                "Python tools are taking longer to start. Check the Build monitor for details."
                    .into();
        }
        if let Some(path) = ctx.input(|i| {
            i.raw
                .dropped_files
                .first()
                .and_then(|file| file.path.clone())
        }) && self.idle()
            && self.folder_picker.is_none()
            && !self.board_dialog
            && !self.resources_open
        {
            let path = path.to_string_lossy().into_owned();
            if self.project_dialog {
                self.project_input = path;
                self.error.clear();
                ctx.memory_mut(|memory| memory.request_focus(egui::Id::new(PROJECT_PATH)));
            } else {
                self.open_project(path);
            }
        }
        match self.take_logo_clicks(Instant::now()) {
            1 => self.about_open = true,
            5 => {
                self.send(json!({"cmd": "developer_access"}));
            }
            _ => {}
        }
        let palette = Palette::from_context(ctx);
        egui::TopBottomPanel::top("header")
            .frame(
                egui::Frame::new()
                    .fill(palette.paper)
                    .corner_radius(frame::corners(ctx, true))
                    .inner_margin(egui::Margin::symmetric(12, 8)),
            )
            .show_separator_line(false)
            .show(ctx, |ui| {
                self.window_handle(ui, ui.max_rect().expand2(egui::vec2(12.0, 8.0)));
                let width = ui.available_width();
                // Narrow windows give up the mode's label first, then the name beside the logo.
                let (compact, narrow, bare) = (width < 600.0, width < 484.0, width < 424.0);
                ui.horizontal(|ui| {
                    logo_button(ui, &mut self.logo_gesture, Instant::now());
                    let name = RichText::new("MCU Lite")
                        .size(if compact { 20.0 } else { 22.0 })
                        .family(FontFamily::Name("bold".into()));
                    if self.offline_preview && !bare {
                        ui.vertical(|ui| {
                            ui.label(name);
                            ui.label(
                                RichText::new("Visual preview")
                                    .size(11.0)
                                    .color(palette.muted),
                            );
                        });
                    } else if !bare {
                        ui.label(name);
                    }
                    ui.add_space(if compact { 6.0 } else { 14.0 });
                    self.flavour_menu(ui, compact);
                    ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                        self.window_buttons(ui);
                        if button(
                            ui,
                            if narrow {
                                ""
                            } else if compact && palette.dark {
                                "Dark"
                            } else if compact {
                                "Light"
                            } else if palette.dark {
                                "Dark mode"
                            } else {
                                "Light mode"
                            },
                            if palette.dark { "moon" } else { "sun" },
                            Tone::Secondary,
                            egui::vec2(
                                if narrow {
                                    42.0
                                } else if compact {
                                    96.0
                                } else {
                                    140.0
                                },
                                38.0,
                            ),
                        )
                        .on_hover_text(if palette.dark {
                            "Switch to Light mode"
                        } else {
                            "Switch to Dark mode"
                        })
                        .clicked()
                        {
                            apply_theme(ctx, !palette.dark);
                            ctx.request_repaint();
                        }
                    });
                });
            });
        egui::CentralPanel::default()
            .frame(
                egui::Frame::new()
                    .fill(palette.paper)
                    .corner_radius(frame::corners(ctx, false))
                    .inner_margin(egui::Margin::symmetric(12, 6)),
            )
            .show(ctx, |ui| {
                if self.starting_up() {
                    self.starting_banner(ui);
                }
                self.primary_actions(ui);
                ui.add_space(8.0);
                if !self.error.is_empty() && !self.project_dialog {
                    egui::Frame::new()
                        .fill(CORAL)
                        .stroke(Stroke::new(2.0_f32, INK))
                        .shadow(hard_shadow(palette, 3))
                        .inner_margin(6)
                        .show(ui, |ui| {
                            ui.horizontal(|ui| {
                                let width = (ui.available_width() - 100.0).max(1.0);
                                ui.add_sized(
                                    egui::vec2(width, 32.0),
                                    egui::Label::new(RichText::new(&self.error).color(INK))
                                        .truncate(),
                                )
                                .on_hover_text(&self.error);
                                if button(
                                    ui,
                                    "Dismiss",
                                    "",
                                    Tone::Secondary,
                                    egui::vec2(92.0, 32.0),
                                )
                                .clicked()
                                {
                                    self.error.clear();
                                }
                            });
                        });
                    ui.add_space(6.0);
                }
                self.workspace(ui);
            });
        self.modal_dialogs(ctx);
        if self.project_dialog
            && self.project_picker(ctx)
            && let Some(frame) = frame
        {
            self.browse_folder(ctx, frame);
        }
        if self.resources_open {
            self.resources(ctx);
        } else {
            self.installed.open = false;
        }
        if self.board_dialog {
            self.board_picker(ctx);
        }
        self.unsaved_question(ctx);
        self.terminal_question(ctx);
        self.reject_question(ctx);
        if self.speed_question.is_some() {
            self.speed_question(ctx);
        }
        if self.question.is_some() {
            self.upload_question(ctx);
        }
        if self.logs_guide {
            self.logs_guide_window(ctx);
        }
        if self.keys_open {
            self.keys_window(ctx);
        }
        if self.keys_open && self.keys_cloud_picker {
            self.cloud_keys_window(ctx);
        }
        if self.about_open {
            self.about_window(ctx);
        }
        self.window_frame(ctx);
    }

    fn open_keys(&mut self) {
        self.keys = KeysView::default();
        self.key_shown.clear();
        self.clear_key_entry();
        self.keys_open = true;
        self.keys_request(json!({"action": "open"}));
    }

    /// Closing locks it: the next opening asks for the password again, as in the main app.
    fn close_keys(&mut self) {
        self.keys_open = false;
        self.keys_cloud_picker = false;
        self.keys_grow = None;
        self.keys_grown = false;
        self.keys = KeysView::default();
        self.key_shown.clear();
        self.clear_key_entry();
        self.key_password.clear();
        self.key_again.clear();
        if self.bridge.is_some() {
            self.send(json!({"cmd": "secret_keys", "action": "close"}));
        }
    }

    fn clear_key_entry(&mut self) {
        self.key_name.clear();
        self.key_value.clear();
        self.key_editing.clear();
        self.key_type = self.keys.default_type.clone();
    }

    /// Flavour, in the header: Arduino IDE's Tools options for the selected board, kept with the
    /// open sketch in its build cache, the same file the main app reads. Defaults change nothing.
    fn flavour_menu(&mut self, ui: &mut egui::Ui, compact: bool) {
        let palette = Palette::from_context(ui.ctx());
        let size = egui::vec2(if compact { 92.0 } else { 112.0 }, 38.0);
        let response = button(ui, "Flavour", "", Tone::Secondary, size)
            .on_hover_text("This sketch's board options, as in Arduino IDE's Tools menu");
        if response.clicked() {
            // Read when it opens: the board, the sketch and their options may have changed.
            self.flavour_waiting = true;
            self.send(json!({"cmd": "flavour"}));
        }
        let state = self.flavour.clone();
        let waiting = self.flavour_waiting || state.is_null();
        let mut choice: Option<Value> = None;
        let mut restore = false;
        egui::Popup::menu(&response)
            .width(330.0)
            .show(|ui| {
                ui.spacing_mut().button_padding = egui::vec2(8.0, 5.0);
                if waiting {
                    ui.label(RichText::new("Reading the board's options…").color(palette.muted));
                    return;
                }
                let board = state["board"].as_str().unwrap_or("");
                ui.label(
                    RichText::new(if board.is_empty() { "No board selected" } else { board })
                        .font(bold(14.0)),
                );
                if !state["available"].as_bool().unwrap_or(false) {
                    ui.label(
                        RichText::new(state["reason"].as_str().unwrap_or(""))
                            .size(12.0)
                            .color(palette.muted),
                    );
                    return;
                }
                ui.separator();
                let locked = state["locked"].as_bool().unwrap_or(false);
                for menu in state["menus"].as_array().into_iter().flatten() {
                    let id = menu["id"].as_str().unwrap_or("").to_owned();
                    let title = menu["title"].as_str().unwrap_or("").to_owned();
                    let selected = menu["selected"].as_str().unwrap_or("").to_owned();
                    let default = menu["default"].as_str().unwrap_or("").to_owned();
                    let options = flavour_options(menu);
                    let current = options
                        .iter()
                        .find(|(option, _, _)| *option == selected)
                        .map(|(_, label, _)| label.clone())
                        .unwrap_or_else(|| selected.clone());
                    let mut caption = RichText::new(format!("{title}: \"{current}\"")).size(13.0);
                    if selected != default {
                        caption = caption.font(bold(13.0));
                    }
                    ui.add_enabled_ui(!locked, |ui| {
                        ui.menu_button(caption, |ui| {
                            for (option, label, supported) in &options {
                                let text = if *option == default {
                                    format!("{label}  (default)")
                                } else {
                                    label.clone()
                                };
                                let row = ui
                                    .add_enabled(
                                        *supported,
                                        egui::RadioButton::new(*option == selected, text),
                                    )
                                    .on_disabled_hover_text(
                                        "Arduino IDE only: MCU Flasher's PlatformIO build has no equivalent.",
                                    );
                                if row.clicked() {
                                    choice = Some(json!({"cmd": "flavour_set", "menu": id,
                                        "option": option, "title": title, "label": label}));
                                    ui.close();
                                }
                            }
                        });
                    });
                }
                ui.separator();
                let changed = state["changed"].as_u64().unwrap_or(0) > 0;
                if ui
                    .add_enabled(changed && !locked, egui::Button::new("Restore to default"))
                    .on_hover_text("Put every option of this board back to its default for this sketch")
                    .clicked()
                {
                    restore = true;
                    ui.close();
                }
                if locked {
                    ui.label(
                        RichText::new("Locked while compiling or uploading")
                            .size(12.0)
                            .color(palette.muted),
                    );
                }
            });
        if let Some(request) = choice {
            self.flavour_waiting = true;
            self.send(request);
        }
        if restore {
            self.flavour_waiting = true;
            self.send(json!({"cmd": "flavour_restore"}));
        }
    }

    /// Sends one Secret Keys request; the worker answers each with one "secret_keys" event.
    fn keys_request(&mut self, mut request: Value) {
        #[cfg(test)]
        self.requests.push(request.clone());
        if self.bridge.is_none() {
            self.keys.status = "Secret Keys needs Lite's Python tools.".into();
            self.keys.problem = true;
            return;
        }
        request["cmd"] = json!("secret_keys");
        self.keys_waiting = true;
        self.send(request);
        if !self.awaiting.contains(&self.next_id) {
            self.keys_waiting = false; // It never reached the worker.
        }
    }

    fn keys_event(&mut self, data: Value) {
        let view: KeysView = serde_json::from_value(data).unwrap_or_default();
        self.keys_waiting = false;
        if !self.keys_open {
            return; // A late answer for a window already closed.
        }
        let opened = view.unlocked && !self.keys.unlocked;
        let gate = |view: &KeysView| view.gate.as_ref().map(|gate| gate.mode.clone());
        if view.unlocked || gate(&view) != gate(&self.keys) || view.problem {
            self.key_password.clear();
            self.key_again.clear();
        }
        if !view.unlocked || view.scope != self.keys.scope {
            self.key_shown.clear();
        }
        let keep_entry = view.unlocked && !opened && view.scope == self.keys.scope && !view.saved;
        // Add from Cloud belongs to the tab it opened on, while the account's Cloud Keys are open.
        if !view.unlocked || !view.cloud_add || view.scope != self.keys.scope {
            self.keys_cloud_picker = false;
        }
        self.keys = view;
        if !keep_entry {
            self.clear_key_entry();
        }
        // After a save, the next key's name; on opening, the first; while locked, the password.
        self.key_focus = opened || self.keys.saved || !self.keys.unlocked;
    }

    /// Secret Keys (python/keys.py): the main app's Local, Global and Cloud Keys, behind the same password.
    fn keys_window(&mut self, ctx: &egui::Context) {
        let palette = Palette::from_context(ctx);
        let mut open = true;
        let (window, body, chrome) =
            fitted_picker_window(ctx, SECRET_KEYS_DIALOG, KEYS_SIZE, 300.0);
        let mut window = window.open(&mut open).pivot(Align2::LEFT_TOP).vscroll(true);
        if let Some(size) = self.keys_size(ctx) {
            // egui positions the window before laying out this frame's size.
            let size = size.min(body);
            let top_left = frame::dialog_bounds(ctx).center() - (size + chrome) / 2.0;
            window = window.fixed_pos(top_left).fixed_size(size).constrain(false);
        }
        window.show(ctx, |ui| {
            ui.spacing_mut().item_spacing.y = 8.0;
            if self.keys.unlocked {
                self.keys_page(ui);
            } else {
                self.keys_gate(ui);
            }
            if self.keys_waiting || !self.keys.status.is_empty() {
                ui.horizontal(|ui| {
                    if self.keys_waiting {
                        spinner(ui, 14.0, Palette::from_context(ui.ctx()).ink);
                    }
                    let color = if self.keys.problem {
                        palette.log_color(LogTone::Error)
                    } else {
                        palette.muted
                    };
                    ui.add(egui::Label::new(RichText::new(&self.keys.status).color(color)).wrap());
                });
            }
        });
        if !open {
            self.close_keys();
        }
    }

    /// Locked, the password asks in a small window sized for its fields; unlocked, the window grows
    /// to the keys over a short ease-out, then is the keys' resizable window (None).
    fn keys_size(&mut self, ctx: &egui::Context) -> Option<Vec2> {
        if !self.keys.unlocked {
            self.keys_grow = None;
            self.keys_grown = false;
            self.keys_gate_size = match self.keys.gate.as_ref().map_or(0, |gate| gate.fields) {
                0 => egui::vec2(420.0, 170.0),
                1 => KEYS_GATE_SIZE,
                _ => egui::vec2(420.0, 300.0),
            };
            return Some(self.keys_gate_size);
        }
        if self.keys_grown {
            return None;
        }
        let now = ctx.input(|i| i.time);
        let start = *self.keys_grow.get_or_insert(now);
        let t = ((now - start) / KEYS_GROW_SECONDS).clamp(0.0, 1.0) as f32;
        if t >= 1.0 {
            self.keys_grown = true; // This frame is the full size; the next one is resizable from it.
        } else {
            ctx.request_repaint();
        }
        let from = self.keys_gate_size;
        Some(from + (KEYS_SIZE - from) * (1.0 - (1.0 - t).powi(3)))
    }

    /// Add from Cloud (python/keys.py's "add_from_cloud"): the account's Cloud Keys by name and type, never
    /// their values, in a window over Secret Keys. Add copies the ticked keys, with their types, to the open tab.
    fn cloud_keys_window(&mut self, ctx: &egui::Context) {
        let palette = Palette::from_context(ctx);
        let where_ = self
            .keys
            .scopes
            .iter()
            .find(|scope| scope.id == self.keys.scope)
            .map_or_else(|| self.keys.scope.clone(), |scope| scope.label.clone());
        let keys = self.keys.cloud_keys.clone();
        let (mut open, mut cancel, mut add) = (true, false, false);
        picker_window(ctx, CLOUD_KEYS_DIALOG, egui::vec2(440.0, 400.0), 240.0)
            .open(&mut open)
            .show(ctx, |ui| {
                ui.spacing_mut().item_spacing.y = 8.0;
                ui.add(
                    egui::Label::new(
                        RichText::new(format!(
                            "Tick the Cloud Keys to add to {where_}. They are copied with their types, and \
                             builds use them from {where_}."
                        ))
                        .color(palette.muted),
                    )
                    .wrap(),
                );
                if keys.len() > 6 {
                    ui.add(
                        egui::TextEdit::singleline(&mut self.keys_cloud_find)
                            .hint_text("Find a key")
                            .margin(egui::vec2(6.0, 6.0))
                            .desired_width(f32::INFINITY),
                    );
                }
                let find = self.keys_cloud_find.trim().to_lowercase();
                let shown: Vec<&CloudKey> =
                    keys.iter().filter(|key| find.is_empty() || key.name.to_lowercase().contains(&find)).collect();
                egui::Frame::new()
                    .fill(palette.surface)
                    .stroke(Stroke::new(2.0_f32, palette.border))
                    .inner_margin(8)
                    .show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        egui::ScrollArea::vertical()
                            .id_salt("cloud-key-rows")
                            .max_height((ui.available_height() - 52.0).max(90.0))
                            .auto_shrink([false, true])
                            .show(ui, |ui| {
                                if keys.is_empty() {
                                    ui.label(
                                        RichText::new("Your Cloud Keys have no keys yet. Add them on the Cloud Keys tab.")
                                            .color(palette.muted),
                                    );
                                } else if shown.is_empty() {
                                    ui.label(RichText::new("No Cloud Key has that name.").color(palette.muted));
                                }
                                for key in shown {
                                    ui.horizontal(|ui| {
                                        let mut ticked = self.keys_cloud_ticked.contains(&key.name);
                                        let name = RichText::new(&key.name).font(bold(13.0));
                                        let changed = ui.checkbox(&mut ticked, name).changed();
                                        ui.label(RichText::new(&key.label).monospace().size(12.0).color(palette.muted));
                                        if changed && !self.keys_cloud_ticked.remove(&key.name) {
                                            self.keys_cloud_ticked.insert(key.name.clone());
                                        }
                                    });
                                }
                            });
                    });
                action_row(ui, false, 36.0, |ui| {
                    let count = self.keys_cloud_ticked.len();
                    let label = if count > 1 { format!("Add {count} keys") } else { "Add key".into() };
                    add = ui
                        .add_enabled_ui(count > 0 && !self.keys_waiting, |ui| {
                            button(ui, &label, "", Tone::Primary, egui::vec2(130.0, 36.0)).clicked()
                        })
                        .inner;
                    cancel = button(ui, "Cancel", "", Tone::Secondary, egui::vec2(110.0, 36.0)).clicked();
                });
            });
        if add {
            self.keys_cloud_picker = false;
            let names: Vec<_> = keys
                .iter()
                .map(|key| &key.name)
                .filter(|name| self.keys_cloud_ticked.contains(*name))
                .collect();
            self.keys_request(json!({"action": "add_from_cloud", "names": names}));
        } else if cancel || !open {
            self.keys_cloud_picker = false;
        }
    }

    fn keys_gate(&mut self, ui: &mut egui::Ui) {
        let palette = Palette::from_context(ui.ctx());
        let Some(gate) = self.keys.gate.clone() else {
            ui.label(RichText::new("Opening Secret Keys…").font(bold(17.0)));
            return;
        };
        ui.label(RichText::new(&gate.title).font(bold(17.0)));
        if !gate.text.is_empty() {
            ui.add(egui::Label::new(RichText::new(&gate.text).color(palette.muted)).wrap());
        }
        let enter = ui.input(|i| i.key_pressed(egui::Key::Enter));
        let mut submit = false;
        if gate.fields >= 1 {
            let field = ui.add_enabled(
                !self.keys_waiting,
                egui::TextEdit::singleline(&mut self.key_password)
                    .password(true)
                    .hint_text(if gate.fields == 2 {
                        "New Secret Keys password"
                    } else {
                        "Secret Keys password"
                    })
                    .margin(egui::vec2(6.0, 6.0))
                    .desired_width(f32::INFINITY),
            );
            if std::mem::take(&mut self.key_focus) {
                field.request_focus();
            }
            submit |= gate.fields == 1 && field.lost_focus() && enter;
        }
        if gate.fields == 2 {
            let again = ui.add_enabled(
                !self.keys_waiting,
                egui::TextEdit::singleline(&mut self.key_again)
                    .password(true)
                    .hint_text("The same password again")
                    .margin(egui::vec2(6.0, 6.0))
                    .desired_width(f32::INFINITY),
            );
            submit |= again.lost_focus() && enter;
        }
        let mut skip = false;
        action_row(ui, false, 36.0, |ui| {
            ui.add_enabled_ui(!self.keys_waiting, |ui| {
                if !gate.button.is_empty() {
                    submit |= button(ui, &gate.button, "", Tone::Primary, egui::vec2(170.0, 36.0))
                        .clicked();
                }
                if gate.skip {
                    skip = button(
                        ui,
                        "Keep my password",
                        "",
                        Tone::Secondary,
                        egui::vec2(170.0, 36.0),
                    )
                    .clicked();
                }
            });
        });
        if self.keys_waiting {
            return;
        }
        if skip {
            self.keys_request(json!({"action": "skip"}));
        } else if submit {
            let request = match gate.mode.as_str() {
                "retry" => json!({"action": "retry"}),
                "enter" => json!({"action": "unlock", "password": self.key_password}),
                _ => {
                    json!({"action": "set_password", "password": self.key_password, "again": self.key_again})
                }
            };
            self.keys_request(request);
        }
    }

    fn keys_page(&mut self, ui: &mut egui::Ui) {
        let palette = Palette::from_context(ui.ctx());
        let mut chosen = None;
        ui.horizontal_wrapped(|ui| {
            for scope in &self.keys.scopes {
                let selected = scope.id == self.keys.scope;
                let tone = if selected {
                    Tone::Primary
                } else {
                    Tone::Secondary
                };
                if button(ui, &scope.label, "", tone, egui::vec2(132.0, 36.0)).clicked()
                    && !selected
                {
                    chosen = Some(scope.id.clone());
                }
            }
        });
        if let Some(scope) = chosen {
            self.keys_request(json!({"action": "scope", "scope": scope}));
        }
        ui.add(egui::Label::new(RichText::new(&self.keys.hint).color(palette.muted)).wrap());
        if !self.keys.cloud_problem.is_empty() {
            // Cloud Keys could not reach the account; Local and Global Keys work as usual.
            ui.label(RichText::new(&self.keys.cloud_problem_title).font(bold(15.0)));
            ui.add(
                egui::Label::new(
                    RichText::new(&self.keys.cloud_problem)
                        .color(palette.log_color(LogTone::Error)),
                )
                .wrap(),
            );
            let again = ui
                .add_enabled_ui(!self.keys_waiting, |ui| {
                    button(ui, "Try again", "", Tone::Primary, egui::vec2(116.0, 36.0)).clicked()
                })
                .inner;
            if again {
                self.keys_request(json!({"action": "retry"}));
            }
            return;
        }
        if !self.keys.signed_in {
            // Cloud Keys, signed out: the Open sketch dialog's Cloud tab signs in.
            let running = self.action_running();
            let sign_in = ui
                .add_enabled_ui(!running, |ui| {
                    button(ui, "Sign in", "", Tone::Primary, egui::vec2(116.0, 36.0))
                        .on_disabled_hover_text("Wait for the current operation to finish")
                        .clicked()
                })
                .inner;
            if sign_in {
                self.close_keys();
                self.project_dialog = true;
                self.picker_tab = PickerTab::Cloud;
            }
            return;
        }
        let mut picked = None;
        egui::Frame::new()
            .fill(palette.surface)
            .stroke(Stroke::new(2.0_f32, palette.border))
            .inner_margin(8)
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                // A narrow window scrolls the table sideways rather than growing past the screen.
                egui::ScrollArea::both()
                    .id_salt("secret-key-rows")
                    .max_height(220.0)
                    .auto_shrink([false, true])
                    .show(ui, |ui| {
                        // The Key column reaches the table's right edge, so each stripe spans the table.
                        let right = ui.max_rect().right();
                        egui::Grid::new("secret-key-grid")
                            .num_columns(3)
                            .spacing([18.0, 8.0])
                            .striped(true)
                            .show(ui, |ui| {
                                caption(ui, "Type");
                                caption(ui, "Variable");
                                caption(ui, "Key");
                                ui.end_row();
                                for row in &self.keys.rows {
                                    ui.label(RichText::new(&row.label).monospace().size(12.0));
                                    if ui
                                        .add(
                                            egui::Label::new(
                                                RichText::new(&row.name).font(bold(13.0)),
                                            )
                                            .sense(Sense::click()),
                                        )
                                        .on_hover_cursor(egui::CursorIcon::PointingHand)
                                        .on_hover_text("Edit this key")
                                        .clicked()
                                    {
                                        picked = Some(row.clone());
                                    }
                                    let width =
                                        (right - ui.available_rect_before_wrap().left()).max(136.0);
                                    let size = egui::vec2(width, ui.spacing().interact_size.y);
                                    let end = egui::Layout::right_to_left(Align::Center);
                                    ui.allocate_ui_with_layout(size, end, |ui| {
                                        ui.add_space(6.0);
                                        let shown = self.key_shown.contains(&row.name);
                                        if row.value.is_some() {
                                            // One width for both words keeps the buttons in one column.
                                            let toggle = egui::Button::new(if shown {
                                                "Hide"
                                            } else {
                                                "Show"
                                            });
                                            if ui.add_sized([64.0, 20.0], toggle.small()).clicked()
                                                && !self.key_shown.remove(&row.name)
                                            {
                                                self.key_shown.insert(row.name.clone());
                                            }
                                        }
                                        let value = match &row.value {
                                            Some(value) if shown => {
                                                RichText::new(value).monospace()
                                            }
                                            Some(_) => RichText::new("••••••••").monospace(),
                                            None => RichText::new("Saved on another computer")
                                                .italics()
                                                .color(palette.muted),
                                        };
                                        ui.with_layout(
                                            egui::Layout::left_to_right(Align::Center),
                                            |ui| ui.add(egui::Label::new(value).wrap()),
                                        );
                                    });
                                    ui.end_row();
                                }
                            });
                        if self.keys.rows.is_empty() {
                            ui.label(RichText::new("No keys yet.").color(palette.muted));
                        }
                    });
            });
        if !self.keys.priority.is_empty() {
            let mut prefer = None;
            ui.add_enabled_ui(!self.keys_waiting, |ui| {
                ui.horizontal_wrapped(|ui| {
                    ui.label("If both have the same name, this sketch uses:");
                    for (scope, label) in [("local", "Local"), ("global", "Global")] {
                        let selected = scope == self.keys.priority;
                        let tone = if selected {
                            Tone::Primary
                        } else {
                            Tone::Secondary
                        };
                        if button(ui, label, "", tone, egui::vec2(84.0, 30.0)).clicked()
                            && !selected
                        {
                            prefer = Some(scope);
                        }
                    }
                })
            });
            if let Some(scope) = prefer {
                self.keys_request(json!({"action": "priority", "scope": scope}));
            }
        }
        if let Some(row) = picked {
            self.key_type = row.kind;
            self.key_value = row.value.unwrap_or_default();
            self.key_editing = row.name.clone();
            self.key_name = row.name;
        }
        let ready = self.keys.usable && !self.keys_waiting;
        let enter = ui.input(|i| i.key_pressed(egui::Key::Enter));
        let mut save = false;
        ui.add_enabled_ui(ready, |ui| {
            let width = ui.available_width();
            // Side by side when they fit, else one under another at full width.
            let narrow = width < 520.0;
            let mut fields = |ui: &mut egui::Ui| {
                let (type_width, name_width) = if narrow {
                    (width - 24.0, width)
                } else {
                    ((width * 0.26).max(110.0), (width * 0.34).max(120.0))
                };
                let label = self
                    .keys
                    .types
                    .iter()
                    .find(|kind| kind.id == self.key_type)
                    .map_or(self.key_type.clone(), |kind| kind.label.clone());
                egui::ComboBox::from_id_salt("secret-key-type")
                    .width(type_width)
                    .selected_text(label)
                    .show_ui(ui, |ui| {
                        for kind in &self.keys.types {
                            ui.selectable_value(&mut self.key_type, kind.id.clone(), &kind.label);
                        }
                    });
                let name = ui.add(
                    egui::TextEdit::singleline(&mut self.key_name)
                        .hint_text("VARIABLE_NAME")
                        .font(egui::TextStyle::Monospace)
                        .margin(egui::vec2(6.0, 6.0))
                        .desired_width(name_width),
                );
                if name.changed() {
                    // Names are constants: capitals, digits and underscores, as the main app types them.
                    self.key_name = self.key_name.to_uppercase().replace([' ', '-'], "_");
                    if self.key_name != self.key_editing {
                        self.key_editing.clear(); // A new name: saving over a taken one asks first.
                    }
                }
                if std::mem::take(&mut self.key_focus) {
                    name.request_focus();
                }
                let value = ui.add(
                    egui::TextEdit::singleline(&mut self.key_value)
                        .password(true)
                        .hint_text("Key")
                        .margin(egui::vec2(6.0, 6.0))
                        .desired_width(f32::INFINITY),
                );
                save |= (name.lost_focus() || value.lost_focus()) && enter;
            };
            if narrow {
                ui.vertical(|ui| fields(ui));
            } else {
                ui.horizontal(|ui| fields(ui));
            }
        });
        let confirm = self.keys.confirm.clone();
        let (mut replace, mut keep, mut delete) = (false, false, false);
        let mut from_cloud = false;
        let cloud_add = self.keys.cloud_add;
        action_row(ui, false, 36.0, |ui| {
            ui.add_enabled_ui(ready, |ui| {
                if let Some(name) = &confirm {
                    replace = button(
                        ui,
                        &format!("Replace {name}"),
                        "",
                        Tone::Danger,
                        egui::vec2(170.0, 36.0),
                    )
                    .clicked();
                    keep = button(ui, "Keep it", "", Tone::Secondary, egui::vec2(110.0, 36.0))
                        .clicked();
                } else {
                    save |=
                        button(ui, "Save", "", Tone::Primary, egui::vec2(110.0, 36.0)).clicked();
                    delete = button(ui, "Delete", "", Tone::Danger, egui::vec2(110.0, 36.0))
                        .on_hover_text("Delete the key named in Variable")
                        .clicked();
                    // Cloud Keys are a wallet: a build uses one once it is added here.
                    if cloud_add {
                        from_cloud = button(
                            ui,
                            "Add from Cloud",
                            "",
                            Tone::Secondary,
                            egui::vec2(150.0, 36.0),
                        )
                        .on_hover_text("Pick a key from your Cloud Keys in its own window")
                        .clicked();
                    }
                }
            });
        });
        ui.add(
            egui::Label::new(
                RichText::new(&self.keys.usage)
                    .size(12.0)
                    .color(palette.muted),
            )
            .wrap(),
        );
        if !ready {
            return;
        }
        let store = |replace: bool, app: &Self| {
            json!({"action": "store", "name": app.key_name.trim(), "value": app.key_value,
                   "type": app.key_type, "editing": app.key_editing, "replace": replace})
        };
        if (keep || replace) && !self.keys.confirm_from_cloud.is_empty() {
            let names = self.keys.confirm_from_cloud.clone();
            self.keys_request(
                json!({"action": "add_from_cloud", "names": names, "replace": replace}),
            );
        } else if keep {
            self.keys.confirm = None;
            self.keys.status = format!("{} was kept as it was.", confirm.unwrap_or_default());
            self.keys.problem = false;
        } else if replace {
            self.keys_request(store(true, self));
        } else if save && confirm.is_none() {
            self.keys_request(store(false, self));
        } else if delete {
            self.keys_request(json!({"action": "remove", "name": self.key_name.trim()}));
        } else if from_cloud {
            self.keys_cloud_find.clear();
            self.keys_cloud_ticked.clear();
            self.keys_cloud_picker = true;
        }
    }

    /// One click on the logo: what MCU Lite is, who made it, its credits and its disclaimer.
    fn about_window(&mut self, ctx: &egui::Context) {
        let muted = Palette::from_context(ctx).muted;
        let heading = |text: &str| RichText::new(text).family(FontFamily::Name("bold".into()));
        let (mut open, mut close) = (true, false);
        picker_window(ctx, ABOUT_DIALOG, egui::vec2(460.0, 400.0), 0.0)
            .resizable(false)
            .open(&mut open)
            .vscroll(true)
            .show(ctx, |ui| {
                ui.label(heading("MCU Lite").size(18.0));
                ui.label(
                    "The light edition of MCU Flasher: compile, upload and monitor sketches in \
                     Standard Arduino and MicroPython, over USB or Wi-Fi.",
                );
                ui.add_space(4.0);
                ui.label(heading("Developer"));
                ui.label("Naphtali Williams F. Go");
                ui.add_space(4.0);
                ui.label(heading("Credits"));
                ui.label(
                    "Built in Rust with egui, on MCU Flasher's PlatformIO, Arduino CLI, esptool and \
                     MicroPython tools. Board packages and libraries come from, and belong to, their \
                     own makers.",
                );
                ui.add_space(4.0);
                ui.label(heading("Disclaimer"));
                ui.label(
                    "MCU Lite is free software under the MIT License and comes with no warranty. \
                     Uploading firmware replaces what a board runs: you are responsible for the code \
                     you upload, for your hardware, and for using each tool under its owner's terms.",
                );
                ui.add_space(4.0);
                ui.label(RichText::new("\u{a9} 2026 Naphtali Williams F. Go").color(muted));
                ui.add_space(6.0);
                action_row(ui, false, 36.0, |ui| {
                    ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                        close = button(ui, "Close", "", Tone::Secondary, egui::vec2(96.0, 36.0))
                            .clicked();
                    });
                });
            });
        if !open || close {
            self.about_open = false;
        }
    }

    /// The Logs list's guide: how a sketch puts each message in a named log.
    fn logs_guide_window(&mut self, ctx: &egui::Context) {
        let example = if self.micropython_project {
            "print(\"<LOGS#Setup>Wi-Fi up<LOGS#Setup>\")\n\
             print(\"<LOGS#Sensors>%.1f C<LOGS#Sensors>\" % t)\n\
             print(\"<LOGS#!Status!>Battery low<LOGS#!Status!>\")"
        } else {
            "Serial.println(\"<LOGS#Setup>Wi-Fi up<LOGS#Setup>\");\n\
             Serial.printf(\"<LOGS#Sensors>%.1f C<LOGS#Sensors>\\n\", t);\n\
             Serial.println(\"<LOGS#!Status!>Battery low<LOGS#!Status!>\");"
        };
        let (mut open, mut close) = (true, false);
        picker_window(ctx, LOGS_GUIDE_DIALOG, egui::vec2(500.0, 290.0), 0.0)
            .resizable(false)
            .open(&mut open)
            .vscroll(true)
            .show(ctx, |ui| {
                ui.label("Put each message between two copies of its log's tag:");
                egui::Frame::group(ui.style()).show(ui, |ui| {
                    ui.add(egui::Label::new(RichText::new(example).monospace()).selectable(true));
                });
                ui.label(
                    "On a Wi-Fi board's port, the Logs list shows ALL logs or one log at a time. \
                     ALL, and every USB port, shows a message after its name: [Setup] Wi-Fi up.",
                );
                ui.label(
                    "A name between ! marks, as in <LOGS#!Status!>, makes a global log: every log \
                     shows its messages, after its name.",
                );
                ui.label(
                    "A name has 1 to 24 letters, digits, _ or -. The list offers the names in the \
                     sketch and any new one the board prints. A message ends at its closing tag or \
                     the end of its line.",
                );
                ui.add_space(6.0);
                action_row(ui, false, 36.0, |ui| {
                    ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                        close = button(ui, "Close", "", Tone::Secondary, egui::vec2(96.0, 36.0))
                            .clicked();
                    });
                });
            });
        if !open || close {
            self.logs_guide = false;
        }
    }

    /// The Wi-Fi upload waits for this answer: send a sketch that changes the board's
    /// Wi-Fi or OTA settings, or the board's OTA password when no saved one worked.
    fn upload_question(&mut self, ctx: &egui::Context) {
        let Some(question) = self.question.clone() else {
            return;
        };
        let password = question.kind == "password";
        let declined = if password { Value::Null } else { json!(false) };
        let (mut answer, mut open) = (None, true);
        let preferred = egui::vec2(460.0, if password { 190.0 } else { 320.0 });
        picker_window(ctx, QUESTION_DIALOG, preferred, 0.0)
            .resizable(false)
            .open(&mut open)
            .vscroll(true)
            .show(ctx, |ui| {
                ui.label(RichText::new(&question.title).strong());
                ui.add_space(4.0);
                let mut enter = false;
                if password {
                    if question.failed {
                        ui.label("That password did not work. Try again.");
                    }
                    let field = ui.add(
                        egui::TextEdit::singleline(&mut self.question_password)
                            .password(true)
                            .hint_text("OTA password")
                            .desired_width(ui.available_width()),
                    );
                    enter = field.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                    if ui.memory(|memory| memory.focused().is_none()) {
                        field.request_focus(); // Typing starts here; Tab still reaches the buttons.
                    }
                } else {
                    ui.label(&question.message);
                }
                ui.add_space(10.0);
                let accept = match question.accept.as_str() {
                    "" if password => "Upload",
                    "" => "Upload anyway",
                    label => label,
                };
                let spacing = ui.spacing().item_spacing.x;
                let width = ((ui.available_width() - spacing) / 2.0).clamp(96.0, 150.0);
                let stacked = ui.available_width() < 2.0 * 96.0 + spacing;
                action_row(ui, stacked, 36.0, |ui| {
                    ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                        if button(ui, accept, "", Tone::Primary, egui::vec2(width, 36.0)).clicked()
                            || enter
                        {
                            answer = Some(if password {
                                json!(self.question_password)
                            } else {
                                json!(true)
                            });
                        }
                        if button(ui, "Cancel", "", Tone::Secondary, egui::vec2(width, 36.0))
                            .clicked()
                        {
                            answer = Some(declined.clone());
                        }
                    });
                });
                if ui.input(|i| i.key_pressed(egui::Key::Escape)) {
                    answer = Some(declined.clone());
                }
            });
        if !open && answer.is_none() {
            answer = Some(declined);
        }
        if let Some(value) = answer {
            self.question = None;
            self.question_password.clear();
            self.send(json!({"cmd": "answer", "id": question.id, "value": value}));
        }
    }

    /// Asked before uploads use the uncommon speed: it works, but not with every
    /// USB adapter or cable, so the user decides.
    fn speed_question(&mut self, ctx: &egui::Context) {
        let Some(kept) = self.speed_question else {
            return;
        };
        let uncommon = preferences::UNCOMMON_UPLOAD_SPEED;
        let (mut answer, mut open) = (None, true);
        #[cfg(test)]
        let mut use_rect = egui::Rect::NOTHING;
        let window = picker_window(ctx, SPEED_DIALOG, egui::vec2(420.0, 170.0), 150.0)
            .resizable(false)
            .open(&mut open)
            .show(ctx, |ui| {
                ui.label(RichText::new(format!("Use {uncommon} baud for uploads?")).strong());
                ui.add_space(4.0);
                ui.label(format!(
                    "{uncommon} baud is an uncommon upload speed, and uploads at it might be \
                     unstable on some boards, USB adapters or cables. If an upload fails, \
                     choose a lower speed such as 921600 and upload again."
                ));
                ui.add_space(10.0);
                let keep_label = format!("Keep {kept}");
                let use_label = format!("Use {uncommon}");
                let spacing = ui.spacing().item_spacing.x;
                let width = ((ui.available_width() - spacing) / 2.0).clamp(96.0, 150.0);
                let stacked = ui.available_width() < 2.0 * 96.0 + spacing;
                action_row(ui, stacked, 36.0, |ui| {
                    ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {
                        let accept =
                            button(ui, &use_label, "", Tone::Primary, egui::vec2(width, 36.0));
                        #[cfg(test)]
                        {
                            use_rect = accept.rect;
                        }
                        if accept.clicked() {
                            answer = Some(true);
                        }
                        if button(
                            ui,
                            &keep_label,
                            "",
                            Tone::Secondary,
                            egui::vec2(width, 36.0),
                        )
                        .clicked()
                        {
                            answer = Some(false);
                        }
                    });
                });
                if ui.input(|i| i.key_pressed(egui::Key::Escape)) {
                    answer = Some(false);
                }
            });
        #[cfg(test)]
        {
            self.speed_dialog_geometry = window.map(|window| (window.response.rect, use_rect));
        }
        #[cfg(not(test))]
        let _ = window;
        if !open {
            answer = Some(false);
        }
        match answer {
            Some(true) => {
                self.speed_question = None;
                self.speed = uncommon;
                self.send(json!({"cmd": "upload_speed", "value": uncommon}));
            }
            Some(false) => {
                self.speed_question = None;
                self.speed = kept;
            }
            None => (),
        }
    }
}

impl eframe::App for LiteApp {
    fn update(&mut self, ctx: &egui::Context, frame: &mut eframe::Frame) {
        self.update_ui(ctx, Some(frame));
    }

    /// The window's round corners show what lies behind it.
    fn clear_color(&self, _: &egui::Visuals) -> [f32; 4] {
        [0.0; 4]
    }

    fn raw_input_hook(&mut self, _: &egui::Context, input: &mut egui::RawInput) {
        self.window_released(input);
    }

    fn on_exit(&mut self, _gl: Option<&eframe::glow::Context>) {
        self.save_preferences();
    }
}

fn configure(ctx: &egui::Context) {
    egui_extras::install_image_loaders(ctx);
    let mut fonts = egui::FontDefinitions::default();
    fonts.font_data.insert(
        "lite-body".into(),
        egui::FontData::from_static(include_bytes!(
            "../../src/fonts/Montserrat/static/Montserrat-Regular.ttf"
        ))
        .into(),
    );
    fonts.font_data.insert(
        "lite-bold".into(),
        egui::FontData::from_static(include_bytes!(
            "../../src/fonts/Montserrat/static/Montserrat-Bold.ttf"
        ))
        .into(),
    );
    fonts
        .families
        .entry(FontFamily::Proportional)
        .or_default()
        .insert(0, "lite-body".into());
    fonts
        .families
        .insert(FontFamily::Name("bold".into()), vec!["lite-bold".into()]);
    ctx.set_fonts(fonts);
    apply_theme(ctx, false);
}

fn apply_theme(ctx: &egui::Context, dark: bool) {
    let palette = Palette::new(dark);
    let mut style = egui::Style::default();
    let mut visuals = if dark {
        egui::Visuals::dark()
    } else {
        egui::Visuals::light()
    };
    visuals.override_text_color = Some(palette.ink);
    visuals.panel_fill = palette.paper;
    visuals.window_fill = palette.paper;
    visuals.extreme_bg_color = palette.surface;
    visuals.text_edit_bg_color = Some(palette.surface);
    visuals.faint_bg_color = palette.track;
    visuals.window_stroke = Stroke::new(2.0_f32, palette.border);
    visuals.window_corner_radius = egui::CornerRadius::ZERO;
    visuals.menu_corner_radius = egui::CornerRadius::ZERO;
    visuals.window_shadow = hard_shadow(palette, 4);
    visuals.popup_shadow = hard_shadow(palette, 3);
    visuals.hyperlink_color = palette.ink;
    // Fields, menus and selections share one surface, one outline and one
    // highlight; hover and selection change color only, never the box.
    visuals.selection.bg_fill = if dark { palette.highlight } else { YELLOW };
    visuals.selection.stroke = Stroke::new(1.5_f32, palette.ink);
    for widgets in [
        &mut visuals.widgets.noninteractive,
        &mut visuals.widgets.inactive,
        &mut visuals.widgets.hovered,
        &mut visuals.widgets.active,
        &mut visuals.widgets.open,
    ] {
        widgets.corner_radius = egui::CornerRadius::ZERO;
        widgets.bg_stroke = Stroke::new(2.0_f32, palette.border);
        widgets.fg_stroke = Stroke::new(1.5_f32, palette.ink);
        widgets.bg_fill = palette.surface;
        widgets.weak_bg_fill = palette.surface;
        widgets.expansion = 0.0;
    }
    visuals.widgets.noninteractive.bg_stroke = Stroke::new(1.0_f32, palette.border);
    visuals.widgets.noninteractive.bg_fill = palette.paper;
    for widgets in [&mut visuals.widgets.hovered, &mut visuals.widgets.open] {
        widgets.bg_fill = palette.highlight;
        widgets.weak_bg_fill = palette.highlight;
    }
    visuals.widgets.active.bg_fill = visuals.selection.bg_fill;
    visuals.widgets.active.weak_bg_fill = visuals.selection.bg_fill;
    style.visuals = visuals;
    style.animation_time = 0.0;
    style.spacing.item_spacing = egui::vec2(8.0, 6.0);
    style.spacing.button_padding = egui::vec2(10.0, 7.0);
    style.spacing.interact_size = egui::vec2(36.0, 32.0);
    style.spacing.combo_height = 320.0;
    style.text_styles.insert(
        egui::TextStyle::Body,
        FontId::new(14.0, FontFamily::Proportional),
    );
    style
        .text_styles
        .insert(egui::TextStyle::Monospace, FontId::monospace(13.0));
    style.spacing.scroll = scroll_style();
    style
        .text_styles
        .insert(egui::TextStyle::Heading, bold(17.0));
    style.text_styles.insert(
        egui::TextStyle::Button,
        FontId::new(14.0, FontFamily::Proportional),
    );
    // egui keeps a style for each theme and follows the system's: without this, a computer in the
    // other theme shows egui's own style instead of this one.
    ctx.set_theme(if dark {
        egui::Theme::Dark
    } else {
        egui::Theme::Light
    });
    ctx.set_style(style);
}

#[cfg(test)]
mod verification {
    use super::*;

    #[test]
    fn monitor_changes_fit_logical_size_once_without_pinning_normal_resizes() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.offline_preview = false; // No bridge was constructed for this fixture.
        for (monitor, scale, expected) in [
            (egui::vec2(1280.0, 720.0), 1.5, egui::vec2(1140.0, 624.0)),
            (egui::vec2(640.0, 360.0), 2.0, egui::vec2(608.0, 264.0)),
        ] {
            let input = || {
                let mut raw = egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(1140.0, 800.0),
                    )),
                    ..Default::default()
                };
                let viewport = raw.viewports.get_mut(&egui::ViewportId::ROOT).unwrap();
                viewport.monitor_size = Some(monitor);
                viewport.native_pixels_per_point = Some(scale);
                raw
            };
            let output = ctx.run(input(), |ctx| app.fit_viewport(ctx));
            let commands = &output.viewport_output[&egui::ViewportId::ROOT].commands;
            assert!(
                commands.contains(&egui::ViewportCommand::InnerSize(expected)),
                "Fit applies logical monitor dimensions only once: {commands:?}"
            );
            let output = ctx.run(input(), |ctx| app.fit_viewport(ctx));
            assert!(
                !output.viewport_output[&egui::ViewportId::ROOT]
                    .commands
                    .iter()
                    .any(|command| matches!(command, egui::ViewportCommand::InnerSize(_))),
                "Ordinary frames must not pin user resizing"
            );
        }
        // Windows starts a window that was left maximized at its full size: no command may touch it.
        let mut app = LiteApp::with_context(&ctx, true);
        app.offline_preview = false;
        app.start_maximized = true;
        for maximized in [true, true, false] {
            let mut raw = egui::RawInput::default();
            let viewport = raw.viewports.get_mut(&egui::ViewportId::ROOT).unwrap();
            viewport.monitor_size = Some(egui::vec2(1920.0, 1080.0));
            viewport.maximized = Some(maximized);
            let output = ctx.run(raw, |ctx| app.fit_viewport(ctx));
            let commands = &output.viewport_output[&egui::ViewportId::ROOT].commands;
            assert_eq!(commands.is_empty(), maximized, "{commands:?}");
        }
        // X11 starts it at its ordinary size: ask for the other once.
        app.start_maximized = true;
        for asked in [true, false] {
            let output = ctx.run(egui::RawInput::default(), |ctx| app.fit_viewport(ctx));
            let commands = &output.viewport_output[&egui::ViewportId::ROOT].commands;
            let maximize = egui::ViewportCommand::Maximized(true);
            assert_eq!(commands.contains(&maximize), asked);
        }
    }

    #[test]
    fn protected_phase_disables_stale_stop_before_the_next_policy_batch() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.event(Event {
            event: "stop:state".into(),
            data: json!({"enabled": true, "reason": "Compilation"}),
        });
        assert!(app.stop_enabled);
        app.event(Event {
            event: "operation:phase".into(),
            data: json!({"is_busy": true, "phase": "flashing"}),
        });
        assert!(!app.stop_enabled);
        app.event(Event {
            event: "operation:phase".into(),
            data: json!({"is_busy": true, "phase": "compiling"}),
        });
        assert!(
            !app.stop_enabled,
            "A display phase alone cannot grant cancellation"
        );
        app.event(Event {
            event: "stop:state".into(),
            data: json!({"enabled": true, "reason": "Compilation"}),
        });
        assert!(app.stop_enabled);
        app.event(Event {
            event: "fatal".into(),
            data: json!({"message": "Fixture worker ended"}),
        });
        assert!(!app.stop_enabled);
    }

    #[test]
    fn monitor_frame_includes_both_scrollbar_gutters_inside_the_pane() {
        for size in [egui::vec2(340.0, 240.0), egui::vec2(778.0, 500.0)] {
            let ctx = egui::Context::default();
            let mut app = LiteApp::with_context(&ctx, true);
            let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
            for _ in 0..4 {
                let _ = ctx.run(
                    egui::RawInput {
                        screen_rect: Some(screen),
                        ..Default::default()
                    },
                    |ctx| {
                        egui::CentralPanel::default().show(ctx, |ui| app.monitor(ui));
                    },
                );
            }
            assert!(
                screen.shrink(7.5).contains_rect(app.monitor_frame.unwrap()),
                "Monitor's rim or scrollbar leaves its pane at {size:?}: {:?}",
                app.monitor_frame
            );
        }
    }

    #[test]
    fn control_scrollbars_and_shadows_never_cover_cards_or_long_sources() {
        for scale in [1.0, 1.25, 1.5, 1.75, 2.0] {
            for size in [
                egui::vec2(248.0, 240.0),
                egui::vec2(276.0, 800.0),
                egui::vec2(520.0, 300.0),
            ] {
                let ctx = egui::Context::default();
                let mut app = LiteApp::with_context(&ctx, true);
                ctx.set_pixels_per_point(scale);
                app.source = format!("/fixture/{}", "LongSketchName".repeat(15));
                app.files = (0..12)
                    .map(|n| format!("{n}_{}.hpp", "long_source_name".repeat(12)))
                    .collect();
                app.framework = "arduino".into();
                for _ in 0..5 {
                    let _ = ctx.run(
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                            ..Default::default()
                        },
                        |ctx| {
                            egui::CentralPanel::default().show(ctx, |ui| app.controls_panel(ui));
                        },
                    );
                }
                let viewport = app.controls_viewport.unwrap();
                assert_eq!(app.control_cards.len(), 2);
                for card in &app.control_cards {
                    assert!(
                        card.left() >= viewport.left()
                            && card.right() + 4.0 <= viewport.right() + 0.5,
                        "Card/shadow overlaps scrollbar at {size:?}/{scale}: {card:?} in {viewport:?}"
                    );
                }
            }
        }
    }

    #[test]
    fn scrolling_dialogs_keep_action_rows_at_their_content_height() {
        // A centered row given the rest of a scrolling window centered its buttons
        // in that whole height, opening hundreds of pixels of empty space.
        for scale in [1.0, 1.5, 2.0] {
            for kind in 0..3 {
                let ctx = egui::Context::default();
                let mut app = LiteApp::with_context(&ctx, true);
                ctx.set_pixels_per_point(scale);
                let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1140.0, 800.0));
                app.project_dialog = true;
                app.resources_open = true;
                app.resource_tab = kind == 2;
                let mut heights = Vec::new();
                for _ in 0..8 {
                    let _ = ctx.run(
                        egui::RawInput {
                            screen_rect: Some(screen),
                            ..Default::default()
                        },
                        |ctx| match kind {
                            0 => {
                                app.project_picker(ctx);
                            }
                            _ => app.resources(ctx),
                        },
                    );
                    let window = if kind == 0 {
                        app.project_geometry
                    } else {
                        app.resource_geometry
                    };
                    heights.push(window.unwrap().height());
                }
                let last = *heights.last().unwrap();
                // Both open at one roomy size and neither outgrows it.
                assert!(
                    (DIALOG_SIZE.y..DIALOG_SIZE.y + 90.0).contains(&last),
                    "Dialog {kind} at {scale} is not the shared size: {heights:?}"
                );
                assert!(
                    (heights[3] - last).abs() < 1.0,
                    "Dialog {kind} at {scale} keeps growing: {heights:?}"
                );
                if kind == 0 {
                    // The recents take the spare room; the buttons stay a row.
                    let (actions, _) = app.picker_actions.unwrap();
                    assert!(
                        actions.height() <= 40.0,
                        "Actions stretch at {scale}: {actions:?}"
                    );
                }
            }
        }
    }

    #[test]
    fn dialogs_are_modal_and_the_board_picker_stays_above_resources() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1140.0, 800.0));
        let frame = |app: &mut LiteApp, events: Vec<egui::Event>| {
            let _ = ctx.run(
                egui::RawInput {
                    screen_rect: Some(screen),
                    events,
                    ..Default::default()
                },
                |ctx| app.update_ui(ctx, None),
            );
        };
        let layer = |title: &str| egui::LayerId::new(egui::Order::Foreground, egui::Id::new(title));
        frame(&mut app, Vec::new());
        assert!(ctx.memory(|m| m.top_modal_layer()).is_none());
        app.project_dialog = true;
        for _ in 0..3 {
            frame(&mut app, Vec::new());
        }
        assert_eq!(
            ctx.memory(|m| m.top_modal_layer()),
            Some(layer(PROJECT_DIALOG))
        );
        assert!(
            !ctx.memory(|m| m.allows_interaction(egui::LayerId::background())),
            "The workspace behind Open sketch must not take input"
        );
        let escape = egui::Event::Key {
            key: egui::Key::Escape,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers: Default::default(),
        };
        frame(&mut app, vec![escape]);
        assert!(!app.project_dialog, "Escape closes the top dialog");
        app.resources_open = true;
        app.board_dialog = true;
        for _ in 0..3 {
            frame(&mut app, Vec::new());
        }
        assert_eq!(
            ctx.memory(|m| m.top_modal_layer()),
            Some(layer(BOARD_DIALOG))
        );
        assert!(!ctx.memory(|m| m.allows_interaction(layer(RESOURCES_DIALOG))));
        app.board_dialog = false;
        app.resources_open = false;
        for _ in 0..3 {
            frame(&mut app, Vec::new());
        }
        assert!(ctx.memory(|m| m.allows_interaction(egui::LayerId::background())));
    }

    #[test]
    fn open_sketch_looks_like_the_setup_windows_and_keeps_what_its_title_bar_did() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.project_dialog = true;
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(1400.0, 1000.0));
        let frame = |app: &mut LiteApp, events: Vec<egui::Event>| {
            let input = egui::RawInput {
                screen_rect: Some(screen),
                events,
                ..Default::default()
            };
            ctx.run(input, |ctx| app.update_ui(ctx, None)).shapes
        };
        let press = |pos, pressed| egui::Event::PointerButton {
            pos,
            button: egui::PointerButton::Primary,
            pressed,
            modifiers: Default::default(),
        };
        let mut shapes = Vec::new();
        for _ in 0..4 {
            shapes = frame(&mut app, Vec::new());
        }
        let window = app.project_geometry.unwrap();
        let round = egui::CornerRadius::same(FRAMELESS_RADIUS);
        fn rounded(shape: &egui::Shape, radius: egui::CornerRadius) -> bool {
            match shape {
                egui::Shape::Rect(rect) => rect.corner_radius == radius,
                egui::Shape::Vec(shapes) => shapes.iter().any(|shape| rounded(shape, radius)),
                _ => false,
            }
        }
        assert!(shapes.iter().any(|shape| rounded(&shape.shape, round)));

        // The heading is an empty part: it moves the window, as its title bar did.
        let start = window.left_top() + egui::vec2(60.0, 26.0);
        let end = start + egui::vec2(50.0, 40.0);
        frame(&mut app, vec![egui::Event::PointerMoved(start)]);
        frame(&mut app, vec![press(start, true)]);
        frame(&mut app, vec![egui::Event::PointerMoved(end)]);
        frame(&mut app, vec![press(end, false)]);
        frame(&mut app, Vec::new());
        let moved = app.project_geometry.unwrap();
        assert!(
            (moved.min - window.min - (end - start)).length() < 2.0,
            "{window:?} did not move with the pointer: {moved:?}"
        );
        assert!(app.project_dialog);

        let close = moved.right_bottom() - egui::vec2(60.0, 34.0);
        frame(&mut app, vec![egui::Event::PointerMoved(close)]);
        frame(&mut app, vec![press(close, true)]);
        frame(&mut app, vec![press(close, false)]);
        assert!(!app.project_dialog, "Close closes the window");
    }

    #[test]
    fn project_selection_waits_for_worker_validation() {
        assert!(same_folder("/home/me/Blink/", "/home/me/Blink"));
        assert!(!same_folder("/home/me/Blink", "/home/me/Fade"));
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.project_dialog = true;
        app.open_project("/home/me/Blink".into());
        assert_eq!(app.next_id, 1, "The first sketch opens in this window");
        assert!(app.source.is_empty());
        assert!(app.project_dialog);
        app.event(Event {
            event: "project".into(),
            data: json!({"path": "/home/me/Blink", "files": ["Blink.ino"]}),
        });
        assert!(!app.project_dialog);
        app.project_dialog = true;
        app.open_project("/home/me/Fade".into());
        assert_eq!(
            app.next_id, 2,
            "Other sketches are also validated by the worker"
        );
        assert!(app.project_dialog);
        assert_eq!(app.source, "/home/me/Blink");
        app.event(Event {
            event: "project:files".into(),
            data: json!({"path": "/home/me/Blink", "files": ["Blink.ino", "pins.h"]}),
        });
        app.event(Event {
            event: "project:files".into(),
            data: json!({"path": "/home/me/Old Sketch", "files": ["Old.ino"]}),
        });
        assert_eq!(app.files, ["Blink.ino", "pins.h"]);
        assert_eq!(app.project_input, "/home/me/Fade");
        assert!(app.project_dialog);
    }

    #[test]
    fn native_folder_chooser_keeps_its_project_dialog_open() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.project_dialog = true;
        app.project_input = "/preview/Existing".into();
        for path in [None, Some(PathBuf::from("/preview/New Sketch"))] {
            let (tx, rx) = mpsc::channel();
            app.folder_picker = Some(rx);
            let escape = egui::Event::Key {
                key: egui::Key::Escape,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: egui::Modifiers::NONE,
            };
            let _ = ctx.run(
                egui::RawInput {
                    events: vec![escape],
                    ..Default::default()
                },
                |ctx| app.update_ui(ctx, None),
            );
            assert!(app.project_dialog);
            tx.send(path.clone()).unwrap();
            let _ = ctx.run(egui::RawInput::default(), |ctx| app.update_ui(ctx, None));
            assert!(app.folder_picker.is_none() && app.project_dialog);
            assert_eq!(
                app.project_input,
                path.as_deref()
                    .and_then(|p| p.to_str())
                    .unwrap_or("/preview/Existing"),
            );
            assert_eq!(app.next_id, 0, "Choosing a folder does not submit it");
        }
    }

    #[test]
    fn pickers_and_resources_fit_short_portrait_and_scaled_desktops() {
        for scale in [1.0, 1.25, 1.5, 1.75, 2.0] {
            // 4 and 5: the Open sketch dialog's Cloud tab, signed in with a name conflict, then signed out.
            // 6 and 7: its Shared Sketch tab, the same.
            for kind in 0..8 {
                let ctx = egui::Context::default();
                let mut app = LiteApp::with_context(&ctx, true);
                ctx.set_pixels_per_point(scale);
                fixture_boards(&mut app);
                app.board_dialog = true;
                app.project_dialog = true;
                app.resources_open = true;
                app.resource_tab = kind == 3;
                if kind >= 4 {
                    app.picker_tab = if kind < 6 {
                        PickerTab::Cloud
                    } else {
                        PickerTab::Shared
                    };
                    app.cloud_asked = true;
                    app.source = "/preview/Sketch".into();
                    app.event(cloud_fixture(kind % 2 == 0));
                }
                let board = app.boards[0].name.clone();
                let path = "/preview/Sketch with a long folder name/Sketch.ino";
                app.board_candidate = board.clone();
                app.project_input = path.into();
                for size in [
                    egui::vec2(700.0, 560.0),
                    egui::vec2(496.0, 252.0),
                    egui::vec2(360.0, 240.0),
                    egui::vec2(320.0, 200.0),
                    egui::vec2(480.0, 800.0),
                ] {
                    let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
                    for _ in 0..5 {
                        let _ = ctx.run(
                            egui::RawInput {
                                screen_rect: Some(screen),
                                ..Default::default()
                            },
                            |ctx| match kind {
                                0 => app.board_picker(ctx),
                                1 | 4..=7 => {
                                    app.project_picker(ctx);
                                }
                                _ => app.resources(ctx),
                            },
                        );
                    }
                    let window = match kind {
                        0 => app.board_geometry,
                        1 | 4..=7 => app.project_geometry,
                        _ => app.resource_geometry,
                    }
                    .unwrap();
                    assert!(
                        screen.expand(1.0).contains_rect(window),
                        "Dialog {kind} exceeds {size:?}/{scale}: {window:?}"
                    );
                    if kind <= 1 || kind >= 4 {
                        let (actions, clip) = app.picker_actions.unwrap();
                        assert!(
                            window.contains_rect(actions) && clip.contains_rect(actions),
                            "Dialog {kind} clips its actions at {size:?}/{scale}: {actions:?} in {clip:?}"
                        );
                    }
                    assert_eq!(app.board_candidate, board);
                    assert_eq!(app.project_input, path);
                }
            }
        }
    }

    /// The worker's "cloud" event: signed in with one sketch and a Save to Cloud name conflict, or signed out.
    fn keys_fixture(extra: Value) -> Event {
        let mut data = json!({"unlocked": true, "scope": "local", "signed_in": true, "usable": true,
            "hint": "Sketch Blink. Only this sketch can use these keys.", "default_type": "const char*",
            "scopes": [{"id": "local", "label": "Local Keys"}, {"id": "global", "label": "Global Keys"},
                       {"id": "cloud", "label": "Cloud Keys"}],
            "types": [{"id": "const char*", "label": "const char*"}, {"id": "int", "label": "int"}],
            "rows": []});
        for (key, value) in extra.as_object().unwrap() {
            data[key] = value.clone();
        }
        Event {
            event: "secret_keys".into(),
            data,
        }
    }

    #[test]
    fn secret_keys_follow_the_worker_and_a_save_returns_to_variable() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.keys_open = true;
        app.event(keys_fixture(json!({"unlocked": false, "gate": {"mode": "enter",
            "title": "Enter your Secret Keys password", "text": "", "fields": 1, "button": "Unlock", "skip": false}})));
        assert!(
            !app.keys.unlocked && app.key_focus,
            "Locked, the password takes the cursor"
        );
        let _ = ctx.run(egui::RawInput::default(), |ctx| app.keys_window(ctx));
        assert!(!app.key_focus, "The gate's field took the focus");
        app.event(keys_fixture(json!({})));
        assert!(
            app.keys.unlocked && app.key_focus && app.key_type == "const char*",
            "Opening puts the cursor in Variable with the default type"
        );
        let _ = ctx.run(egui::RawInput::default(), |ctx| app.keys_window(ctx));
        assert!(!app.key_focus);
        (app.key_type, app.key_name, app.key_value) = ("int".into(), "PORT".into(), "8080".into());
        app.event(keys_fixture(json!({"confirm": "PORT",
            "status": "PORT already exists in Local Keys. Do you want to replace it?"})));
        assert!(
            app.key_name == "PORT"
                && app.key_value == "8080"
                && app.key_type == "int"
                && !app.key_focus,
            "A question keeps what was typed"
        );
        app.event(keys_fixture(
            json!({"saved": true, "status": "Saved PORT in Local Keys.",
            "rows": [{"name": "PORT", "type": "int", "label": "int", "value": "8080"}]}),
        ));
        assert!(
            app.key_name.is_empty()
                && app.key_value.is_empty()
                && app.key_type == "const char*"
                && app.key_focus
                && app.keys.rows.len() == 1,
            "A save empties the entry row and returns the cursor to Variable"
        );
        let _ = ctx.run(egui::RawInput::default(), |ctx| app.keys_window(ctx));
        assert!(!app.key_focus, "Variable took the focus");
        app.event(keys_fixture(
            json!({"scope": "cloud", "signed_in": false, "usable": false, "rows": []}),
        ));
        let _ = ctx.run(egui::RawInput::default(), |ctx| app.keys_window(ctx));
        // An account that does not answer: only the Cloud tab says so, with Try again.
        app.event(keys_fixture(json!({"scope": "cloud", "usable": false, "rows": [],
            "cloud_problem": "Fixture outage", "cloud_problem_title": "Cloud Keys could not reach your account"})));
        assert!(app.keys.unlocked && app.keys.cloud_problem == "Fixture outage");
        let _ = ctx.run(egui::RawInput::default(), |ctx| app.keys_window(ctx));
        // Global Keys with Cloud Keys open: Add from Cloud lists them; a taken name asks first.
        app.event(keys_fixture(json!({"scope": "global", "cloud_add": true,
            "cloud_keys": [{"name": "API_PORT", "label": "int (MicroPython)"}]})));
        assert!(app.keys.cloud_add && app.keys.cloud_keys[0].name == "API_PORT");
        let _ = ctx.run(egui::RawInput::default(), |ctx| app.keys_window(ctx));
        // Add from Cloud opens its own window over Secret Keys; Add sends the key and closes it.
        app.keys_cloud_picker = true;
        let _ = ctx.run(egui::RawInput::default(), |ctx| {
            app.keys_window(ctx);
            app.cloud_keys_window(ctx);
        });
        assert!(
            ctx.memory(|memory| memory.area_rect(egui::Id::new(CLOUD_KEYS_DIALOG)))
                .is_some(),
            "Add from Cloud is a window of its own"
        );
        app.event(keys_fixture(json!({"scope": "local", "cloud_add": true,
            "cloud_keys": [{"name": "API_PORT", "label": "int (MicroPython)"}]})));
        assert!(
            !app.keys_cloud_picker,
            "Another tab closes the picker opened on Global Keys"
        );
        app.event(keys_fixture(
            json!({"scope": "global", "confirm": "API_PORT", "confirm_from_cloud": ["API_PORT"]}),
        ));
        assert_eq!(app.keys.confirm_from_cloud, ["API_PORT"]);
        let _ = ctx.run(egui::RawInput::default(), |ctx| app.keys_window(ctx));
        app.close_keys();
        assert!(!app.keys_open && !app.keys.unlocked && app.key_password.is_empty());
        app.event(keys_fixture(json!({})));
        assert!(
            !app.keys.unlocked,
            "A late answer cannot reopen a closed window"
        );
    }

    /// Every text a frame painted and where it is.
    pub(super) fn painted(output: &egui::FullOutput) -> Vec<(String, egui::Rect)> {
        fn add(shape: &egui::Shape, found: &mut Vec<(String, egui::Rect)>) {
            match shape {
                egui::Shape::Text(text) => {
                    found.push((text.galley.text().to_owned(), text.visual_bounding_rect()))
                }
                egui::Shape::Vec(shapes) => shapes.iter().for_each(|shape| add(shape, found)),
                _ => {}
            }
        }
        let mut found = Vec::new();
        output
            .shapes
            .iter()
            .for_each(|shape| add(&shape.shape, &mut found));
        found
    }

    /// One frame of `show` in a window of this size, at rest or with a click at a point.
    pub(super) fn frame_of(
        ctx: &egui::Context,
        size: Vec2,
        click: Option<egui::Pos2>,
        mut show: impl FnMut(&egui::Context),
    ) -> Vec<(String, egui::Rect)> {
        let mut frame = |events| {
            let input = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                events,
                ..Default::default()
            };
            painted(&ctx.run(input, |ctx| show(ctx)))
        };
        if let Some(pos) = click {
            frame(vec![egui::Event::PointerMoved(pos)]);
            for pressed in [true, false] {
                frame(vec![egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                }]);
            }
        }
        for _ in 0..5 {
            frame(Vec::new()); // A table's columns settle over a few frames.
        }
        frame(Vec::new())
    }

    #[test]
    fn secret_keys_show_and_hide_in_one_column_at_the_end_of_the_rows() {
        for size in [egui::vec2(1280.0, 800.0), egui::vec2(430.0, 700.0)] {
            let ctx = egui::Context::default();
            let mut app = LiteApp::with_context(&ctx, true);
            app.keys_open = true;
            app.keys_grown = true;
            let long = "8f3a".repeat(20);
            app.event(keys_fixture(json!({"rows": [
                {"name": "A", "type": "int", "label": "int", "value": "1"},
                {"name": "LONG_TOKEN", "type": "const char*", "label": "const char*", "value": long},
                {"name": "OTHER", "type": "const char*", "label": "const char*", "value": null},
                {"name": "WIFI_PASSWORD", "type": "const char*", "label": "const char*", "value": "secret"}]})));
            let texts = frame_of(&ctx, size, None, |ctx| app.keys_window(ctx));
            let of = |texts: &[(String, egui::Rect)], label: &str| -> Vec<egui::Rect> {
                texts
                    .iter()
                    .filter(|(text, _)| text == label)
                    .map(|(_, rect)| *rect)
                    .collect()
            };
            let show = of(&texts, "Show");
            assert_eq!(
                show.len(),
                3,
                "One button for each key this computer can read"
            );
            let window = ctx
                .memory(|memory| memory.area_rect(egui::Id::new(SECRET_KEYS_DIALOG)))
                .unwrap();
            assert!(
                (0.0..50.0).contains(&(window.right() - show[0].right())),
                "{size:?}: {show:?} in {window:?}"
            );
            let column = |rects: &[egui::Rect]| {
                assert!(
                    rects
                        .iter()
                        .all(|rect| (rect.center().x - rects[0].center().x).abs() < 1.5),
                    "{size:?}: {rects:?}"
                );
            };
            column(&show);
            let (name, last) = (of(&texts, "WIFI_PASSWORD")[0], show[2]);
            assert!(
                last.left() > name.right() && (last.center().y - name.center().y).abs() < 2.0,
                "{size:?}: a button ends its own row: {name:?} {last:?}"
            );
            // A key that shows leaves its button in the column, and a long one wraps before it.
            let texts = frame_of(&ctx, size, Some(show[1].center()), |ctx| {
                app.keys_window(ctx)
            });
            assert!(
                app.key_shown.contains("LONG_TOKEN"),
                "{size:?}: {show:?} {texts:?}"
            );
            let hide = of(&texts, "Hide")[0];
            column(&[vec![hide], of(&texts, "Show")].concat());
            let value = of(&texts, &long)[0];
            assert!(
                value.right() < hide.left(),
                "{size:?}: {value:?} reaches {hide:?}"
            );
        }
    }

    #[test]
    fn several_cloud_keys_are_ticked_and_added_together() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.keys_open = true;
        app.keys_grown = true;
        app.event(keys_fixture(json!({"scope": "global", "cloud_add": true, "priority": "local",
            "cloud_keys": [{"name": "HOST", "label": "const char*"}, {"name": "PORT", "label": "int"},
                           {"name": "TOKEN", "label": "const char*"}]})));
        app.keys_cloud_picker = true;
        let size = egui::vec2(1280.0, 800.0);
        let press = |app: &mut LiteApp, label: Option<&str>| {
            let at = label.map(|label| {
                let texts = frame_of(&ctx, size, None, |ctx| app.cloud_keys_window(ctx));
                texts
                    .iter()
                    .find(|(text, _)| text == label)
                    .unwrap_or_else(|| panic!("{label} in {texts:?}"))
                    .1
                    .center()
            });
            frame_of(&ctx, size, at, |ctx| app.cloud_keys_window(ctx))
        };
        press(&mut app, Some("Add key"));
        assert!(
            app.requests.is_empty() && app.keys_cloud_picker,
            "Nothing is ticked, so nothing is added"
        );
        for name in ["TOKEN", "PORT", "HOST", "PORT"] {
            press(&mut app, Some(name)); // The second click on PORT unticks it.
        }
        press(&mut app, Some("Add 2 keys"));
        assert_eq!(
            app.requests,
            [json!({"action": "add_from_cloud", "names": ["HOST", "TOKEN"]})]
        );
        assert!(!app.keys_cloud_picker);
        // A name both lists have: the sketch chooses the list its builds take it from.
        app.keys_waiting = false;
        let texts = frame_of(&ctx, size, None, |ctx| app.keys_window(ctx));
        let global = texts
            .iter()
            .find(|(text, _)| text == "Global")
            .expect("The choice is offered")
            .1
            .center();
        frame_of(&ctx, size, Some(global), |ctx| app.keys_window(ctx));
        assert_eq!(
            app.requests[1..],
            [json!({"action": "priority", "scope": "global"})]
        );
        app.event(keys_fixture(json!({"scope": "cloud"})));
        let texts = frame_of(&ctx, size, None, |ctx| app.keys_window(ctx));
        assert!(
            !texts.iter().any(|(text, _)| text == "Global"),
            "Cloud Keys has no such choice"
        );
    }

    #[test]
    fn secret_keys_ask_in_a_small_window_that_grows_to_the_keys() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.keys_open = true;
        app.event(keys_fixture(json!({"unlocked": false, "gate": {"mode": "enter",
            "title": "Enter your Secret Keys password", "text": "", "fields": 1, "button": "Unlock", "skip": false}})));
        let at = |time: f64| egui::RawInput {
            time: Some(time),
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1280.0, 800.0),
            )),
            ..Default::default()
        };
        let size = |ctx: &egui::Context| {
            ctx.memory(|memory| memory.area_rect(egui::Id::new(SECRET_KEYS_DIALOG)))
                .expect("Secret Keys is open")
                .size()
        };
        let render = |app: &mut LiteApp, time| {
            let output = ctx.run(at(time), |ctx| app.keys_window(ctx));
            for shape in output.shapes {
                if let egui::Shape::Vec(shapes) = shape.shape
                    && let [_, egui::Shape::Rect(frame)] = shapes.as_slice()
                {
                    let center = frame.rect.center();
                    assert!(
                        center.distance(frame::dialog_bounds(&ctx).center()) <= 2.0,
                        "The painted window stays centered: {center:?} at {time}"
                    );
                    return true;
                }
            }
            false
        };
        for time in [0.0, 0.05] {
            render(&mut app, time);
        }
        let locked = size(&ctx);
        assert!(
            locked.x < 520.0 && locked.y < 380.0,
            "The password asks in a small window: {locked:?}"
        );
        app.event(keys_fixture(json!({})));
        assert!(render(&mut app, 1.0));
        assert!(render(&mut app, 1.12));
        let middle = size(&ctx);
        assert!(
            middle.x > locked.x && !app.keys_grown,
            "Unlocking grows the window: {middle:?}"
        );
        for time in [1.5, 1.6, 1.7] {
            assert!(render(&mut app, time));
        }
        let full = size(&ctx);
        assert!(
            app.keys_grown && full.x > middle.x && full.y > middle.y,
            "The keys reach full size: {full:?}"
        );
        app.close_keys();
        assert!(app.keys_grow.is_none() && !app.keys_grown && !app.keys_cloud_picker);
    }

    fn cloud_fixture(signed_in: bool) -> Event {
        let rover = json!({"id": "s1", "name": "Rover", "revision": 3,
                           "detail": "Updated Dec 10, 2026 10:00 · 2 files", "language": "Standard Arduino"});
        Event {
            event: "cloud".into(),
            data: if signed_in {
                json!({"configured": true, "signed_in": true, "email": "maker@example.com", "secure": true,
                       "sketches": [rover.clone()], "message": "A Cloud sketch with this name already exists.",
                       "failed": true, "busy": false, "conflict": {"name": "Rover", "matches": [rover]},
                       "shared": {"id": "mc-flshr-sktch-AbCd2345", "detail": "Blink · 3 files\nThis ID is permanent."},
                       "shares": {"sketch": "s1", "ids": [
                           {"id": "mc-flshr-sktch-Xy7kPq2M", "detail": "Used 1 of 5 times · made Jan 02, 2027 10:00"},
                           {"id": "mc-flshr-sktch-Lm8nRt4W", "detail": "Permanent · not used yet · made Jan 02, 2027 10:00"}]}})
            } else {
                json!({"configured": true, "signed_in": false, "secure": true, "message": "", "busy": false})
            },
        }
    }

    #[test]
    fn the_cloud_tab_follows_the_worker_and_opens_sketches_as_recent_ones_do() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.project_dialog = true;
        app.picker_tab = PickerTab::Cloud;
        app.cloud_password = "typed".into();
        app.event(cloud_fixture(true));
        assert!(
            app.cloud.signed_in && app.cloud.sketches.len() == 1 && app.cloud.conflict.is_some()
        );
        assert!(
            app.cloud_password.is_empty(),
            "A signed-in window keeps no password"
        );
        let _ = ctx.run(egui::RawInput::default(), |ctx| {
            app.project_picker(ctx);
        });
        // A Cloud sketch now on this computer opens through the path field, as a recent sketch would.
        app.event(Event {
            event: "cloud:open".into(),
            data: json!({"path": "/Cloud/Rover"}),
        });
        assert_eq!(app.project_input, "/Cloud/Rover");
        // A Cloud sketch's own copy offers no Save to Cloud; a local sketch does.
        let project = |cloud| Event {
            event: "project".into(),
            data: json!({"path": "/Cloud/Rover", "files": ["Rover.ino"], "language": "arduino",
                         "channels": [], "cloud": cloud}),
        };
        app.event(project(true));
        assert!(app.source_in_cloud && !app.project_dialog);
        app.event(project(false));
        assert!(!app.source_in_cloud);
        // A worker that stops leaves no Cloud request spinning.
        app.cloud.busy = true;
        app.event(Event {
            event: "fatal".into(),
            data: json!({"message": "gone"}),
        });
        assert!(!app.cloud.busy);
    }

    #[test]
    fn a_shared_id_is_read_out_of_what_was_pasted() {
        let id = Some("mc-flshr-sktch-AbCd2345".to_owned());
        for text in [
            "mc-flshr-sktch-AbCd2345",
            " Here: MC-FLSHR-sktch-AbCd2345. Enjoy!",
            "é mc-flshr-mc-flshr-sktch-AbCd2345",
        ] {
            assert_eq!(share_id(text), id, "{text}");
        }
        assert!(share_id("mc-flshr-simul-AbCd2345").is_some());
        for text in [
            "",
            "mc-flshr-sktch-AbCd234",
            "mc-flshr-sktch-AbCd23456",
            "mc-flshr-other-AbCd2345",
            "mc-flshr-sktch-AbCdé345",
            "amc-flshr-sktch-AbCd2345",
        ] {
            assert_eq!(share_id(text), None, "{text}");
        }
    }

    #[test]
    fn an_entered_id_is_looked_up_once_and_opened_by_a_press() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.project_dialog = true;
        app.picker_tab = PickerTab::Shared;
        app.cloud_asked = true;
        app.ready = true;
        app.starting = false;
        app.event(cloud_fixture(true));
        app.shared_input = "mc-flshr-sktch-".into();
        let frame = |app: &mut LiteApp| {
            let _ = ctx.run(egui::RawInput::default(), |ctx| {
                app.project_picker(ctx);
            });
        };
        frame(&mut app);
        assert!(
            app.shared_asked.is_empty(),
            "Half an ID asks the Cloud nothing"
        );
        app.shared_input = "mc-flshr-sktch-AbCd2345".into();
        frame(&mut app);
        assert_eq!(app.shared_asked, app.shared_input);
        app.event(Event {
            event: "cloud:open".into(),
            data: json!({"path": "/SHARED/Blink"}),
        });
        assert!(app.shared_input.is_empty() && app.project_input == "/SHARED/Blink");
    }

    #[test]
    fn resources_show_the_sample_code_beside_its_list() {
        for scale in [1.0, 1.25, 1.5, 2.0] {
            for size in [
                egui::vec2(1140.0, 800.0),
                egui::vec2(1334.0, 672.0),
                egui::vec2(760.0, 430.0),
                egui::vec2(1888.0, 984.0),
            ] {
                let ctx = egui::Context::default();
                let mut app = LiteApp::with_context(&ctx, true);
                ctx.set_pixels_per_point(scale);
                let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
                app.installed.preview(true);
                app.resources_open = true;
                let mut windows = Vec::new();
                for _ in 0..10 {
                    let _ = ctx.run(
                        egui::RawInput {
                            screen_rect: Some(screen),
                            ..Default::default()
                        },
                        |ctx| app.resources(ctx),
                    );
                    windows.push(app.resource_geometry.unwrap());
                }
                let window = *windows.last().unwrap();
                assert!(
                    screen.expand(1.0).contains_rect(window),
                    "Resources leaves {size:?}/{scale}: {window:?}"
                );
                assert!(
                    (windows[4].size() - window.size()).length() < 1.0,
                    "Resources keeps growing at {size:?}/{scale}: {windows:?}"
                );
                let (list, code) = app.resource_columns.expect("Two columns");
                assert!(
                    window.contains_rect(list) && window.expand(0.5).contains_rect(code),
                    "A column leaves the window at {size:?}/{scale}: {list:?} {code:?} in {window:?}"
                );
                assert!(
                    list.right() + 8.0 <= code.left() && code.width() > list.width(),
                    "The code needs the larger side at {size:?}/{scale}: {list:?} {code:?}"
                );
                assert!(
                    (list.top() - code.top()).abs() < 1.0 && code.height() > window.height() * 0.6,
                    "The code does not use its side at {size:?}/{scale}: {code:?} in {window:?}"
                );
            }
        }
    }

    #[test]
    fn micropython_samples_sit_beside_or_below_their_list_under_the_firmware_tools() {
        for (size, columns) in [
            (egui::vec2(1140.0, 800.0), true),
            (egui::vec2(1334.0, 672.0), true),
            (egui::vec2(700.0, 800.0), false),
            (egui::vec2(1140.0, 380.0), false),
        ] {
            let ctx = egui::Context::default();
            let mut app = LiteApp::with_context(&ctx, true);
            let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
            app.resources_open = true;
            app.micropython_tab = true;
            app.micropython.idf_version = "v5.5.2".into();
            app.micropython.idf_ready = true;
            app.micropython_samples
                .show_sample(&resource_browser::MICROPYTHON_SAMPLES[0]);
            for _ in 0..6 {
                let _ = ctx.run(
                    egui::RawInput {
                        screen_rect: Some(screen),
                        ..Default::default()
                    },
                    |ctx| app.resources(ctx),
                );
            }
            let window = app.resource_geometry.unwrap();
            assert!(
                screen.expand(1.0).contains_rect(window),
                "{size:?}: {window:?}"
            );
            assert_eq!(app.resource_columns.is_some(), columns, "{size:?}");
            if let Some((list, code)) = app.resource_columns {
                assert!(
                    list.right() + 8.0 <= code.left() && code.width() > list.width(),
                    "{size:?}: {list:?} {code:?}"
                );
                assert!(code.height() > window.height() * 0.5, "{size:?}: {code:?}");
            }
        }
    }

    #[test]
    fn narrow_resources_keep_the_code_below_its_list() {
        for size in [egui::vec2(700.0, 800.0), egui::vec2(1140.0, 380.0)] {
            let ctx = egui::Context::default();
            let mut app = LiteApp::with_context(&ctx, true);
            app.installed.preview(true);
            app.resources_open = true;
            for _ in 0..5 {
                let _ = ctx.run(
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                        ..Default::default()
                    },
                    |ctx| app.resources(ctx),
                );
            }
            assert!(app.resource_columns.is_none(), "{size:?}");
        }
    }

    #[test]
    fn monitor_baud_belongs_to_the_serial_tab_and_upload_speed_stays_in_connection() {
        for scale in [1.0, 1.5, 2.0] {
            for size in [
                egui::vec2(1140.0, 800.0),
                egui::vec2(660.0, 520.0),
                egui::vec2(360.0, 420.0),
                egui::vec2(496.0, 240.0),
            ] {
                let ctx = egui::Context::default();
                let mut app = LiteApp::with_context(&ctx, true);
                ctx.set_pixels_per_point(scale);
                app.ready = true;
                let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
                let frame = |app: &mut LiteApp| {
                    for _ in 0..3 {
                        let _ = ctx.run(
                            egui::RawInput {
                                screen_rect: Some(screen),
                                ..Default::default()
                            },
                            |ctx| app.update_ui(ctx, None),
                        );
                    }
                };
                app.serial_tab = false;
                frame(&mut app);
                assert!(
                    app.baud_geometry.is_none(),
                    "Build has no baud at {size:?}/{scale}"
                );
                app.serial_tab = true;
                app.compact_controls = false;
                frame(&mut app);
                let baud = app
                    .baud_geometry
                    .expect("The serial monitor offers its baud");
                assert!(
                    screen.contains_rect(baud) && baud.width() >= 90.0 && baud.height() >= 28.0,
                    "Baud is clipped at {size:?}/{scale}: {baud:?}"
                );
                // USB lists the logs beside its baud rate.
                let logs = app
                    .logs_geometry
                    .expect("The USB serial monitor lists its logs");
                assert!(
                    screen.contains_rect(logs)
                        && logs.width() >= 90.0
                        && logs.left() >= baud.right()
                        && (logs.center().y - baud.center().y).abs() < 1.0,
                    "Logs are clipped or not beside the baud at {size:?}/{scale}: {logs:?}"
                );
                app.compact_controls = true;
                app.speed_geometry = None;
                frame(&mut app);
                let speed = app
                    .speed_geometry
                    .expect("Connection keeps the upload speed");
                let card = app.control_cards[1];
                assert!(
                    speed.left() >= card.left() && speed.right() <= card.right(),
                    "Upload speed leaves its card at {size:?}/{scale}: {speed:?} in {card:?}"
                );
                assert!(speed.width() > card.width() * 0.75, "{speed:?} in {card:?}");
                app.micropython_project = true;
                app.speed_geometry = None;
                frame(&mut app);
                assert!(
                    app.speed_geometry.is_none(),
                    "MicroPython has no upload speed at {size:?}/{scale}"
                );
                app.micropython_project = false;
            }
        }
    }

    #[test]
    fn flavour_keeps_the_workers_description_and_lists_each_menu() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.ready = true;
        app.flavour_waiting = true;
        app.event(Event {
            event: "flavour".into(),
            data: json!({"available": true, "board": "ESP32S3 Dev Module", "changed": 1,
                "locked": false, "menus": [{"id": "CPUFreq", "title": "CPU Frequency",
                "default": "240", "selected": "80", "options": [
                    {"id": "240", "label": "240MHz (WiFi)", "supported": true},
                    {"id": "80", "label": "80MHz (WiFi)", "supported": true},
                    {"id": "10", "label": "10MHz", "supported": false}]}]}),
        });
        assert!(!app.flavour_waiting);
        assert_eq!(app.flavour["board"], "ESP32S3 Dev Module");
        let menus = app.flavour["menus"].as_array().expect("menus");
        let options = flavour_options(&menus[0]);
        assert_eq!(options.len(), 3);
        assert!(
            !options[2].2,
            "An option PlatformIO cannot build stays listed but not offered"
        );
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(900.0, 640.0));
        for _ in 0..2 {
            let _ = ctx.run(
                egui::RawInput {
                    screen_rect: Some(screen),
                    ..Default::default()
                },
                |ctx| app.update_ui(ctx, None),
            );
        }
    }

    #[test]
    fn the_uncommon_upload_speed_asks_first_and_other_boards_keep_their_own() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.ready = true;
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(660.0, 520.0));
        let frame = |app: &mut LiteApp, events: Vec<egui::Event>| {
            let _ = ctx.run(
                egui::RawInput {
                    screen_rect: Some(screen),
                    events,
                    ..Default::default()
                },
                |ctx| app.update_ui(ctx, None),
            );
        };
        let state = |app: &mut LiteApp, fixed: Value| {
            app.event(Event {
                event: "state".into(),
                data: json!({"upload_speed": 921600, "fixed_upload_speed": fixed}),
            });
        };
        state(&mut app, Value::Null);
        assert_eq!((app.speed, app.fixed_speed), (921600, None));
        for answer_yes in [false, true] {
            app.speed_question = Some(921600);
            let sent = app.next_id;
            for _ in 0..3 {
                frame(&mut app, Vec::new());
            }
            let (dialog, accept) = app.speed_dialog_geometry.expect("The question is shown");
            assert!(
                screen.contains_rect(dialog) && dialog.contains_rect(accept),
                "{dialog:?}"
            );
            assert!(
                !ctx.memory(|m| m.allows_interaction(egui::LayerId::background())),
                "The workspace behind the question must not take input"
            );
            assert_eq!(app.next_id, sent, "Nothing is sent before the answer");
            if answer_yes {
                let pos = accept.center();
                for pressed in [true, false] {
                    frame(
                        &mut app,
                        vec![
                            egui::Event::PointerMoved(pos),
                            egui::Event::PointerButton {
                                pos,
                                button: egui::PointerButton::Primary,
                                pressed,
                                modifiers: egui::Modifiers::NONE,
                            },
                        ],
                    );
                }
                assert_eq!((app.speed_question, app.speed), (None, 2000000));
                assert_eq!(app.next_id, sent + 1, "The chosen speed goes to the worker");
            } else {
                let escape = egui::Event::Key {
                    key: egui::Key::Escape,
                    physical_key: None,
                    pressed: true,
                    repeat: false,
                    modifiers: Default::default(),
                };
                frame(&mut app, vec![escape]);
                assert_eq!(
                    (app.speed_question, app.speed, app.next_id),
                    (None, 921600, sent)
                );
            }
        }
        // A board with its own bootloader rate (Arduino UNO) shows it and offers no choice.
        state(&mut app, json!(115200));
        assert_eq!(app.fixed_speed, Some(115200));
        state(&mut app, json!(0));
        assert_eq!(app.fixed_speed, Some(0));
    }

    #[test]
    fn worker_state_owns_both_speeds_and_startup_work_never_offers_stop() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.event(Event {
            event: "state".into(),
            data: json!({"busy": true, "baud": 74880, "upload_speed": 921600, "starting": true,
                "stop": {"enabled": false, "reason": "Lite is finishing its start"}}),
        });
        assert_eq!((app.baud, app.speed), (74880, 921600));
        assert!(app.starting && !app.stop_enabled);
        let closes = |app: &mut LiteApp| {
            let mut raw = egui::RawInput::default();
            raw.viewports
                .get_mut(&egui::ViewportId::ROOT)
                .unwrap()
                .events
                .push(egui::ViewportEvent::Close);
            let output = ctx.run(raw, |ctx| app.update_ui(ctx, None));
            !output.viewport_output[&egui::ViewportId::ROOT]
                .commands
                .contains(&egui::ViewportCommand::CancelClose)
        };
        app.resource_busy = true;
        assert!(closes(&mut app), "Start-up work ends with the window");
        app.starting = false;
        assert!(
            !closes(&mut app),
            "An operation the user started finishes first"
        );
    }

    #[test]
    fn the_window_reopens_as_it_was_left() {
        let folder = std::env::temp_dir().join(format!("lite-window-state-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&folder);
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.restore(&ctx, Some(folder.clone()));
        assert!(!Palette::from_context(&ctx).dark);
        apply_theme(&ctx, true);
        app.serial_tab = true;
        app.autoscroll = false;
        app.clear_build = false;
        app.clear_serial = true;
        app.line_ending = "nl".into();
        app.speed = 115200;
        app.board = "Arduino UNO".into();
        let input = |size: Vec2, maximized| {
            let mut raw = egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(egui::Pos2::ZERO, size)),
                ..Default::default()
            };
            let viewport = raw.viewports.get_mut(&egui::ViewportId::ROOT).unwrap();
            viewport.maximized = Some(maximized);
            raw
        };
        let _ = ctx.run(input(egui::vec2(900.0, 640.0), false), |ctx| {
            app.remember(ctx)
        });
        assert!(!folder.exists(), "Changes settle before they are written");
        app.save_preferences();

        let ctx = egui::Context::default();
        let mut reopened = LiteApp::with_context(&ctx, true);
        reopened.restore(&ctx, Some(folder.clone()));
        assert!(
            Palette::from_context(&ctx).dark,
            "Dark mode must be on before the first frame"
        );
        assert!(reopened.serial_tab && !reopened.autoscroll);
        assert!(!reopened.clear_build && reopened.clear_serial);
        assert_eq!(reopened.line_ending, "nl");
        assert_eq!(reopened.speed, 115200);
        assert_eq!(reopened.startup_board.as_deref(), Some("Arduino UNO"));
        assert!(
            reopened.board.is_empty(),
            "Only the worker confirms a board"
        );
        let mut another = LiteApp::with_context(&ctx, true);
        another.startup_project = Some("another sketch".into());
        another.restore(&ctx, Some(folder.clone()));
        assert!(
            another.startup_board.is_none(),
            "Another sketch's window starts without a board"
        );
        assert_eq!(
            (reopened.preferences.width, reopened.preferences.height),
            (900.0, 640.0)
        );
        // Maximizing keeps the size to restore to.
        let _ = ctx.run(input(egui::vec2(1920.0, 1000.0), true), |ctx| {
            reopened.remember(ctx)
        });
        assert!(reopened.preferences.maximized);
        assert_eq!(reopened.preferences.width, 900.0);
        let mut preview = LiteApp::with_context(&ctx, true);
        let _ = ctx.run(egui::RawInput::default(), |ctx| preview.remember(ctx));
        assert!(
            preview.preferences_folder.is_none() && preview.preferences_changed.is_none(),
            "A preview never reads or writes window state"
        );
        std::fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn one_row_per_board_shows_its_exact_target() {
        let board: Board = serde_json::from_value(json!({
            "name": "Arduino UNO", "platform": "atmelavr", "mcu": "atmega328p", "id": "uno"
        }))
        .unwrap();
        assert_eq!(board.detail(), "atmelavr / atmega328p / uno");
        let older: Board =
            serde_json::from_value(json!({"name": "X", "platform": "p", "mcu": "m"})).unwrap();
        assert_eq!(older.detail(), "p / m");
    }

    #[test]
    fn the_last_sketch_is_offered_in_the_opening_dialog() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.project_dialog = true;
        app.event(Event {
            event: "history".into(),
            data: json!({"projects": ["/sketches/Blink", "/sketches/Fade"], "boards": []}),
        });
        let sketches = || Event {
            event: "sketches".into(),
            data: json!({"open_elsewhere": ["/sketches/Blink"]}),
        };
        app.event(sketches());
        assert_eq!(
            app.project_input, "/sketches/Fade",
            "A sketch open in another window is not offered"
        );
        app.project_input.clear();
        app.event(sketches());
        assert!(app.project_input.is_empty(), "Offered once, never forced");
        assert_eq!(app.next_id, 0, "Offering it opens nothing");
        let mut typing = LiteApp::with_context(&ctx, true);
        typing.project_dialog = true;
        typing.project_input = "/typed".into();
        typing.recent_projects = vec!["/sketches/Fade".into()];
        typing.event(sketches());
        assert_eq!(typing.project_input, "/typed", "Typing is never replaced");
    }

    #[test]
    fn workspace_keeps_stop_visible_and_monitor_reachable_on_scaled_screens() {
        for scale in [1.0, 1.25, 1.5, 1.75, 2.0] {
            for physical in [
                egui::vec2(1024.0, 600.0),
                egui::vec2(1366.0, 768.0),
                egui::vec2(1920.0, 1080.0),
                egui::vec2(1080.0, 1920.0),
                egui::vec2(3840.0, 2160.0),
            ] {
                let ctx = egui::Context::default();
                let mut app = LiteApp::with_context(&ctx, true);
                let size = (physical - egui::vec2(32.0, 96.0)) / scale;
                ctx.set_pixels_per_point(scale);
                let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
                for busy in [false, true, false] {
                    app.busy = busy;
                    app.stop_enabled = busy;
                    for _ in 0..3 {
                        let _ = ctx.run(
                            egui::RawInput {
                                screen_rect: Some(screen),
                                ..Default::default()
                            },
                            |ctx| app.update_ui(ctx, None),
                        );
                    }
                    let (stop, enabled) = app.stop_geometry.expect("Stop stays present while idle");
                    assert!(
                        screen.contains_rect(stop),
                        "Stop leaves {size:?} at {scale}: {stop:?}"
                    );
                    assert_eq!(enabled, busy);
                    let (monitor, _) = app.monitor_geometry.expect("Monitor remains available");
                    assert!(
                        screen.expand(1.0).contains_rect(monitor),
                        "Monitor leaves {size:?} at {scale}: {monitor:?}"
                    );
                    assert!(
                        monitor.width() >= 200.0 && monitor.height() >= 30.0,
                        "No useful reading area at {size:?}: {monitor:?}"
                    );
                }
            }
        }
    }

    #[test]
    fn nothing_is_sent_between_ready_and_the_first_state() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.ready = false;
        app.startup_board = Some("Arduino UNO".into());
        app.startup_project = Some("fixture startup sketch".into());
        app.event(Event {
            event: "ready".into(),
            data: json!({"state_path": "fixture"}),
        });
        let frame = |app: &mut LiteApp| {
            let _ = ctx.run(egui::RawInput::default(), |ctx| app.update_ui(ctx, None));
        };
        frame(&mut app);
        assert!(
            !app.idle() && app.startup_project.is_some() && app.next_id == 0,
            "The worker's start-up work is not known yet"
        );
        let state = |busy| Event {
            event: "state".into(),
            data: json!({"busy": busy, "starting": busy, "stop": {"enabled": false}}),
        };
        app.event(state(true));
        frame(&mut app);
        assert!(app.startup_project.is_some());
        app.event(state(false));
        frame(&mut app);
        assert!(app.startup_project.is_none() && app.phase == "Ready");
    }

    #[test]
    fn startup_project_waits_for_busy_startup_and_dispatches_only_once() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.ready = false;
        app.startup_project = Some("fixture startup sketch".into());
        app.event(Event {
            event: "ready".into(),
            data: json!({"state_path": "fixture"}),
        });
        assert!(
            app.startup_project.is_some(),
            "Ready cannot discard a busy launch's sketch"
        );
        let frame = |app: &mut LiteApp| {
            let _ = ctx.run(egui::RawInput::default(), |ctx| app.update_ui(ctx, None));
        };
        frame(&mut app);
        assert!(app.startup_project.is_some());
        app.busy = false;
        app.resource_busy = true;
        frame(&mut app);
        assert!(app.startup_project.is_some());
        app.resource_busy = false;
        frame(&mut app);
        assert!(app.startup_project.is_none());
        assert_eq!(app.next_id, 1);
        frame(&mut app);
        assert_eq!(app.next_id, 1, "The startup sketch must not be replayed");
    }

    #[test]
    fn the_last_board_waits_for_startup_and_dispatches_only_once() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.busy = true;
        app.startup_board = Some("Arduino UNO".into());
        let frame = |app: &mut LiteApp| {
            let _ = ctx.run(egui::RawInput::default(), |ctx| app.update_ui(ctx, None));
        };
        frame(&mut app);
        assert!(app.startup_board.is_some(), "Startup work ends first");
        app.busy = false;
        frame(&mut app);
        assert!(app.startup_board.is_none());
        assert_eq!(app.next_id, 1);
        frame(&mut app);
        assert_eq!(app.next_id, 1, "The last board must not be replayed");
    }

    #[test]
    fn startup_does_not_discard_the_developer_gesture() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.offline_preview = false;
        app.ready = false;
        let start = Instant::now();
        for n in 0..5 {
            app.logo_gesture
                .click(start + Duration::from_millis(n * 100));
        }
        assert_eq!(app.take_logo_clicks(start + Duration::from_secs(2)), 0);
        app.ready = true;
        assert_eq!(app.take_logo_clicks(start + Duration::from_secs(3)), 5);
        assert_eq!(app.take_logo_clicks(start + Duration::from_secs(4)), 0);
    }

    #[test]
    fn port_mark_colors_follow_the_monitor_state() {
        let (green, _, steady) = port_status("connected", true);
        let (yellow, words, _) = port_status("reconnecting", true);
        let (red, idle, _) = port_status("disconnected", false);
        assert!(!steady);
        assert_eq!(port_status("connecting", false).0, yellow);
        assert_eq!(port_status("", true).0, red);
        assert!(green != yellow && yellow != red && green != red);
        assert_eq!(words, "Reconnecting over Wi-Fi...");
        assert_eq!(idle, "Not connected");
        // Blinking: green while an action runs, red for a DTR/RTS reset, yellow when reachable
        // with an issue. Steady: everything else.
        assert_eq!(
            port_status("busy", false),
            (green, "Busy with the current action", true)
        );
        assert_eq!(port_status("resetting", true).0, red);
        assert!(port_status("resetting", false).2);
        for issue in ["no_server", "no_answer"] {
            let (color, _, blink) = port_status(issue, true);
            assert!(color == yellow && blink, "{issue}");
        }
        for state in ["connected", "connecting", "reconnecting", "disconnected"] {
            assert!(!port_status(state, false).2, "{state} is steady");
        }

        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.port = "/dev/ttyUSB0".into();
        let now = Instant::now();
        let status = |app: &mut LiteApp, data: serde_json::Value| {
            app.event(Event {
                event: "serial:status".into(),
                data,
            });
        };
        status(&mut app, json!({"connected": true, "state": "connected"}));
        assert_eq!(app.port_light(now), "connected");
        app.busy = true;
        app.phase = "compiling".into();
        assert_eq!(app.port_light(now), "busy");
        app.phase = "reset".into();
        assert_eq!(app.port_light(now), "resetting");
        app.busy = false;
        app.event(Event {
            event: "port:reset".into(),
            data: json!({"port": "/dev/ttyUSB9"}),
        });
        assert_eq!(
            app.port_light(now),
            "connected",
            "another port's reset leaves this mark alone"
        );
        app.event(Event {
            event: "port:reset".into(),
            data: json!({"port": "/dev/ttyUSB0"}),
        });
        assert_eq!(app.port_light(Instant::now()), "resetting");
        assert_eq!(app.port_light(Instant::now() + RESET_BLINK), "connected");
        status(
            &mut app,
            json!({"connected": false, "state": "reconnecting", "online": true}),
        );
        assert_eq!(app.port_light(Instant::now() + RESET_BLINK), "no_server");
        status(
            &mut app,
            json!({"connected": false, "state": "reconnecting", "online": true, "issue": "no_answer"}),
        );
        assert_eq!(app.port_light(Instant::now() + RESET_BLINK), "no_answer");
        status(
            &mut app,
            json!({"connected": false, "state": "reconnecting"}),
        );
        assert_eq!(app.port_light(Instant::now() + RESET_BLINK), "reconnecting");
        status(
            &mut app,
            json!({"connected": false, "state": "disconnected"}),
        );
        assert_eq!(app.port_light(Instant::now() + RESET_BLINK), "disconnected");
    }

    #[test]
    fn one_click_on_the_logo_opens_about_even_while_starting() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.offline_preview = false;
        app.ready = false;
        let start = Instant::now();
        app.logo_gesture.click(start);
        assert_eq!(app.take_logo_clicks(start + Duration::from_millis(799)), 0);
        assert_eq!(app.take_logo_clicks(start + Duration::from_millis(800)), 1);
        assert_eq!(app.take_logo_clicks(start + Duration::from_secs(2)), 0);
    }

    fn fixture_boards(app: &mut LiteApp) {
        app.boards = [
            ("Arduino Uno [atmelavr:uno]", "atmelavr", "ATmega328P"),
            ("ESP32 Development Board with a deliberately long vendor and product name [espressif32:esp32dev]", "espressif32", "ESP32"),
            ("STM32 Nucleo [ststm32:nucleo_f401re]", "ststm32", "STM32F401RE"),
        ].map(|(name, platform, mcu)| Board { name: name.into(), platform: platform.into(), mcu: mcu.into(), ..Default::default() }).to_vec();
        app.board_total = app.boards.len();
        app.recent_boards = vec![app.boards[0].name.clone()];
    }

    #[test]
    fn current_board_is_visible_when_reopening_the_small_picker() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        fixture_boards(&mut app);
        app.board = app.boards[2].name.clone();
        app.open_board_picker();
        for _ in 0..5 {
            let _ = ctx.run(
                egui::RawInput {
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(360.0, 240.0),
                    )),
                    ..Default::default()
                },
                |ctx| app.board_picker(ctx),
            );
        }
        let viewport = app.board_viewport.unwrap();
        let (_, current) = app
            .board_rows
            .iter()
            .find(|(name, _)| name == &app.board)
            .unwrap();
        assert!(
            viewport.expand(1.0).contains_rect(*current),
            "Current board {current:?} should be visible in {viewport:?}"
        );
    }

    #[test]
    fn board_picker_keeps_rows_aligned_and_bounded_at_windows_scales() {
        for scale in [1.0, 1.25, 1.5, 1.75, 2.0] {
            for size in [egui::vec2(700.0, 560.0), egui::vec2(1140.0, 800.0)] {
                let ctx = egui::Context::default();
                let mut app = LiteApp::with_context(&ctx, true);
                ctx.set_pixels_per_point(scale);
                fixture_boards(&mut app);
                app.open_board_picker();
                let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size);
                for _ in 0..5 {
                    let _ = ctx.run(
                        egui::RawInput {
                            screen_rect: Some(screen),
                            ..Default::default()
                        },
                        |ctx| app.board_picker(ctx),
                    );
                }
                let window = app.board_geometry.unwrap();
                assert!(
                    screen.expand(1.0).contains_rect(window),
                    "Board picker exceeds {size:?} at {scale}: {window:?}"
                );
                let listed: Vec<_> = app.board_rows.iter().map(|(name, _)| name).collect();
                let boards: Vec<_> = app.boards.iter().map(|board| &board.name).collect();
                assert_eq!(
                    listed, boards,
                    "A recent board has no second place in this list"
                );
                let first = app.board_rows[0].1;
                for (_, row) in &app.board_rows {
                    assert!((row.height() - PICKER_ROW_HEIGHT).abs() < 0.1);
                    assert!((row.left() - first.left()).abs() < 0.1);
                    assert!(
                        (row.width() - first.width()).abs() < 0.1,
                        "Long names must not resize rows"
                    );
                    assert!(window.contains_rect(*row));
                }
                // Arrow navigation changes the candidate, never the configured target.
                let input = |key| egui::RawInput {
                    screen_rect: Some(screen),
                    events: vec![egui::Event::Key {
                        key,
                        physical_key: None,
                        pressed: true,
                        repeat: false,
                        modifiers: egui::Modifiers::NONE,
                    }],
                    ..Default::default()
                };
                let _ = ctx.run(input(egui::Key::ArrowDown), |ctx| app.board_picker(ctx));
                assert_eq!(app.board_candidate, app.boards[0].name);
                assert!(app.board.is_empty());
                assert!(app.board_dialog);
                let _ = ctx.run(input(egui::Key::Escape), |ctx| app.board_picker(ctx));
                assert!(!app.board_dialog);
                assert!(app.board.is_empty());
            }
        }
    }

    #[test]
    fn logo_widget_keeps_clicks_batched_by_a_slow_native_frame() {
        let ctx = egui::Context::default();
        configure(&ctx);
        let start = Instant::now();
        let mut gesture = LogoGesture::default();
        let mut rect = egui::Rect::NOTHING;
        let _ = ctx.run(egui::RawInput::default(), |ctx| {
            egui::CentralPanel::default().show(ctx, |ui| {
                rect = logo_button(ui, &mut gesture, start).rect;
            });
        });
        let pos = rect.center();
        let mut events = vec![egui::Event::PointerMoved(pos)];
        for _ in 0..5 {
            for pressed in [true, false] {
                events.push(egui::Event::PointerButton {
                    pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                });
            }
        }
        let _ = ctx.run(
            egui::RawInput {
                events,
                ..Default::default()
            },
            |ctx| {
                egui::CentralPanel::default().show(ctx, |ui| {
                    logo_button(ui, &mut gesture, start + Duration::from_millis(500));
                });
                if ctx.current_pass_index() == 0 {
                    ctx.request_discard("fixture layout retry");
                }
            },
        );
        assert_eq!(
            gesture.count, 5,
            "Native pointer releases must not collapse into one rendered click"
        );
    }

    #[test]
    fn logo_widget_counts_real_pointer_releases_including_double_clicks() {
        let ctx = egui::Context::default();
        configure(&ctx);
        let start = Instant::now();
        let mut gesture = LogoGesture::default();
        let mut rect = egui::Rect::NOTHING;
        for frame in 0..11 {
            let pos = rect.center();
            let events = if frame == 0 {
                vec![]
            } else {
                vec![
                    egui::Event::PointerMoved(pos),
                    egui::Event::PointerButton {
                        pos,
                        button: egui::PointerButton::Primary,
                        pressed: frame % 2 == 1,
                        modifiers: egui::Modifiers::NONE,
                    },
                ]
            };
            let now = start + Duration::from_millis(frame * 50);
            let _ = ctx.run(
                egui::RawInput {
                    time: Some(frame as f64 * 0.05),
                    screen_rect: Some(egui::Rect::from_min_size(
                        egui::Pos2::ZERO,
                        egui::vec2(700.0, 560.0),
                    )),
                    events,
                    ..Default::default()
                },
                |ctx| {
                    egui::CentralPanel::default().show(ctx, |ui| {
                        rect = logo_button(ui, &mut gesture, now).rect;
                    });
                },
            );
        }
        assert_eq!(gesture.count, 5);
        assert_eq!(gesture.take_clicks(start + Duration::from_millis(1301)), 5);
    }

    fn contrast(a: Color32, b: Color32) -> f32 {
        fn light(color: Color32) -> f32 {
            let c = color.to_array().map(|c| {
                let c = c as f32 / 255.0;
                if c <= 0.04045 {
                    c / 12.92
                } else {
                    ((c + 0.055) / 1.055).powf(2.4)
                }
            });
            0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        }
        let (a, b) = (light(a), light(b));
        (a.max(b) + 0.05) / (a.min(b) + 0.05)
    }

    #[test]
    fn controls_share_one_readable_material_in_both_modes() {
        for dark in [false, true] {
            let ctx = egui::Context::default();
            configure(&ctx);
            apply_theme(&ctx, dark);
            let palette = Palette::new(dark);
            let visuals = ctx.style().visuals.clone();
            // Every field, menu and combo uses the same surface and outline;
            // only hover/selection add the single highlight color.
            for state in [&visuals.widgets.inactive, &visuals.widgets.active] {
                assert_eq!(state.bg_stroke, Stroke::new(2.0_f32, palette.border));
            }
            assert_eq!(visuals.widgets.inactive.weak_bg_fill, palette.surface);
            assert_eq!(visuals.widgets.hovered.weak_bg_fill, palette.highlight);
            assert_eq!(
                visuals.widgets.hovered.bg_stroke, visuals.widgets.inactive.bg_stroke,
                "Hover must not change a field's box"
            );
            for background in [
                palette.paper,
                palette.surface,
                palette.highlight,
                visuals.selection.bg_fill,
            ] {
                assert!(contrast(palette.ink, background) >= 4.5);
            }
            assert!(contrast(palette.muted, palette.surface) >= 4.5);
            for tone in [Tone::Primary, Tone::Secondary, Tone::Danger] {
                let (fill, ink, _) = palette.tone(tone);
                assert!(contrast(ink, fill) >= 4.5, "Button ink must stay readable");
            }
            let mut rect = egui::Rect::NOTHING;
            let mut opened = false;
            for frame in 0..4 {
                let pos = rect.center();
                let events = if frame == 1 || frame == 2 {
                    vec![
                        egui::Event::PointerMoved(pos),
                        egui::Event::PointerButton {
                            pos,
                            button: egui::PointerButton::Primary,
                            pressed: frame == 1,
                            modifiers: egui::Modifiers::NONE,
                        },
                    ]
                } else {
                    vec![]
                };
                let _ = ctx.run(
                    egui::RawInput {
                        screen_rect: Some(egui::Rect::from_min_size(
                            egui::Pos2::ZERO,
                            egui::vec2(500.0, 400.0),
                        )),
                        events,
                        ..Default::default()
                    },
                    |ctx| {
                        egui::CentralPanel::default().show(ctx, |ui| {
                            let response = egui::ComboBox::from_id_salt("fixture-port")
                                .selected_text("Select port")
                                .show_ui(ui, |ui| {
                                    opened = true;
                                    assert_eq!(ui.visuals().override_text_color, Some(palette.ink));
                                    assert!(contrast(palette.ink, ui.visuals().window_fill) >= 4.5);
                                    ui.label("Fixture port");
                                });
                            rect = response.response.rect;
                        });
                    },
                );
            }
            assert!(opened, "The actual connection dropdown must open");
        }
    }

    #[test]
    fn the_port_list_fits_every_port_without_scrolling() {
        let ctx = egui::Context::default();
        let _ = ctx.run(egui::RawInput::default(), |ctx| {
            egui::CentralPanel::default().show(ctx, |ui| {
                let spacing = ui.spacing();
                let row = spacing.interact_size.y + spacing.item_spacing.y;
                assert_eq!(port_list_height(ui, 2), 200.0);
                for ports in [8, 14, 30] {
                    assert!(port_list_height(ui, ports) >= (ports + 1) as f32 * row);
                }
                assert!(port_list_height(ui, 14) > port_list_height(ui, 8));
            });
        });
    }

    #[test]
    fn developer_gesture_requires_exactly_five_releases_then_a_pause() {
        let start = Instant::now();
        for count in [1, 4, 5, 6] {
            let mut gesture = LogoGesture::default();
            for n in 0..count {
                gesture.click(start + Duration::from_millis(n as u64 * 100));
            }
            assert_eq!(
                gesture.take_clicks(start + Duration::from_millis((count as u64 - 1) * 100 + 799)),
                0
            );
            assert_eq!(
                gesture.take_clicks(start + Duration::from_millis((count as u64 - 1) * 100 + 800)),
                count
            );
            assert_eq!(gesture.take_clicks(start + Duration::from_secs(3)), 0);
        }
        let mut gesture = LogoGesture::default();
        for n in 0..5 {
            gesture.click(start + Duration::from_millis(n * 900));
        }
        assert_ne!(gesture.take_clicks(start + Duration::from_secs(6)), 5);
    }

    #[test]
    fn progress_updates_one_owned_row_and_keeps_diagnostics() {
        let mut log = Log::default();
        log.push_progress("Writing 0%", "info", true, Some("1:writing"));
        log.push("Diagnostic retained", "warning", true);
        log.push_progress(
            "Writing 100% / 1702 bytes written",
            "success",
            true,
            Some("1:writing"),
        );
        assert_eq!(log.lines.len(), 2);
        assert!(log.lines[0].text.contains("1702 bytes"));
        assert!(log.lines[0].tone == LogTone::Success);
        assert_eq!(log.lines[1].text, "Diagnostic retained");
        log.push_progress("Writing 0%", "info", true, Some("2:writing"));
        assert_eq!(
            log.lines.len(),
            3,
            "A new upload must have its own progress history"
        );
        log.push("", "info", true);
        assert_eq!(log.lines.back().unwrap().text, "");
    }

    #[test]
    fn hard_reset_leaves_only_the_connected_boot_row() {
        // The worker keys each boot row by its pattern; the waiting row is a live row.
        let key = Some("1:pattern:boot");
        let mut log = Log::default();
        log.push_progress(
            "  Boot connection [ ▱▰▰▱ ] | Hold BOOT.",
            "orange",
            true,
            key,
        );
        log.push_progress(
            "  Boot connection [ ▱▱▰▰ ] | Hold BOOT..",
            "orange",
            true,
            key,
        );
        log.push_progress(
            "  Boot connection [ ▰▰▰▰ ] | Connected — release BOOT",
            "success",
            true,
            key,
        );
        assert_eq!(log.lines.len(), 1);
        assert!(log.lines[0].text.ends_with("Connected — release BOOT"));
        assert!(log.lines[0].tone == LogTone::Success);
    }

    #[test]
    fn an_action_locks_the_project_selector_and_cloud() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.ready = true;
        app.starting = false;
        assert!(!app.action_running());
        for (busy, pending, resource_busy) in [
            (true, false, false),
            (false, true, false),
            (false, false, true),
        ] {
            app.busy = busy;
            app.pending = pending;
            app.resource_busy = resource_busy;
            assert!(app.action_running());
        }
        app.busy = false;
        app.pending = false;
        app.resource_busy = false;
        assert!(!app.action_running());
        // Lite's own start is no action: a sketch chosen then still opens once it can.
        app.ready = false;
        assert!(!app.action_running());
    }

    #[test]
    fn theme_switch_preserves_logs_and_monospaced_table_alignment() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        assert!(
            !ctx.style().visuals.dark_mode,
            "Light must be the launch default"
        );
        app.build_log.push("Saved output", "success", true);
        for dark in [false, true, false] {
            apply_theme(&ctx, dark);
            assert_eq!(ctx.style().visuals.dark_mode, dark);
            let _ = ctx.run(egui::RawInput::default(), |ctx| {
                let rows = [
                    format!("╔{}╗", "═".repeat(69)),
                    format!(
                        "║ {:<67} ║",
                        "Restart : DTR/RTS pulse; Serial Monitor attached at 115200 baud"
                    ),
                ];
                let widths: Vec<_> = rows
                    .iter()
                    .map(|row| {
                        ctx.fonts_mut(|fonts| {
                            fonts
                                .layout_no_wrap(row.clone(), FontId::monospace(13.0), INK)
                                .size()
                                .x
                        })
                    })
                    .collect();
                assert!(
                    (widths[0] - widths[1]).abs() < 1.0,
                    "Box borders and ASCII fields must share the same column grid"
                );
            });
            assert!(app.build_log.text().contains("Saved output"));
            let palette = Palette::new(dark);
            for tone in [
                LogTone::Info,
                LogTone::Error,
                LogTone::Warning,
                LogTone::Success,
                LogTone::Dim,
            ] {
                assert!(
                    contrast(palette.log_color(tone), palette.terminal) >= 4.5,
                    "Log colors must remain readable in either theme"
                );
            }
        }
    }

    #[test]
    fn actions_follow_board_port_and_operation_readiness() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        assert!(app.action_problem(false).is_some());
        app.source = "/fixture/Sketch".into();
        assert!(app.action_problem(false).is_some());
        app.board = "fixture-board".into();
        assert!(app.action_problem(false).is_some());
        app.framework = "arduino".into();
        assert_eq!(app.action_problem(false), None);
        assert!(app.action_problem(true).is_some());
        app.port = "fixture-port".into();
        assert!(app.action_problem(true).is_some());
        app.ports.push(Port {
            device: app.port.clone(),
            ..Default::default()
        });
        assert_eq!(app.action_problem(true), None);
        for flag in 0..3 {
            app.pending = flag == 0;
            app.busy = flag == 1;
            app.resource_busy = flag == 2;
            assert!(app.action_problem(false).is_some());
            assert!(app.action_problem(true).is_some());
        }
        app.resource_busy = false;
        app.resources_open = true;
        assert_eq!(
            app.action_problem(false),
            Some("Close Resources to compile or upload")
        );
        assert!(app.action_problem(true).is_some());
        app.resources_open = false;
        app.ports.clear();
        assert!(app.action_problem(true).is_some());
        assert_eq!(app.action_problem(false), None);
    }

    #[test]
    fn the_monitor_shows_one_log_channel_at_a_time() {
        assert_eq!(
            log_messages("<LOGS#Setup>Wi-Fi up<LOGS#Setup>"),
            [(Some(("Setup", false)), "Wi-Fi up")]
        );
        assert_eq!(
            log_messages("<LOGS#Setup> line start only"),
            [(Some(("Setup", false)), "line start only")]
        );
        assert_eq!(
            log_messages("T=<LOGS@115200#Sensors>24<LOGS#Sensors> ok<LOGS#A>x<LOGS#B>y"),
            [
                (None, "T="),
                (Some(("Sensors", false)), "24"),
                (None, " ok"),
                (Some(("A", false)), "x"),
                (Some(("B", false)), "y")
            ]
        );
        assert_eq!(
            log_messages("<LOGS@9600#!Status!>low<LOGS#Status> ok"),
            [(Some(("Status", true)), "low"), (None, " ok")],
            "A global log's tag, closed by its name"
        );
        assert_eq!(log_messages("<LOGS#A><LOGS#A>"), [(None, "")]);
        for plain in [
            "<b>bold</b>",
            "<LOGS@#Setup> x",
            "<LOGS@12345678#Setup> x",
            "<LOGS#two words> x",
            "<LOGS#NameLongerThanTwentyFour5> x",
            "<LOGS#> x",
            "LOGS#Setup> x",
            "<LOGS#!Setup> x",
            "<LOGS#Setup!> x",
            "<LOGS#!!> x",
        ] {
            assert_eq!(log_messages(plain), [(None, plain)], "{plain}");
        }

        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.ready = true;
        app.event(Event {
            event: "project".into(),
            data: json!({"path": "/fixture/Sketch", "files": ["Sketch.ino"],
                         "channels": ["Setup", "Sensors"]}),
        });
        app.event(Event {
            event: "ports".into(),
            data: json!([{"device": "/dev/ttyUSB0"},
                         {"device": "192.168.1.50", "description": "ESP32 (Wi-Fi OTA)", "network": true}]),
        });
        let select = |app: &mut LiteApp, port: &str| {
            app.event(Event {
                event: "state".into(),
                data: json!({"port": port, "baud": 115200, "board": "fixture-esp32",
                             "platform": "espressif32", "framework": "arduino"}),
            })
        };
        select(&mut app, "192.168.1.50");
        let serial = |app: &mut LiteApp, text: &str, device: bool| {
            app.event(Event {
                event: "serial:log".into(),
                data: json!({"text": text, "newline": !device, "stream": device}),
            })
        };
        serial(&mut app, "boot\n<LOGS#Se", true);
        serial(
            &mut app,
            "tup>Wi-Fi up<LOGS#Setup>\r\n<LOGS@9600#Sensors>T=24.1<LOGS#Sensors>\r\n\
             <LOGS#Motor>on<LOGS#Motor>\r\n<LOGS#!Status!>Battery low<LOGS#!Status!>\r\n\
             <LOGS#Sensors>T=2",
            true,
        );
        serial(&mut app, "Disconnected", false);
        assert_eq!(
            app.log_channels(),
            ["Setup", "Sensors", "Motor", "Status"],
            "The sketch's logs, then those first seen live"
        );
        assert_eq!(
            app.serial_log.text(),
            "boot\n[Setup] Wi-Fi up\n[Sensors] T=24.1\n[Motor] on\n[Status] Battery low\n\
             [Sensors] T=2\nDisconnected\n"
        );
        app.serial_tab = true;
        app.log_channel = "Sensors".into();
        assert_eq!(app.channel_filter().as_deref(), Some("Sensors"));
        assert_eq!(
            app.serial_log.channel_text("Sensors"),
            "T=24.1\n[Status] Battery low\nT=2\nDisconnected",
            "A log shows its own lines without their name, a global log's with it, and the app's"
        );
        assert_eq!(
            app.serial_log.channel_text("Status"),
            "Battery low\nDisconnected"
        );
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(900.0, 640.0));
        let frame = |app: &mut LiteApp| {
            for _ in 0..2 {
                let _ = ctx.run(
                    egui::RawInput {
                        screen_rect: Some(screen),
                        ..Default::default()
                    },
                    |ctx| app.update_ui(ctx, None),
                );
            }
        };
        frame(&mut app);
        assert_eq!(app.monitor_rows.len(), 4);
        select(&mut app, "/dev/ttyUSB0");
        assert_eq!(
            app.channel_filter().as_deref(),
            Some("Sensors"),
            "USB lists the logs too"
        );
        app.log_channel.clear();
        assert_eq!(
            app.channel_filter(),
            None,
            "ALL shows every line with its log's name"
        );
        frame(&mut app);
        assert_eq!(app.monitor_rows.len(), 7);
        serial(&mut app, "<LOGS#Motor>half", true);
        assert_eq!(
            app.serial_log.partial_view(None).as_deref(),
            Some("[Motor] half")
        );
        assert_eq!(
            app.serial_log.partial_view(Some("Motor")).as_deref(),
            Some("half")
        );
        assert_eq!(app.serial_log.partial_view(Some("Setup")), None);
        serial(&mut app, "<LOGS#!Status!>low", true);
        assert_eq!(
            app.serial_log.partial_view(Some("Setup")).as_deref(),
            Some("[Status] low"),
            "An unfinished global message shows in every log"
        );

        app.logs_guide = true;
        frame(&mut app);
        assert!(app.logs_guide, "The logs guide stays open until closed");
        let _ = ctx.run(
            egui::RawInput {
                screen_rect: Some(screen),
                events: vec![egui::Event::Key {
                    key: egui::Key::Escape,
                    physical_key: None,
                    pressed: true,
                    repeat: false,
                    modifiers: Default::default(),
                }],
                ..Default::default()
            },
            |ctx| app.update_ui(ctx, None),
        );
        assert!(!app.logs_guide, "Escape closes the logs guide");
        app.event(Event {
            event: "project".into(),
            data: json!({"path": "/fixture/Other", "files": ["Other.ino"]}),
        });
        assert!(app.log_channel.is_empty() && app.sketch_channels.is_empty());
    }

    #[test]
    fn a_wifi_board_takes_esp_uploads_monitors_without_baud_and_gets_its_answers() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.ready = true;
        app.source = "/fixture/Sketch".into();
        app.event(Event {
            event: "ports".into(),
            data: json!([{"device": "/dev/ttyUSB0"},
                         {"device": "192.168.1.50", "description": "ESP32 (Wi-Fi OTA)", "network": true}]),
        });
        let select = |app: &mut LiteApp, port: &str| {
            app.event(Event {
                event: "state".into(),
                data: json!({"port": port, "baud": 115200, "board": "fixture-esp32",
                             "platform": "espressif32", "framework": "arduino"}),
            })
        };
        select(&mut app, "192.168.1.50");
        assert!(app.network_port());
        assert_eq!(app.action_problem(true), None);
        app.platform = "atmelavr".into();
        assert_eq!(
            app.action_problem(true),
            Some("Wi-Fi uploads work with ESP32 and ESP8266 Arduino sketches")
        );
        app.platform = "espressif32".into();
        let status = |app: &mut LiteApp, state: &str| {
            app.event(Event {
                event: "serial:status".into(),
                data: json!({"connected": state == "connected", "state": state}),
            })
        };
        status(&mut app, "reconnecting");
        assert!(
            app.monitor_active(),
            "Disconnect stops a monitor still trying"
        );
        status(&mut app, "disconnected");
        assert!(!app.monitor_active());
        select(&mut app, "/dev/ttyUSB0");
        assert!(!app.network_port());

        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(900.0, 640.0));
        let frame = |app: &mut LiteApp, events: Vec<egui::Event>| {
            let _ = ctx.run(
                egui::RawInput {
                    screen_rect: Some(screen),
                    events,
                    ..Default::default()
                },
                |ctx| app.update_ui(ctx, None),
            );
        };
        app.event(Event {
            event: "question".into(),
            data: json!({"id": 7, "kind": "password", "title": "OTA password for garage", "failed": true}),
        });
        for _ in 0..3 {
            frame(&mut app, Vec::new());
        }
        assert!(!ctx.memory(|m| m.allows_interaction(egui::LayerId::background())));
        frame(&mut app, vec![egui::Event::Text("ota-secret".into())]);
        assert_eq!(
            app.question_password, "ota-secret",
            "Typing starts in the password field"
        );
        let sent = app.next_id;
        let enter = egui::Event::Key {
            key: egui::Key::Enter,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers: Default::default(),
        };
        frame(&mut app, vec![enter]);
        assert!(app.question.is_none() && app.question_password.is_empty());
        assert_eq!(
            app.next_id,
            sent + 1,
            "The answer goes to the waiting upload"
        );
        app.event(Event {
            event: "question".into(),
            data: json!({"id": 8, "kind": "confirm", "title": "Check your sketch", "message": "Upload anyway?"}),
        });
        frame(&mut app, Vec::new());
        app.event(Event {
            event: "operation:phase".into(),
            data: json!({"is_busy": false, "phase": "idle"}),
        });
        frame(&mut app, Vec::new());
        assert!(
            app.question.is_none(),
            "A stopped upload waits for no answer"
        );
        assert_eq!(app.next_id, sent + 1);
        app.compact_controls = true;
        for (port, shown) in [("192.168.1.50", false), ("/dev/ttyUSB0", true)] {
            select(&mut app, port);
            app.speed_geometry = None;
            frame(&mut app, Vec::new());
            assert_eq!(
                app.speed_geometry.is_some(),
                shown,
                "Upload speed on {port}"
            );
        }
    }

    #[test]
    fn a_restored_board_enables_compile_from_the_worker_state_alone() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.source = "/fixture/Sketch".into();
        // No "target" event: the board came back from this window or the sketch.
        app.event(Event {
            event: "state".into(),
            data: json!({"board": "ESP32 Dev Module", "platform": "espressif32",
                         "framework": "arduino", "stop": {"enabled": false}}),
        });
        assert_eq!(
            (app.platform.as_str(), app.framework.as_str()),
            ("espressif32", "arduino")
        );
        assert_eq!(app.action_problem(false), None);
        app.event(Event {
            event: "state".into(),
            data: json!({"board": "", "stop": {"enabled": false}}),
        });
        assert!(app.framework.is_empty() && app.action_problem(false).is_some());
    }

    #[test]
    fn a_sketch_chosen_while_lite_loads_opens_when_it_is_ready() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.ready = false;
        app.phase = STARTING_TOOLS.into();
        app.project_dialog = true;
        let frame = |app: &mut LiteApp| {
            let _ = ctx.run(egui::RawInput::default(), |ctx| app.update_ui(ctx, None));
        };
        frame(&mut app);
        assert!(
            app.starting_up(),
            "the loading banner and picker spinner show"
        );
        app.open_project("/fixture/Chosen while loading".into());
        assert_eq!(
            app.startup_project.as_deref(),
            Some("/fixture/Chosen while loading")
        );
        assert_eq!(app.next_id, 0, "nothing is sent before the worker is ready");
        app.event(Event {
            event: "ready".into(),
            data: json!({"state_path": "fixture"}),
        });
        app.event(Event {
            event: "state".into(),
            data: json!({"busy": true, "starting": true, "stop": {"enabled": false}}),
        });
        frame(&mut app);
        assert!(app.starting_up() && app.startup_project.is_some());
        app.event(Event {
            event: "state".into(),
            data: json!({"busy": false, "starting": false, "stop": {"enabled": false}}),
        });
        // ready sends "boards" and "history" (ids 0, 1); then the queued sketch, once.
        let before = app.next_id;
        frame(&mut app);
        assert!(!app.starting_up() && app.startup_project.is_none());
        assert_eq!(app.next_id, before + 1);
        frame(&mut app);
        assert_eq!(app.next_id, before + 1);
        // A failed start is not loading, and a click then opens nothing.
        app.event(Event {
            event: "fatal".into(),
            data: json!({"message": "fixture failure"}),
        });
        assert!(!app.starting_up());
        app.open_project("/fixture/Another".into());
        assert!(app.startup_project.is_none());
    }

    #[test]
    fn micropython_rows_carry_their_firmware_id_and_setup_heads_each_board_log() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.event(Event {
            event: "boards".into(),
            data: json!({"query": "", "total": 1, "items": [
                {"name": "ESP32-S3", "platform": "espressif32", "mcu": "esp32s3", "tag": "ESP32_GENERIC_S3"}]}),
        });
        assert_eq!(app.boards[0].tag, "ESP32_GENERIC_S3");
        // Opening a MicroPython sketch drops the PlatformIO results the picker held.
        app.event(Event {
            event: "project".into(),
            data: json!({"path": "/fixture/PythonSketch", "language": "micropython", "files": ["main.py"]}),
        });
        assert!(app.boards.is_empty() && app.board_loading);
        app.event(Event {
            event: "firmware".into(),
            data: json!({"name": "ESP32-S3", "tag": "ESP32_GENERIC_S3", "step": "Board 3 of 10",
                         "detail": "MicroPython 1.29.0", "percent": 42}),
        });
        assert_eq!(
            app.firmware.as_ref().and_then(|board| board.percent),
            Some(42)
        );
        for step in 0..40 {
            app.build_log
                .push(&format!("[{step}/40] Building C object"), "dim", true);
        }
        let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(778.0, 500.0));
        for _ in 0..3 {
            let _ = ctx.run(
                egui::RawInput {
                    screen_rect: Some(screen),
                    ..Default::default()
                },
                |ctx| {
                    egui::CentralPanel::default().show(ctx, |ui| app.monitor(ui));
                },
            );
        }
        // The header stays a few lines high, so the board's log remains readable below it.
        assert!(
            app.monitor_rows.len() >= 8,
            "{} log rows visible",
            app.monitor_rows.len()
        );
        app.event(Event {
            event: "firmware".into(),
            data: Value::Null,
        });
        assert!(app.firmware.is_none());
    }

    #[test]
    fn micropython_requires_a_compatible_worker_target() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.event(Event {
            event: "project".into(),
            data: json!({"path": "/fixture/PythonSketch", "language": "micropython", "files": ["main.py"]}),
        });
        assert_eq!(app.action_problem(false), Some("Choose a board first"));
        assert_eq!(app.action_problem(true), Some("Choose a board first"));
        app.micropython.idf_ready = true;
        app.board = "Arduino Uno".into();
        assert_eq!(
            app.action_problem(false),
            Some("Choose a MicroPython board")
        );
        assert_eq!(app.action_problem(true), Some("Choose a MicroPython board"));
        app.event(Event {
            event: "state".into(),
            data: json!({"board": "ESP32 / WROOM", "fixed_upload_speed": 115200,
                         "micropython": {"idf_version": "v5.5.2", "idf_ready": true,
                                         "compile_board": true, "upload_board": true, "firmware_board": "ESP32_GENERIC"}}),
        });
        assert_eq!(app.fixed_speed, Some(115200));
        assert!(app.micropython.idf_ready);
        assert_eq!(app.micropython.firmware_board, "ESP32_GENERIC");
        assert_eq!(app.action_problem(false), None);
        assert!(app.action_problem(true).is_some());
        app.port = "fixture-port".into();
        app.ports.push(Port {
            device: app.port.clone(),
            ..Default::default()
        });
        assert_eq!(app.action_problem(true), None);
        app.ports.clear();
        assert!(app.action_problem(true).is_some());
    }

    #[test]
    fn late_search_results_cannot_replace_the_current_query() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.open_board_picker();
        app.board_query = "uno".into();
        app.board_loading = true;
        app.event(Event {
            event: "boards".into(),
            data: json!({"query": "esp", "items": [{"name": "Wrong board"}], "total": 1}),
        });
        assert!(app.boards.is_empty());
        assert!(app.board_loading);
        app.event(Event {
            event: "boards".into(),
            data: json!({"query": "uno", "items": [{"name": "Exact board"}], "total": 1}),
        });
        assert_eq!(app.boards[0].name, "Exact board");
        assert_eq!(app.board_candidate, "Exact board");
        assert!(app.board.is_empty());
        assert!(!app.board_loading);
    }

    #[test]
    fn returning_to_the_last_board_query_sends_it_again() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.offline_preview = false; // No bridge for this fixture.
        app.open_board_picker();
        app.board_query = "uno".into();
        app.board_sent = Some("uno".into());
        let frame = |app: &mut LiteApp, events| {
            let _ = ctx.run(
                egui::RawInput {
                    events,
                    ..Default::default()
                },
                |ctx| app.update_ui(ctx, None),
            );
        };
        for _ in 0..3 {
            frame(&mut app, vec![]);
        }
        for query in ["mega", "uno"] {
            frame(
                &mut app,
                vec![
                    egui::Event::Key {
                        key: egui::Key::A,
                        physical_key: None,
                        pressed: true,
                        repeat: false,
                        modifiers: egui::Modifiers::COMMAND,
                    },
                    egui::Event::Text(query.into()),
                ],
            );
            assert_eq!(app.board_query, query);
            assert!(app.board_sent.is_none());
        }
        app.board_query_at = Instant::now() - Duration::from_millis(200);
        frame(&mut app, vec![]);
        assert_eq!(app.board_sent.as_deref(), Some("uno"));
    }

    #[test]
    fn streaming_monitors_keep_fixed_viewports_and_row_heights() {
        for scale in [1.0, 1.5, 2.0] {
            for width in [350.0, 778.0] {
                let ctx = egui::Context::default();
                ctx.set_pixels_per_point(scale);
                let mut app = LiteApp::with_context(&ctx, true);
                let mut baseline = None;
                let mut content_widths = [0.0_f32; 2];
                // Apply the pending DPI/font change before measuring stream
                // frames, as the native host does before its first layout.
                let _ = ctx.run(egui::RawInput::default(), |_| {});
                for frame in 0..90 {
                    app.serial_tab = frame % 2 == 1;
                    let index = usize::from(app.serial_tab);
                    let log = if app.serial_tab {
                        &mut app.serial_log
                    } else {
                        &mut app.build_log
                    };
                    match frame % 6 {
                        0 => log.push(&"long output ".repeat(90), "info", true),
                        1 => log.push("partial", "info", false),
                        2 => log.push("\tmore\nshort\n", "success", false),
                        3 => log.push("Unicode: 温度 24°C\n", "info", false),
                        _ => log.push("short\n", "info", false),
                    }
                    let _ = ctx.run(
                        egui::RawInput {
                            screen_rect: Some(egui::Rect::from_min_size(
                                egui::Pos2::ZERO,
                                egui::vec2(width, 700.0),
                            )),
                            ..Default::default()
                        },
                        |ctx| {
                            egui::CentralPanel::default().show(ctx, |ui| {
                                app.monitor(ui);
                            });
                        },
                    );
                    let (viewport, content) = app.monitor_geometry.unwrap();
                    // Only the options row sits under the output, at the pane's bottom.
                    let options = app.options_geometry.unwrap();
                    assert!(
                        options.bottom() > 670.0
                            && viewport.bottom() > 658.0 - options.height() - 8.0,
                        "Monitor left an unused footer below its viewport: {viewport:?} over {options:?}"
                    );
                    assert!(
                        app.monitor_offset.x.abs() < 0.1,
                        "Streaming output moved the horizontal scroll position"
                    );
                    if let Some(expected) = baseline {
                        assert_eq!(
                            viewport, expected,
                            "Monitor moved at scale {scale}, width {width}, frame {frame}"
                        );
                    } else {
                        baseline = Some(viewport);
                    }
                    assert!(
                        content.x >= content_widths[index],
                        "Streaming output shrank its horizontal extent"
                    );
                    content_widths[index] = content.x;
                    for (row, origin) in app.monitor_rows.iter().zip(&app.monitor_text_origins) {
                        assert!(
                            (origin - row.left()).abs() < 0.1,
                            "Partial text moved away from the left edge"
                        );
                    }
                    for rows in app.monitor_rows.windows(2) {
                        assert!(
                            (rows[0].height() - rows[1].height()).abs() < 0.1,
                            "Virtual rows changed height"
                        );
                        assert!(
                            (rows[1].top() - rows[0].bottom()).abs() < 0.1,
                            "Virtual rows overlap or change spacing"
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn only_a_reported_upload_success_opens_the_serial_monitor_when_chosen() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        let finish = |app: &mut LiteApp, data: serde_json::Value| {
            app.serial_tab = false;
            app.event(Event {
                event: "operation:phase".into(),
                data,
            });
            app.serial_tab
        };
        // A build that fails inside Upload ends with no success report at all.
        assert!(!finish(
            &mut app,
            json!({"is_busy": false, "phase": "idle"})
        ));
        assert!(!finish(
            &mut app,
            json!({"is_busy": false, "phase": "idle", "op": "upload", "success": false})
        ));
        assert!(!finish(
            &mut app,
            json!({"is_busy": false, "phase": "idle", "op": "clean", "success": true})
        ));
        assert!(finish(
            &mut app,
            json!({"is_busy": false, "phase": "idle", "op": "upload", "success": true})
        ));
        assert!(finish(
            &mut app,
            json!({"is_busy": false, "phase": "idle", "op": "flash", "success": true})
        ));
        app.serial_on_success = false;
        assert!(!finish(
            &mut app,
            json!({"is_busy": false, "phase": "idle", "op": "upload", "success": true})
        ));
    }

    #[test]
    fn compile_and_upload_bring_the_build_monitor_forward() {
        let ctx = egui::Context::default();
        for cmd in ["compile", "upload"] {
            let mut app = LiteApp::with_context(&ctx, true);
            app.serial_tab = true;
            app.compact_controls = true;
            app.action(cmd);
            assert!(!app.serial_tab && !app.compact_controls, "{cmd}");
        }
        let mut app = LiteApp::with_context(&ctx, true);
        app.serial_tab = true;
        app.action("clean");
        assert!(
            app.serial_tab,
            "other actions leave the chosen monitor alone"
        );
    }

    #[test]
    fn serial_addresses_are_underlined_in_the_link_color() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.serial_tab = true;
        app.serial_log.push("IP address: 192.168.4.1", "", true);
        let links = crate::links::find(&app.serial_log.lines[0].text);
        assert_eq!(links.len(), 1);
        assert_eq!(links[0].url, "http://192.168.4.1");
        let _ = ctx.run(Default::default(), |ctx| {
            egui::CentralPanel::default().show(ctx, |ui| app.monitor(ui));
        });
        assert!(app.error.is_empty());
        assert_eq!(job_byte("aé1", 2), 3);
    }

    #[test]
    fn monitor_options_sit_at_the_bottom_left_under_the_output() {
        for scale in [1.0, 1.5, 2.0] {
            for size in [
                egui::vec2(720.0, 600.0), // At 200%, the narrowest window Lite allows.
                egui::vec2(1000.0, 700.0),
                egui::vec2(1920.0, 1000.0),
            ] {
                for serial in [false, true] {
                    let ctx = egui::Context::default();
                    let mut app = LiteApp::with_context(&ctx, true);
                    ctx.set_pixels_per_point(scale);
                    app.serial_tab = serial;
                    let screen = egui::Rect::from_min_size(egui::Pos2::ZERO, size / scale);
                    for _ in 0..4 {
                        let _ = ctx.run(
                            egui::RawInput {
                                screen_rect: Some(screen),
                                ..Default::default()
                            },
                            |ctx| {
                                egui::CentralPanel::default().show(ctx, |ui| app.monitor(ui));
                            },
                        );
                    }
                    let frame = app.monitor_frame.unwrap();
                    let options = app.options_geometry.expect("The monitor shows its options");
                    assert!(
                        options.top() >= frame.bottom() - 0.5
                            && (options.left() - frame.left()).abs() <= 1.0
                            && options.bottom() <= screen.bottom() + 0.5,
                        "Options leave the bottom-left at {size:?}/{scale}/{serial}: {options:?} under {frame:?}"
                    );
                }
            }
        }
    }

    #[test]
    fn monitor_tools_stay_in_the_monitor_and_never_cover_its_tabs() {
        for scale in [1.0, 1.25, 1.5, 2.0] {
            for width in [
                360.0, 500.0, 649.0, 700.0, 850.0, 1000.0, 1040.0, 1080.0, 1092.0, 1140.0, 1400.0,
            ] {
                for serial in [false, true] {
                    let ctx = egui::Context::default();
                    let mut app = LiteApp::with_context(&ctx, true);
                    ctx.set_pixels_per_point(scale);
                    app.ready = true;
                    app.serial_tab = serial;
                    let screen =
                        egui::Rect::from_min_size(egui::Pos2::ZERO, egui::vec2(width, 800.0));
                    for _ in 0..3 {
                        let _ = ctx.run(
                            egui::RawInput {
                                screen_rect: Some(screen),
                                ..Default::default()
                            },
                            |ctx| app.update_ui(ctx, None),
                        );
                    }
                    let tabs = app.tab_geometry;
                    let tools = app.tool_geometry.expect("The monitor shows its tools");
                    assert!(
                        tools.left() >= tabs.left() - 0.5 && tools.right() <= screen.right(),
                        "Tools leave the monitor at {width}/{scale}/{serial}: {tools:?} by {tabs:?}"
                    );
                    assert!(
                        tools.left() > tabs.right() || tools.top() > tabs.bottom(),
                        "Tools cover the tabs at {width}/{scale}/{serial}: {tools:?} over {tabs:?}"
                    );
                }
            }
        }
    }
}
