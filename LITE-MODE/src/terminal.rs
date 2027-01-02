//! The terminals under the monitors: shells in the open sketch's folder, one of them on screen. Alacritty's
//! engine runs them and keeps their screens, this file paints one, and the Python worker has no part in it.
use super::{INK, LiteApp, Palette, Tone, YELLOW, ask, bold, button, menu_button, tab};
use crate::ansi::{Color as Tint, Colors, Style, line};
use crate::{glyphs, links};
use alacritty_terminal::event::{Event as Engine, EventListener, WindowSize};
use alacritty_terminal::event_loop::{EventLoop, EventLoopSender, Msg};
use alacritty_terminal::grid::{Dimensions, Row, Scroll};
use alacritty_terminal::index::{Column, Line, Point, Side};
use alacritty_terminal::selection::{Selection, SelectionType};
use alacritty_terminal::sync::FairMutex;
use alacritty_terminal::term::cell::{Cell, Flags};
use alacritty_terminal::term::{self, Term, TermMode, test::TermSize};
use alacritty_terminal::tty::{self, Shell};
use alacritty_terminal::vte::ansi::{Color, CursorShape, Rgb};
use eframe::egui::{
    self, Align, Color32, FontId, Key, Mesh, Modifiers, PointerButton, Pos2, Rect, RichText, Sense,
    Shape, Stroke, Vec2,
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
/// The scrollbar and the room before it.
const BAR: f32 = 14.0;
/// The list of terminals at the pane's right side.
const TABS: f32 = 132.0;
/// How long a new size has to rest before the shell hears of it: a drag changes it every frame, and a
/// full-screen program redraws itself for each one.
const REST: f64 = 0.1;

/// What a terminal that Lite was started from says about itself: a program here would use that one's
/// features (`_OUTER_TERMINAL` in main/core/terminal_frames.py, where the last two are removed as well).
const OUTER: [&str; 24] = [
    "TMUX",
    "TMUX_PANE",
    "STY",
    "ZELLIJ",
    "ZELLIJ_SESSION_NAME",
    "VTE_VERSION",
    "WT_SESSION",
    "WT_PROFILE_ID",
    "KITTY_WINDOW_ID",
    "KITTY_PID",
    "TERM_PROGRAM_VERSION",
    "TERMINAL_EMULATOR",
    "KONSOLE_VERSION",
    "ITERM_SESSION_ID",
    "LC_TERMINAL",
    "LC_TERMINAL_VERSION",
    "WEZTERM_PANE",
    "ALACRITTY_WINDOW_ID",
    "ZED_TERM",
    "INSIDE_EMACS",
    "VIM_TERMINAL",
    "NVIM",
    "VIRTUAL_ENV",
    "VIRTUAL_ENV_PROMPT",
];

/// This computer's fonts for what Lite's own cannot draw: symbols such as ✓, then CJK text.
#[cfg(windows)]
const FONTS: [&[&str]; 2] = [
    &["seguisym.ttf", "seguiemj.ttf"],
    &["msyh.ttc", "malgun.ttf", "YuGothM.ttc", "msgothic.ttc"],
];
#[cfg(not(windows))]
const FONTS: [&[&str]; 2] = [
    &[
        "truetype/dejavu/DejaVuSansMono.ttf",
        "truetype/dejavu/DejaVuSans.ttf",
        "truetype/noto/NotoSansSymbols2-Regular.ttf",
        "truetype/freefont/FreeMono.ttf",
    ],
    &[
        "opentype/noto/NotoSansCJK-Regular.ttc",
        "truetype/droid/DroidSansFallbackFull.ttf",
        "truetype/wqy/wqy-zenhei.ttc",
    ],
];

/// The size of a letter's cell, in whole pixels so that lines and colors meet, and how many fit.
#[derive(Clone, Copy)]
struct Cells {
    size: Vec2,
    /// What a letter lacks to fill its cell.
    spacing: f32,
    columns: usize,
    lines: usize,
}

impl Cells {
    fn new(ctx: &egui::Context, space: Vec2) -> Self {
        let letter = ctx
            .fonts_mut(|fonts| egui::vec2(fonts.glyph_width(&FONT, 'M'), fonts.row_height(&FONT)));
        let pixels = ctx.pixels_per_point();
        let size = ((letter * pixels).round().max(Vec2::splat(1.0))) / pixels;
        Self {
            size,
            spacing: size.x - letter.x,
            columns: ((space.x - BAR) / size.x).max(2.0) as usize,
            lines: (space.y / size.y).max(1.0) as usize,
        }
    }
}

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

/// The newer console host that the main app's terminals use as well. The engine takes a `conpty.dll` that is
/// already loaded, and this one starts the OpenConsole.exe beside it.
#[cfg(windows)]
fn console_host(root: &Path) {
    use std::os::windows::ffi::OsStrExt;
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| {
        let places =
            ["env", "src/_python"].map(|place| root.join(place).join("Lib/site-packages/winpty"));
        if let Some(place) = places
            .iter()
            .find(|place| place.join("OpenConsole.exe").is_file())
        {
            let file = place.join("conpty.dll");
            let name: Vec<u16> = file.as_os_str().encode_wide().chain([0]).collect();
            // SAFETY: a text that ends in zero. Without the library the engine uses Windows' own console host.
            unsafe { windows_sys::Win32::System::LibraryLoader::LoadLibraryW(name.as_ptr()) };
        }
    });
}

/// Remove the note about an OpenCode server that no longer runs (`forget_dead_server` in
/// src/modules/opencode_repair.py): an `opencode` typed here would first wait 5 seconds for it.
fn forget_dead_server(state: &Path) {
    let note = state.join("opencode").join("service.json");
    let server = std::fs::read(&note)
        .ok()
        .and_then(|text| serde_json::from_slice::<serde_json::Value>(&text).ok())
        .and_then(|note| u32::try_from(note.get("pid")?.as_u64()?).ok());
    if server.is_some_and(|pid| pid > 0 && !opencode_runs(pid)) {
        let _ = std::fs::remove_file(note);
    }
}

/// Where programs keep their state, by the rule that OpenCode follows on every system.
fn state_folder() -> Option<PathBuf> {
    std::env::var_os("XDG_STATE_HOME")
        .filter(|place| !place.is_empty())
        .map(PathBuf::from)
        .or_else(|| Some(std::env::home_dir()?.join(".local").join("state")))
}

