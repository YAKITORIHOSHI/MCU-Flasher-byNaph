//! ANSI escape sequences in Serial Monitor: SGR colors and styles paint a row as the
//! device meant it, screen clears empty the view, and every other sequence is hidden.
//! Copied text and column widths never include the escapes.

use eframe::egui::{
    Color32, FontId, Stroke,
    text::{LayoutJob, TextFormat},
};
use std::borrow::Cow;

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Color {
    Index(u8),
    Rgb(u8, u8, u8),
}

#[derive(Clone, Copy, Default, PartialEq, Debug)]
pub struct Style {
    pub fg: Option<Color>,
    pub bg: Option<Color>,
    pub bold: bool,
    pub dim: bool,
    pub italic: bool,
    pub underline: bool,
    pub strike: bool,
    pub inverse: bool,
}

impl Style {
    fn apply(&mut self, params: &[u16]) {
        let params: &[u16] = if params.is_empty() { &[0] } else { params };
        let mut index = 0;
        while index < params.len() {
            match params[index] {
                0 => *self = Self::default(),
                1 => self.bold = true,
                2 => self.dim = true,
                3 => self.italic = true,
                4 => self.underline = true,
                7 => self.inverse = true,
                9 => self.strike = true,
                22 => (self.bold, self.dim) = (false, false),
                23 => self.italic = false,
                24 => self.underline = false,
                27 => self.inverse = false,
                29 => self.strike = false,
                code @ 30..=37 => self.fg = Some(Color::Index((code - 30) as u8)),
                code @ 90..=97 => self.fg = Some(Color::Index((code - 90 + 8) as u8)),
                39 => self.fg = None,
                code @ 40..=47 => self.bg = Some(Color::Index((code - 40) as u8)),
                code @ 100..=107 => self.bg = Some(Color::Index((code - 100 + 8) as u8)),
                49 => self.bg = None,
                code @ (38 | 48) => {
                    let color = match params.get(index + 1) {
                        Some(5) => {
                            let value = params
                                .get(index + 2)
                                .map(|n| Color::Index(*n.min(&255) as u8));
                            index += 2;
                            value
                        }
                        Some(2) => {
                            let part = |offset: usize| {
                                params.get(index + offset).map(|n| *n.min(&255) as u8)
                            };
                            let value = match (part(2), part(3), part(4)) {
                                (Some(r), Some(g), Some(b)) => Some(Color::Rgb(r, g, b)),
                                _ => None,
                            };
                            index += 4;
                            value
                        }
                        _ => None,
                    };
                    if code == 38 {
                        self.fg = color.or(self.fg);
                    } else {
                        self.bg = color.or(self.bg);
                    }
                }
                _ => {}
            }
            index += 1;
        }
    }
}

/// One escape sequence at the start of `text` (which starts with ESC): its length, and its
/// SGR parameters when it sets colors or styles.
fn sequence(text: &str) -> (usize, Option<Vec<u16>>) {
    let bytes = text.as_bytes();
    match bytes.get(1) {
        Some(b'[') => {
            // CSI: parameter and intermediate bytes, then one final byte in @..~.
            let end = bytes[2..]
                .iter()
                .position(|byte| (0x40..=0x7e).contains(byte));
            match end {
                Some(end) => {
                    let length = end + 3;
                    let sgr = (bytes[2 + end] == b'm').then(|| {
                        text[2..2 + end]
                            .split([';', ':'])
                            .map(|part| part.parse::<u16>().unwrap_or(0))
                            .collect::<Vec<_>>()
                    });
                    let sgr = sgr.map(|params| {
                        if text[2..2 + end].is_empty() {
                            Vec::new()
                        } else {
                            params
                        }
                    });
                    (length, sgr)
                }
                None => (text.len(), None), // Unfinished: hidden until the rest arrives.
            }
        }
        Some(b']') => {
            // OSC (a window title, say): ends at BEL or ESC \.
            let rest = &text[2..];
            let end = rest
                .find('\x07')
                .map(|at| at + 1)
                .or_else(|| rest.find("\x1b\\").map(|at| at + 2))
                .unwrap_or(rest.len());
            (2 + end, None)
        }
        Some(_) => {
            let next = text[1..].chars().next().map_or(0, char::len_utf8);
            (1 + next, None)
        }
        None => (1, None),
    }
}

