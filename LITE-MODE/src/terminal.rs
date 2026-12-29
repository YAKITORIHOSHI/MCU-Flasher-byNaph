//! The terminal under the monitors: one shell in the open sketch's folder. Alacritty's engine runs it
//! and keeps its screen, this file paints that screen, and the Python worker has no part in it.
use super::{LiteApp, Palette, Tone, ask, bold, button, tab};
use crate::ansi::{Color as Tint, Style};
use alacritty_terminal::event::{Event as Engine, EventListener, WindowSize};
use alacritty_terminal::event_loop::{EventLoop, EventLoopSender, Msg};
use alacritty_terminal::grid::{Dimensions, Row};
use alacritty_terminal::index::{Column, Line, Point, Side};
use alacritty_terminal::selection::{Selection, SelectionType};
use alacritty_terminal::sync::FairMutex;
use alacritty_terminal::term::cell::{Cell, Flags};
use alacritty_terminal::term::{self, Term, TermMode, test::TermSize};
use alacritty_terminal::tty::{self, Shell};
use alacritty_terminal::vte::ansi::{Color, CursorShape, Rgb};
use eframe::egui::{
    self, Align, FontId, Key, Modifiers, PointerButton, Pos2, Rect, RichText, Sense, Stroke, Vec2,
    emath::GuiRounding,
    text::{LayoutJob, TextFormat},
};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering::Relaxed};
use std::sync::{Arc, OnceLock};

pub(super) const CLOSE_DIALOG: &str = "Close MCU Lite";
/// The lowest useful pane (divider, header, three rows) and what the monitor keeps above it.
pub(super) const LEAST: f32 = 120.0;
const LEAST_VIEW: f32 = 160.0;
const DIVIDER: f32 = 8.0;
const FONT: FontId = FontId::monospace(13.0);
const SCROLLBACK: usize = 5000;
/// How far egui moves for one notch of a wheel: one report to a program that reads the mouse.
const NOTCH: f32 = 40.0;

/// A shell the pane offers: its name, how it starts (none: the engine's own choice, `$SHELL`) and what
/// clears its screen.
struct Offer {
    name: String,
    run: Option<Shell>,
    clear: &'static [u8],
}

#[cfg(windows)]
fn offers() -> Vec<Offer> {
    let folder = |name: &str, otherwise: &str| {
        PathBuf::from(std::env::var_os(name).unwrap_or(otherwise.into()))
    };
    let system = folder("SystemRoot", "C:\\Windows").join("System32");
    // PowerShell 7 where it is installed, as the main app chooses.
    let search = std::env::var_os("PATH").unwrap_or_default();
    let power = std::env::split_paths(&search)
        .chain([folder("ProgramFiles", "C:\\Program Files").join("PowerShell\\7")])
        .map(|place| place.join("pwsh.exe"))
        .find(|program| program.is_file())
        .unwrap_or_else(|| system.join("WindowsPowerShell\\v1.0\\powershell.exe"));
    let offer = |name: &str, program: PathBuf, arguments: &[&str], clear| Offer {
        name: name.into(),
        // The engine joins these into one command line without quoting the program.
        run: Some(Shell::new(
            format!("\"{}\"", program.display()),
            arguments
                .iter()
                .map(|argument| argument.to_string())
                .collect(),
        )),
        clear,
    };
    vec![
        // The policy, for this shell only: without it Windows refuses what npm installs, such as opencode.
        offer(
            "PowerShell",
            power,
            &["-NoLogo", "-ExecutionPolicy", "Bypass"],
            b"\x0c",
        ),
        // shortcut: CMD opens in the Windows folder for a sketch on a network path, map a drive as Main does if asked.
        offer("CMD", system.join("cmd.exe"), &[], b"\x1bcls\r"),
    ]
}

#[cfg(not(windows))]
fn offers() -> Vec<Offer> {
    let shell = std::env::var_os("SHELL").map(PathBuf::from);
    let name = shell
        .as_deref()
        .and_then(|path| path.file_name())
        .unwrap_or("shell".as_ref());
    vec![Offer {
        name: name.to_string_lossy().into_owned(),
        run: None,
        clear: b"\x0c",
    }]
}

/// PATH with the main app's `codex` in front, where Codex is installed. It runs the same Codex, and adds
/// `--no-daemon` when Codex's background server cannot start (`main/core/codex_start.py`).
fn search_path(root: &Path, search: &std::ffi::OsStr) -> Option<String> {
    let starter = root.join("src").join("agent-bin").join("codex-start");
    let names: &[&str] = if cfg!(windows) {
        &["codex.cmd", "codex.exe"]
    } else {
        &["codex"]
    };
    let installed = |place: PathBuf| names.iter().any(|name| place.join(name).is_file());
    if !starter.is_dir() || !std::env::split_paths(search).any(installed) {
        return None;
    }
    let places = std::iter::once(starter).chain(std::env::split_paths(search));
    std::env::join_paths(places).ok()?.into_string().ok()
}

/// What the engine's own thread shares with the window.
struct Shared {
    ctx: egui::Context,
    /// Where typed keys go; empty in a preview, which runs no shell.
    shell: OnceLock<EventLoopSender>,
    dark: AtomicBool,
    shown: AtomicBool,
    ended: AtomicBool,
}

impl Shared {
    fn write(&self, bytes: Vec<u8>) {
        // The engine stops reading after an empty message.
        if let Some(shell) = self.shell.get().filter(|_| !bytes.is_empty()) {
            let _ = shell.send(Msg::Input(bytes.into()));
        }
    }
}

struct Listener(Arc<Shared>);

impl EventListener for Listener {
    fn send_event(&self, event: Engine) {
        let shared = &self.0;
        match event {
            Engine::Wakeup if shared.shown.load(Relaxed) => shared.ctx.request_repaint(),
            Engine::Exit => {
                shared.ended.store(true, Relaxed);
                shared.ctx.request_repaint();
            }
            // Programs ask where the cursor is, and which colors they are drawn on.
            Engine::PtyWrite(reply) => shared.write(reply.into_bytes()),
            Engine::ColorRequest(index, reply) => {
                let palette = Palette::new(shared.dark.load(Relaxed));
                let color = match index {
                    0..=255 => palette
                        .ansi_colors()
                        .resolve(Tint::Index(index as u8), false),
                    257 => palette.terminal,
                    _ => palette.ink,
                };
                shared.write(
                    reply(Rgb {
                        r: color.r(),
                        g: color.g(),
                        b: color.b(),
                    })
                    .into_bytes(),
                );
            }
            _ => {}
        }
    }
}

struct Session {
    name: String,
    clear: &'static [u8],
    pid: u32,
    term: Arc<FairMutex<Term<Listener>>>,
    shared: Arc<Shared>,
    columns: usize,
    lines: usize,
}

