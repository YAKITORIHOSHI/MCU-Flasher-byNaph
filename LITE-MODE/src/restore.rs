use eframe::egui::{self, Color32, RichText, Stroke};
use std::fs::{self, Metadata};
use std::io;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver};
use std::thread;
use std::time::Duration;

const URL: &str =
    "https://codeload.github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/tar.gz/refs/heads/main";
const ARCHIVE: &str = "main.tar.gz";
const EXCLUDED: [&str; 2] = ["installers", "MCU_Flasher_APK"];
const MISSING: &str = "MCU Flasher's files are missing next to this program.";
const FAILED: &str =
    "MCU Flasher could not be downloaded again. Check the internet connection, then start again.";
const PAPER: Color32 = Color32::from_rgb(246, 243, 232);
const INK: Color32 = Color32::from_rgb(23, 25, 24);

const REQUIRED: &[&str] = &[
    #[cfg(windows)]
    "LAUNCHER/WINDOWS.exe",
    #[cfg(windows)]
    "direct/windows/run.vbs",
    #[cfg(windows)]
    "src/python-runtime/python.exe",
    #[cfg(not(windows))]
    "direct/ubuntu/run.sh",
    #[cfg(not(windows))]
    "direct/ubuntu/launch.py",
    "src/modules/bootstrap.py",
    "mcu_flash_gui.py",
    "main/core/config.py",
];

fn main_missing(root: &Path) -> bool {
    REQUIRED.iter().any(|file| !root.join(file).is_file())
}

pub fn main_ready(root: &Path) -> bool {
    if !main_missing(root) {
        return true;
    }
    let blocked = !matches!(root.join(".git").symlink_metadata(), Err(error) if error.kind() == io::ErrorKind::NotFound)
        || std::env::var_os("MCU_FLASH_GUI_SKIP_UPDATES").is_some_and(|value| value == "1");
    let cancelled = AtomicBool::new(false);
    let mut restored = false;
    thread::scope(|scope| {
        let (send, receive) = mpsc::channel();
        let stop = &cancelled;
        let options = eframe::NativeOptions {
            viewport: egui::ViewportBuilder::default()
                .with_inner_size([420.0, 120.0])
                .with_decorations(false)
                .with_resizable(false)
                .with_transparent(true)
                .with_icon(crate::ui::app_icon()),
            centered: true,
            ..Default::default()
        };
        let window = eframe::run_native(
            "MCU Lite",
            options,
            Box::new(|cc| {
                let mut fonts = egui::FontDefinitions::default();
                fonts.font_data.insert(
                    "lite-body".into(),
                    egui::FontData::from_static(include_bytes!(
                        "../../src/fonts/Montserrat/static/Montserrat-Regular.ttf"
                    ))
                    .into(),
                );
                fonts
                    .families
                    .entry(egui::FontFamily::Proportional)
                    .or_default()
                    .insert(0, "lite-body".into());
                cc.egui_ctx.set_fonts(fonts);
                cc.egui_ctx.set_visuals(egui::Visuals::light());
                if !blocked {
                    let ctx = cc.egui_ctx.clone();
                    scope.spawn(move || {
                        let result = restore(root, stop, || {
                            let _ = send.send(Progress::PuttingBack);
                            ctx.request_repaint();
                        });
                        let _ = send.send(Progress::Finished(
                            result.map_err(|error| format!("{FAILED}\n{error}")),
                        ));
                        ctx.request_repaint();
                    });
                }
                let progress = if blocked {
                    Progress::Finished(Err(MISSING.into()))
                } else {
                    Progress::Downloading
                };
                Ok(Box::new(RestoreWindow {
                    receive,
                    progress,
                    restored: &mut restored,
                }))
            }),
        );
        stop.store(true, Ordering::Relaxed);
        if let Err(error) = window {
            eprintln!("{MISSING}\n{error}");
        }
    });
    restored
}

enum Progress {
    Downloading,
    PuttingBack,
    Finished(Result<(), String>),
}

struct RestoreWindow<'a> {
    receive: Receiver<Progress>,
    progress: Progress,
    restored: &'a mut bool,
}