#[cfg(not(windows))]
fn opencode_runs(pid: u32) -> bool {
    std::fs::read(format!("/proc/{pid}/cmdline")).is_ok_and(|line| {
        line.split(|byte| *byte == 0)
            .take(3)
            .any(|word| String::from_utf8_lossy(word).contains("opencode"))
    })
}

#[cfg(windows)]
fn opencode_runs(pid: u32) -> bool {
    use windows_sys::Win32::Foundation::{CloseHandle, STILL_ACTIVE};
    use windows_sys::Win32::System::Threading::{
        GetExitCodeProcess, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION,
        QueryFullProcessImageNameW,
    };
    let (mut name, mut length, mut state) = ([0_u16; 1024], 1024_u32, 0_u32);
    // SAFETY: the handle is closed once, and the name's length is that of its buffer.
    unsafe {
        let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if process.is_null() {
            return false; // No such process, or one of the system's.
        }
        let known = QueryFullProcessImageNameW(process, 0, name.as_mut_ptr(), &mut length) != 0
            && GetExitCodeProcess(process, &mut state) != 0;
        CloseHandle(process);
        known
            && state == STILL_ACTIVE as u32
            && String::from_utf16_lossy(&name[..length as usize])
                .to_lowercase()
                .contains("opencode")
    }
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
    cells: Cells,
    /// The pane's new size, unchanged since this moment.
    resting: Option<(Vec2, f64)>,
    /// Whether the shell's program was last told that it has the keyboard.
    focused: bool,
}