impl Session {
    fn new(ctx: &egui::Context, offer: &Offer) -> Self {
        let (columns, lines) = (80, 24);
        let shared = Arc::new(Shared {
            ctx: ctx.clone(),
            shell: OnceLock::new(),
            dark: AtomicBool::default(),
            shown: AtomicBool::default(),
            ended: AtomicBool::default(),
        });
        let config = term::Config {
            scrolling_history: SCROLLBACK,
            osc52: term::Osc52::Disabled,
            ..Default::default()
        };
        let term = Term::new(
            config,
            &TermSize::new(columns, lines),
            Listener(shared.clone()),
        );
        Self {
            name: offer.name.clone(),
            clear: offer.clear,
            pid: 0,
            term: Arc::new(FairMutex::new(term)),
            shared,
            columns,
            lines,
        }
    }

    fn start(ctx: &egui::Context, offer: &Offer, folder: PathBuf) -> std::io::Result<Self> {
        let mut session = Self::new(ctx, offer);
        let variables = [
            ("TERM", "xterm-256color"),
            ("COLORTERM", "truecolor"),
            ("TERM_PROGRAM", "MCUFlasher"),
        ];
        let path = crate::bridge::lite_root().ok().and_then(|root| {
            search_path(
                root.parent()?,
                &std::env::var_os("PATH").unwrap_or_default(),
            )
        });
        let options = tty::Options {
            shell: offer.run.clone(),
            working_directory: Some(folder),
            env: variables
                .map(|(name, value)| (name.into(), value.into()))
                .into_iter()
                .chain(path.map(|path| ("PATH".to_owned(), path)))
                .collect(),
            ..Default::default()
        };
        let pty = tty::new(&options, session.window(egui::vec2(8.0, 16.0)), 0)?;
        #[cfg(windows)]
        let pid = pty.child_watcher().pid().map_or(0, |pid| pid.get());
        #[cfg(not(windows))]
        let pid = pty.child().id();
        session.pid = pid;
        let engine = EventLoop::new(
            session.term.clone(),
            Listener(session.shared.clone()),
            pty,
            false,
            false,
        )?;
        let _ = session.shared.shell.set(engine.channel());
        engine.spawn();
        Ok(session)
    }

    fn window(&self, cell: Vec2) -> WindowSize {
        WindowSize {
            num_lines: self.lines as u16,
            num_cols: self.columns as u16,
            cell_width: cell.x as u16,
            cell_height: cell.y as u16,
        }
    }

    fn fit(&mut self, columns: usize, lines: usize, cell: Vec2) {
        if (columns, lines) == (self.columns, self.lines) {
            return;
        }
        (self.columns, self.lines) = (columns, lines);
        self.term.lock().resize(TermSize::new(columns, lines));
        if let Some(shell) = self.shared.shell.get() {
            let _ = shell.send(Msg::Resize(self.window(cell)));
        }
    }

    fn selected(&self) -> Option<String> {
        self.term
            .lock()
            .selection_to_string()
            .filter(|text| !text.is_empty())
    }

    /// Copy what is selected, as the main app's terminals do: a second Ctrl+C then interrupts.
    fn copy(&self) {
        if let Some(text) = self.selected() {
            self.shared.ctx.copy_text(text);
            self.term.lock().selection = None;
        }
    }

    /// A program is running in front of the shell's prompt.
    #[cfg(not(windows))]
    fn running(&self) -> bool {
        // After the name in brackets, the sixth field is the terminal's foreground process group.
        std::fs::read_to_string(format!("/proc/{}/stat", self.pid)).is_ok_and(|stat| {
            let group = stat
                .rsplit(')')
                .next()
                .and_then(|rest| rest.split_whitespace().nth(5));
            group.is_some_and(|group| group != self.pid.to_string())
        })
    }

    /// The shell has a program of its own running.
    #[cfg(windows)]
    fn running(&self) -> bool {
        use windows_sys::Win32::Foundation::{CloseHandle, INVALID_HANDLE_VALUE};
        use windows_sys::Win32::System::Diagnostics::ToolHelp::{
            CreateToolhelp32Snapshot, PROCESSENTRY32W, Process32FirstW, Process32NextW,
            TH32CS_SNAPPROCESS,
        };
        // SAFETY: the entry is a plain structure of the size it names, and the snapshot is closed once.
        unsafe {
            let snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
            if snapshot == INVALID_HANDLE_VALUE {
                return false;
            }
            let mut entry: PROCESSENTRY32W = std::mem::zeroed();
            entry.dwSize = size_of::<PROCESSENTRY32W>() as u32;
            let mut more = Process32FirstW(snapshot, &mut entry) != 0;
            while more && entry.th32ParentProcessID != self.pid {
                more = Process32NextW(snapshot, &mut entry) != 0;
            }
            CloseHandle(snapshot);
            more
        }
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        // The engine's thread hangs up on the shell, which ends it and what runs in it.
        if let Some(shell) = self.shared.shell.get() {
            let _ = shell.send(Msg::Shutdown);
        }
    }
}

pub(super) struct Terminal {
    pub open: bool,
    pub height: f32,
    /// Asking before Lite closes on a running program.
    pub closing: bool,
    offers: Vec<Offer>,
    session: Option<Session>,
    /// The offer to start once the pane knows its size.
    start: Option<usize>,
    /// No shell was started yet, so a pane left open starts one as soon as its sketch is open.
    untouched: bool,
    take_focus: bool,
    /// The clipboard was asked for, so the paste that follows is meant.
    pasting: bool,
    /// Rows to scroll on the next frame.
    scroll: f32,
    wheel: f32,
    /// The mouse button a program was told about, and the cell it last heard of.
    held: Option<u8>,
    pointed: Point,
}

impl Terminal {
    pub(super) fn new(open: bool, height: f32) -> Self {
        Self {
            open,
            height,
            closing: false,
            offers: offers(),
            session: None,
            start: None,
            untouched: true,
            take_focus: false,
            pasting: false,
            scroll: 0.0,
            wheel: 0.0,
            held: None,
            pointed: Point::default(),
        }
    }

    /// A shell is there, shown or hidden.
    pub(super) fn alive(&self) -> bool {
        self.session.is_some()
    }

    pub(super) fn running(&self) -> bool {
        self.session.as_ref().is_some_and(Session::running)
    }

    /// A finished session, without a shell, for `--preview-terminal`.
    pub(super) fn preview(&mut self, ctx: &egui::Context) {
        const TEXT: &str = "\x1b[1;32mmcu@lite\x1b[0m:\x1b[1;34m~/Blink\x1b[0m$ git status --short\r\n \
            \x1b[31mM\x1b[0m Blink.ino\r\n\x1b[31m??\x1b[0m src/h/pins.h\r\n\
            \x1b[1;32mmcu@lite\x1b[0m:\x1b[1;34m~/Blink\x1b[0m$ ";
        let session = Session::new(ctx, &self.offers[0]);
        let mut parser = alacritty_terminal::vte::ansi::Processor::<
            alacritty_terminal::vte::ansi::StdSyncHandler,
        >::new();
        parser.advance(&mut *session.term.lock(), TEXT.as_bytes());
        (self.session, self.untouched) = (Some(session), false);
    }

