//! Lite's own window frame: the header moves the window, its three buttons minimize, maximize and close it,
//! and the window's edges resize it. The system draws no title bar.
use super::{CORAL, INK, LiteApp, Palette, YELLOW};
use eframe::egui::{
    self, CornerRadius, CursorIcon, Pos2, Rect, Sense, Stroke, Vec2, ViewportCommand,
    viewport::ResizeDirection,
};

/// The header's height, its margins included.
pub(super) const HEADER: f32 = 54.0;
/// The window's round corners; a maximized window fills its screen.
const RADIUS: u8 = 14;
/// How far from the window's rim the pointer resizes it, and how far along a rim still means the corner.
const RIM: f32 = 5.0;
const CORNER: f32 = 16.0;
const BUTTON: Vec2 = egui::vec2(34.0, 34.0);

#[derive(Clone, Copy, PartialEq, Debug)]
enum Act {
    Minimize,
    Maximize,
    Close,
}

#[derive(Default)]
pub(super) struct Frame {
    /// The window manager has the pointer after a move or resize began, so egui never hears its release.
    pub let_go: bool,
}

fn maximized(ctx: &egui::Context) -> bool {
    ctx.input(|input| {
        let viewport = input.viewport();
        viewport.maximized == Some(true) || viewport.fullscreen == Some(true)
    })
}

/// The corners of the window's upper and lower part, for the panels that fill them.
pub(super) fn corners(ctx: &egui::Context, top: bool) -> CornerRadius {
    let radius = if maximized(ctx) { 0 } else { RADIUS };
    if top {
        CornerRadius {
            nw: radius,
            ne: radius,
            ..CornerRadius::ZERO
        }
    } else {
        CornerRadius {
            sw: radius,
            se: radius,
            ..CornerRadius::ZERO
        }
    }
}

/// All four corners, for what covers the whole window.
pub(super) fn round(ctx: &egui::Context) -> CornerRadius {
    CornerRadius::same(if maximized(ctx) { 0 } else { RADIUS })
}

/// Where dialogs may stand: below the header while the window is tall enough to leave it free.
pub(super) fn dialog_bounds(ctx: &egui::Context) -> Rect {
    let mut bounds = ctx.content_rect().shrink(8.0);
    if ctx.content_rect().height() >= 560.0 {
        bounds.min.y = ctx.content_rect().top() + HEADER;
    }
    bounds
}

fn direction(window: Rect, pointer: Pos2) -> Option<ResizeDirection> {
    if !window.contains(pointer) || window.shrink(RIM).contains(pointer) {
        return None;
    }
    let (left, right) = (
        pointer.x < window.left() + CORNER,
        pointer.x > window.right() - CORNER,
    );
    let (top, bottom) = (
        pointer.y < window.top() + CORNER,
        pointer.y > window.bottom() - CORNER,
    );
    Some(match (left, right, top, bottom) {
        (true, _, true, _) => ResizeDirection::NorthWest,
        (_, true, true, _) => ResizeDirection::NorthEast,
        (true, _, _, true) => ResizeDirection::SouthWest,
        (_, true, _, true) => ResizeDirection::SouthEast,
        (true, ..) => ResizeDirection::West,
        (_, true, ..) => ResizeDirection::East,
        (_, _, true, _) => ResizeDirection::North,
        _ => ResizeDirection::South,
    })
}

fn cursor(direction: ResizeDirection) -> CursorIcon {
    match direction {
        ResizeDirection::North => CursorIcon::ResizeNorth,
        ResizeDirection::South => CursorIcon::ResizeSouth,
        ResizeDirection::East => CursorIcon::ResizeEast,
        ResizeDirection::West => CursorIcon::ResizeWest,
        ResizeDirection::NorthEast => CursorIcon::ResizeNorthEast,
        ResizeDirection::SouthEast => CursorIcon::ResizeSouthEast,
        ResizeDirection::NorthWest => CursorIcon::ResizeNorthWest,
        ResizeDirection::SouthWest => CursorIcon::ResizeSouthWest,
    }
}