impl Session {
    fn new(ctx: &egui::Context, offer: &Offer, cells: Cells) -> Self {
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
            &TermSize::new(cells.columns, cells.lines),
            Listener(shared.clone()),
        );
        Self {
            name: offer.name.clone(),
            clear: offer.clear,
            pid: 0,
            term: Arc::new(FairMutex::new(term)),
            shared,
            cells,
            resting: None,
            focused: false,
        }
    }

    fn start(
        ctx: &egui::Context,
        offer: &Offer,
        folder: PathBuf,
        cells: Cells,
    ) -> std::io::Result<Self> {
        let mut session = Self::new(ctx, offer, cells);
        // The engine only adds variables: an empty one counts as none.
        let outer = OUTER
            .into_iter()
            .filter(|name| std::env::var_os(name).is_some());
        let mut variables: Vec<_> = outer.map(|name| (name, "")).collect();
        variables.extend([
            ("TERM", "xterm-256color"),
            ("COLORTERM", "truecolor"),
            ("TERM_PROGRAM", "MCUFlasher"),
        ]);
        if cfg!(not(windows)) {
            // Claude Code shows each redraw as a whole only in terminals it knows; on Windows the console
            // host between them repaints on its own.
            variables.push(("CLAUDE_CODE_FORCE_SYNC_OUTPUT", "1"));
        }
        let root = crate::bridge::lite_root().ok();
        let root = root.as_deref().and_then(Path::parent);
        #[cfg(windows)]
        if let Some(root) = root {
            console_host(root);
        }
        let path =
            root.and_then(|root| search_path(root, &std::env::var_os("PATH").unwrap_or_default()));
        let options = tty::Options {
            shell: offer.run.clone(),
            working_directory: Some(folder),
            env: variables
                .into_iter()
                .map(|(name, value)| (name.into(), value.into()))
                .chain(path.map(|path| ("PATH".to_owned(), path)))
                .collect(),
            ..Default::default()
        };
        if let Some(state) = state_folder() {
            forget_dead_server(&state);
        }
        let pty = tty::new(&options, session.window(), 0)?;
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

    fn window(&self) -> WindowSize {
        WindowSize {
            num_lines: self.cells.lines as u16,
            num_cols: self.cells.columns as u16,
            cell_width: self.cells.size.x as u16,
            cell_height: self.cells.size.y as u16,
        }
    }

    /// Take a new number of cells once the pane's size has rested.
    fn fit(&mut self, cells: Cells, space: Vec2) {
        let grid = |cells: Cells| (cells.columns, cells.lines);
        if grid(cells) == grid(self.cells) {
            (self.cells, self.resting) = (cells, None);
            return;
        }
        let ctx = &self.shared.ctx;
        let now = ctx.input(|input| input.time);
        let since = match self.resting {
            Some((wanted, since)) if wanted == space => since,
            _ => now,
        };
        if now - since < REST {
            self.resting = Some((space, since));
            ctx.request_repaint_after_secs((REST - (now - since)) as f32);
            return;
        }
        (self.cells, self.resting) = (cells, None);
        self.term
            .lock()
            .resize(TermSize::new(cells.columns, cells.lines));
        if let Some(shell) = self.shared.shell.get() {
            let _ = shell.send(Msg::Resize(self.window()));
        }
    }

    /// Tell a program that asked for it whether it has the keyboard.
    fn focus(&mut self, now: bool) {
        if std::mem::replace(&mut self.focused, now) != now
            && self.term.lock().mode().contains(TermMode::FOCUS_IN_OUT)
        {
            self.shared
                .write(if now { b"\x1b[I" } else { b"\x1b[O" }.to_vec());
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

    fn select_all(&self) {
        let mut term = self.term.lock();
        let start = Point::new(term.topmost_line(), Column(0));
        let end = Point::new(term.bottommost_line(), term.last_column());
        let mut all = Selection::new(SelectionType::Simple, start, Side::Left);
        all.update(end, Side::Right);
        term.selection = Some(all);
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
    /// The list of terminals is shown.
    pub tabs: bool,
    /// Asking before Lite closes on a running program.
    pub closing: bool,
    offers: Vec<Offer>,
    sessions: Vec<Session>,
    /// The session on screen.
    active: usize,
    /// The offer to start once the pane knows its size.
    start: Option<usize>,
    /// No shell was started yet, so a pane left open starts one as soon as its sketch is open.
    untouched: bool,
    take_focus: bool,
    /// The clipboard was asked for, so the paste that follows is meant.
    pasting: bool,
    wheel: f32,
    /// The mouse button a program was told about, and the cell it last heard of.
    held: Option<u8>,
    pointed: Point,
    /// Where the scrollbar's handle was taken.
    grip: f32,
    /// How many of the computer's `FONTS` were tried.
    fonts: [usize; 2],
}

impl Terminal {
    pub(super) fn new(open: bool, height: f32) -> Self {
        Self {
            open,
            height,
            tabs: true,
            closing: false,
            offers: offers(),
            sessions: Vec::new(),
            active: 0,
            start: None,
            untouched: true,
            take_focus: false,
            pasting: false,
            wheel: 0.0,
            held: None,
            pointed: Point::default(),
            grip: 0.0,
            fonts: [0; 2],
        }
    }

    /// A shell is there, shown or hidden.
    pub(super) fn alive(&self) -> bool {
        !self.sessions.is_empty()
    }

    pub(super) fn running(&self) -> bool {
        self.sessions.iter().any(Session::running)
    }

    fn session(&self) -> Option<&Session> {
        self.sessions.get(self.active)
    }

    fn add(&mut self, session: Session) {
        self.sessions.push(session);
        self.active = self.sessions.len() - 1;
    }

    /// End a session; the one after it, or else before it, takes its place on screen.
    fn end(&mut self, index: usize) {
        self.sessions.remove(index);
        if index < self.active || self.active == self.sessions.len() {
            self.active = self.active.saturating_sub(1);
        }
    }

    /// Two finished sessions, without a shell, for `--preview-terminal`.
    pub(super) fn preview(&mut self, ctx: &egui::Context) {
        const TEXT: &str = "\x1b[1;32mmcu@lite\x1b[0m:\x1b[1;34m~/Blink\x1b[0m$ git status --short\r\n \
            \x1b[31mM\x1b[0m Blink.ino\r\n\x1b[31m??\x1b[0m src/h/pins.h\r\n\
            \x1b[1;32mmcu@lite\x1b[0m:\x1b[1;34m~/Blink\x1b[0m$ ";
        let cells = Cells {
            size: egui::vec2(8.0, 15.0),
            spacing: 0.0,
            columns: 80,
            lines: 24,
        };
        for _ in 0..2 {
            let session = Session::new(ctx, &self.offers[0], cells);
            let mut parser = alacritty_terminal::vte::ansi::Processor::<
                alacritty_terminal::vte::ansi::StdSyncHandler,
            >::new();
            parser.advance(&mut *session.term.lock(), TEXT.as_bytes());
            self.add(session);
        }
        self.untouched = false;
    }

    /// Read one more of the computer's fonts for a letter that none so far holds.
    fn find_font(&mut self, ctx: &egui::Context, missing: char) {
        let group = usize::from(matches!(
            missing,
            '\u{1100}'..='\u{11ff}'
                | '\u{2e80}'..='\u{a4cf}'
                | '\u{ac00}'..='\u{d7ff}'
                | '\u{f900}'..='\u{faff}'
                | '\u{fe30}'..='\u{fe4f}'
                | '\u{ff00}'..='\u{ffef}'
                | '\u{20000}'..='\u{3ffff}'
        ));
        #[cfg(windows)]
        let folder = PathBuf::from(std::env::var_os("SystemRoot").unwrap_or("C:\\Windows".into()))
            .join("Fonts");
        #[cfg(not(windows))]
        let folder = PathBuf::from("/usr/share/fonts");
        while let Some(name) = FONTS[group].get(self.fonts[group]) {
            self.fonts[group] += 1;
            // egui stops the program on a file that is no font.
            let read = std::fs::read(folder.join(name)).ok().filter(|font| {
                [&b"\0\x01\0\0"[..], b"OTTO", b"ttcf"].contains(&font.get(..4).unwrap_or_default())
            });
            if let Some(font) = read {
                ctx.add_font(egui::epaint::text::FontInsert::new(
                    name,
                    egui::FontData::from_owned(font),
                    vec![egui::epaint::text::InsertFontFamily {
                        family: egui::FontFamily::Monospace,
                        priority: egui::epaint::text::FontPriority::Lowest,
                    }],
                ));
                ctx.request_repaint();
                return;
            }
        }
    }

    /// Once a frame, before anything else in the window reads the keyboard: keys go to the shell.
    pub(super) fn update(&mut self, ctx: &egui::Context) {
        for index in (0..self.sessions.len()).rev() {
            if self.sessions[index].shared.ended.load(Relaxed) {
                self.end(index);
            }
        }
        let dark = Palette::from_context(ctx).dark;
        for (index, session) in self.sessions.iter_mut().enumerate() {
            session.shared.shown.store(false, Relaxed);
            session.shared.dark.store(dark, Relaxed);
            if !self.open || index != self.active {
                session.focus(false);
            }
        }
        let Some(session) = self.sessions.get(self.active) else {
            return;
        };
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
                        Key::PageUp if modifiers.shift => {
                            session.term.lock().scroll_display(Scroll::PageUp);
                        }
                        Key::PageDown if modifiers.shift => {
                            session.term.lock().scroll_display(Scroll::PageDown);
                        }
                        Key::A if modifiers.shift && modifiers.ctrl => session.select_all(),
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
            let mut term = session.term.lock();
            term.selection = None;
            term.scroll_display(Scroll::Bottom);
            drop(term);
            session.shared.write(typed);
        }
    }

    /// The shell's screen, its history above it, and the mouse on both. Gives the address that was clicked.
    fn screen(&mut self, ui: &mut egui::Ui) -> Option<String> {
        let ctx = ui.ctx().clone();
        let pixels = ctx.pixels_per_point();
        let space = ui.available_rect_before_wrap();
        let cells = Cells::new(&ctx, space.size());
        let session = self.sessions.get_mut(self.active)?;
        session.shared.shown.store(true, Relaxed);
        session.fit(cells, space.size());
        let Cells {
            size: cell,
            spacing,
            columns,
            lines,
        } = session.cells;
        let palette = Palette::from_context(&ctx);
        let colors = Colors {
            contrast: if palette.dark { 4.5 } else { 7.0 },
            assistant: true,
            ..palette.ansi_colors()
        };
        let area = Rect::from_min_max(
            space.min.round_to_pixels(pixels),
            space.max - egui::vec2(BAR, 0.0),
        );
        let track = Rect::from_min_max(egui::pos2(space.right() - 6.0, space.top()), space.max);

        let response = ui.interact(area, pane(), Sense::click_and_drag());
        let mut response = response.on_hover_cursor(egui::CursorIcon::Text);
        // A quick tap presses and lets go within one frame.
        if std::mem::take(&mut self.take_focus)
            || response.is_pointer_button_down_on()
            || response.clicked()
        {
            response.request_focus();
        }
        let focused = response.has_focus() && ui.input(|input| input.focused);
        session.focus(focused);

        let mut term = session.term.lock();
        let history = term.history_size();
        let mut reply = String::new();
        let mut open = None;

        // The scrollbar, before anything is painted: the picture is never a step behind it.
        let bar = ui.interact(track.expand(3.0), pane().with("bar"), Sense::drag());
        if history > 0 {
            let handle = |offset: usize| {
                let length = track.height() * lines as f32 / (history + lines) as f32;
                let length = length.max(24.0).min(track.height());
                let room = track.height() - length;
                let top = track.top() + room * (1.0 - offset as f32 / history as f32);
                let size = egui::vec2(track.width(), length);
                (
                    Rect::from_min_size(egui::pos2(track.left(), top), size),
                    room,
                )
            };
            let (place, room) = handle(term.grid().display_offset());
            if let Some(pos) = bar.interact_pointer_pos().filter(|_| room > 0.0) {
                if bar.drag_started() {
                    let start = ui
                        .input(|input| input.pointer.press_origin())
                        .unwrap_or(pos);
                    self.grip = if place.y_range().contains(start.y) {
                        start.y - place.top()
                    } else {
                        place.height() / 2.0
                    };
                }
                let part = ((pos.y - self.grip - track.top()) / room).clamp(0.0, 1.0);
                let wanted = ((1.0 - part) * history as f32).round() as i32;
                let now = term.grid().display_offset() as i32;
                term.scroll_display(Scroll::Delta(wanted - now));
            }
            let (place, _) = handle(term.grid().display_offset());
            let color = if bar.hovered() || bar.dragged() {
                palette.ink
            } else {
                palette.handle
            };
            ui.painter().rect_filled(track, 0.0, palette.track);
            ui.painter().rect_filled(place, 0.0, color);
        }

        let find = |pos: Pos2, offset: usize| {
            let at = (pos - area.min) / cell;
            let line = (at.y.max(0.0) as usize).min(lines - 1) as i32 - offset as i32;
            let side = if at.x.fract() < 0.5 {
                Side::Left
            } else {
                Side::Right
            };
            let column = Column((at.x.max(0.0) as usize).min(columns - 1));
            (Point::new(Line(line), column), side)
        };
        let mode = *term.mode();
        let reads_mouse = mode.intersects(TermMode::MOUSE_MODE)
            && mode.contains(TermMode::SGR_MOUSE)
            && !ui.input(|input| input.modifiers.shift);
        if response.hovered() || bar.hovered() {
            // A program that asked for it scrolls itself: a report, or an arrow key, for each step.
            let full_screen = mode.contains(TermMode::ALT_SCREEN | TermMode::ALTERNATE_SCROLL);
            self.wheel += ui.input_mut(|input| std::mem::take(&mut input.smooth_scroll_delta.y))
                / if reads_mouse { NOTCH } else { cell.y };
            let steps = self.wheel.trunc();
            self.wheel -= steps;
            let pointer = ui.input(|input| input.pointer.hover_pos());
            for _ in 0..steps.abs() as usize {
                if reads_mouse {
                    let button = if steps > 0.0 { 64 } else { 65 };
                    let point = pointer.map(|pos| find(pos, 0).0).unwrap_or_default();
                    reply += &report(button, point, true);
                } else if full_screen {
                    reply += if steps > 0.0 { "\x1bOA" } else { "\x1bOB" };
                }
            }
            if !reads_mouse && !full_screen {
                term.scroll_display(Scroll::Delta(steps as i32));
            }
        }
        let find = |pos: Pos2, term: &Term<Listener>| find(pos, term.grid().display_offset());
        let link = response
            .hover_pos()
            .filter(|_| response.hovered() && !response.dragged())
            .and_then(|pos| link_at(&term, find(pos, &term).0));
        if let Some((_, _, url)) = &link {
            if response.clicked() {
                open = Some(url.clone());
            }
            let cursor = egui::CursorIcon::PointingHand;
            response = response.on_hover_cursor(cursor);
            response = response.on_hover_text_at_pointer(url);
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
                            reply += &report(code, find(pos, &term).0, pressed);
                        }
                    }
                    egui::Event::PointerMoved(pos) if find(pos, &term).0 != self.pointed => {
                        self.pointed = find(pos, &term).0;
                        let dragged =
                            mode.intersects(TermMode::MOUSE_DRAG | TermMode::MOUSE_MOTION);
                        let moved = mode.contains(TermMode::MOUSE_MOTION) && response.hovered();
                        if if self.held.is_some() { dragged } else { moved } {
                            reply += &report(32 + self.held.unwrap_or(3), self.pointed, true);
                        }
                    }
                    _ => {}
                }
            }
        } else if let Some(pos) = response.interact_pointer_pos() {
            let (point, side) = find(pos, &term);
            if response.triple_clicked() {
                term.selection = Some(Selection::new(SelectionType::Lines, point, side));
            } else if response.double_clicked() {
                term.selection = Some(Selection::new(SelectionType::Semantic, point, side));
            } else if response.clicked() {
                term.selection = None;
            } else if response.dragged_by(PointerButton::Primary) {
                if response.drag_started() {
                    let start = ui.input(|input| input.pointer.press_origin());
                    let (point, side) = find(start.unwrap_or(pos), &term);
                    term.selection = Some(Selection::new(SelectionType::Simple, point, side));
                }
                // Past an edge the text moves under the pointer.
                let past = i32::from(pos.y < area.top()) - i32::from(pos.y > area.bottom());
                if past != 0 {
                    term.scroll_display(Scroll::Delta(past));
                    ctx.request_repaint();
                }
                let (point, side) = find(pos, &term);
                if let Some(selection) = &mut term.selection {
                    selection.update(point, side);
                }
            }
        }

        let painter = ui.painter_at(Rect::from_min_max(area.min, space.max));
        let offset = term.grid().display_offset() as i32;
        let cursor = term.renderable_content().cursor;
        let block = focused && cursor.shape == CursorShape::Block;
        let marked = term
            .selection
            .as_ref()
            .and_then(|selection| selection.to_range(&*term));
        let marking = ui.visuals().selection.bg_fill;
        let place = |line: i32, column: usize| {
            area.min + egui::vec2(column as f32 * cell.x, line as f32 * cell.y)
        };
        // Every color under the letters is one picture, below all of them.
        let under = painter.add(Shape::Noop);
        let (mut fills, mut shapes) = (Mesh::default(), Mesh::default());
        let missing = std::cell::Cell::new(None);
        let advance = |c| {
            ctx.fonts_mut(|fonts| {
                if !fonts.has_glyph(&FONT, c) {
                    missing.set(Some(c));
                }
                fonts.glyph_width(&FONT, c) + spacing
            })
        };
        for index in 0..lines as i32 {
            let line_here = Line(index - offset);
            let row = &term.grid()[line_here];
            let look = |column: usize| {
                let point = Point::new(line_here, Column(column));
                let mut style = style(&row[Column(column)]);
                style.inverse ^= block && point == cursor.point;
                (style, marked.is_some_and(|marked| marked.contains(point)))
            };
            // Lite has no bold letters of one width: bold text is written twice, a pixel apart.
            let mut jobs = [(LayoutJob::default(), 0.0), (LayoutJob::default(), 0.0)];
            for run in runs(row, columns, cell.x, look, advance) {
                let (mut ink, mut fill) = colors.paint(&run.style, palette.ink);
                if run.marked {
                    (ink, fill) = (colors.on(ink, marking), Some(marking));
                }
                if let Some(fill) = fill {
                    let block =
                        Rect::from_min_max(place(index, run.start), place(index + 1, run.end));
                    fills.add_colored_rect(block, fill);
                }
                for (column, c) in &run.shapes {
                    let own = Rect::from_min_size(place(index, *column), cell);
                    glyphs::draw(&mut shapes, own, 1.0 / pixels, *c, ink);
                }
                let lined = run.style.underline || run.style.strike;
                if !lined && !run.text.contains(|c| c != ' ') {
                    continue;
                }
                let left = run.start as f32 * cell.x;
                let format = TextFormat {
                    font_id: FontId::monospace(FONT.size * run.scale),
                    color: ink,
                    italics: run.style.italic,
                    underline: line(run.style.underline, ink),
                    strikethrough: line(run.style.strike, ink),
                    extra_letter_spacing: spacing,
                    line_height: Some(cell.y),
                    valign: if run.scale < 1.0 {
                        Align::Center
                    } else {
                        Align::BOTTOM
                    },
                    ..Default::default()
                };
                for (job, laid) in &mut jobs[..if run.style.bold { 2 } else { 1 }] {
                    job.append(&run.text, left - *laid, format.clone());
                    // egui adds the spacing between a part's letters, not after its last one.
                    *laid = left + run.width - spacing * run.scale;
                }
            }
            for (twice, (job, _)) in jobs.into_iter().enumerate() {
                if !job.is_empty() {
                    let at = place(index, 0) + egui::vec2(twice as f32 / pixels, 0.0);
                    painter.galley(at, painter.layout_job(job), palette.ink);
                }
            }
            if let Some((start, end, _)) = &link
                && (start.line..=end.line).contains(&line_here)
            {
                let from = if start.line == line_here {
                    start.column.0
                } else {
                    0
                };
                let to = if end.line == line_here {
                    end.column.0 + 1
                } else {
                    columns
                };
                let below = egui::vec2(0.0, 1.0 / pixels);
                let rule = Rect::from_min_max(place(index + 1, from) - below, place(index + 1, to));
                shapes.add_colored_rect(rule, palette.link_color());
            }
        }
        painter.set(under, fills);
        painter.add(shapes);

        let spot = Rect::from_min_size(
            place(cursor.point.line.0 + offset, cursor.point.column.0),
            cell,
        );
        let thin = 2.0;
        match cursor.shape {
            CursorShape::Hidden => {}
            CursorShape::Block if focused => {} // Drawn with its letter, in swapped colors.
            CursorShape::Beam => {
                painter.rect_filled(spot.with_max_x(spot.left() + thin), 0.0, palette.ink);
            }
            CursorShape::Underline => {
                painter.rect_filled(spot.with_min_y(spot.bottom() - thin), 0.0, palette.ink);
            }
            _ => {
                let line = Stroke::new(1.0_f32, palette.ink);
                painter.rect_stroke(spot, 0.0, line, egui::StrokeKind::Inside);
            }
        }
        if response.has_focus() {
            let keep = egui::EventFilter {
                tab: true,
                horizontal_arrows: true,
                vertical_arrows: true,
                escape: true,
            };
            ui.memory_mut(|memory| memory.set_focus_lock_filter(pane(), keep));
            let ime = egui::output::IMEOutput {
                rect: area,
                cursor_rect: spot,
            };
            ui.output_mut(|output| output.ime = Some(ime));
        }

        drop(term);
        session.shared.write(reply.into_bytes());
        if !reads_mouse {
            response.context_menu(|ui| {
                if ui.button("Copy").clicked() {
                    session.copy();
                }
                if ui.button("Paste").clicked() {
                    (self.pasting, self.take_focus) = (true, true);
                    ui.ctx()
                        .send_viewport_cmd(egui::ViewportCommand::RequestPaste);
                }
                if ui.button("Select all").clicked() {
                    session.select_all();
                    self.take_focus = true;
                }
            });
        }
        if let Some(c) = missing.get() {
            self.find_font(&ctx, c);
        }
        open
    }

    /// Every terminal by name, at the pane's right side. The one on screen is yellow.
    fn list(&mut self, ui: &mut egui::Ui) {
        let palette = Palette::from_context(ui.ctx());
        let mut ended = None;
        egui::ScrollArea::vertical()
            .id_salt("terminal-tabs")
            .auto_shrink([false, false])
            .show(ui, |ui| {
                ui.spacing_mut().item_spacing.y = 2.0;
                for (index, session) in self.sessions.iter().enumerate() {
                    let selected = index == self.active;
                    let size = egui::vec2(ui.available_width(), 26.0);
                    let (rect, row) = ui.allocate_exact_size(size, Sense::click());
                    let row = row.on_hover_cursor(egui::CursorIcon::PointingHand);
                    row.widget_info(|| {
                        let kind = egui::WidgetType::SelectableLabel;
                        egui::WidgetInfo::selected(kind, true, selected, &session.name)
                    });
                    let over = ui.rect_contains_pointer(rect);
                    let (fill, ink) = match (selected, over) {
                        (true, _) => (YELLOW, INK),
                        (_, true) => (palette.highlight, palette.ink),
                        _ => (Color32::TRANSPARENT, palette.ink),
                    };
                    let painter = ui.painter_at(rect);
                    painter.rect_filled(rect, 0.0, fill);
                    // A terminal's sign: a frame around a prompt.
                    let sign = Rect::from_center_size(
                        rect.left_center() + egui::vec2(15.0, 0.0),
                        egui::vec2(16.0, 14.0),
                    );
                    let thin = Stroke::new(1.5_f32, ink);
                    painter.rect_stroke(sign, 0.0, thin, egui::StrokeKind::Inside);
                    let at = |x: f32, y: f32| sign.min + egui::vec2(x, y);
                    painter.line(vec![at(4.0, 4.0), at(7.0, 7.0), at(4.0, 10.0)], thin);
                    painter.line_segment([at(8.5, 10.0), at(12.0, 10.0)], thin);
                    let cross =
                        Rect::from_min_max(egui::pos2(rect.right() - 24.0, rect.top()), rect.max);
                    let name =
                        Rect::from_min_max(egui::pos2(rect.left() + 29.0, rect.top()), rect.max);
                    let room = if over {
                        cross.left()
                    } else {
                        rect.right() - 4.0
                    };
                    ui.painter_at(name.with_max_x(room)).text(
                        name.left_center(),
                        egui::Align2::LEFT_CENTER,
                        &session.name,
                        bold(13.0),
                        ink,
                    );
                    if over {
                        let end = ui.interact(cross, row.id.with("end"), Sense::click());
                        let end = end.on_hover_cursor(egui::CursorIcon::PointingHand);
                        let end = end.on_hover_text("End this session");
                        let stroke = Stroke::new(if end.hovered() { 2.5_f32 } else { 1.5 }, ink);
                        let (mark, reach) = (cross.center(), 4.0);
                        for slope in [reach, -reach] {
                            let half = egui::vec2(reach, slope);
                            painter.line_segment([mark - half, mark + half], stroke);
                        }
                        if end.clicked() {
                            ended = Some(index);
                        }
                    }
                    if row.clicked() {
                        (self.active, self.take_focus) = (index, true);
                    }
                }
            });
        if let Some(index) = ended {
            self.end(index);
            self.take_focus = true;
        }
    }
}