    /// Once a frame, before anything else in the window reads the keyboard: keys go to the shell.
    pub(super) fn update(&mut self, ctx: &egui::Context) {
        if self
            .session
            .as_ref()
            .is_some_and(|session| session.shared.ended.load(Relaxed))
        {
            self.session = None;
        }
        let Some(session) = &self.session else { return };
        session.shared.shown.store(false, Relaxed);
        session
            .shared
            .dark
            .store(Palette::from_context(ctx).dark, Relaxed);
        if !ctx.memory(|memory| memory.has_focus(pane()) && memory.top_modal_layer().is_none()) {
            return;
        }
        let (keys, held) = ctx.input_mut(|input| {
            let (keys, rest) = std::mem::take(&mut input.events)
                .into_iter()
                .partition(for_shell);
            input.events = rest;
            let keys: Vec<_> = keys;
            (keys, input.modifiers)
        });
        let mode = *session.term.lock().mode();
        // egui turns Ctrl+C, Ctrl+X and Ctrl+V into events that do not say which other keys were held.
        // A quick tap's release, later in the same frame, still says it; a key that stays down does too.
        let held = |event: usize| {
            let later = keys[event..].iter().find_map(|event| match event {
                egui::Event::Key { modifiers, .. } => Some(*modifiers),
                _ => None,
            });
            later.unwrap_or(held)
        };
        let mut typed: Vec<u8> = Vec::new();
        let mut alt = false;
        for (index, event) in keys.iter().enumerate() {
            match event {
                &egui::Event::Key {
                    key,
                    pressed: true,
                    modifiers,
                    ..
                } => {
                    alt = modifiers.alt && !modifiers.ctrl;
                    match key {
                        Key::PageUp if modifiers.shift => self.scroll = -(session.lines as f32),
                        Key::PageDown if modifiers.shift => self.scroll = session.lines as f32,
                        Key::Insert if modifiers.shift => {
                            self.pasting = true;
                            ctx.send_viewport_cmd(egui::ViewportCommand::RequestPaste);
                        }
                        _ => typed.extend(key_bytes(
                            key,
                            modifiers,
                            mode.contains(TermMode::APP_CURSOR),
                        )),
                    }
                }
                egui::Event::Text(text) => {
                    typed.extend(alt.then_some(0x1b));
                    typed.extend(text.bytes());
                }
                // shortcut: an input method's unfinished word is not drawn, show it if someone types that way.
                egui::Event::Ime(egui::ImeEvent::Commit(text)) => typed.extend(text.bytes()),
                egui::Event::Copy if held(index).shift || session.selected().is_some() => {
                    session.copy()
                }
                egui::Event::Copy => typed.push(0x03),
                // Windows also calls Shift+Delete a cut.
                egui::Event::Cut if held(index).shift && !held(index).ctrl => {
                    typed.extend(key_bytes(Key::Delete, Modifiers::SHIFT, false));
                }
                egui::Event::Cut => typed.push(0x18),
                // Plain Ctrl+V pastes on Windows; on Linux it stays ^V for vim and nano.
                egui::Event::Paste(text) => {
                    if std::mem::take(&mut self.pasting) || held(index).shift || cfg!(windows) {
                        typed.extend(pasted(text, mode.contains(TermMode::BRACKETED_PASTE)));
                    } else {
                        typed.push(0x16);
                    }
                }
                _ => {}
            }
        }
        if !typed.is_empty() {
            session.term.lock().selection = None;
            self.scroll = f32::INFINITY;
            session.shared.write(typed);
        }
    }