impl eframe::App for RestoreWindow<'_> {
    fn clear_color(&self, _: &egui::Visuals) -> [f32; 4] {
        [0.0; 4]
    }

    fn update(&mut self, ctx: &egui::Context, _: &mut eframe::Frame) {
        if ctx.input(|input| input.viewport().close_requested()) {
            return;
        }
        if let Some(progress) = self.receive.try_iter().last() {
            self.progress = progress;
        }
        let mut on_close_button = false;
        egui::CentralPanel::default()
            .frame(
                egui::Frame::new()
                    .fill(PAPER)
                    .stroke(Stroke::new(2.0_f32, INK))
                    .corner_radius(crate::ui::FRAMELESS_RADIUS)
                    .inner_margin(12),
            )
            .show(ctx, |ui| {
                let message = match &self.progress {
                    Progress::Downloading => "MCU Flasher is missing. Downloading it again…",
                    Progress::PuttingBack => "Putting the files back…",
                    Progress::Finished(Ok(())) => {
                        *self.restored = true;
                        ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                        return;
                    }
                    Progress::Finished(Err(error)) => {
                        egui::ScrollArea::vertical()
                            .max_height(62.0)
                            .show(ui, |ui| {
                                ui.label(RichText::new(error).color(INK));
                            });
                        let close = ui.button(RichText::new("Close").color(INK));
                        on_close_button = close.contains_pointer();
                        if close.clicked() {
                            ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                        }
                        return;
                    }
                };
                ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                    ui.add(egui::Spinner::new().size(18.0).color(INK));
                    ui.label(RichText::new(message).color(INK));
                });
            });
        if !on_close_button && ctx.input(|input| input.pointer.primary_pressed()) {
            ctx.send_viewport_cmd(egui::ViewportCommand::StartDrag);
        }
    }
}

fn restore(root: &Path, cancelled: &AtomicBool, putting_back: impl FnOnce()) -> io::Result<()> {
    check_cancelled(cancelled)?;
    let temp = root.join("temp");
    if !ensure_directory(&temp)? {
        return Err(io::Error::other("Could not open the download folder."));
    }
    let stage = temp.join(format!("restore-{}", std::process::id()));
    fs::create_dir(&stage)?;
    let result = (|| {
        let files = stage.join("files");
        fs::create_dir(&files)?;
        #[cfg(windows)]
        let system =
            Path::new(&std::env::var_os("SystemRoot").unwrap_or_else(|| r"C:\Windows".into()))
                .join("System32");
        #[cfg(windows)]
        let mut download = Command::new(system.join("curl.exe"));
        #[cfg(windows)]
        download.args([
            "--disable",
            "--fail",
            "--location",
            "--silent",
            "--show-error",
            "--connect-timeout",
            "20",
            "--speed-limit",
            "1",
            "--speed-time",
            "60",
            "--retry",
            "2",
            "--output",
            ARCHIVE,
            URL,
        ]);
        #[cfg(not(windows))]
        let mut download = Command::new("/usr/bin/python3");
        #[cfg(not(windows))]
        download.args(["-I", "-c", "import shutil, sys, urllib.request\nwith urllib.request.urlopen(sys.argv[1], timeout=60) as response, open(sys.argv[2], 'wb') as output:\n    shutil.copyfileobj(response, output)", URL, ARCHIVE]);
        run_tool(download.current_dir(&stage), &stage, cancelled)?;
        putting_back();
        #[cfg(windows)]
        let mut tar = Command::new(system.join("tar.exe"));
        #[cfg(not(windows))]
        let mut tar = Command::new("/usr/bin/tar");
        tar.current_dir(&files)
            .env_remove("TAR_OPTIONS")
            .arg("-xzf")
            .arg(Path::new("..").join(ARCHIVE))
            .args([
                "--strip-components=1",
                "--no-same-owner",
                "--no-same-permissions",
            ]);
        for folder in EXCLUDED {
            tar.arg(format!("--exclude=*/{folder}"));
        }
        run_tool(&mut tar, &stage, cancelled)?;
        put_files_back(&files, root, root, cancelled)?;
        if main_missing(root) {
            return Err(io::Error::other(MISSING));
        }
        Ok(())
    })();
    result.and(fs::remove_dir_all(stage))
}

fn check_cancelled(cancelled: &AtomicBool) -> io::Result<()> {
    if cancelled.load(Ordering::Relaxed) {
        return Err(io::Error::other("Download stopped."));
    }
    Ok(())
}