/// The address under a cell with its first and last cell: one that a program marked as a link, or one
/// written in the text, also over the end of a row.
fn link_at(term: &Term<Listener>, at: Point) -> Option<(Point, Point, String)> {
    let grid = term.grid();
    let wraps = |line: Line| {
        grid[line][grid.last_column()]
            .flags
            .contains(Flags::WRAPLINE)
    };
    let mut first = at.line;
    while first > grid.topmost_line() && at.line - first < 32 && wraps(first - 1) {
        first -= 1;
    }
    let (mut text, mut places) = (String::new(), Vec::new());
    let mut line = first;
    loop {
        for column in 0..grid.columns() {
            let cell = &grid[line][Column(column)];
            if !cell.flags.contains(Flags::WIDE_CHAR_SPACER) {
                text.push(cell.c);
                places.resize(text.len(), Point::new(line, Column(column)));
            }
        }
        if !wraps(line) || line >= grid.bottommost_line() || line - at.line > 32 {
            break;
        }
        line += 1;
    }
    let here = places.iter().position(|place| *place == at)?;
    if let Some(link) = grid[at].hyperlink() {
        let same = |place: &&Point| grid[**place].hyperlink().as_ref() == Some(&link);
        let start = places[..here].iter().rev().take_while(same).last();
        let end = places[here..].iter().take_while(same).last();
        return Some((
            *start.unwrap_or(&at),
            *end.unwrap_or(&at),
            link.uri().to_owned(),
        ));
    }
    links::find(&text)
        .into_iter()
        .find(|link| link.range.contains(&here))
        .map(|link| {
            (
                places[link.range.start],
                places[link.range.end - 1],
                link.url,
            )
        })
}