    /// The shell's screen, its history above it, and the mouse on both.
    fn screen(&mut self, ui: &mut egui::Ui) {
        let Some(session) = &mut self.session else {
            return;
        };
        session.shared.shown.store(true, Relaxed);
        let palette = Palette::from_context(ui.ctx());
        let colors = palette.ansi_colors();
        let ctx = ui.ctx().clone();
        let cell = ctx
            .fonts_mut(|fonts| egui::vec2(fonts.glyph_width(&FONT, 'M'), fonts.row_height(&FONT)));
        let space = ui.available_size() - egui::vec2(ui.spacing().scroll.allocated_width(), 0.0);
        session.fit(
            (space.x / cell.x).max(2.0) as usize,
            (space.y / cell.y).max(1.0) as usize,
            cell,
        );
        let (columns, lines) = (session.columns, session.lines);
        let mut term = session.term.lock();
        let history = term.history_size();
        let mut reply = String::new();
        let mut copy = false;
        egui::ScrollArea::vertical()
            .id_salt("terminal-output")
            .animated(false)
            .auto_shrink([false, false])
            .stick_to_bottom(true)
            .max_height(lines as f32 * cell.y)
            .min_scrolled_height(0.0)
            .show_viewport(ui, |ui, view| {
                let size = egui::vec2(ui.available_width(), (history + lines) as f32 * cell.y);
                let area = ui.allocate_space(size).1;
                let response = ui.interact(area, pane(), Sense::click_and_drag());
                let response = response.on_hover_cursor(egui::CursorIcon::Text);
                // A quick tap presses and lets go within one frame.
                if std::mem::take(&mut self.take_focus)
                    || response.is_pointer_button_down_on()
                    || response.clicked()
                {
                    response.request_focus();
                }
                let down = (std::mem::take(&mut self.scroll) * cell.y).clamp(-size.y, size.y);
                if down != 0.0 {
                    ui.scroll_with_delta(egui::vec2(0.0, -down));
                }

                let focused = response.has_focus();
                let cursor = term.renderable_content().cursor;
                let block = focused && cursor.shape == CursorShape::Block;
                let marked = term
                    .selection
                    .as_ref()
                    .and_then(|selection| selection.to_range(&*term));
                let place = |line: usize, column: usize| {
                    area.min + egui::vec2(column as f32 * cell.x, line as f32 * cell.y)
                };
                let last = ((view.max.y / cell.y).ceil() as usize).min(history + lines);
                for index in (view.min.y / cell.y).max(0.0) as usize..last {
                    let line = Line(index as i32 - history as i32);
                    let row = &term.grid()[line];
                    let look = |column: usize| {
                        let point = Point::new(line, Column(column));
                        let mut style = style(&row[Column(column)]);
                        style.inverse ^= block && point == cursor.point;
                        (style, marked.is_some_and(|marked| marked.contains(point)))
                    };
                    let mut job = LayoutJob::default();
                    let mut laid = 0.0;
                    let advance = |c| ctx.fonts_mut(|fonts| fonts.glyph_width(&FONT, c));
                    for run in runs(row, columns, cell.x, look, advance) {
                        let (ink, fill) = colors.paint(&run.style, palette.ink);
                        let fill = if run.marked {
                            Some(ui.visuals().selection.bg_fill)
                        } else {
                            fill
                        };
                        if let Some(fill) = fill {
                            let block = Rect::from_min_max(
                                place(index, run.start),
                                place(index + 1, run.end),
                            );
                            ui.painter().rect_filled(
                                block.round_to_pixels(ctx.pixels_per_point()),
                                0.0,
                                fill,
                            );
                        }
                        if run.style.underline || run.text.contains(|c| c != ' ') {
                            let left = run.start as f32 * cell.x;
                            let underline = if run.style.underline {
                                Stroke::new(1.0_f32, ink)
                            } else {
                                Stroke::NONE
                            };
                            let format = TextFormat {
                                font_id: FONT,
                                color: ink,
                                italics: run.style.italic,
                                underline,
                                ..Default::default()
                            };
                            job.append(&run.text, left - laid, format);
                            laid = left + run.width;
                        }
                    }
                    if !job.is_empty() {
                        ui.painter().galley(
                            place(index, 0),
                            ui.painter().layout_job(job),
                            palette.ink,
                        );
                    }
                }
                let spot = place(
                    history + cursor.point.line.0 as usize,
                    cursor.point.column.0,
                );
                let spot = Rect::from_min_size(spot, cell).round_to_pixels(ctx.pixels_per_point());
                match cursor.shape {
                    CursorShape::Hidden => {}
                    CursorShape::Block if focused => {} // Drawn with its letter, in swapped colors.
                    CursorShape::Beam => {
                        ui.painter().rect_filled(
                            spot.with_max_x(spot.left() + 2.0),
                            0.0,
                            palette.ink,
                        );
                    }
                    CursorShape::Underline => {
                        ui.painter().rect_filled(
                            spot.with_min_y(spot.bottom() - 2.0),
                            0.0,
                            palette.ink,
                        );
                    }
                    _ => {
                        let line = Stroke::new(1.0_f32, palette.ink);
                        ui.painter()
                            .rect_stroke(spot, 0.0, line, egui::StrokeKind::Inside);
                    }
                }

                if focused {
                    let keep = egui::EventFilter {
                        tab: true,
                        horizontal_arrows: true,
                        vertical_arrows: true,
                        escape: true,
                    };
                    ui.memory_mut(|memory| memory.set_focus_lock_filter(pane(), keep));
                    let ime = egui::output::IMEOutput {
                        rect: ui.clip_rect(),
                        cursor_rect: spot,
                    };
                    ui.output_mut(|output| output.ime = Some(ime));
                }

                let find = |pos: Pos2| {
                    let at = (pos - area.min) / cell;
                    let line =
                        (at.y.max(0.0) as usize).min(history + lines - 1) as i32 - history as i32;
                    let side = if at.x.fract() < 0.5 {
                        Side::Left
                    } else {
                        Side::Right
                    };
                    (
                        Point::new(
                            Line(line),
                            Column((at.x.max(0.0) as usize).min(columns - 1)),
                        ),
                        side,
                    )
                };
                let mode = *term.mode();
                let reads_mouse = mode.intersects(TermMode::MOUSE_MODE)
                    && mode.contains(TermMode::SGR_MOUSE)
                    && !ui.input(|input| input.modifiers.shift);
                let full_screen = mode.contains(TermMode::ALT_SCREEN | TermMode::ALTERNATE_SCROLL);
                if response.hovered() && (reads_mouse || full_screen) {
                    // The program scrolls, not this pane: a report, or an arrow key, for each step.
                    self.wheel += ui
                        .input_mut(|input| std::mem::take(&mut input.smooth_scroll_delta.y))
                        / if reads_mouse { NOTCH } else { cell.y };
                    let up = self.wheel > 0.0;
                    let point = ui
                        .input(|input| input.pointer.hover_pos())
                        .map(|pos| find(pos).0);
                    while self.wheel.abs() >= 1.0 {
                        self.wheel -= self.wheel.signum();
                        if reads_mouse {
                            reply +=
                                &report(if up { 64 } else { 65 }, point.unwrap_or_default(), true);
                        } else {
                            reply += if up { "\x1bOA" } else { "\x1bOB" };
                        }
                    }
                }
                if reads_mouse {
                    for event in ui.input(|input| input.events.clone()) {
                        match event {
                            egui::Event::PointerButton {
                                pos,
                                button,
                                pressed,
                                ..
                            } => {
                                let code = match button {
                                    PointerButton::Primary => 0,
                                    PointerButton::Middle => 1,
                                    PointerButton::Secondary => 2,
                                    _ => continue,
                                };
                                if if pressed {
                                    response.hovered()
                                } else {
                                    self.held == Some(code)
                                } {
                                    self.held = pressed.then_some(code);
                                    reply += &report(code, find(pos).0, pressed);
                                }
                            }
                            egui::Event::PointerMoved(pos) if find(pos).0 != self.pointed => {
                                self.pointed = find(pos).0;
                                let dragged =
                                    mode.intersects(TermMode::MOUSE_DRAG | TermMode::MOUSE_MOTION);
                                let moved =
                                    mode.contains(TermMode::MOUSE_MOTION) && response.hovered();
                                if if self.held.is_some() { dragged } else { moved } {
                                    reply +=
                                        &report(32 + self.held.unwrap_or(3), self.pointed, true);
                                }
                            }
                            _ => {}
                        }
                    }
                    return;
                }
                if let Some(pos) = response.interact_pointer_pos() {
                    let (point, side) = find(pos);
                    if response.triple_clicked() {
                        term.selection = Some(Selection::new(SelectionType::Lines, point, side));
                    } else if response.double_clicked() {
                        term.selection = Some(Selection::new(SelectionType::Semantic, point, side));
                    } else if response.clicked() {
                        term.selection = None;
                    } else if response.dragged_by(PointerButton::Primary) {
                        if response.drag_started() {
                            let (point, side) = find(
                                ui.input(|input| input.pointer.press_origin())
                                    .unwrap_or(pos),
                            );
                            term.selection =
                                Some(Selection::new(SelectionType::Simple, point, side));
                        }
                        if let Some(selection) = &mut term.selection {
                            selection.update(point, side);
                        }
                    }
                }
                response.context_menu(|ui| {
                    copy = ui.button("Copy").clicked();
                    if ui.button("Paste").clicked() {
                        (self.pasting, self.take_focus) = (true, true);
                        ui.ctx()
                            .send_viewport_cmd(egui::ViewportCommand::RequestPaste);
                    }
                });
            });
        drop(term);
        session.shared.write(reply.into_bytes());
        if copy {
            session.copy();
        }
    }
}

