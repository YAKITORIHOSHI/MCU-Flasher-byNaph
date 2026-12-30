//! Lines, blocks and spinner dots of terminal programs, drawn into their cells pixel by pixel: a font
//! leaves gaps between them, and Lite's fonts hold no spinner dots.
use eframe::egui::{Color32, Mesh, Rect, Vec2, pos2, vec2};

/// The arms of U+2500 to U+257F as left, up, right and down: 1 light, 2 heavy, 3 double, from Unicode's names.
const ARMS: &str = "\
    1010 2020 0101 0202 1010 2020 0101 0202 1010 2020 0101 0202 0011 0021 0012 0022 \
    1001 2001 1002 2002 0110 0120 0210 0220 1100 2100 1200 2200 0111 0121 0211 0112 \
    0212 0221 0122 0222 1101 2101 1201 1102 1202 2201 2102 2202 1011 2011 1021 2021 \
    1012 2012 1022 2022 1110 2110 1120 2120 1210 2210 1220 2220 1111 2111 1121 2121 \
    1211 1112 1212 2211 1221 2112 1122 2221 2122 2212 1222 2222 1010 2020 0101 0202 \
    3030 0303 0031 0013 0033 3001 1003 3003 0130 0310 0330 3100 1300 3300 0131 0313 \
    0333 3101 1303 3303 3031 1013 3033 3130 1310 3330 3131 1313 3333 0011 1001 1100 \
    0110 0000 0000 0000 1000 0100 0010 0001 2000 0200 0020 0002 1020 0102 2010 0201 ";

/// Left, up, right and down of a line that is drawn here.
fn arms(c: char) -> Option<[f32; 4]> {
    let at = (c as usize).checked_sub(0x2500).filter(|at| *at < 128)?;
    let arms = ARMS.as_bytes()[at * 5..at * 5 + 4].iter();
    let mut found = [0.0; 4];
    for (arm, weight) in found.iter_mut().zip(arms) {
        *arm = f32::from(weight - b'0');
    }
    // shortcut: double lines and the three diagonals come from the font, draw them if their gaps show.
    (!found.contains(&3.0) && found != [0.0; 4]).then_some(found)
}

pub fn drawn(c: char) -> bool {
    matches!(c, '\u{2580}'..='\u{259f}' | '\u{2800}'..='\u{28ff}') || arms(c).is_some()
}