/// What the list of terminals takes of the pane, with the room before it.
fn tabs_width(space: Rect) -> f32 {
    (TABS + 13.0).min(space.width() * 0.4)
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
        strike: cell.flags.contains(Flags::STRIKEOUT),
        inverse: cell.flags.contains(Flags::INVERSE),
    }
}

/// Neighbouring cells that look the same, how wide the font draws their text, and what is drawn without it.
struct Run {
    start: usize,
    end: usize,
    style: Style,
    marked: bool,
    text: String,
    width: f32,
    /// Below one for a letter that the font draws wider than its cells.
    scale: f32,
    shapes: Vec<(usize, char)>,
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
        let spacer = Flags::WIDE_CHAR_SPACER | Flags::LEADING_WIDE_CHAR_SPACER;
        let shape = glyphs::drawn(here.c) && !here.flags.contains(Flags::HIDDEN);
        let blank = here.c == '\t' || shape || here.flags.contains(Flags::HIDDEN);
        let letter = if blank { ' ' } else { here.c };
        let span = cell
            * if here.flags.contains(Flags::WIDE_CHAR) {
                2.0
            } else {
                1.0
            };
        let wide = if letter.is_ascii() || here.flags.intersects(spacer) {
            cell
        } else {
            advance(letter)
        };
        // Over a blank neighbour there is room for a wide symbol; before a letter it shrinks into its cell.
        let room = column + 1 < columns && row[Column(column + 1)].c == ' ';
        let scale = if room { 1.0 } else { (span / wide).min(1.0) };
        if !open
            || scale < 0.99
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
                scale: if scale < 0.99 { scale } else { 1.0 },
                shapes: Vec::new(),
            });
        }
        let Some(run) = runs.last_mut() else { break };
        run.end = column + 1;
        if !here.flags.intersects(spacer) {
            if shape {
                run.shapes.push((column, here.c));
            }
            run.text.push(letter);
            run.width += wide * run.scale;
            for c in here.zerowidth().unwrap_or_default() {
                run.text.push(*c);
                run.width += advance(*c);
            }
        }
        // A letter that the font draws wider or narrower than its cells ends its run, so that the next
        // one starts in its own column.
        let cells = cell * (run.end - run.start) as f32;
        open = here.flags.contains(Flags::WIDE_CHAR)
            || run.scale == 1.0 && (run.width - cells).abs() < 0.01;
    }
    runs
}