fn run_tool(command: &mut Command, stage: &Path, cancelled: &AtomicBool) -> io::Result<()> {
    check_cancelled(cancelled)?;
    let log = stage.join("error.txt");
    command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(fs::File::create(&log)?);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    #[cfg(not(windows))]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    let mut child = command.spawn()?;
    let status = loop {
        if let Err(error) = check_cancelled(cancelled) {
            break Err(error);
        }
        match child.try_wait() {
            Ok(Some(status)) => break Ok(status),
            Ok(None) => thread::sleep(Duration::from_millis(50)),
            Err(error) => break Err(error),
        }
    }
    .inspect_err(|_| {
        #[cfg(not(windows))]
        {
            unsafe extern "C" {
                fn kill(pid: i32, signal: i32) -> i32;
            }
            // SAFETY: the unreaped child still owns the group, including tar's decompressor.
            unsafe {
                kill(-(child.id() as i32), 9);
            }
        }
        let _ = child.kill();
        let _ = child.wait();
    })?;
    if status.success() {
        return Ok(());
    }
    let diagnostic = fs::read(log)?;
    let text = String::from_utf8_lossy(&diagnostic);
    Err(io::Error::other(
        text.lines()
            .rev()
            .map(str::trim)
            .find(|line| !line.is_empty())
            .map_or_else(
                || format!("The repair program stopped ({status})."),
                str::to_owned,
            ),
    ))
}

fn ordinary(metadata: &Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        metadata.file_attributes() & 0x400 == 0 // FILE_ATTRIBUTE_REPARSE_POINT
    }
    #[cfg(not(windows))]
    {
        !metadata.file_type().is_symlink()
    }
}

fn ensure_directory(folder: &Path) -> io::Result<bool> {
    match fs::create_dir(folder) {
        Ok(()) => Ok(true),
        Err(error) if error.kind() == io::ErrorKind::AlreadyExists => {
            let metadata = folder.symlink_metadata()?;
            Ok(ordinary(&metadata) && metadata.is_dir())
        }
        Err(error) => Err(error),
    }
}

fn restore_folders(root: &Path, folder: &Path) -> io::Result<bool> {
    if folder == root {
        return Ok(true);
    }
    Ok(
        restore_folders(root, folder.parent().expect("restore folder under root"))?
            && ensure_directory(folder)?,
    )
}

fn put_files_back(
    source: &Path,
    root: &Path,
    folder: &Path,
    cancelled: &AtomicBool,
) -> io::Result<()> {
    for entry in fs::read_dir(source)? {
        check_cancelled(cancelled)?;
        let entry = entry?;
        let name = entry.file_name();
        if EXCLUDED
            .iter()
            .any(|excluded| name.eq_ignore_ascii_case(excluded))
        {
            continue;
        }
        let metadata = entry.metadata()?;
        if !ordinary(&metadata) {
            continue;
        }
        let target = folder.join(name);
        if metadata.is_dir() {
            put_files_back(&entry.path(), root, &target, cancelled)?;
        } else if metadata.is_file()
            && restore_folders(root, folder)?
            && target.symlink_metadata().is_err()
        {
            fs::rename(entry.path(), target)?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    struct Fixture(PathBuf);

    impl Fixture {
        fn new(name: &str) -> Self {
            let folder =
                std::env::temp_dir().join(format!("lite-restore-{name}-{}", std::process::id()));
            fs::create_dir(&folder).unwrap();
            Self(folder)
        }
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn write(root: &Path, name: &str, content: &str) {
        let file = root.join(name);
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::write(file, content).unwrap();
    }

    #[test]
    fn restore_requires_each_main_file() {
        let root = Fixture::new("required");
        assert!(main_missing(&root.0));
        for file in REQUIRED {
            write(&root.0, file, "main");
        }
        assert!(!main_missing(&root.0));
        for file in REQUIRED {
            let path = root.0.join(file);
            fs::remove_file(&path).unwrap();
            fs::create_dir(&path).unwrap();
            assert!(main_missing(&root.0), "{file} is a directory");
            fs::remove_dir(path).unwrap();
            write(&root.0, file, "main");
        }
    }

    #[test]
    fn restore_moves_only_missing_regular_files() {
        let fixture = Fixture::new("move");
        let root = fixture.0.join("root");
        let staged = fixture.0.join("stage");
        write(&root, "src/existing", "keep");
        write(&staged, "src/existing", "replace");
        write(&staged, "src/dbs/source_revision.json", "move");
        write(&staged, "installers/tool", "skip");
        write(&staged, "MCU_Flasher_APK/app", "skip");
        #[cfg(not(windows))]
        std::os::unix::fs::symlink(staged.join("src/existing"), staged.join("link")).unwrap();
        put_files_back(&staged, &root, &root, &AtomicBool::new(false)).unwrap();
        assert_eq!(
            fs::read_to_string(root.join("src/existing")).unwrap(),
            "keep"
        );
        assert_eq!(
            fs::read_to_string(root.join("src/dbs/source_revision.json")).unwrap(),
            "move"
        );
        assert!(!staged.join("src/dbs/source_revision.json").exists());
        for name in ["installers", "MCU_Flasher_APK", "link"] {
            assert!(!root.join(name).exists());
        }
    }
}