fn pane() -> egui::Id {
    egui::Id::new("lite-terminal")
}

/// Everything typed is the shell's, except the window's zoom keys and Ctrl+` (show or hide the terminal).
fn for_shell(event: &egui::Event) -> bool {
    match event {
        egui::Event::Key { key, modifiers, .. } => {
            !modifiers.command
                || !matches!(
                    key,
                    Key::Backtick | Key::Plus | Key::Equals | Key::Minus | Key::Num0
                )
        }
        egui::Event::Copy
        | egui::Event::Cut
        | egui::Event::Paste(_)
        | egui::Event::Text(_)
        | egui::Event::Ime(_) => true,
        _ => false,
    }
}

/// What xterm sends for a key that types no letter, or for Ctrl with one.
fn key_bytes(key: Key, modifiers: Modifiers, application: bool) -> Vec<u8> {
    let held =
        1 + u8::from(modifiers.shift) + 2 * u8::from(modifiers.alt) + 4 * u8::from(modifiers.ctrl);
    let letter = |letter: char, plain: &str| match held {
        1 => format!("\x1b{plain}{letter}"),
        _ => format!("\x1b[1;{held}{letter}"),
    };
    let arrow = |name| letter(name, if application { "O" } else { "[" });
    let number = |number: u8| match held {
        1 => format!("\x1b[{number}~"),
        _ => format!("\x1b[{number};{held}~"),
    };
    let alone = |text: &str| {
        if modifiers.alt {
            format!("\x1b{text}")
        } else {
            text.into()
        }
    };
    let text = match key {
        Key::Enter => alone("\r"),
        Key::Escape => alone("\x1b"),
        Key::Backspace => alone(if modifiers.ctrl { "\x08" } else { "\x7f" }),
        Key::Tab if modifiers.shift => "\x1b[Z".into(),
        Key::Tab => "\t".into(),
        Key::ArrowUp => arrow('A'),
        Key::ArrowDown => arrow('B'),
        Key::ArrowRight => arrow('C'),
        Key::ArrowLeft => arrow('D'),
        Key::End => arrow('F'),
        Key::Home => arrow('H'),
        Key::Insert => number(2),
        Key::Delete => number(3),
        Key::PageUp => number(5),
        Key::PageDown => number(6),
        Key::F1 => letter('P', "O"),
        Key::F2 => letter('Q', "O"),
        Key::F3 => letter('R', "O"),
        Key::F4 => letter('S', "O"),
        Key::F5 => number(15),
        Key::F6 => number(17),
        Key::F7 => number(18),
        Key::F8 => number(19),
        Key::F9 => number(20),
        Key::F10 => number(21),
        Key::F11 => number(23),
        Key::F12 => number(24),
        _ if !modifiers.ctrl => String::new(),
        Key::Space => alone("\0"),
        Key::OpenBracket => alone("\x1b"),
        Key::Backslash => alone("\x1c"),
        Key::CloseBracket => alone("\x1d"),
        Key::Slash => alone("\x1f"),
        // Ctrl+A to Ctrl+Z are the bytes 1 to 26.
        key => match key.name().as_bytes() {
            [name @ b'A'..=b'Z'] => alone(&char::from(name & 0x1f).to_string()),
            _ => String::new(),
        },
    };
    text.into_bytes()
}

/// Pasted text as typed text: marked as one paste for a program that asked for it.
fn pasted(text: &str, bracketed: bool) -> Vec<u8> {
    if bracketed {
        format!("\x1b[200~{}\x1b[201~", text.replace(['\x1b', '\x03'], "")).into_bytes()
    } else {
        text.replace("\r\n", "\r").replace('\n', "\r").into_bytes()
    }
}

/// One mouse report as xterm writes it (SGR): the button, the cell counted from one, down or up.
fn report(button: u8, point: Point, down: bool) -> String {
    let end = if down { 'M' } else { 'm' };
    format!(
        "\x1b[<{button};{};{}{end}",
        point.column.0 + 1,
        point.line.0.max(0) + 1
    )
}

fn style(cell: &Cell) -> Style {
    let tint = |color: Color| match color {
        Color::Named(name) if (name as usize) < 16 => Some(Tint::Index(name as u8)),
        Color::Named(_) => None, // The terminal's own text or background color.
        Color::Indexed(index) => Some(Tint::Index(index)),
        Color::Spec(Rgb { r, g, b }) => Some(Tint::Rgb(r, g, b)),
    };
    Style {
        fg: tint(cell.fg),
        bg: tint(cell.bg),
        bold: cell.flags.contains(Flags::BOLD),
        dim: cell.flags.contains(Flags::DIM),
        italic: cell.flags.contains(Flags::ITALIC),
        underline: cell.flags.intersects(Flags::ALL_UNDERLINES),
        inverse: cell.flags.contains(Flags::INVERSE),
    }
}

/// Neighbouring cells that look the same, and how wide the font draws their text.
struct Run {
    start: usize,
    end: usize,
    style: Style,
    marked: bool,
    text: String,
    width: f32,
}

fn runs(
    row: &Row<Cell>,
    columns: usize,
    cell: f32,
    look: impl Fn(usize) -> (Style, bool),
    advance: impl Fn(char) -> f32,
) -> Vec<Run> {
    let mut runs: Vec<Run> = Vec::new();
    let mut open = false;
    for column in 0..columns {
        let here = &row[Column(column)];
        let (style, marked) = look(column);
        if !open
            || runs
                .last()
                .is_none_or(|run| (run.style, run.marked) != (style, marked))
        {
            runs.push(Run {
                start: column,
                end: column,
                style,
                marked,
                text: String::new(),
                width: 0.0,
            });
        }
        let Some(run) = runs.last_mut() else { break };
        run.end = column + 1;
        if !here
            .flags
            .intersects(Flags::WIDE_CHAR_SPACER | Flags::LEADING_WIDE_CHAR_SPACER)
        {
            let blank = here.c == '\t' || here.flags.contains(Flags::HIDDEN);
            let marks = here.zerowidth().unwrap_or_default();
            for c in [if blank { ' ' } else { here.c }].iter().chain(marks) {
                run.text.push(*c);
                run.width += if c.is_ascii() { cell } else { advance(*c) };
            }
        }
        // A letter that the font draws wider or narrower than its cells ends its run, so that the next
        // one starts in its own column.
        let cells = cell * (run.end - run.start) as f32;
        open = here.flags.contains(Flags::WIDE_CHAR) || (run.width - cells).abs() < 0.01;
    }
    runs
}

impl LiteApp {
    pub(super) fn toggle_terminal(&mut self) {
        let terminal = &mut self.terminal;
        terminal.open = !terminal.open;
        if terminal.open {
            terminal.take_focus = true;
            if terminal.session.is_none() {
                terminal.start = Some(0);
            }
            self.compact_controls = false;
        }
    }

