#!/usr/bin/env python3
"""Draw the phone app's icon and logo: the MCU Flasher family's bolt over a phone with a chip's pins.

One list of shapes, in the adaptive icon's 108-unit square, becomes every picture:
  drawable/ic_launcher_background.xml, ic_launcher_foreground.xml   the adaptive icon
  drawable/ic_launcher_monochrome.xml                               its one-color form for themed icons
  drawable/ic_flasher_mark.xml                                      the logo inside the app
  mipmap-*/ic_launcher.webp, ic_launcher_round.webp                 Android 7, which has no adaptive icon
  tools/icon.svg                                                    the whole drawing, for a look

Run it with Python, PySide6 and Pillow after changing a shape: python3 tools/make_icon.py
"""
from __future__ import annotations

import io
import os
from pathlib import Path

RES = Path(__file__).resolve().parents[1] / "app/src/main/res"
# The bolt of src/assets/mcu_icon.svg, its corners rounded by the outline around it.
BOLT = "M62.6,28.4L55.7,51.2L67.6,50.3L44.9,81.4L51.6,58.6L39.9,59.4Z"


def linear(x1, y1, x2, y2, *stops):
    return ("linear", (x1, y1, x2, y2), stops)


def radial(x, y, r, *stops):
    return ("radial", (x, y, r), stops)


GOLD_PIN = linear(0, 0, 0, 3.4, (0, "#F6E0A4"), (.4, "#E6CA83"), (1, "#8F753D"))
TILE = linear(0, 18, 0, 90, (0, "#3A4358"), (.5, "#27303D"), (1, "#181D28"))
RIM = linear(62, 28, 45, 82, (0, "#FFF3C4"), (.45, "#FFD768"), (1, "#FFC941"))


def rounded(x, y, w, h, r):
    return (f"M{x + r:g},{y:g}h{w - 2 * r:g}a{r:g},{r:g} 0,0 1,{r:g} {r:g}v{h - 2 * r:g}a{r:g},{r:g} 0,0 1,-{r:g} {r:g}"
            f"h-{w - 2 * r:g}a{r:g},{r:g} 0,0 1,-{r:g} -{r:g}v-{h - 2 * r:g}a{r:g},{r:g} 0,0 1,{r:g} -{r:g}z")


def circle(x, y, r):
    return f"M{x - r:g},{y:g}a{r:g},{r:g} 0,1 0,{2 * r:g} 0a{r:g},{r:g} 0,1 0,-{2 * r:g} 0z"


def shape(path, fill=None, stroke=None, width=0, alpha=1.0, evenodd=False):
    return {"path": path, "fill": fill, "stroke": stroke, "width": width, "alpha": alpha, "evenodd": evenodd}