impl LiteApp {
    pub(super) fn toggle_terminal(&mut self) {
        let terminal = &mut self.terminal;
        terminal.open = !terminal.open;
        if terminal.open {
            terminal.take_focus = true;
            if !terminal.alive() {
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
                let terminal = &mut self.terminal;
                let small = |label, width| (label, egui::vec2(width, 30.0));
                let press =
                    |ui: &mut egui::Ui, (label, size)| button(ui, label, "", Tone::Secondary, size);
                if terminal.alive() {
                    let (label, hint) = if terminal.tabs {
                        (">", "Hide the list of terminals")
                    } else {
                        ("<", "Show the list of terminals")
                    };
                    if press(ui, small(label, 34.0)).on_hover_text(hint).clicked() {
                        (terminal.tabs, terminal.take_focus) = (!terminal.tabs, true);
                    }
                    if press(ui, small("End session", 112.0)).clicked() {
                        terminal.end(terminal.active);
                        terminal.take_focus = true;
                    }
                }
                if let Some(session) = terminal.session() {
                    if press(ui, small("Clear", 72.0)).clicked() {
                        session.term.lock().grid_mut().clear_history();
                        session.shared.write(session.clear.to_vec());
                        terminal.take_focus = true;
                    }
                    let (label, size) = small("New", 64.0);
                    if let [_] = terminal.offers[..] {
                        if press(ui, (label, size)).clicked() {
                            (terminal.start, terminal.take_focus) = (Some(0), true);
                        }
                    } else {
                        menu_button(ui, label, size, |ui| {
                            for (index, offer) in terminal.offers.iter().enumerate() {
                                if ui.button(&offer.name).clicked() {
                                    (terminal.start, terminal.take_focus) = (Some(index), true);
                                }
                            }
                        });
                    }
                }
                let name = terminal
                    .session()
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
                let mut space = ui.available_rect_before_wrap();
                if self.terminal.untouched && !self.source.is_empty() {
                    self.terminal.start = Some(0);
                }
                if let Some(index) = self.terminal.start.take().filter(|_| !self.offline_preview) {
                    self.terminal.untouched = false;
                    let folder = match self.source.as_str() {
                        "" => std::env::home_dir().unwrap_or_default(),
                        source => source.into(),
                    };
                    let list = if self.terminal.tabs {
                        tabs_width(space)
                    } else {
                        0.0
                    };
                    let cells = Cells::new(ui.ctx(), space.size() - egui::vec2(list, 0.0));
                    match Session::start(ui.ctx(), &self.terminal.offers[index], folder, cells) {
                        Ok(session) => self.terminal.add(session),
                        Err(error) => self.error = format!("The terminal did not start: {error}"),
                    }
                }
                if self.terminal.alive() {
                    if self.terminal.tabs {
                        let left = space.right() - tabs_width(space);
                        let line = Stroke::new(2.0_f32, palette.border);
                        let reach = area.bottom() - 1.0;
                        let edge = egui::Rangef::new(space.top() - 8.0, reach);
                        ui.painter().vline(left + 8.0, edge, line);
                        let list =
                            Rect::from_min_max(egui::pos2(left + 13.0, space.top()), space.max);
                        space.max.x = left;
                        self.terminal
                            .list(&mut ui.new_child(egui::UiBuilder::new().max_rect(list)));
                    }
                    if let Some(url) = self
                        .terminal
                        .screen(&mut ui.new_child(egui::UiBuilder::new().max_rect(space)))
                        && let Err(error) = crate::desktop::open_url(&url)
                    {
                        self.error = error;
                    }
                    return;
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
            self.terminal.sessions.clear();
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
        let session = app.terminal.session().unwrap();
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
            "\x1b[2J\x1b[Hab\t\x1b[31mred\x1b[0m\u{754c}x\u{2192}y\u{2192} \x1b[7m \x1b[0m",
        );
        let session = app.terminal.session().unwrap();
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
                (13, 14, "x", false),
                (14, 15, "\u{2192}", false),
                (15, 17, "y\u{2192}", false),
                (17, 18, "", false),
                (18, 19, "", true),
                (19, 20, "", false),
            ]
        );
        assert_eq!(runs[1].style.fg, Some(Tint::Index(1)));
        // An arrow before a letter shrinks into its cell, the others keep their size.
        let scales: Vec<_> = runs.iter().map(|run| run.scale).collect();
        assert_eq!(scales, [1.0, 1.0, 1.0, 1.0, 8.0 / 11.0, 1.0, 1.0, 1.0, 1.0]);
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
            let Some(session) = app.terminal.session() else {
                return String::new();
            };
            let term = session.term.lock();
            let cell = |line, column| term.grid()[Line(line)][Column(column)].c;
            let row = |line| {
                (0..session.cells.columns)
                    .map(|column| cell(line, column))
                    .collect::<String>()
            };
            (0..session.cells.lines as i32)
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
        let pid = |app: &LiteApp| app.terminal.session().map(|session| session.pid);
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
                .session()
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
        // A second terminal beside it, chosen in the list; a program in the hidden one still counts.
        frame(&ctx, &mut app, SIZE, enter("sleep 60"));
        let new = find(&mut app, "New").center();
        frame(&ctx, &mut app, SIZE, click(new));
        wait(&mut app, "third shell", &|app| {
            app.terminal.sessions.len() == 2 && text(app).contains('$')
        });
        assert_ne!(pid(&app), Some(second));
        assert!(app.terminal.running() && !close(&mut app));
        app.terminal.closing = false;
        app.terminal.end(0);
        assert!(app.terminal.active == 0 && pid(&app) != Some(second));
        wait(&mut app, "ended process", &|_| {
            !std::path::Path::new(&format!("/proc/{second}")).exists()
        });
        std::fs::remove_dir_all(&folder).unwrap();
    }

