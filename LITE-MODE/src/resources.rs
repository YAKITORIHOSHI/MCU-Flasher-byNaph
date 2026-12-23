//! Installed resources and an in-process, read-only sample viewer.
use super::code::{CodeView, Language, field};
use super::{Palette, Tone, action_row, bold, button, picker_row};
use eframe::egui::{self, RichText};
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Default, Deserialize)]
struct InstalledLibrary {
    id: String,
    name: String,
    version: String,
    origin: String,
    description: String,
    #[serde(skip)]
    search: String,
}

#[derive(Default, Deserialize)]
struct InstalledBoard {
    name: String,
    platform: String,
    mcu: String,
    #[serde(default)]
    id: String,
    frameworks: Vec<String>,
    #[serde(skip)]
    search: String,
}

#[derive(Default, Deserialize)]
struct Sample {
    id: String,
    name: String,
}

/// A MicroPython sample that ships inside Lite, so it reads offline.
pub(super) struct BundledSample {
    group: &'static str,
    title: &'static str,
    code: &'static str,
}

pub(super) const MICROPYTHON_SAMPLES: &[BundledSample] = &[
    BundledSample {
        group: "Digital I/O",
        title: "Digital Write: blink",
        code: include_str!("../assets/micropython/01_digital_write.py"),
    },
    BundledSample {
        group: "Digital I/O",
        title: "Digital Read: button",
        code: include_str!("../assets/micropython/02_digital_read.py"),
    },
    BundledSample {
        group: "Digital I/O",
        title: "Button interrupt",
        code: include_str!("../assets/micropython/03_button_interrupt.py"),
    },
    BundledSample {
        group: "Analog",
        title: "Analog Read: potentiometer",
        code: include_str!("../assets/micropython/04_analog_read.py"),
    },
    BundledSample {
        group: "Analog",
        title: "Analog Write: PWM fade",
        code: include_str!("../assets/micropython/05_analog_write.py"),
    },
    BundledSample {
        group: "Analog",
        title: "Servo angle",
        code: include_str!("../assets/micropython/06_servo.py"),
    },
    BundledSample {
        group: "Python on an MCU",
        title: "Types of imports",
        code: include_str!("../assets/micropython/07_imports.py"),
    },
    BundledSample {
        group: "Python on an MCU",
        title: "Functions",
        code: include_str!("../assets/micropython/08_functions.py"),
    },
    BundledSample {
        group: "Python on an MCU",
        title: "Classes: LED and button",
        code: include_str!("../assets/micropython/09_classes.py"),
    },
    BundledSample {
        group: "Python on an MCU",
        title: "Data types",
        code: include_str!("../assets/micropython/10_data_types.py"),
    },
    BundledSample {
        group: "Python on an MCU",
        title: "Errors and cleanup",
        code: include_str!("../assets/micropython/11_errors_and_cleanup.py"),
    },
    BundledSample {
        group: "Python on an MCU",
        title: "Board information",
        code: include_str!("../assets/micropython/12_board_info.py"),
    },
    BundledSample {
        group: "Timing",
        title: "Ticks and the clock",
        code: include_str!("../assets/micropython/13_ticks_and_clock.py"),
    },
    BundledSample {
        group: "Timing",
        title: "Hardware timer",
        code: include_str!("../assets/micropython/14_hardware_timer.py"),
    },
    BundledSample {
        group: "Timing",
        title: "asyncio tasks",
        code: include_str!("../assets/micropython/15_asyncio_tasks.py"),
    },
    BundledSample {
        group: "Timing",
        title: "Deep sleep",
        code: include_str!("../assets/micropython/16_deep_sleep.py"),
    },
    BundledSample {
        group: "Communication",
        title: "Serial monitor commands",
        code: include_str!("../assets/micropython/17_serial_monitor.py"),
    },
    BundledSample {
        group: "Communication",
        title: "UART",
        code: include_str!("../assets/micropython/18_uart.py"),
    },
    BundledSample {
        group: "Communication",
        title: "I2C scan",
        code: include_str!("../assets/micropython/19_i2c_scan.py"),
    },
    BundledSample {
        group: "Communication",
        title: "SPI",
        code: include_str!("../assets/micropython/20_spi.py"),
    },
    BundledSample {
        group: "Sensors and outputs",
        title: "DHT11 / DHT22",
        code: include_str!("../assets/micropython/21_dht_sensor.py"),
    },
    BundledSample {
        group: "Sensors and outputs",
        title: "HC-SR04 distance",
        code: include_str!("../assets/micropython/22_ultrasonic.py"),
    },
    BundledSample {
        group: "Sensors and outputs",
        title: "NeoPixel rainbow",
        code: include_str!("../assets/micropython/23_neopixel.py"),
    },
    BundledSample {
        group: "Sensors and outputs",
        title: "Capacitive touch",
        code: include_str!("../assets/micropython/24_touch.py"),
    },
    BundledSample {
        group: "Network and files",
        title: "Wi-Fi connect and scan",
        code: include_str!("../assets/micropython/25_wifi.py"),
    },
    BundledSample {
        group: "Network and files",
        title: "Web server",
        code: include_str!("../assets/micropython/26_web_server.py"),
    },
    BundledSample {
        group: "Network and files",
        title: "Files and JSON settings",
        code: include_str!("../assets/micropython/27_files_and_json.py"),
    },
];