/// The text with every escape sequence removed.
pub fn strip(text: &str) -> Cow<'_, str> {
    if !text.contains('\x1b') {
        return Cow::Borrowed(text);
    }
    let mut plain = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(at) = rest.find('\x1b') {
        plain.push_str(&rest[..at]);
        let (length, _) = sequence(&rest[at..]);
        rest = &rest[(at + length).min(rest.len())..];
    }
    plain.push_str(rest);
    Cow::Owned(plain)
}

/// What a device printed after its last screen clear (ESC[2J, ESC[3J, ESC[H ESC[J or ESC c),
/// when it cleared the screen.
pub fn after_clear(text: &str) -> Option<&str> {
    [
        "\x1b[2J",
        "\x1b[3J",
        "\x1b[H\x1b[J",
        "\x1b[1;1H\x1b[J",
        "\x1bc",
    ]
    .iter()
    .filter_map(|clear| text.rfind(clear).map(|at| at + clear.len()))
    .max()
    .map(|end| &text[end..])
}

/// The theme's colors a row is painted with.
pub struct Colors {
    pub ink: Color32,
    pub background: Color32,
    /// The 16 system colors (30–37, then the bright 90–97), readable on the monitor.
    pub system: [Color32; 16],
    /// The least contrast of text with what is under it.
    pub contrast: f32,
    /// A program's own blocks follow this look, light or dark.
    pub assistant: bool,
}

// The classic console colors, for backgrounds: a device that paints one means that color.
const DEVICE: [(u8, u8, u8); 16] = [
    (12, 12, 12),
    (197, 15, 31),
    (19, 161, 14),
    (193, 156, 0),
    (0, 55, 218),
    (136, 23, 152),
    (58, 150, 221),
    (204, 204, 204),
    (118, 118, 118),
    (231, 72, 86),
    (22, 198, 12),
    (249, 241, 165),
    (59, 120, 255),
    (180, 0, 158),
    (97, 214, 214),
    (242, 242, 242),
];

fn xterm(index: u8) -> (u8, u8, u8) {
    match index {
        0..=15 => DEVICE[index as usize],
        16..=231 => {
            let level = |n: u8| if n == 0 { 0 } else { 55 + n * 40 };
            let n = index - 16;
            (level(n / 36), level(n / 6 % 6), level(n % 6))
        }
        _ => {
            let gray = 8 + (index - 232) * 10;
            (gray, gray, gray)
        }
    }
}

fn luminance(color: Color32) -> f32 {
    let channel = |value: u8| {
        let value = value as f32 / 255.0;
        if value <= 0.04045 {
            value / 12.92
        } else {
            ((value + 0.055) / 1.055).powf(2.4)
        }
    };
    0.2126 * channel(color.r()) + 0.7152 * channel(color.g()) + 0.0722 * channel(color.b())
}

fn contrast(a: Color32, b: Color32) -> f32 {
    let (a, b) = (luminance(a), luminance(b));
    (a.max(b) + 0.05) / (a.min(b) + 0.05)
}

fn mix(a: Color32, b: Color32, amount: f32) -> Color32 {
    let blend = |x: u8, y: u8| (x as f32 + (y as f32 - x as f32) * amount).round() as u8;
    Color32::from_rgb(
        blend(a.r(), b.r()),
        blend(a.g(), b.g()),
        blend(a.b(), b.b()),
    )
}

