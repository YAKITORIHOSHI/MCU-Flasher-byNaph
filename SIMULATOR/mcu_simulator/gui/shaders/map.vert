#version 440
// One shape of the map for every instance. Build with: pyside6-qsb --glsl "300 es,150" --hlsl 50 --msl 12 -o map.vert.qsb map.vert
layout(location = 0) in vec2 corner;  // 0 or 1 across and down
layout(location = 1) in vec4 its_axes;    // where one of its own units goes on the map, across and down
layout(location = 2) in vec4 its_box;     // its middle on the map, and half of its width and height in its own units
layout(location = 3) in vec4 its_piece;   // the pixels of the texture that it shows: x, y, width and height
layout(location = 4) in vec4 its_ink;
layout(location = 5) in vec4 its_line;
layout(location = 6) in vec4 its_shape;   // its kind, as in `gui/card_painter.py`, and three numbers of that kind
// The names from here on are the ones in `map.frag`, because older cards join the two by name.
layout(location = 0) out vec2 at;  // from its middle, in its own units
layout(location = 1) flat out vec4 axes;
layout(location = 2) flat out vec4 box;
layout(location = 3) flat out vec4 piece;
layout(location = 4) flat out vec4 ink;
layout(location = 5) flat out vec4 line;
layout(location = 6) flat out vec4 shape;
layout(location = 7) flat out float unit;  // pixels of the screen in one of its units
layout(std140, binding = 0) uniform Screen {
    mat4 pixels;
    vec4 map;     // pixels for one unit of the map, where its origin is, and how far the charges have come
};

void main()
{
    axes = its_axes;
    box = its_box;
    piece = its_piece;
    ink = its_ink;
    line = its_line;
    shape = its_shape;
    int kind = int(shape.x + 0.5);
    vec2 spot;
    unit = kind == 10 ? 1.0 : length(axes.xy) * map.x;
    if (kind == 8) {  // charges: from the first place that one can be at to the last
        vec2 last = box.xy + axes.xy * (axes.w - axes.z);
        spot = mix(min(box.xy, last) - box.zw, max(box.xy, last) + box.zw, corner);
        at = spot - box.xy;
    } else {
        // Smooth edges and lines need some room around the shape.
        float room = kind == 4 ? 0.0 : 1.0 / unit + (kind == 1 || kind == 2 ? shape.z * 0.5 : 0.0);
        at = (corner * 2.0 - 1.0) * (box.zw + room);
        spot = box.xy + axes.xy * at.x + axes.zw * at.y;
    }
    gl_Position = pixels * vec4(kind == 10 ? spot : spot * map.x + map.yz, 0.0, 1.0);
}