fn window_button(ui: &mut egui::Ui, act: Act) -> egui::Response {
    let palette = Palette::from_context(ui.ctx());
    let full = maximized(ui.ctx());
    let label = match act {
        Act::Minimize => "Minimize",
        Act::Maximize if full => "Restore",
        Act::Maximize => "Maximize",
        Act::Close => "Close",
    };
    let (rect, response) = ui.allocate_exact_size(BUTTON, Sense::click());
    response.widget_info(|| egui::WidgetInfo::labeled(egui::WidgetType::Button, true, label));
    let mut rect = rect.shrink2(egui::vec2(3.0, 4.0));
    let shadow = egui::vec2(2.0, 2.0);
    ui.painter()
        .rect_filled(rect.translate(shadow), 0, palette.shadow);
    if response.is_pointer_button_down_on() {
        rect = rect.translate(shadow);
    }
    let (fill, ink, outline) = match act {
        _ if !response.hovered() => (palette.surface, palette.ink, palette.border),
        Act::Close => (CORAL, INK, INK),
        _ => (YELLOW, INK, INK),
    };
    let painter = ui.painter();
    painter.rect(
        rect,
        0,
        fill,
        Stroke::new(2.0_f32, outline),
        egui::StrokeKind::Inside,
    );
    let stroke = Stroke::new(2.0_f32, ink);
    let center = rect.center();
    let mark = Rect::from_center_size(center, Vec2::splat(10.0));
    match act {
        Act::Minimize => {
            painter.line_segment(
                [mark.left_bottom(), mark.right_bottom()],
                Stroke::new(2.5_f32, ink),
            );
        }
        Act::Maximize if full => {
            let front =
                Rect::from_min_size(mark.left_top() + egui::vec2(0.0, 3.0), Vec2::splat(8.0));
            painter.line(
                vec![
                    mark.left_top() + egui::vec2(3.0, 1.0),
                    mark.right_top() + egui::vec2(0.0, 1.0),
                    mark.right_bottom() - egui::vec2(0.0, 2.0),
                ],
                stroke,
            );
            painter.rect_stroke(front, 0, stroke, egui::StrokeKind::Inside);
        }
        Act::Maximize => {
            painter.rect_stroke(mark, 0, stroke, egui::StrokeKind::Inside);
        }
        Act::Close => {
            painter.line_segment([mark.left_top(), mark.right_bottom()], stroke);
            painter.line_segment([mark.right_top(), mark.left_bottom()], stroke);
        }
    }
    response.on_hover_text(label)
}

impl LiteApp {
    /// The three window buttons, from the right.
    pub(super) fn window_buttons(&mut self, ui: &mut egui::Ui) {
        ui.scope(|ui| {
            ui.spacing_mut().item_spacing.x = 1.0;
            for act in [Act::Close, Act::Maximize, Act::Minimize] {
                if !window_button(ui, act).clicked() {
                    continue;
                }
                let command = match act {
                    Act::Minimize => ViewportCommand::Minimized(true),
                    Act::Maximize => ViewportCommand::Maximized(!maximized(ui.ctx())),
                    Act::Close => ViewportCommand::Close,
                };
                ui.ctx().send_viewport_cmd(command);
            }
        });
    }

    /// The empty part of the header: dragging moves the window, a double click maximizes or restores it.
    /// Called before the header's controls, which stand on top of it.
    pub(super) fn window_handle(&mut self, ui: &egui::Ui, rect: Rect) {
        let handle = ui.interact(rect, ui.id().with("window-handle"), Sense::click_and_drag());
        if handle.double_clicked() {
            ui.ctx()
                .send_viewport_cmd(ViewportCommand::Maximized(!maximized(ui.ctx())));
        } else if handle.drag_started_by(egui::PointerButton::Primary) {
            ui.ctx().send_viewport_cmd(ViewportCommand::StartDrag);
            self.frame.let_go = true;
        }
    }

    /// The window's rim, on top of everything, and its header while a dialog holds the rest of the window.
    pub(super) fn window_frame(&mut self, ctx: &egui::Context) {
        let palette = Palette::from_context(ctx);
        let window = ctx.content_rect();
        let header = Rect::from_min_size(window.min, egui::vec2(window.width(), HEADER));
        let dialog = ctx.memory(|memory| {
            memory
                .top_modal_layer()
                .map(|layer| memory.area_rect(layer.id))
        });
        // A dialog stops the panels below it; the window still has to move and close.
        if let Some(dialog) = dialog
            && dialog.is_some_and(|dialog| !dialog.intersects(header.shrink(4.0)))
        {
            egui::Area::new(egui::Id::new("window-header"))
                .order(egui::Order::Tooltip)
                .fixed_pos(header.min)
                .constrain(false)
                .show(ctx, |ui| {
                    ui.set_min_size(header.size());
                    self.window_handle(ui, header);
                    let row = header.shrink2(egui::vec2(12.0, 8.0));
                    let mut buttons = ui.new_child(
                        egui::UiBuilder::new()
                            .max_rect(row)
                            .layout(egui::Layout::right_to_left(egui::Align::Center)),
                    );
                    self.window_buttons(&mut buttons);
                });
        }
        if maximized(ctx) {
            return;
        }
        let focused = ctx.input(|input| input.viewport().focused.unwrap_or(true));
        let rim = if focused {
            palette.border
        } else {
            palette.muted
        };
        ctx.layer_painter(egui::LayerId::new(
            egui::Order::Tooltip,
            egui::Id::new("window-rim"),
        ))
        .rect_stroke(
            window,
            round(ctx),
            Stroke::new(2.0_f32, rim),
            egui::StrokeKind::Inside,
        );
        let (pointer, pressed, held) = ctx.input(|input| {
            (
                input.pointer.hover_pos(),
                input.pointer.primary_pressed(),
                input.pointer.any_down(),
            )
        });
        if let Some(edge) = pointer.and_then(|pointer| direction(window, pointer))
            && (pressed || !held)
        {
            ctx.set_cursor_icon(cursor(edge));
            if pressed {
                ctx.send_viewport_cmd(ViewportCommand::BeginResize(edge));
                self.frame.let_go = true;
            }
        }
    }