/// How a list fits its place: stacked above its code, or a column of this height.
#[derive(Clone, Copy)]
pub(super) enum Fit {
    Stacked,
    Column(f32),
}

impl Fit {
    /// A stacked list ends with its rows; a column keeps its whole height.
    fn shrinks(self) -> bool {
        matches!(self, Self::Stacked)
    }

    /// Rows may use this much; `used` is what the column already spent.
    fn list_height(self, used: f32) -> f32 {
        match self {
            Self::Stacked => 300.0,
            Self::Column(height) => (height - used).max(48.0),
        }
    }
}

#[derive(Default)]
pub(super) struct ResourceBrowser {
    pub open: bool,
    pub loaded: bool,
    token: u64,
    loading: bool,
    error: String,
    libraries: Vec<InstalledLibrary>,
    boards: Vec<InstalledBoard>,
    samples: Vec<Sample>,
    query: String,
    sample_query: String,
    library: String,
    library_name: String,
    /// The chosen sample file.
    code: CodeView,
    /// Lite's bundled MicroPython samples rather than installed libraries.
    micropython: bool,
}

impl ResourceBrowser {
    pub fn micropython() -> Self {
        Self {
            micropython: true,
            ..Self::default()
        }
    }

    /// The bundled MicroPython samples by group; the chosen one's code below or beside.
    pub fn bundled(&mut self, ui: &mut egui::Ui, fit: Fit) {
        let palette = Palette::from_context(ui.ctx());
        let top = ui.cursor().top();
        ui.add(
            field(&mut self.sample_query)
                .hint_text("Filter samples")
                .desired_width(f32::INFINITY),
        );
        let query = self.sample_query.to_lowercase();
        let rows: Vec<_> = MICROPYTHON_SAMPLES
            .iter()
            .filter(|sample| {
                sample.title.to_lowercase().contains(&query)
                    || sample.group.to_lowercase().contains(&query)
            })
            .collect();
        let height = match fit {
            Fit::Stacked if !self.code.id.is_empty() => 150.0,
            _ => fit.list_height(ui.cursor().top() - top),
        };
        let mut selected = None;
        egui::ScrollArea::vertical()
            .id_salt("micropython-samples")
            .auto_shrink([false, fit.shrinks()])
            .min_scrolled_height(height)
            .max_height(height)
            .show(ui, |ui| {
                let mut group = "";
                for sample in &rows {
                    if sample.group != group {
                        group = sample.group;
                        ui.add_space(4.0);
                        ui.label(
                            RichText::new(group.to_uppercase())
                                .font(bold(10.5))
                                .color(palette.muted),
                        );
                    }
                    if file_row(ui, sample.title, sample.title == self.code.id).clicked() {
                        selected = Some(*sample);
                    }
                }
                if rows.is_empty() {
                    ui.label("No sample matches the filter.");
                }
            });
        if let Some(sample) = selected {
            self.show_sample(sample);
        }
        if matches!(fit, Fit::Stacked) && !self.code.id.is_empty() {
            ui.separator();
            self.code_view(ui, Fit::Stacked);
        }
    }