    /// Lines of the screen as painted, top to bottom.
    fn screen(ctx: &egui::Context, app: &mut LiteApp, size: Vec2) -> Vec<(String, Rect)> {
        painted(&frame(ctx, app, size, Vec::new()))
    }

    #[test]
    fn the_list_switches_ends_and_hides() {
        const SIZE: Vec2 = egui::vec2(1140.0, 800.0);
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.terminal.open = true;
        app.terminal.preview(&ctx);
        app.terminal.sessions[0].name = "first".into();
        app.terminal.sessions[1].name = "second".into();
        feed(&app, "\r\nin the second");
        let find = |app: &mut LiteApp, label: &str| {
            (0..40).for_each(|_| drop(screen(&ctx, app, SIZE)));
            let texts = screen(&ctx, app, SIZE);
            let found = texts.into_iter().filter(|(text, _)| text.trim() == label);
            found
                .map(|(_, rect)| rect)
                .max_by(|a, b| a.left().total_cmp(&b.left()))
        };
        assert!(find(&mut app, "in the second").is_some());
        let row = find(&mut app, "first").expect("the hidden one is listed");
        let press = |app: &mut LiteApp, pos: Pos2| {
            for pressed in [true, false] {
                let button = egui::Event::PointerButton {
                    pos,
                    button: PointerButton::Primary,
                    pressed,
                    modifiers: Modifiers::NONE,
                };
                let events = vec![egui::Event::PointerMoved(pos), button];
                frame(&ctx, app, SIZE, events);
            }
        };
        press(&mut app, row.center());
        assert_eq!(app.terminal.active, 0);
        assert!(find(&mut app, "in the second").is_none());
        assert!(
            ctx.memory(|memory| memory.has_focus(pane())),
            "typing goes to it"
        );
        // `>` hides the list and gives its room to the terminal, `<` shows it again.
        let columns = app.terminal.sessions[0].cells.columns;
        let hide = find(&mut app, ">").expect("a button that hides the list");
        press(&mut app, hide.center());
        assert!(!app.terminal.tabs && find(&mut app, "second").is_none());
        assert!(app.terminal.sessions[0].cells.columns > columns + 10);
        let show = find(&mut app, "<").expect("a button that shows it");
        assert_eq!(show.center().round(), hide.center().round());
        press(&mut app, show.center());
        assert!(app.terminal.tabs);
        // The cross at the end of a row ends that session only.
        let row = find(&mut app, "second").unwrap();
        let cross = egui::pos2(hide.right() - 6.0, row.center().y);
        frame(&ctx, &mut app, SIZE, vec![egui::Event::PointerMoved(cross)]);
        press(&mut app, cross);
        assert_eq!(app.terminal.sessions.len(), 1);
        assert_eq!(app.terminal.sessions[0].name, "first");
        app.terminal.end(0);
        assert!(!app.terminal.alive() && find(&mut app, "No terminal is running.").is_some());
    }