def foreground():
    shapes = []
    pins = [36.5 + 6.5 * index for index in range(6)]
    for y in pins:
        for x in (29.6, 70.4):
            pin = linear(0, y, 0, y + 3.2, *GOLD_PIN[2])
            shapes.append(shape(rounded(x, y, 8, 3.2, .7), pin))
    # The phone: a metal frame, its glass, the camera and the bar to swipe on.
    frame = linear(36, 24, 72, 84, (0, "#8FA3B8"), (.35, "#4A586B"), (1, "#7C8FA5"))
    shapes += [
        shape(rounded(35.4, 24.6, 37.2, 58.8, 7.6), "#0A0E16"),
        shape(rounded(36.2, 25.4, 35.6, 57.2, 6.9), frame),
        shape(rounded(37.7, 26.9, 32.6, 54.2, 5.6), linear(0, 27, 0, 81, (0, "#16202E"), (1, "#0C121B"))),
        shape("M49.5,29.9h9", stroke="#2C3A4D", width=1.5),
        shape("M48.5,78.4h11", stroke="#5D7087", width=1.1),
    ]
    # Traces and two lights, as on the family's chip.
    shapes += [
        shape("M41,33.5v8.2l3.4,3.4v4.2M44.2,33.5v5l2.6,2.6M67,74.5v-8.2l-3.4,-3.4v-3.6M63.8,74.5v-4.6l-2.4,-2.4",
              stroke="#2FA9BE", width=.8),
        shape("M41,66.5h3.2l2.2,2.2M41,70h1.8l2.2,2.2", stroke="#C98F3A", width=.8),
        shape(circle(66.2, 35, 3.6), radial(66.2, 35, 3.6, (0, "#B34FE3F2"), (1, "#004FE3F2"))),
        shape(circle(66.2, 35, 1.25), "#7DEDF9"),
        shape(circle(42, 75, 3.6), radial(42, 75, 3.6, (0, "#B3FFB347"), (1, "#00FFB347"))),
        shape(circle(42, 75, 1.25), "#FFC36B"),
    ]
    # The bolt: a dark edge that lifts it, a gold rim and four facets.
    shapes += [
        shape(BOLT, "#080B12", "#080B12", 7.4, .82),
        shape(BOLT, RIM, RIM, 4.2),
        shape(BOLT, "#8A5510", "#8A5510", 1.5),
        shape("M62.6,28.4L39.9,59.4L48.6,54.2Z", linear(62, 28, 42, 60, (0, "#FFF6DA"), (1, "#E9BE6E"))),
        shape("M62.6,28.4L48.6,54.2L51.6,58.6L55.7,51.2Z", linear(62, 28, 50, 56, (0, "#F2CB5C"), (1, "#B97A1C"))),
        shape("M39.9,59.4L48.6,54.2L51.6,58.6Z", linear(40, 59, 52, 56, (0, "#F6E3AE"), (1, "#C98F26"))),
        shape("M67.6,50.3L55.7,51.2L51.6,58.6L57.8,56.6Z", linear(68, 50, 52, 58, (0, "#FFF0C2"), (1, "#E3B250"))),
        shape("M51.6,58.6L57.8,56.6L44.9,81.4Z", linear(56, 57, 45, 81, (0, "#D2922B"), (1, "#FFDB6B"))),
        shape("M67.6,50.3L57.8,56.6L44.9,81.4Z", linear(68, 50, 45, 81, (0, "#C48A2A"), (.6, "#9A6315"), (1, "#F2C858"))),
    ]
    return shapes


def monochrome():
    ink = "#FFFFFF"
    shapes = [shape(rounded(x, y, 5.4, 3.2, .7), ink) for y in (36.5 + 6.5 * i for i in range(6)) for x in (29.6, 73)]
    # The screen is cut out of the phone, so the bolt stays readable in one color.
    shapes.append(shape(rounded(36.2, 25.4, 35.6, 57.2, 6.9) + rounded(39.7, 28.9, 28.6, 50.2, 3.6), ink, evenodd=True))
    shapes.append(shape("M58.6,35.5L43.6,57.2h8.2L48.4,72.5L64.4,50.8h-8.4Z", ink, ink, 1.6))
    return shapes


def android(shapes, size=108, shift=0.0, viewport=108.0, comment=""):
    out = ['<?xml version="1.0" encoding="utf-8"?>', f"<!-- {comment} Drawn by tools/make_icon.py. -->",
           '<vector xmlns:android="http://schemas.android.com/apk/res/android"',
           '    xmlns:aapt="http://schemas.android.com/aapt"',
           f'    android:width="{size}dp"', f'    android:height="{size}dp"',
           f'    android:viewportWidth="{viewport:g}"', f'    android:viewportHeight="{viewport:g}">']
    inside = "    "
    if shift:
        out.append(f'    <group android:translateX="{-shift:g}" android:translateY="{-shift:g}">')
        inside = "        "

    def argb(color, alpha=1.0):
        color = color[1:]
        own = int(color[:2], 16) / 255 if len(color) == 8 else 1.0
        return f"#{round(own * alpha * 255):02X}{color[-6:]}" if own * alpha < 1 else f"#{color[-6:]}"

    for item in shapes:
        gradients, attributes = [], [f'android:pathData="{item["path"]}"']
        for name, paint in (("fillColor", item["fill"]), ("strokeColor", item["stroke"])):
            if paint is None:
                continue
            if isinstance(paint, str):
                attributes.append(f'android:{name}="{argb(paint, item["alpha"])}"')
                continue
            kind, place, stops = paint
            where = (dict(zip(("startX", "startY", "endX", "endY"), place)) if kind == "linear"
                     else dict(zip(("centerX", "centerY", "gradientRadius"), place)))
            gradients.append((name, kind, where, stops))
        if item["width"]:
            attributes += [f'android:strokeWidth="{item["width"]:g}"', 'android:strokeLineCap="round"',
                           'android:strokeLineJoin="round"']
        if item["evenodd"]:
            attributes.append('android:fillType="evenOdd"')
        out.append(f"{inside}<path")
        out += [f"{inside}    {line}" for line in attributes]
        if not gradients:
            out[-1] += " />"
            continue
        out[-1] += ">"
        for name, kind, where, stops in gradients:
            out.append(f'{inside}    <aapt:attr name="android:{name}">')
            out.append(f'{inside}        <gradient android:type="{kind}" '
                       + " ".join(f'android:{key}="{value:g}"' for key, value in where.items()) + ">")
            out += [f'{inside}            <item android:offset="{at:g}" android:color="{argb(color)}" />' for at, color in stops]
            out += [f"{inside}        </gradient>", f"{inside}    </aapt:attr>"]
        out.append(f"{inside}</path>")
    if shift:
        out.append("    </group>")
    return "\n".join(out) + "\n</vector>\n"


