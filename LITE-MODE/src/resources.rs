//! Installed resources and an in-process, read-only sample viewer.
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
    source_id: String,
    source_name: String,
    source: String,
    find: String,
    case_sensitive: bool,
    matches: Vec<(usize, usize)>,
    current: usize,
    reveal: bool,
    focus_find: bool,
    find_id: Option<egui::Id>,
    layout: Option<(bool, egui::text::LayoutJob)>,
    search_text: String,
    search_offsets: Vec<usize>,
    search_case: Option<bool>,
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
            Fit::Stacked if !self.source_id.is_empty() => 150.0,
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
                    if file_row(ui, sample.title, sample.title == self.source_id).clicked() {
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
        if matches!(fit, Fit::Stacked) && !self.source_id.is_empty() {
            ui.separator();
            self.code_view(ui, Fit::Stacked);
        }
    }

    /// Read one bundled sample; also what a visual preview opens with.
    pub fn show_sample(&mut self, sample: &BundledSample) {
        self.source_id = sample.title.into();
        self.source_name = sample.title.into();
        self.source = sample.code.into();
        self.layout = None;
        self.search_case = None;
        self.search();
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
        !self.source_id.is_empty()
    }

    pub fn escape_find(&mut self, ctx: &egui::Context) -> bool {
        if let Some(id) = self.find_id
            && ctx.memory(|memory| memory.has_focus(id))
        {
            ctx.memory_mut(|memory| memory.surrender_focus(id));
            self.find.clear();
            self.search();
            return true;
        }
        false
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
            self.source_id = "demo".into();
            self.source_name = "examples/Blink/Blink.ino".into();
            self.source = "#include <Arduino.h>\n\nvoid setup() {\n    pinMode(LED_BUILTIN, OUTPUT);\n}\n\nvoid loop() {\n    digitalWrite(LED_BUILTIN, HIGH);\n    delay(500);\n    digitalWrite(LED_BUILTIN, LOW);\n    delay(500);\n}\n".into();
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
                    self.source.clear();
                    self.layout = None;
                    self.search_case = None;
                }
                if let Some(items) = data["items"].as_array() {
                    for item in items {
                        self.source_id = item["id"].as_str().unwrap_or_default().into();
                        self.source_name = item["name"].as_str().unwrap_or_default().into();
                        self.source
                            .push_str(item["text"].as_str().unwrap_or_default());
                    }
                }
                if data["done"].as_bool().unwrap_or(false) {
                    self.search();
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
                            .add_enabled_ui(idle, |ui| picker_row(ui, &item.name, &detail, "", false))
                            .inner;
                        if response.on_hover_text(&item.name).clicked() {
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
                        if picker_row(ui, &item.name, &detail, "", false)
                            .on_hover_text(format!("{}\n{}", item.name, item.description))
                            .clicked()
                        {
                            selected = Some((item.id.clone(), item.name.clone()));
                        }
                    }
                });
            if let Some((id, name)) = selected {
                self.library = id;
                self.library_name = name;
                self.samples.clear();
                self.source_id.clear();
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
            self.source_id.clear();
            return;
        }
        ui.add(egui::Label::new(RichText::new(&self.library_name).font(bold(14.0))).truncate())
            .on_hover_text(&self.library_name);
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
            Fit::Stacked if !self.source_id.is_empty() => 112.0,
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
                    if file_row(ui, &item.name, item.id == self.source_id).clicked() {
                        selected = Some(item.id.clone());
                    }
                }
            });
        if let Some(id) = selected {
            self.source_id = id.clone();
            self.source_name = self
                .samples
                .iter()
                .find(|sample| sample.id == id)
                .map(|sample| sample.name.clone())
                .unwrap_or_default();
            self.source.clear();
            self.layout = None;
            self.search_case = None;
            self.matches.clear();
            let mut request = self.request("sample_source");
            request["sample"] = json!(id);
            commands.push(request);
        }
        if self.samples.is_empty() && !self.loading {
            ui.label("This library has no sample files.");
        }
        if matches!(fit, Fit::Stacked) && !self.source_id.is_empty() && !self.loading {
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
        if self.source_id.is_empty() || self.loading {
            let palette = Palette::from_context(ui.ctx());
            let text = if self.micropython {
                "Choose a sample to read its code here. Copy code, then paste it into your sketch's main.py."
            } else if !self.source_id.is_empty() {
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

    fn search(&mut self) {
        self.matches.clear();
        self.current = 0;
        if !self.find.is_empty() {
            // Character offsets belong to the original source, even when a
            // Unicode lowercase conversion changes a character's byte length.
            if self.search_case != Some(self.case_sensitive) {
                self.search_text.clear();
                self.search_offsets.clear();
                for (index, character) in self.source.chars().enumerate() {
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

    fn code_view(&mut self, ui: &mut egui::Ui, fit: Fit) {
        let palette = Palette::from_context(ui.ctx());
        let top = ui.cursor().top();
        ui.horizontal(|ui| {
            let count = if self.find.is_empty() {
                String::new()
            } else if self.matches.is_empty() {
                "No matches".into()
            } else {
                format!("{} / {} matches", self.current + 1, self.matches.len())
            };
            let reserved = if count.is_empty() { 0.0 } else { 124.0 };
            let width = (ui.available_width() - reserved).max(40.0);
            ui.allocate_ui_with_layout(
                egui::vec2(width, 18.0),
                egui::Layout::left_to_right(egui::Align::Center),
                |ui| {
                    ui.set_min_width(width);
                    let name = RichText::new(&self.source_name).font(bold(14.0));
                    ui.add(egui::Label::new(name).truncate())
                        .on_hover_text(&self.source_name);
                },
            );
            if !count.is_empty() {
                ui.label(RichText::new(count).color(palette.muted));
            }
        });
        if ui.input_mut(|input| input.consume_key(egui::Modifiers::CTRL, egui::Key::F)) {
            self.focus_find = true;
        }
        let mut step = 0;
        if ui.input_mut(|input| input.consume_key(egui::Modifiers::SHIFT, egui::Key::F3)) {
            step = -1;
        }
        if ui.input_mut(|input| input.consume_key(egui::Modifiers::NONE, egui::Key::F3)) {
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
                    ui.ctx().copy_text(self.source.clone());
                }
            });
        });
        if !self.matches.is_empty() && step != 0 {
            self.current =
                (self.current as isize + step).rem_euclid(self.matches.len() as isize) as usize;
            self.reveal = true;
        }
        if self
            .layout
            .as_ref()
            .is_none_or(|(dark, _)| *dark != palette.dark)
        {
            self.layout = Some((
                palette.dark,
                code_layout(&self.source, palette, self.micropython),
            ));
        }
        let layout = &self.layout.as_ref().unwrap().1;
        // The frame's margins and rim and the horizontal scrollbar stay inside.
        let chrome = 20.0 + ui.spacing().scroll.allocated_width();
        let reading = match fit {
            // A short window scrolls to the code, which then nearly fills it.
            Fit::Stacked => (ui.ctx().content_rect().height() - 130.0).clamp(96.0, 340.0),
            Fit::Column(height) => (height - (ui.cursor().top() - top) - chrome)
                .max(80.0)
                .floor(),
        };
        let mut layouter = |ui: &egui::Ui, _text: &dyn egui::TextBuffer, _width: f32| {
            ui.fonts_mut(|fonts| fonts.layout_job(layout.clone()))
        };
        egui::Frame::new()
            .fill(palette.surface)
            .stroke(egui::Stroke::new(2.0_f32, palette.border))
            .inner_margin(8)
            .show(ui, |ui| {
                egui::ScrollArea::both()
                    .id_salt((&self.source_id, "source-code"))
                    .auto_shrink([false, fit.shrinks()])
                    .min_scrolled_height(reading)
                    .max_height(reading)
                    .show(ui, |ui| {
                        let mut text = self.source.as_str();
                        let mut output = egui::TextEdit::multiline(&mut text)
                            .code_editor()
                            .frame(false)
                            .layouter(&mut layouter)
                            .desired_rows(12)
                            .desired_width(ui.available_width().max(280.0))
                            .id_salt("sample-source")
                            .show(ui);
                        if self.reveal {
                            self.reveal = false;
                            if let Some(&(start, end)) = self.matches.get(self.current) {
                                let cursor = egui::text::CCursor::new(start);
                                output.state.cursor.set_char_range(Some(
                                    egui::text::CCursorRange::two(
                                        cursor,
                                        egui::text::CCursor::new(end),
                                    ),
                                ));
                                output.state.store(ui.ctx(), output.response.id);
                                ui.scroll_to_rect(
                                    output
                                        .galley
                                        .pos_from_cursor(cursor)
                                        .translate(output.galley_pos.to_vec2()),
                                    Some(egui::Align::Center),
                                );
                            }
                        }
                    });
            });
    }
}

const FILE_ROW_HEIGHT: f32 = 32.0;
const PYTHON_KEYWORDS: &[&str] = &[
    "False", "None", "True", "and", "as", "assert", "async", "await", "break", "class", "continue",
    "def", "del", "elif", "else", "except", "finally", "for", "from", "global", "if", "import",
    "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try", "while",
    "with", "yield",
];
/// Aa, Previous, Next and Copy code beside the find field.
const TOOLS_WIDTH: f32 = 342.0;

fn field(text: &mut String) -> egui::TextEdit<'_> {
    egui::TextEdit::singleline(text)
        .margin(egui::vec2(6.0, 6.0))
        .char_limit(200)
}

/// One sample file; its exact height keeps long lists aligned while scrolling.
fn file_row(ui: &mut egui::Ui, name: &str, selected: bool) -> egui::Response {
    let palette = Palette::from_context(ui.ctx());
    let (rect, response) = ui.allocate_exact_size(
        egui::vec2(ui.available_width(), FILE_ROW_HEIGHT),
        egui::Sense::click(),
    );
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
    response
        .on_hover_cursor(egui::CursorIcon::PointingHand)
        .on_hover_text(name)
}

/// Comments, strings and keywords of C++ sketches or, with `python`, MicroPython samples.
fn code_layout(source: &str, palette: Palette, python: bool) -> egui::text::LayoutJob {
    let mut job = egui::text::LayoutJob::default();
    let bytes = source.as_bytes();
    let mut index = 0;
    let keyword = if palette.dark {
        egui::Color32::from_rgb(161, 199, 255)
    } else {
        egui::Color32::from_rgb(31, 72, 140)
    };
    let string = if palette.dark {
        egui::Color32::from_rgb(179, 231, 172)
    } else {
        egui::Color32::from_rgb(31, 98, 45)
    };
    while index < bytes.len() {
        let start = index;
        let mut color = palette.ink;
        let rest = &source[start..];
        if python && rest.starts_with('#') {
            index += rest.find('\n').unwrap_or(rest.len());
            color = palette.muted;
        } else if python && (rest.starts_with("\"\"\"") || rest.starts_with("'''")) {
            index = rest[3..]
                .find(&rest[..3])
                .map_or(source.len(), |end| start + end + 6);
            color = string;
        } else if !python && rest.starts_with("//") {
            index += source[start..].find('\n').unwrap_or(source.len() - start);
            color = palette.muted;
        } else if !python && source[start..].starts_with("/*") {
            index = source[start + 2..]
                .find("*/")
                .map_or(source.len(), |end| start + end + 4);
            color = palette.muted;
        } else if matches!(bytes[index], b'\"' | b'\'') {
            let quote = bytes[index];
            index += 1;
            while index < bytes.len() {
                if bytes[index] == b'\\' {
                    index = (index + 2).min(bytes.len());
                } else if bytes[index] == quote {
                    index += 1;
                    break;
                } else {
                    index += 1;
                }
            }
            color = string;
        } else if bytes[index].is_ascii_alphabetic() || bytes[index] == b'_' {
            index += 1;
            while index < bytes.len()
                && (bytes[index].is_ascii_alphanumeric() || bytes[index] == b'_')
            {
                index += 1;
            }
            let word = &source[start..index];
            let is_keyword = if python {
                PYTHON_KEYWORDS.contains(&word)
            } else {
                matches!(
                    word,
                    "void"
                        | "int"
                        | "char"
                        | "bool"
                        | "float"
                        | "double"
                        | "const"
                        | "static"
                        | "return"
                        | "if"
                        | "else"
                        | "for"
                        | "while"
                        | "class"
                        | "struct"
                        | "public"
                        | "private"
                        | "include"
                        | "define"
                        | "true"
                        | "false"
                        | "unsigned"
                        | "long"
                        | "auto"
                )
            };
            if is_keyword {
                color = keyword;
            }
        } else {
            index += source[start..].chars().next().unwrap().len_utf8();
        }
        let format = egui::TextFormat {
            font_id: egui::FontId::monospace(14.0),
            color,
            ..Default::default()
        };
        // Adjacent tokens with the same ink share one section; whitespace and
        // punctuation must not cost a layout allocation for every character.
        if let Some(last) = job.sections.last_mut()
            && last.format == format
        {
            job.text.push_str(&source[start..index]);
            last.byte_range.end = job.text.len();
        } else {
            job.append(&source[start..index], 0.0, format);
        }
    }
    job
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bundled_micropython_samples_are_grouped_and_read_as_python() {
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
        let palette = Palette::new(false);
        let source = "# note\ndef f():\n    \"\"\"Doc # inside\"\"\"\n    return 'x'  # end\n";
        let job = code_layout(source, palette, true);
        let colour = |text: &str| {
            let start = job.text.find(text).unwrap();
            let section = job.sections.iter();
            section
                .clone()
                .find(|section| section.byte_range.contains(&start))
                .unwrap()
                .format
                .color
        };
        assert_eq!(job.text, source);
        assert_eq!(colour("# note"), palette.muted);
        assert_eq!(colour("# end"), palette.muted);
        assert!(colour("def") != palette.ink && colour("return") == colour("def"));
        assert!(colour("Doc") == colour("'x'") && colour("Doc") != palette.muted);
        let cpp = code_layout("#include <Wire.h>\n// note\n", palette, false);
        assert_eq!(
            cpp.sections[0].format.color, palette.ink,
            "C++ # is not a comment"
        );
    }

    #[test]
    fn native_viewer_find_keys_select_matches_without_editing_the_source() {
        let ctx = egui::Context::default();
        super::super::configure(&ctx);
        let mut browser = ResourceBrowser::default();
        browser.preview(true);
        let original = browser.source.clone();
        fn frame(ctx: &egui::Context, browser: &mut ResourceBrowser, events: Vec<egui::Event>) {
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
                    egui::CentralPanel::default()
                        .show(ctx, |ui| browser.code_view(ui, Fit::Stacked));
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
        frame(&ctx, &mut browser, vec![]);
        frame(
            &ctx,
            &mut browser,
            vec![key(egui::Key::F, egui::Modifiers::CTRL)],
        );
        frame(&ctx, &mut browser, vec![egui::Event::Text("delay".into())]);
        assert_eq!(browser.find, "delay");
        assert_eq!(browser.matches.len(), 2);
        frame(
            &ctx,
            &mut browser,
            vec![key(egui::Key::F3, egui::Modifiers::NONE)],
        );
        assert_eq!(browser.current, 1);
        frame(
            &ctx,
            &mut browser,
            vec![key(egui::Key::F3, egui::Modifiers::SHIFT)],
        );
        assert_eq!(browser.current, 0);
        assert!(browser.escape_find(&ctx));
        assert!(browser.find.is_empty());
        assert_eq!(browser.source, original);
    }

    #[test]
    fn source_is_assembled_only_for_the_current_request_and_find_keeps_unicode_offsets() {
        let mut browser = ResourceBrowser::default();
        browser.request("sample_source");
        browser.event(
            "resources:source",
            &json!({"token": 0, "reset": true, "items": [{"text": "stale"}]}),
        );
        assert!(browser.source.is_empty());
        browser.event("resources:source", &json!({"token": 1, "reset": true, "items": [{"id":"a", "name":"demo.ino", "text":"İ blink\n"}]}));
        browser.event("resources:source", &json!({"token": 1, "done": true, "items": [{"id":"a", "name":"demo.ino", "text":"BLINK"}]}));
        browser.find = "blink".into();
        browser.search();
        assert_eq!(browser.matches, vec![(2, 7), (8, 13)]);
        browser.case_sensitive = true;
        browser.search();
        assert_eq!(browser.matches, vec![(2, 7)]);
    }
}