/// Draw a character that is `drawn` into its cell, which starts on a whole pixel and measures whole pixels.
pub fn draw(mesh: &mut Mesh, cell: Rect, pixel: f32, c: char, color: Color32) {
    let size = cell.size() / pixel;
    let mut fill = |left: f32, top: f32, right: f32, bottom: f32, color: Color32| {
        if right > left && bottom > top {
            let corner = |x, y| cell.min + vec2(x, y) * pixel;
            mesh.add_colored_rect(
                Rect::from_min_max(corner(left, top), corner(right, bottom)),
                color,
            );
        }
    };
    let code = c as u32;
    match code {
        0x2800..=0x28ff => {
            let dot = (size.x * 0.22).round().max(1.0);
            // Dots 1 to 8 as column and row.
            let places = [
                (0, 0),
                (0, 1),
                (0, 2),
                (1, 0),
                (1, 1),
                (1, 2),
                (0, 3),
                (1, 3),
            ];
            for (bit, (column, row)) in places.into_iter().enumerate() {
                if code & (1 << bit) != 0 {
                    let x = (size.x * (0.25 + 0.5 * column as f32) - dot / 2.0).round();
                    let y = (size.y * (0.125 + 0.25 * row as f32) - dot / 2.0).round();
                    fill(x, y, x + dot, y + dot, color);
                }
            }
        }
        0x2580..=0x259f => {
            let across = |eighths: u32| (size.x * eighths as f32 / 8.0).round();
            let down = |eighths: u32| (size.y * eighths as f32 / 8.0).round();
            let Vec2 { x: w, y: h } = size;
            match code {
                0x2580 => fill(0.0, 0.0, w, down(4), color),
                0x2581..=0x2588 => fill(0.0, down(0x2588 - code), w, h, color),
                0x2589..=0x258f => fill(0.0, 0.0, across(0x2590 - code), h, color),
                0x2590 => fill(across(4), 0.0, w, h, color),
                0x2591..=0x2593 => {
                    let shade = color.gamma_multiply((code - 0x2590) as f32 / 4.0);
                    fill(0.0, 0.0, w, h, shade);
                }
                0x2594 => fill(0.0, 0.0, w, down(1), color),
                0x2595 => fill(across(7), 0.0, w, h, color),
                _ => {
                    // Quarters: 1 upper left, 2 upper right, 4 lower left, 8 lower right.
                    let quarters = [4, 8, 1, 13, 9, 7, 11, 2, 6, 14][(code - 0x2596) as usize];
                    for (bit, [left, top]) in [[0, 0], [4, 0], [0, 4], [4, 4]].iter().enumerate() {
                        if quarters & (1 << bit) != 0 {
                            let (right, bottom) = (across(left + 4), down(top + 4));
                            fill(across(*left), down(*top), right, bottom, color);
                        }
                    }
                }
            }
        }
        _ => {
            let Some(arms) = arms(c) else { return };
            let light = (1.0 / pixel).round().max(1.0);
            let [left, up, right, down] = arms.map(|weight| weight * light);
            let start = |whole: f32, line: f32| ((whole - line) / 2.0).floor();
            // The crossing, which every arm reaches.
            let (wide, high) = (up.max(down), left.max(right));
            let (x, y) = (start(size.x, wide), start(size.y, high));
            if (0x256d..=0x2570).contains(&code) {
                let radius = (size.x.min(size.y) / 2.0).floor();
                let (sx, sy) = (
                    if right > 0.0 { 1.0 } else { -1.0 },
                    if down > 0.0 { 1.0 } else { -1.0 },
                );
                let middle = pos2(x + light / 2.0, y + light / 2.0);
                let center = middle + vec2(sx, sy) * radius;
                let mut row = 0.0;
                while row < size.y {
                    let mut column = 0.0;
                    while column < size.x {
                        let at = pos2(column + 0.5, row + 0.5);
                        let (dx, dy) = ((center.x - at.x) * sx, (center.y - at.y) * sy);
                        let away = match (dx > 0.0, dy > 0.0) {
                            (true, true) => (dx.hypot(dy) - radius).abs(),
                            (true, false) => (dx - radius).abs(),
                            (false, true) => (dy - radius).abs(),
                            _ => f32::MAX,
                        };
                        let cover = (light / 2.0 + 0.5 - away).clamp(0.0, 1.0);
                        if cover > 0.0 {
                            let ink = color.gamma_multiply(cover);
                            fill(column, row, column + 1.0, row + 1.0, ink);
                        }
                        column += 1.0;
                    }
                    row += 1.0;
                }
                return;
            }
            let dashes = match code {
                0x2504..=0x2507 => 3,
                0x2508..=0x250b => 4,
                0x254c..=0x254f => 2,
                _ => 0,
            };
            for dash in 0..dashes {
                let part = |whole: f32, at: f32| (whole * at / dashes as f32).round();
                let (from, to) = (dash as f32, dash as f32 + 0.6);
                if high > 0.0 {
                    fill(part(size.x, from), y, part(size.x, to), y + high, color);
                } else {
                    fill(x, part(size.y, from), x + wide, part(size.y, to), color);
                }
            }
            if dashes == 0 {
                for (arm, from, to) in [(left, 0.0, x + wide), (right, x, size.x)] {
                    let top = start(size.y, arm);
                    fill(
                        from,
                        top,
                        if arm > 0.0 { to } else { from },
                        top + arm,
                        color,
                    );
                }
                for (arm, from, to) in [(up, 0.0, y + high), (down, y, size.y)] {
                    let left = start(size.x, arm);
                    fill(
                        left,
                        from,
                        left + arm,
                        if arm > 0.0 { to } else { from },
                        color,
                    );
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use eframe::emath::GuiRounding;

    /// The cell as rows of `#` where something is drawn.
    fn picture(c: char) -> Vec<String> {
        let mut mesh = Mesh::default();
        let cell = Rect::from_min_size(pos2(0.0, 0.0), vec2(8.0, 15.0));
        assert!(drawn(c), "{c}");
        draw(&mut mesh, cell, 1.0, c, Color32::WHITE);
        let mut rows = vec![vec![b' '; 8]; 15];
        for corners in mesh.vertices.chunks(4) {
            let rect = Rect::from_points(&[corners[0].pos, corners[3].pos]);
            assert!(cell.contains_rect(rect), "{c}: {rect:?}");
            assert_eq!(rect, rect.round_ui(), "{c}: whole pixels");
            for row in &mut rows[rect.top() as usize..rect.bottom() as usize] {
                row[rect.left() as usize..rect.right() as usize].fill(b'#');
            }
        }
        rows.into_iter()
            .map(|row| String::from_utf8(row).unwrap())
            .collect()
    }

    #[test]
    fn neighbouring_lines_and_blocks_touch() {
        // Which edges of its cell each one reaches: left, up, right, down.
        for (c, edges) in [
            ('─', [true, false, true, false]),
            ('│', [false, true, false, true]),
            ('╭', [false, false, true, true]),
            ('╮', [true, false, false, true]),
            ('╯', [true, true, false, false]),
            ('╰', [false, true, true, false]),
            ('┏', [false, false, true, true]),
            ('┤', [true, true, false, true]),
            ('┼', [true; 4]),
            ('╋', [true; 4]),
            ('╴', [true, false, false, false]),
            ('█', [true; 4]),
            ('▛', [true; 4]),
            ('▗', [false, false, true, true]),
            ('▁', [true, false, true, true]),
            ('▏', [true, true, false, true]),
        ] {
            let rows = picture(c);
            let found = [
                rows.iter().any(|row| row.starts_with('#')),
                rows[0].contains('#'),
                rows.iter().any(|row| row.ends_with('#')),
                rows[14].contains('#'),
            ];
            assert_eq!(found, edges, "{c}\n{}", rows.join("\n"));
        }
        // A corner continues the straight lines beside it.
        assert_eq!(picture('╭')[14], picture('│')[14]);
        assert!(picture('╭')[7].ends_with('#') && picture('─')[7] == "########");
        assert_eq!(picture('█').concat().matches('#').count(), 8 * 15);
    }

    #[test]
    fn spinner_dots_and_dashes_stay_apart() {
        let dots = |c| picture(c).concat().matches('#').count();
        assert_eq!((dots('⠁'), dots('⣿')), (4, 32));
        assert_eq!(picture('┄')[7].split_whitespace().count(), 3);
        assert_eq!(dots('⠀'), 0);
        assert!(!drawn('a') && !drawn('═') && !drawn('╳') && !drawn('■'));
    }
}