/// An AI assistant's block on this page, by the rule of the main app's terminals (`mcuBlockColor` in
/// src/editor/terminal_links.js): one made for the other look is drawn as the same tint of this one.
fn block(color: Color32, page: Color32) -> Color32 {
    let rgb = [color.r(), color.g(), color.b()].map(f32::from);
    let page_rgb = [page.r(), page.g(), page.b()].map(f32::from);
    let mean = rgb.iter().sum::<f32>() / 3.0;
    let high = rgb.iter().copied().fold(0.0, f32::max);
    let low = rgb.iter().copied().fold(255.0, f32::min);
    let light = luminance(page) > 0.4;
    // White, black and vivid colors are meant as such.
    let meant = low == 255.0 || high == 0.0 || (high > 200.0 && (high - low) / high > 0.6);
    let own = luminance(color);
    if meant || if light { own > 0.12 } else { own < 0.35 } {
        return color;
    }
    let (share, target) = if light {
        (0.03 + 0.0006 * mean, 0.0)
    } else {
        (0.06 + 0.0015 * (255.0 - mean), 255.0)
    };
    let tinted = ((high - low) / 30.0).min(1.0);
    let gray = page_rgb.iter().sum::<f32>() / 3.0;
    let channel = |index: usize| {
        let under = page_rgb[index] + (gray - page_rgb[index]) * tinted;
        let base = under + (target - under) * share;
        (base + 1.6 * (rgb[index] - mean)).round().clamp(0.0, 255.0) as u8
    };
    Color32::from_rgb(channel(0), channel(1), channel(2))
}

/// Move `color` toward white or black, keeping its hue, until it reads on `background`.
fn readable(color: Color32, background: Color32, least: f32) -> Color32 {
    if contrast(color, background) >= least {
        return color;
    }
    let target = if luminance(background) < 0.18 {
        Color32::WHITE
    } else {
        Color32::BLACK
    };
    (1..=10)
        .map(|step| mix(color, target, step as f32 / 10.0))
        .find(|candidate| contrast(*candidate, background) >= least)
        .unwrap_or(target)
}

impl Colors {
    pub fn resolve(&self, color: Color, background: bool) -> Color32 {
        match color {
            Color::Index(index) if index < 16 && !background => self.system[index as usize],
            Color::Index(index) => {
                let (r, g, b) = xterm(index);
                Color32::from_rgb(r, g, b)
            }
            Color::Rgb(r, g, b) => Color32::from_rgb(r, g, b),
        }
    }

    /// The text and background colors of `style`; `base` is the text's own color.
    pub fn paint(&self, style: &Style, base: Color32) -> (Color32, Option<Color32>) {
        // Bold with one of the eight colors is its bright twin, as terminals show it.
        let fg = match style.fg {
            Some(Color::Index(index)) if style.bold && index < 8 => Some(Color::Index(index + 8)),
            other => other,
        };
        let mut fg = fg.map_or(if style.bold { self.ink } else { base }, |c| {
            self.resolve(c, false)
        });
        let mut bg = style.bg.map(|c| match (self.assistant, c) {
            (false, _) | (_, Color::Index(..16)) => self.resolve(c, true),
            _ => block(self.resolve(c, true), self.background),
        });
        if style.inverse {
            let back = bg.unwrap_or(self.background);
            bg = Some(fg);
            fg = back;
        }
        let surface = bg.unwrap_or(self.background);
        fg = readable(fg, surface, self.contrast);
        if style.dim {
            fg = mix(fg, surface, 0.4);
        }
        (fg, bg)
    }

    /// `ink` where it stands on `surface` instead, such as a selection.
    pub fn on(&self, ink: Color32, surface: Color32) -> Color32 {
        readable(ink, surface, self.contrast)
    }
}

/// The line under or through a text that has one.
pub fn line(on: bool, color: Color32) -> Stroke {
    if on {
        Stroke::new(1.0_f32, color)
    } else {
        Stroke::NONE
    }
}

/// A row with its escapes as colors and styles; `base` is the row's own color.
pub fn layout(text: &str, font: FontId, base: Color32, colors: &Colors) -> LayoutJob {
    let mut job = LayoutJob::default();
    let mut style = Style::default();
    let mut rest = text;
    let mut push = |part: &str, style: &Style| {
        if part.is_empty() {
            return;
        }
        let (fg, bg) = colors.paint(style, base);
        job.append(
            part,
            0.0,
            TextFormat {
                font_id: font.clone(),
                color: fg,
                background: bg.unwrap_or(Color32::TRANSPARENT),
                italics: style.italic,
                underline: line(style.underline, fg),
                strikethrough: line(style.strike, fg),
                ..Default::default()
            },
        );
    };
    while let Some(at) = rest.find('\x1b') {
        push(&rest[..at], &style);
        let (length, sgr) = sequence(&rest[at..]);
        if let Some(params) = sgr {
            style.apply(&params);
        }
        rest = &rest[(at + length).min(rest.len())..];
    }
    push(rest, &style);
    job
}