    pub(super) fn terminal_toggle(&mut self, ui: &mut egui::Ui) {
        let hint = if self.terminal.open {
            "Hide the terminal (Ctrl+`). What runs in it keeps running."
        } else {
            "Show a terminal in the sketch's folder (Ctrl+`)"
        };
        if tab(ui, self.terminal.open, "Terminal")
            .on_hover_text(hint)
            .clicked()
        {
            self.toggle_terminal();
        }
    }

    /// How much of `space` the open terminal takes; all of it where both would be too low to read.
    pub(super) fn terminal_height(&self, space: f32) -> f32 {
        if !self.terminal.open {
            0.0
        } else if space < LEAST + LEAST_VIEW {
            space
        } else {
            self.terminal.height.clamp(LEAST, space - LEAST_VIEW)
        }
    }

    pub(super) fn terminal_pane(&mut self, ui: &mut egui::Ui, height: f32) {
        let palette = Palette::from_context(ui.ctx());
        let area = ui
            .allocate_space(egui::vec2(ui.available_width(), height))
            .1;
        let mut ui = ui.new_child(egui::UiBuilder::new().max_rect(area));
        ui.spacing_mut().item_spacing.y = 4.0;

        let divider = ui.allocate_response(egui::vec2(area.width(), DIVIDER), Sense::drag());
        let divider = divider.on_hover_and_drag_cursor(egui::CursorIcon::ResizeVertical);
        let active = divider.hovered() || divider.dragged();
        let line = Stroke::new(2.0_f32, if active { palette.ink } else { palette.border });
        let grip = Rect::from_center_size(divider.rect.center(), egui::vec2(48.0, 0.0));
        ui.painter().hline(grip.x_range(), grip.center().y, line);
        if let Some(pos) = divider.interact_pointer_pos().filter(|_| divider.dragged()) {
            self.terminal.height = (area.bottom() - pos.y).max(LEAST);
        }

        ui.allocate_ui_with_layout(
            egui::vec2(area.width(), 30.0),
            egui::Layout::right_to_left(Align::Center),
            |ui| {
                let mut end = false;
                if let Some(session) = &self.terminal.session {
                    end = button(
                        ui,
                        "End session",
                        "",
                        Tone::Secondary,
                        egui::vec2(112.0, 30.0),
                    )
                    .clicked();
                    if button(ui, "Clear", "", Tone::Secondary, egui::vec2(72.0, 30.0)).clicked() {
                        session.term.lock().grid_mut().clear_history();
                        session.shared.write(session.clear.to_vec());
                        self.terminal.take_focus = true;
                    }
                }
                if end {
                    self.terminal.session = None;
                }
                let name = self
                    .terminal
                    .session
                    .as_ref()
                    .map_or("Terminal", |session| &session.name);
                ui.with_layout(egui::Layout::left_to_right(Align::Center), |ui| {
                    ui.add(egui::Label::new(RichText::new(name).font(bold(14.0))).truncate());
                });
            },
        );

        egui::Frame::new()
            .fill(palette.terminal)
            .stroke(Stroke::new(2.0_f32, palette.border))
            .inner_margin(8)
            .show(&mut ui, |ui| {
                ui.set_min_size(ui.available_size());
                // The monitors' quiet scrollbars.
                let visuals = ui.visuals_mut();
                visuals.extreme_bg_color = palette.track;
                visuals.widgets.inactive.fg_stroke.color = palette.handle;
                visuals.widgets.hovered.fg_stroke.color = palette.ink;
                visuals.widgets.active.fg_stroke.color = palette.ink;
                ui.spacing_mut().scroll.floating = false;
                if self.terminal.untouched && !self.source.is_empty() {
                    self.terminal.start = Some(0);
                }
                if let Some(index) = self.terminal.start.take().filter(|_| !self.offline_preview) {
                    self.terminal.untouched = false;
                    let folder = match self.source.as_str() {
                        "" => std::env::home_dir().unwrap_or_default(),
                        source => source.into(),
                    };
                    match Session::start(ui.ctx(), &self.terminal.offers[index], folder) {
                        Ok(session) => self.terminal.session = Some(session),
                        Err(error) => self.error = format!("The terminal did not start: {error}"),
                    }
                }
                if self.terminal.session.is_some() {
                    return self.terminal.screen(ui);
                }
                ui.label(RichText::new("No terminal is running.").color(palette.muted));
                ui.horizontal_wrapped(|ui| {
                    for (index, offer) in self.terminal.offers.iter().enumerate() {
                        let label = format!("New {}", offer.name);
                        if button(ui, &label, "", Tone::Primary, egui::vec2(140.0, 36.0)).clicked()
                        {
                            (self.terminal.start, self.terminal.take_focus) = (Some(index), true);
                        }
                    }
                });
            });
    }