    /// Read one bundled sample; also what a visual preview opens with.
    pub fn show_sample(&mut self, sample: &BundledSample) {
        self.code.id = sample.title.into();
        self.code.name = sample.title.into();
        self.code.text = sample.code.into();
        self.code.language = Language::Python;
        self.code.changed();
    }

    fn request(&mut self, command: &str) -> Value {
        self.token += 1;
        self.loading = true;
        self.error.clear();
        json!({"cmd": command, "token": self.token})
    }

    pub fn refresh(&mut self) -> Value {
        self.loaded = true;
        self.request("resources")
    }

    pub fn showing_source(&self) -> bool {
        !self.code.id.is_empty()
    }

    pub fn escape_find(&mut self, ctx: &egui::Context) -> bool {
        self.code.escape_find(ctx)
    }

    pub fn preview(&mut self, code: bool) {
        self.open = true;
        self.loaded = true;
        self.libraries = vec![InstalledLibrary {
            id: "preview".into(),
            name: "Blink library".into(),
            version: "1.0.0".into(),
            origin: "Main".into(),
            description: "Synthetic library preview".into(),
            search: "blink library main synthetic library preview".into(),
        }];
        self.boards = vec![InstalledBoard {
            name: "Arduino Uno [atmelavr:uno]".into(),
            platform: "atmelavr".into(),
            mcu: "ATmega328P".into(),
            id: "uno".into(),
            frameworks: vec!["arduino".into()],
            search: "arduino uno atmelavr uno atmega328p".into(),
        }];
        if code {
            self.library = "preview".into();
            self.library_name = "Blink library".into();
            self.samples = vec![
                Sample {
                    id: "demo".into(),
                    name: "examples/Blink/Blink.ino".into(),
                },
                Sample {
                    id: "header".into(),
                    name: "examples/Blink/pins.h".into(),
                },
            ];
            self.code.id = "demo".into();
            self.code.name = "examples/Blink/Blink.ino".into();
            self.code.language = Language::Cpp;
            self.code.text = "#include <Arduino.h>\n\nvoid setup() {\n    pinMode(LED_BUILTIN, OUTPUT);\n}\n\nvoid loop() {\n    digitalWrite(LED_BUILTIN, HIGH);\n    delay(500);\n    digitalWrite(LED_BUILTIN, LOW);\n    delay(500);\n}\n".into();
        }
    }

    pub fn event(&mut self, name: &str, data: &Value) {
        if data["token"].as_u64() != Some(self.token) {
            return;
        }
        let reset = data["reset"].as_bool().unwrap_or(false);
        match name {
            "resources:libraries" => {
                if reset {
                    self.libraries.clear();
                }
                self.libraries.extend(
                    serde_json::from_value::<Vec<InstalledLibrary>>(data["items"].clone())
                        .unwrap_or_default()
                        .into_iter()
                        .map(|mut item| {
                            item.search =
                                format!("{} {} {}", item.name, item.origin, item.description)
                                    .to_lowercase();
                            item
                        }),
                );
            }
            "resources:boards" => {
                if reset {
                    self.boards.clear();
                }
                self.boards.extend(
                    serde_json::from_value::<Vec<InstalledBoard>>(data["items"].clone())
                        .unwrap_or_default()
                        .into_iter()
                        .map(|mut item| {
                            item.search =
                                format!("{} {} {} {}", item.name, item.platform, item.mcu, item.id)
                                    .to_lowercase();
                            item
                        }),
                );
            }
            "resources:samples" => {
                if reset {
                    self.samples.clear();
                }
                self.samples.extend(
                    serde_json::from_value::<Vec<Sample>>(data["items"].clone())
                        .unwrap_or_default(),
                );
            }
            "resources:source" => {
                if reset {
                    self.code.text.clear();
                }
                if let Some(items) = data["items"].as_array() {
                    for item in items {
                        self.code.id = item["id"].as_str().unwrap_or_default().into();
                        self.code.name = item["name"].as_str().unwrap_or_default().into();
                        self.code.language = Language::of(&self.code.name);
                        self.code
                            .text
                            .push_str(item["text"].as_str().unwrap_or_default());
                    }
                }
                if data["done"].as_bool().unwrap_or(false) {
                    self.code.changed();
                }
            }
            "resources:loaded" => self.loading = false,
            "resources:error" => {
                self.loading = false;
                self.error = data["message"]
                    .as_str()
                    .unwrap_or("Resource scan failed")
                    .into();
            }
            _ => {}
        }
    }