#[cfg(test)]
mod tests {
    use super::*;

    fn colors() -> Colors {
        let mut system = [Color32::from_rgb(200, 200, 200); 16];
        system[1] = Color32::from_rgb(255, 120, 100);
        system[2] = Color32::from_rgb(120, 230, 120);
        system[9] = Color32::from_rgb(255, 160, 150);
        Colors {
            ink: Color32::from_rgb(240, 240, 230),
            background: Color32::from_rgb(26, 30, 28),
            system,
            contrast: 3.0,
            assistant: false,
        }
    }

    #[test]
    fn colors_and_resets_split_a_row() {
        let job = layout(
            "\x1b[31mERR\x1b[0m ok \x1b[1;31mbold",
            FontId::monospace(13.0),
            Color32::GRAY,
            &colors(),
        );
        assert_eq!(job.text, "ERR ok bold");
        let colors_of: Vec<_> = job
            .sections
            .iter()
            .map(|section| section.format.color)
            .collect();
        assert_eq!(colors_of[0], Color32::from_rgb(255, 120, 100));
        assert_eq!(colors_of[1], Color32::GRAY);
        assert_eq!(colors_of[2], Color32::from_rgb(255, 160, 150)); // bold red is bright red
    }

    #[test]
    fn extended_colors_and_backgrounds() {
        let job = layout(
            "\x1b[38;2;10;200;30;48;5;196mX",
            FontId::monospace(13.0),
            Color32::GRAY,
            &colors(),
        );
        assert_eq!(job.text, "X");
        assert_eq!(
            job.sections[0].format.background,
            Color32::from_rgb(255, 0, 0)
        );
    }

    #[test]
    fn an_assistants_block_follows_the_look() {
        let (dark, light) = (colors().background, Color32::from_rgb(255, 253, 247));
        let gray = Color32::from_rgb(40, 44, 52);
        assert_eq!(block(gray, dark), gray);
        assert!(luminance(block(gray, light)) > 0.7);
        let pale = Color32::from_rgb(218, 251, 225); // an added line, made for a light page
        assert_eq!(block(pale, light), pale);
        let shown = block(pale, dark);
        assert!(luminance(shown) < 0.1 && shown.g() > shown.r(), "{shown:?}");
        for meant in [
            Color32::WHITE,
            Color32::BLACK,
            Color32::from_rgb(230, 40, 40),
        ] {
            assert_eq!((block(meant, dark), block(meant, light)), (meant, meant));
        }
        // Text on it stays readable, and a device's own colors stay its own.
        let terminal = Colors {
            background: light,
            contrast: 7.0,
            assistant: true,
            ..colors()
        };
        let style = Style {
            fg: Some(Color::Rgb(200, 200, 200)),
            bg: Some(Color::Rgb(40, 44, 52)),
            ..Default::default()
        };
        let (ink, surface) = terminal.paint(&style, Color32::BLACK);
        assert!(contrast(ink, surface.unwrap()) >= 7.0);
        assert_eq!(colors().paint(&style, Color32::BLACK).1, Some(gray));
    }

    #[test]
    fn other_sequences_are_hidden_and_stripped() {
        assert_eq!(
            strip("\x1b[2K\x1b[1Gprogress \x1b]0;title\x07done\x1b[0m"),
            "progress done"
        );
        let job = layout(
            "\x1b[2K\x1b[1Gline",
            FontId::monospace(13.0),
            Color32::GRAY,
            &colors(),
        );
        assert_eq!(job.text, "line");
        assert_eq!(strip("plain"), "plain");
    }

    #[test]
    fn screen_clears_keep_what_follows() {
        assert_eq!(after_clear("old\x1b[2J\x1b[Hnew"), Some("\x1b[Hnew"));
        assert_eq!(after_clear("a\x1bcb"), Some("b"));
        assert_eq!(after_clear("no clear"), None);
    }
}