    /// Closing Lite ends what runs in the terminal, so it asks first.
    pub(super) fn terminal_question(&mut self, ctx: &egui::Context) {
        if !self.terminal.closing {
            return;
        }
        let answers = [("Close", Tone::Danger), ("Cancel", Tone::Secondary)];
        let Some(answer) = ask(
            ctx,
            CLOSE_DIALOG,
            "A program is still running in the terminal.",
            "Closing MCU Lite ends it.",
            &answers,
        ) else {
            return;
        };
        self.terminal.closing = false;
        if answer == 0 {
            self.terminal.session = None;
            ctx.send_viewport_cmd(egui::ViewportCommand::Close);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::verification::painted;
    use super::*;

    /// One frame of the whole window.
    fn frame(
        ctx: &egui::Context,
        app: &mut LiteApp,
        size: Vec2,
        events: Vec<egui::Event>,
    ) -> egui::FullOutput {
        let shift = events
            .iter()
            .any(|event| matches!(event, egui::Event::Key { modifiers, .. } if modifiers.shift));
        let input = egui::RawInput {
            screen_rect: Some(Rect::from_min_size(Pos2::ZERO, size)),
            modifiers: Modifiers {
                shift,
                ..Default::default()
            },
            events,
            ..Default::default()
        };
        ctx.run(input, |ctx| app.update_ui(ctx, None))
    }

    #[cfg(unix)]
    fn click(pos: Pos2) -> Vec<egui::Event> {
        let button = |pressed| egui::Event::PointerButton {
            pos,
            button: PointerButton::Primary,
            pressed,
            modifiers: Modifiers::NONE,
        };
        vec![egui::Event::PointerMoved(pos), button(true), button(false)]
    }

    fn feed(app: &LiteApp, text: &str) {
        let mut parser = alacritty_terminal::vte::ansi::Processor::<
            alacritty_terminal::vte::ansi::StdSyncHandler,
        >::new();
        let session = app.terminal.session.as_ref().unwrap();
        parser.advance(&mut *session.term.lock(), text.as_bytes());
    }

    #[test]
    fn keys_send_what_xterm_sends() {
        let sent = |key, modifiers, application| {
            String::from_utf8(key_bytes(key, modifiers, application)).unwrap()
        };
        let (none, ctrl, shift, alt) = (
            Modifiers::NONE,
            Modifiers::CTRL,
            Modifiers::SHIFT,
            Modifiers::ALT,
        );
        for (key, modifiers, expected) in [
            (Key::Enter, none, "\r"),
            (Key::Enter, alt, "\x1b\r"),
            (Key::Backspace, none, "\x7f"),
            (Key::Backspace, ctrl, "\x08"),
            (Key::Escape, none, "\x1b"),
            (Key::Tab, none, "\t"),
            (Key::Tab, shift, "\x1b[Z"),
            (Key::ArrowUp, none, "\x1b[A"),
            (Key::ArrowRight, ctrl, "\x1b[1;5C"),
            (Key::ArrowLeft, shift, "\x1b[1;2D"),
            (Key::Home, none, "\x1b[H"),
            (Key::Delete, none, "\x1b[3~"),
            (Key::Delete, ctrl | shift, "\x1b[3;6~"),
            (Key::PageDown, none, "\x1b[6~"),
            (Key::F1, none, "\x1bOP"),
            (Key::F4, ctrl, "\x1b[1;5S"),
            (Key::F12, none, "\x1b[24~"),
            (Key::A, ctrl, "\x01"),
            (Key::Z, ctrl, "\x1a"),
            (Key::D, ctrl | alt, "\x1b\x04"),
            (Key::Space, ctrl, "\0"),
            (Key::OpenBracket, ctrl, "\x1b"),
            // Typed as text, which egui sends by itself.
            (Key::A, none, ""),
            (Key::Num1, shift, ""),
        ] {
            assert_eq!(
                sent(key, modifiers, false),
                expected,
                "{key:?} {modifiers:?}"
            );
        }
        assert_eq!(sent(Key::ArrowUp, none, true), "\x1bOA");
        assert_eq!(sent(Key::ArrowUp, ctrl, true), "\x1b[1;5A");
        assert_eq!(sent(Key::F1, none, true), "\x1bOP");
        assert_eq!(pasted("a\r\nb\n", false), b"a\rb\r");
        assert_eq!(
            pasted("a\n\x1b[201~b", true),
            b"\x1b[200~a\n[201~b\x1b[201~"
        );
        assert_eq!(
            report(64, Point::new(Line(2), Column(4)), true),
            "\x1b[<64;5;3M"
        );
    }

    #[test]
    fn every_letter_keeps_its_own_column() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.terminal.preview(&ctx);
        feed(
            &app,
            "\x1b[2J\x1b[Hab\t\x1b[31mred\x1b[0m\u{754c}x\u{2192}y \x1b[7m \x1b[0m",
        );
        let session = app.terminal.session.as_ref().unwrap();
        let term = session.term.lock();
        let row = &term.grid()[Line(0)];
        // A font that draws the wide letter too narrow and the arrow too wide.
        let advance = |c| if c == '\u{754c}' { 13.0 } else { 11.0 };
        let runs = runs(
            row,
            20,
            8.0,
            |column| (style(&row[Column(column)]), false),
            advance,
        );
        let found: Vec<_> = runs
            .iter()
            .map(|run| (run.start, run.end, run.text.trim_end(), run.style.inverse))
            .collect();
        assert_eq!(
            found,
            [
                (0, 8, "ab", false),
                (8, 11, "red", false),
                (11, 13, "\u{754c}", false),
                (13, 15, "x\u{2192}", false),
                (15, 17, "y", false),
                (17, 18, "", true),
                (18, 20, "", false),
            ]
        );
        assert_eq!(runs[1].style.fg, Some(Tint::Index(1)));
    }

    #[test]
    fn the_button_stays_in_its_corner_and_both_panes_stay_in_the_window() {
        for size in [
            [1140.0, 800.0],
            [900.0, 640.0],
            [430.0, 700.0],
            [700.0, 420.0],
            [360.0, 300.0],
        ] {
            let size = egui::vec2(size[0], size[1]);
            for code in [false, true] {
                let ctx = egui::Context::default();
                let mut app = LiteApp::with_context(&ctx, true);
                app.code_tab = code;
                app.terminal.preview(&ctx);
                let mut show = |open| {
                    app.terminal.open = open;
                    (0..3).for_each(|_| drop(frame(&ctx, &mut app, size, Vec::new())));
                    let texts = painted(&frame(&ctx, &mut app, size, Vec::new()));
                    let place = |label: &str| {
                        let found = texts.iter().find(|(text, _)| text.starts_with(label));
                        found.map(|(_, rect)| *rect)
                    };
                    (
                        place("Terminal"),
                        place("mcu@lite"),
                        app.monitor_frame.take(),
                    )
                };
                let (closed, screen, _) = show(false);
                assert!(screen.is_none());
                let (open, screen, monitor) = show(true);
                assert_eq!(open, closed, "{size:?}");
                let window = Rect::from_min_size(Pos2::ZERO, size);
                let screen = screen.expect("the terminal is painted");
                assert!(window.contains_rect(screen), "{size:?} {screen:?}");
                assert!(open.is_none_or(
                    |open| open.top() > screen.bottom() && open.right() > size.x - 40.0
                ));
                assert!(
                    monitor.is_none_or(|monitor| monitor.bottom() < screen.top()),
                    "{size:?}"
                );
                assert_eq!(monitor.is_some(), !code && size.y >= 640.0, "{size:?}");
            }
        }
    }

    /// A real shell: it opens in the sketch's folder, keeps running while hidden, and closing Lite asks
    /// about what runs in it.
    #[cfg(unix)]
    #[test]
    fn a_shell_works_in_the_sketch_folder_and_outlives_a_hidden_pane() {
        const SIZE: Vec2 = egui::vec2(1140.0, 800.0);
        let folder = std::env::temp_dir().join(format!("lite-terminal-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        (app.offline_preview, app.ready) = (false, true);
        app.source = folder.to_string_lossy().into_owned();
        let run = Some(Shell::new("/bin/sh".into(), Vec::new()));
        app.terminal.offers = vec![Offer {
            name: "sh".into(),
            run,
            clear: b"\x0c",
        }];

        let text = |app: &LiteApp| {
            let Some(session) = &app.terminal.session else {
                return String::new();
            };
            let term = session.term.lock();
            let cell = |line, column| term.grid()[Line(line)][Column(column)].c;
            let row = |line| {
                (0..session.columns)
                    .map(|column| cell(line, column))
                    .collect::<String>()
            };
            (0..session.lines as i32)
                .map(|line| row(line).trim_end().to_owned() + "\n")
                .collect::<String>()
        };
        let wait = |app: &mut LiteApp, what: &str, done: &dyn Fn(&LiteApp) -> bool| {
            let started = std::time::Instant::now();
            while !done(app) {
                assert!(
                    started.elapsed().as_secs() < 10,
                    "No {what} in:\n{}",
                    text(app)
                );
                std::thread::sleep(std::time::Duration::from_millis(10));
                frame(&ctx, app, SIZE, Vec::new());
            }
        };
        let key = |key, modifiers| egui::Event::Key {
            key,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers,
        };
        let enter = |command: &str| {
            vec![
                egui::Event::Text(command.into()),
                key(Key::Enter, Modifiers::NONE),
            ]
        };
        let find = |app: &mut LiteApp, label: &str| {
            let texts = painted(&frame(&ctx, app, SIZE, Vec::new()));
            texts
                .iter()
                .find(|(text, _)| text.starts_with(label))
                .unwrap_or_else(|| panic!("{label} in {texts:?}"))
                .1
        };
        let pid = |app: &LiteApp| app.terminal.session.as_ref().map(|session| session.pid);
        let close = |app: &mut LiteApp| {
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

        frame(&ctx, &mut app, SIZE, Vec::new());
        assert!(
            pid(&app).is_none(),
            "nothing starts before the pane is opened"
        );
        let toggle = find(&mut app, "Terminal").center();
        frame(&ctx, &mut app, SIZE, click(toggle));
        wait(&mut app, "prompt", &|app| text(app).contains('$'));
        // Typed at once: opening the terminal gave it the keyboard.
        frame(&ctx, &mut app, SIZE, enter("pwd"));
        let place = app.source.clone();
        wait(&mut app, "folder", &|app| text(app).contains(&place));
        let shell = pid(&app);

        // Ctrl+` is the window's own: it hides the pane and shows the same shell again.
        for open in [false, true] {
            frame(
                &ctx,
                &mut app,
                SIZE,
                vec![key(Key::Backtick, Modifiers::COMMAND)],
            );
            frame(&ctx, &mut app, SIZE, Vec::new());
            assert_eq!((app.terminal.open, pid(&app)), (open, shell));
        }

        // A second click selects the word, and Ctrl+C copies it; the next one interrupts.
        // A second without clicks, so that the next one is a first click again.
        let rest =
            |app: &mut LiteApp| (0..60).for_each(|_| drop(frame(&ctx, app, SIZE, Vec::new())));
        let word = find(&mut app, &place);
        rest(&mut app);
        for _ in 0..2 {
            frame(
                &ctx,
                &mut app,
                SIZE,
                click(word.left_center() + egui::vec2(3.0, 0.0)),
            );
        }
        let copied = frame(&ctx, &mut app, SIZE, vec![egui::Event::Copy])
            .platform_output
            .commands;
        assert!(
            copied.contains(&egui::OutputCommand::CopyText(place.clone())),
            "{copied:?}"
        );
        frame(&ctx, &mut app, SIZE, enter("sleep 60"));
        wait(&mut app, "running program", &|app| app.terminal.running());
        assert!(
            !close(&mut app) && app.terminal.closing,
            "closing asks first"
        );
        frame(
            &ctx,
            &mut app,
            SIZE,
            vec![key(Key::Escape, Modifiers::NONE)],
        );
        frame(&ctx, &mut app, SIZE, Vec::new());
        assert!(!app.terminal.closing && app.terminal.running());
        let screen = find(&mut app, &place).center();
        rest(&mut app);
        frame(&ctx, &mut app, SIZE, click(screen));
        frame(&ctx, &mut app, SIZE, vec![egui::Event::Copy]);
        wait(&mut app, "interrupted program", &|app| {
            !app.terminal.running()
        });
        assert!(close(&mut app), "a waiting shell has nothing to ask about");

        // A program that reads the mouse hears of a click.
        frame(
            &ctx,
            &mut app,
            SIZE,
            enter("printf '\\033[?1000h\\033[?1006h'; cat"),
        );
        wait(&mut app, "mouse mode", &|app| {
            app.terminal
                .session
                .as_ref()
                .is_some_and(|session| session.term.lock().mode().contains(TermMode::SGR_MOUSE))
        });
        frame(&ctx, &mut app, SIZE, click(screen));
        wait(&mut app, "mouse report", &|app| {
            text(app).contains("^[[<0;")
        });
        // Quick taps, let go within the frame: Ctrl+Shift+C must not interrupt it, Ctrl+X stays ^X.
        let up = |key, modifiers| egui::Event::Key {
            key,
            physical_key: None,
            pressed: false,
            repeat: false,
            modifiers,
        };
        frame(
            &ctx,
            &mut app,
            SIZE,
            vec![
                egui::Event::Copy,
                up(Key::C, Modifiers::CTRL | Modifiers::SHIFT),
            ],
        );
        frame(
            &ctx,
            &mut app,
            SIZE,
            vec![egui::Event::Cut, up(Key::X, Modifiers::CTRL)],
        );
        wait(&mut app, "typed ^X", &|app| text(app).contains("^X"));
        assert!(app.terminal.running());
        frame(&ctx, &mut app, SIZE, vec![egui::Event::Copy]);
        frame(&ctx, &mut app, SIZE, enter("exit"));
        wait(&mut app, "ended shell", &|app| pid(app).is_none());

        // The pane offers a new one, and ending a session ends the shell.
        let offer = find(&mut app, "New sh").center();
        frame(&ctx, &mut app, SIZE, click(offer));
        wait(&mut app, "second shell", &|app| text(app).contains('$'));
        let second = pid(&app).unwrap();
        assert_ne!(Some(second), shell);
        app.terminal.session = None;
        wait(&mut app, "ended process", &|_| {
            !std::path::Path::new(&format!("/proc/{second}")).exists()
        });
        std::fs::remove_dir_all(&folder).unwrap();
    }

    /// A typed `codex` passes the main app's starter, on a computer that has Codex.
    #[test]
    fn a_typed_codex_passes_the_main_apps_starter() {
        let home = std::env::temp_dir().join(format!("lite-codex-{}", std::process::id()));
        let (root, tools) = (home.join("app"), home.join("tools"));
        let starter = root.join("src/agent-bin/codex-start");
        std::fs::create_dir_all(&starter).unwrap();
        std::fs::create_dir_all(&tools).unwrap();
        let search = std::env::join_paths([&tools]).unwrap();
        assert_eq!(search_path(&root, &search), None);
        let name = if cfg!(windows) { "codex.cmd" } else { "codex" };
        std::fs::write(tools.join(name), "").unwrap();
        let found = search_path(&root, &search).unwrap();
        let places: Vec<_> = std::env::split_paths(&found).collect();
        assert_eq!(places, [starter, tools]);
        std::fs::remove_dir_all(&home).unwrap();
    }
}