    pub fn show(&mut self, ui: &mut egui::Ui, boards: bool, idle: bool, fit: Fit) -> Vec<Value> {
        let palette = Palette::from_context(ui.ctx());
        let top = ui.cursor().top();
        let mut commands = vec![];
        if !boards && !self.library.is_empty() {
            self.sample_view(ui, &mut commands, fit);
            return commands;
        }
        action_row(ui, ui.available_width() < 330.0, 34.0, |ui| {
            ui.label(
                RichText::new(if boards {
                    "Downloaded boards"
                } else {
                    "Installed libraries"
                })
                .strong(),
            );
            if button(ui, "Refresh", "", Tone::Secondary, egui::vec2(100.0, 34.0)).clicked() {
                commands.push(self.refresh());
            }
        });
        if self.loading {
            ui.label("Reading installed resources…");
        }
        if !self.error.is_empty() {
            ui.colored_label(palette.log_color(super::LogTone::Error), &self.error);
        }
        let filter = ui.add(
            field(&mut self.query)
                .hint_text(if boards {
                    "Filter board, platform or MCU (Ctrl+F)"
                } else {
                    "Filter installed libraries (Ctrl+F)"
                })
                .desired_width(f32::INFINITY),
        );
        if ui.input_mut(|input| input.consume_key(egui::Modifiers::CTRL, egui::Key::F)) {
            filter.request_focus();
        }
        let query = self.query.to_lowercase();
        if boards {
            let rows: Vec<_> = self
                .boards
                .iter()
                .filter(|item| item.search.contains(&query))
                .collect();
            ui.label(format!("{} downloaded board definitions", rows.len()));
            egui::ScrollArea::vertical()
                .id_salt("installed-boards")
                .auto_shrink([false, fit.shrinks()])
                .max_height(fit.list_height(ui.cursor().top() - top))
                .show_rows(ui, 48.0, rows.len(), |ui, range| {
                    for index in range {
                        let item = rows[index];
                        let detail = format!(
                            "{} / {} / {} · {}",
                            item.platform,
                            item.mcu,
                            item.id,
                            item.frameworks.join(", ")
                        );
                        let response = ui
                            .add_enabled_ui(idle, |ui| {
                                picker_row(ui, &item.name, &detail, "", false)
                            })
                            .inner;
                        if response.clicked() {
                            commands.push(json!({"cmd": "board", "name": item.name}));
                        }
                    }
                });
            if self.boards.is_empty() && !self.loading {
                ui.label("Bootstrap prepares the configured boards. Choose a board in Connection to prepare another exact target automatically on Compile.");
            }
        } else {
            let rows: Vec<_> = self
                .libraries
                .iter()
                .filter(|item| item.search.contains(&query))
                .collect();
            ui.label(format!(
                "{} installed libraries · select a library for its sample files",
                rows.len()
            ));
            let mut selected = None;
            egui::ScrollArea::vertical()
                .id_salt("installed-libraries")
                .auto_shrink([false, fit.shrinks()])
                .max_height(fit.list_height(ui.cursor().top() - top))
                .show_rows(ui, 48.0, rows.len(), |ui, range| {
                    for index in range {
                        let item = rows[index];
                        let detail = format!("{} · {}", item.version, item.origin);
                        if picker_row(ui, &item.name, &detail, "", false).clicked() {
                            selected = Some((item.id.clone(), item.name.clone()));
                        }
                    }
                });
            if let Some((id, name)) = selected {
                self.library = id;
                self.library_name = name;
                self.samples.clear();
                self.code.id.clear();
                self.sample_query.clear();
                let mut request = self.request("samples");
                request["library"] = json!(self.library);
                commands.push(request);
            }
            if self.libraries.is_empty() && !self.loading {
                ui.label("No installed libraries found. Use Find more to install one.");
            }
        }
        commands
    }