    /// Tell egui that the pointer let go once the window manager took it over.
    pub(super) fn window_released(&mut self, input: &mut egui::RawInput) {
        if std::mem::take(&mut self.frame.let_go) {
            input.events.push(egui::Event::PointerButton {
                pos: egui::pos2(-1.0, -1.0),
                button: egui::PointerButton::Primary,
                pressed: false,
                modifiers: input.modifiers,
            });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Draw the whole window, clicking `place`: what it asked of the window.
    fn asked(
        ctx: &egui::Context,
        app: &mut LiteApp,
        size: Vec2,
        steps: &[(Pos2, Option<bool>)],
    ) -> Vec<ViewportCommand> {
        let mut asked = Vec::new();
        let mut frame = |events| {
            let mut input = egui::RawInput {
                screen_rect: Some(Rect::from_min_size(Pos2::ZERO, size)),
                events,
                ..Default::default()
            };
            app.window_released(&mut input);
            let output = ctx.run(input, |ctx| app.update_ui(ctx, None));
            asked.extend(
                output.viewport_output[&egui::ViewportId::ROOT]
                    .commands
                    .clone(),
            );
        };
        for _ in 0..3 {
            frame(Vec::new());
        }
        for (pos, pressed) in steps {
            frame(vec![egui::Event::PointerMoved(*pos)]);
            if let Some(pressed) = *pressed {
                frame(vec![egui::Event::PointerButton {
                    pos: *pos,
                    button: egui::PointerButton::Primary,
                    pressed,
                    modifiers: egui::Modifiers::NONE,
                }]);
            }
        }
        asked
    }

    #[test]
    fn the_header_moves_and_closes_the_window_even_behind_a_dialog() {
        let click = |x, y| {
            let place = egui::pos2(x, y);
            [(place, Some(true)), (place, Some(false))]
        };
        for (size, dialog) in [
            (egui::vec2(1140.0, 800.0), false),
            (egui::vec2(1140.0, 800.0), true),
            (egui::vec2(700.0, 560.0), true),
            (egui::vec2(360.0, 240.0), false),
        ] {
            let ctx = egui::Context::default();
            let mut app = LiteApp::with_context(&ctx, true);
            app.project_dialog = dialog;
            let right = size.x - 12.0 - BUTTON.x / 2.0;
            for (index, command) in [
                ViewportCommand::Close,
                ViewportCommand::Maximized(true),
                ViewportCommand::Minimized(true),
            ]
            .into_iter()
            .enumerate()
            {
                let x = right - index as f32 * (BUTTON.x + 1.0);
                let asked = asked(&ctx, &mut app, size, &click(x, HEADER / 2.0));
                assert!(
                    asked.contains(&command),
                    "{command:?} at {size:?}, dialog {dialog}: {asked:?}"
                );
            }
            let start = egui::pos2(size.x - 180.0, 4.0 + RIM);
            let drag = [
                (start, Some(true)),
                (start + egui::vec2(30.0, 10.0), None),
                (start + egui::vec2(60.0, 10.0), None),
            ];
            let moved = asked(&ctx, &mut app, size, &drag);
            assert!(moved.contains(&ViewportCommand::StartDrag), "{size:?}");
            asked(&ctx, &mut app, size, &[]);
            assert!(!ctx.input(|input| input.pointer.any_down()), "let go");
            let edge = egui::pos2(1.0, size.y / 2.0);
            let resized = asked(&ctx, &mut app, size, &[(edge, Some(true))]);
            assert!(resized.contains(&ViewportCommand::BeginResize(ResizeDirection::West)));
        }
    }

    #[test]
    fn the_rim_resizes_and_the_rest_does_not() {
        let window = Rect::from_min_size(Pos2::ZERO, egui::vec2(800.0, 600.0));
        for (x, y, edge) in [
            (2.0, 300.0, Some(ResizeDirection::West)),
            (798.0, 300.0, Some(ResizeDirection::East)),
            (400.0, 1.0, Some(ResizeDirection::North)),
            (400.0, 599.0, Some(ResizeDirection::South)),
            (2.0, 10.0, Some(ResizeDirection::NorthWest)),
            (790.0, 1.0, Some(ResizeDirection::NorthEast)),
            (3.0, 597.0, Some(ResizeDirection::SouthWest)),
            (797.0, 590.0, Some(ResizeDirection::SouthEast)),
            (12.0, 12.0, None),
            (400.0, 300.0, None),
            (900.0, 300.0, None),
        ] {
            assert_eq!(direction(window, egui::pos2(x, y)), edge, "at {x}, {y}");
        }
    }
}
