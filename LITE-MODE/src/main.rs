#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]

mod ansi;
mod bridge;
mod desktop;
mod glyphs;
mod links;
mod preferences;
mod restore;
mod ui;

fn main() -> eframe::Result {
    let args: Vec<_> = std::env::args().collect();
    let startup_error = match desktop::bootstrap(&args) {
        Ok(true) => return Ok(()),
        Ok(false) => None,
        Err(error) => Some(error),
    };
    let preview = args.iter().any(|arg| arg == "--preview");
    // Open as the window was left; previews never read or write that state.
    let left = if preview {
        preferences::Preferences::default()
    } else {
        preferences::directory()
            .map(|folder| preferences::load(&folder))
            .unwrap_or_default()
    };
    let size = if preview {
        args.windows(2)
            .find(|pair| pair[0] == "--preview-size")
            .and_then(|pair| pair[1].split_once('x'))
            .and_then(|(w, h)| Some([w.parse::<f32>().ok()?, h.parse::<f32>().ok()?]))
            .filter(|size| size[0].is_finite() && size[1].is_finite())
            .map(|size| [size[0].clamp(360.0, 3840.0), size[1].clamp(240.0, 2160.0)])
            .unwrap_or(preferences::DEFAULT_SIZE)
    } else {
        [left.width, left.height]
    };
    // Round corners need a see-through window; a display without one still gets the window.
    let open = |transparent: bool| {
        let options = eframe::NativeOptions {
            viewport: eframe::egui::ViewportBuilder::default()
                .with_title("MCU Lite")
                .with_app_id("dev.naph.mcuflasher.lite")
                .with_inner_size(size)
                .with_maximized(left.maximized)
                .with_min_inner_size([360.0, 240.0])
                .with_clamp_size_to_monitor_size(true)
                .with_decorations(false)
                .with_transparent(transparent)
                .with_icon(ui::app_icon()),
            renderer: eframe::Renderer::Glow,
            ..Default::default()
        };
        let startup_error = startup_error.clone();
        eframe::run_native(
            "MCU Lite",
            options,
            Box::new(move |cc| Ok(Box::new(ui::LiteApp::new(cc, startup_error)))),
        )
    };
    match open(true) {
        Err(eframe::Error::NoGlutinConfigs(..)) => open(false),
        result => result,
    }
}