    fn sample_view(&mut self, ui: &mut egui::Ui, commands: &mut Vec<Value>, fit: Fit) {
        let top = ui.cursor().top();
        if button(
            ui,
            "All libraries",
            "",
            Tone::Secondary,
            egui::vec2(140.0, 32.0),
        )
        .clicked()
        {
            self.library.clear();
            self.code.id.clear();
            return;
        }
        ui.add(egui::Label::new(RichText::new(&self.library_name).font(bold(14.0))).truncate());
        ui.add(
            field(&mut self.sample_query)
                .hint_text("Filter all sample files")
                .desired_width(f32::INFINITY),
        );
        let query = self.sample_query.to_lowercase();
        let rows: Vec<_> = self
            .samples
            .iter()
            .filter(|sample| sample.name.to_lowercase().contains(&query))
            .collect();
        ui.label(format!("{} sample files", rows.len()));
        let mut selected = None;
        let height = match fit {
            Fit::Stacked if !self.code.id.is_empty() => 112.0,
            _ => fit.list_height(ui.cursor().top() - top),
        };
        egui::ScrollArea::vertical()
            .id_salt("sample-files")
            .auto_shrink([false, fit.shrinks()])
            .min_scrolled_height(height)
            .max_height(height)
            .show_rows(ui, FILE_ROW_HEIGHT, rows.len(), |ui, range| {
                for index in range {
                    let item = rows[index];
                    if file_row(ui, &item.name, item.id == self.code.id).clicked() {
                        selected = Some(item.id.clone());
                    }
                }
            });
        if let Some(id) = selected {
            self.code.id = id.clone();
            self.code.name = self
                .samples
                .iter()
                .find(|sample| sample.id == id)
                .map(|sample| sample.name.clone())
                .unwrap_or_default();
            self.code.text.clear();
            self.code.changed();
            let mut request = self.request("sample_source");
            request["sample"] = json!(id);
            commands.push(request);
        }
        if self.samples.is_empty() && !self.loading {
            ui.label("This library has no sample files.");
        }
        if matches!(fit, Fit::Stacked) && !self.code.id.is_empty() && !self.loading {
            ui.separator();
            self.code_view(ui, Fit::Stacked);
        }
        if self.loading {
            ui.label("Reading sample files…");
        }
        if !self.error.is_empty() {
            ui.label(&self.error);
        }
    }

    /// The right column: the chosen sample, or what to choose.
    pub fn code_pane(&mut self, ui: &mut egui::Ui) {
        if self.code.id.is_empty() || self.loading {
            let palette = Palette::from_context(ui.ctx());
            let text = if self.micropython {
                "Choose a sample to read its code here. Copy code, then paste it into your sketch's main.py."
            } else if !self.code.id.is_empty() {
                "Reading sample files…"
            } else if self.library.is_empty() {
                "Choose a library, then one of its sample files, to read the code here."
            } else {
                "Choose a sample file to read its code here."
            };
            ui.add_space(8.0);
            ui.label(RichText::new(text).color(palette.muted));
            return;
        }
        let height = ui.available_height();
        self.code_view(ui, Fit::Column(height));
    }