def svg(shapes, view=(0, 0, 108, 108), clip=""):
    defs, body = [], []

    def paint(value):
        if value is None:
            return "none", 1.0
        if isinstance(value, str):
            return f"#{value[-6:]}", int(value[1:3], 16) / 255 if len(value) == 9 else 1.0
        kind, place, stops = value
        name = f"g{len(defs)}"
        where = (dict(zip(("x1", "y1", "x2", "y2"), place)) if kind == "linear" else dict(zip(("cx", "cy", "r"), place)))
        inner = "".join(f'<stop offset="{at:g}" stop-color="{paint(color)[0]}" stop-opacity="{paint(color)[1]:.3g}"/>'
                        for at, color in stops)
        attributes = " ".join(f'{key}="{number:g}"' for key, number in where.items())
        defs.append(f'<{kind}Gradient id="{name}" gradientUnits="userSpaceOnUse" {attributes}>{inner}</{kind}Gradient>')
        return f"url(#{name})", 1.0

    for item in shapes:
        fill, fill_alpha = paint(item["fill"])
        stroke, stroke_alpha = paint(item["stroke"])
        body.append(f'<path d="{item["path"]}" fill="{fill}" fill-opacity="{fill_alpha * item["alpha"]:.3g}" stroke="{stroke}" '
                    f'stroke-opacity="{stroke_alpha * item["alpha"]:.3g}" stroke-width="{item["width"]:g}" '
                    f'stroke-linecap="round" stroke-linejoin="round" fill-rule="{"evenodd" if item["evenodd"] else "nonzero"}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{" ".join(f"{n:g}" for n in view)}">'
            f'<defs>{"".join(defs)}</defs>{"".join(body)}</svg>\n')


def raster(source, size):
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    from PIL import Image
    renderer = QSvgRenderer(QByteArray(source.encode()))
    image = QImage(size * 4, size * 4, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.ReadWrite)
    image.save(buffer, "PNG")
    return Image.open(io.BytesIO(bytes(buffer.data()))).resize((size, size), Image.Resampling.LANCZOS)


def main():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication
    application = QGuiApplication.instance() or QGuiApplication([])
    front, back = foreground(), [shape("M0,0h108v108h-108z", TILE)]
    drawable = RES / "drawable"
    for name, text in {
        "ic_launcher_background": android(back, comment="The graphite tile of the MCU Flasher icons."),
        "ic_launcher_foreground": android(front, comment="A phone with a chip's pins and the MCU Flasher bolt."),
        "ic_launcher_monochrome": android(monochrome(), comment="The icon in one color, for themed icons."),
        "ic_flasher_mark": android(front, 72, 18.0, 72.0, "The logo inside the app: the icon's drawing without its margin."),
    }.items():
        (drawable / f"{name}.xml").write_text(text, encoding="utf-8", newline="\n")
    view = (18, 18, 72, 72)
    square = svg([shape(rounded(18, 18, 72, 72, 16), TILE), *front], view)
    disc = svg([shape(circle(54, 54, 36), TILE), *front], view)
    (Path(__file__).with_name("icon.svg")).write_text(square, encoding="utf-8", newline="\n")
    for density, size in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
        for name, source in (("ic_launcher", square), ("ic_launcher_round", disc)):
            raster(source, size).save(RES / f"mipmap-{density}" / f"{name}.webp", lossless=True)
    del application


if __name__ == "__main__":
    main()