    #[test]
    fn a_size_rests_before_the_shell_hears_of_it() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.terminal.open = true;
        app.terminal.preview(&ctx);
        let size = |height: f32| egui::vec2(1140.0, height);
        let lines = |app: &LiteApp| app.terminal.session().unwrap().cells.lines;
        (0..20).for_each(|_| drop(screen(&ctx, &mut app, size(800.0))));
        let before = lines(&app);
        for step in 1..60 {
            app.terminal.height += 2.5;
            screen(&ctx, &mut app, size(800.0));
            assert_eq!(lines(&app), before, "step {step}");
        }
        (0..10).for_each(|_| drop(screen(&ctx, &mut app, size(800.0))));
        assert!(lines(&app) > before + 8);
    }

    #[test]
    fn history_stays_in_place_under_new_output() {
        const SIZE: Vec2 = egui::vec2(1140.0, 800.0);
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.terminal.open = true;
        app.terminal.preview(&ctx);
        app.terminal.take_focus = true;
        (0..12).for_each(|_| drop(screen(&ctx, &mut app, SIZE)));
        // More than the history keeps, so that its first lines are gone.
        let numbers = |from: usize, to: usize| {
            (from..to)
                .map(|number| format!("\r\nline {number}."))
                .collect::<String>()
        };
        feed(&app, &numbers(0, SCROLLBACK + 100));
        let top = |app: &mut LiteApp| {
            let texts = screen(&ctx, app, SIZE);
            let line = texts
                .into_iter()
                .find(|(text, _)| text.starts_with("line "));
            line.expect("numbered lines").0.trim().to_owned()
        };
        let end = top(&mut app);
        let page = |key| {
            vec![egui::Event::Key {
                key,
                physical_key: None,
                pressed: true,
                repeat: false,
                modifiers: Modifiers::SHIFT,
            }]
        };
        frame(&ctx, &mut app, SIZE, page(Key::PageUp));
        let above = top(&mut app);
        assert_ne!(above, end);
        feed(&app, &numbers(SCROLLBACK + 100, SCROLLBACK + 140));
        assert_eq!(
            top(&mut app),
            above,
            "new output does not move what is read"
        );
        frame(&ctx, &mut app, SIZE, vec![egui::Event::Text("x".into())]);
        assert_ne!(top(&mut app), above, "typing goes back to the prompt");
    }

    #[test]
    fn addresses_are_found_over_the_end_of_a_row() {
        let ctx = egui::Context::default();
        let mut app = LiteApp::with_context(&ctx, true);
        app.terminal.preview(&ctx);
        let long = format!("https://example.com/{}", "a".repeat(90));
        feed(
            &app,
            &format!(
                "\x1b[2J\x1b[H\u{754c} ({long}), end\r\n\
                 \x1b]8;;https://example.org/x\x1b\\hidden\x1b]8;;\x1b\\ plain"
            ),
        );
        let session = app.terminal.session().unwrap();
        let term = session.term.lock();
        let at = |line, column| Point::new(Line(line), Column(column));
        let found = Some((at(0, 4), at(1, 33), long));
        for place in [at(0, 4), at(0, 79), at(1, 0), at(1, 33)] {
            assert_eq!(link_at(&term, place), found, "{place:?}");
        }
        for place in [at(0, 0), at(0, 3), at(1, 34), at(1, 37), at(2, 8)] {
            assert_eq!(link_at(&term, place), None, "{place:?}");
        }
        let marked = Some((at(2, 0), at(2, 5), "https://example.org/x".to_owned()));
        assert_eq!(link_at(&term, at(2, 3)), marked);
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

    /// An `opencode` typed here waits for a server that is gone, so its note goes. One that runs keeps it.
    #[test]
    fn a_dead_opencode_server_is_forgotten() {
        let state = std::env::temp_dir().join(format!("lite-server-{}", std::process::id()));
        let place = state.join("opencode");
        std::fs::create_dir_all(&place).unwrap();
        let note = place.join("service.json");
        let shell = if cfg!(windows) {
            PathBuf::from(std::env::var_os("SystemRoot").unwrap()).join("System32\\cmd.exe")
        } else {
            "/bin/sh".into()
        };
        // A server's own program is called opencode; a shell that got a dead server's number is not.
        let server = place.join(if cfg!(windows) {
            "server.exe"
        } else {
            "server"
        });
        std::fs::copy(&shell, &server).unwrap();
        for (program, kept) in [(&server, true), (&shell, false)] {
            let mut child = std::process::Command::new(program)
                .stdin(std::process::Stdio::piped())
                .stdout(std::process::Stdio::null())
                .spawn()
                .unwrap();
            let written = format!("{{\"pid\":{},\"url\":\"\"}}", child.id());
            std::fs::write(&note, &written).unwrap();
            forget_dead_server(&state);
            assert_eq!(note.is_file(), kept);
            drop(child.stdin.take());
            child.wait().unwrap();
            std::fs::write(&note, &written).unwrap();
            forget_dead_server(&state);
            assert!(!note.exists());
        }
        std::fs::write(&note, "no note of OpenCode").unwrap();
        forget_dead_server(&state);
        assert!(note.is_file(), "what Lite cannot read is not its to remove");
        std::fs::remove_dir_all(&state).unwrap();
    }
}