    fn code_view(&mut self, ui: &mut egui::Ui, fit: Fit) {
        let palette = Palette::from_context(ui.ctx());
        let top = ui.cursor().top();
        ui.horizontal(|ui| {
            let count = self.code.count();
            let reserved = if count.is_empty() { 0.0 } else { 124.0 };
            let width = (ui.available_width() - reserved).max(40.0);
            ui.allocate_ui_with_layout(
                egui::vec2(width, 18.0),
                egui::Layout::left_to_right(egui::Align::Center),
                |ui| {
                    ui.set_min_width(width);
                    let name = RichText::new(&self.code.name).font(bold(14.0));
                    ui.add(egui::Label::new(name).truncate());
                },
            );
            if !count.is_empty() {
                ui.label(RichText::new(count).color(palette.muted));
            }
        });
        self.code.tools(ui, true);
        let chrome = 20.0; // The frame's margins and rim.
        let reading = match fit {
            // A short window scrolls to the code, which then nearly fills it.
            Fit::Stacked => (ui.ctx().content_rect().height() - 130.0).clamp(96.0, 340.0),
            Fit::Column(height) => (height - (ui.cursor().top() - top) - chrome)
                .max(80.0)
                .floor(),
        };
        self.code.code(ui, reading, fit.shrinks(), false);
    }
}

const FILE_ROW_HEIGHT: f32 = 32.0;
/// One file; its exact height keeps long lists aligned while scrolling.
pub(super) fn file_row(ui: &mut egui::Ui, name: &str, selected: bool) -> egui::Response {
    let palette = Palette::from_context(ui.ctx());
    let (rect, response) = ui.allocate_exact_size(
        egui::vec2(ui.available_width(), FILE_ROW_HEIGHT),
        egui::Sense::click(),
    );
    let mut cut = false;
    if ui.is_rect_visible(rect) {
        if selected || response.hovered() {
            let fill = if selected {
                ui.visuals().selection.bg_fill
            } else {
                palette.highlight
            };
            ui.painter().rect(
                rect,
                0,
                fill,
                egui::Stroke::new(if selected { 2.0_f32 } else { 1.0_f32 }, palette.border),
                egui::StrokeKind::Inside,
            );
        }
        let galley = egui::WidgetText::from(RichText::new(name).color(palette.ink)).into_galley(
            ui,
            Some(egui::TextWrapMode::Truncate),
            (rect.width() - 20.0).max(1.0),
            egui::TextStyle::Body,
        );
        cut = galley.elided;
        let top = rect.center().y - galley.size().y * 0.5;
        ui.painter()
            .galley(egui::pos2(rect.left() + 10.0, top), galley, palette.ink);
    }
    response.widget_info(|| {
        egui::WidgetInfo::selected(
            egui::WidgetType::SelectableLabel,
            ui.is_enabled(),
            selected,
            name,
        )
    });
    let response = response.on_hover_cursor(egui::CursorIcon::PointingHand);
    if cut {
        response.on_hover_text(name)
    } else {
        response
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bundled_micropython_samples_are_grouped() {
        let mut titles = std::collections::HashSet::new();
        let mut groups: Vec<&str> = Vec::new();
        for sample in MICROPYTHON_SAMPLES {
            assert!(titles.insert(sample.title), "{} twice", sample.title);
            assert!(sample.code.contains("import"), "{}", sample.title);
            if groups.last() != Some(&sample.group) {
                assert!(!groups.contains(&sample.group), "{} is split", sample.group);
                groups.push(sample.group);
            }
        }
        assert!(MICROPYTHON_SAMPLES.len() >= 25 && groups.len() >= 6);
    }

    #[test]
    fn source_is_assembled_only_for_the_current_request() {
        let mut browser = ResourceBrowser::default();
        browser.request("sample_source");
        browser.event(
            "resources:source",
            &json!({"token": 0, "reset": true, "items": [{"text": "stale"}]}),
        );
        assert!(browser.code.text.is_empty());
        browser.event("resources:source", &json!({"token": 1, "reset": true, "items": [{"id":"a", "name":"demo.ino", "text":"İ blink\n"}]}));
        browser.event("resources:source", &json!({"token": 1, "done": true, "items": [{"id":"a", "name":"demo.ino", "text":"BLINK"}]}));
        assert_eq!(browser.code.text, "İ blink\nBLINK");
        assert_eq!(browser.code.language, Language::Cpp);
    }
}
