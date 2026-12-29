#version 440
// Build with: pyside6-qsb --glsl "300 es,150" --hlsl 50 --msl 12 -o map.frag.qsb map.frag
layout(location = 0) in vec2 at;
layout(location = 1) flat in vec4 axes;
layout(location = 2) flat in vec4 box;
layout(location = 3) flat in vec4 piece;
layout(location = 4) flat in vec4 ink;
layout(location = 5) flat in vec4 line;
layout(location = 6) flat in vec4 shape;
layout(location = 7) flat in float unit;
layout(location = 0) out vec4 color;
layout(std140, binding = 0) uniform Screen {
    mat4 pixels;
    vec4 map;
};
layout(binding = 1) uniform sampler2D picture;

// How much of a pixel lies inside an edge that is this many pixels away. Inside is below zero.
float inside(float away) { return clamp(0.5 - away, 0.0, 1.0); }

// The same for a shape that is only `depth` pixels from its edge at most, so a thin line gets fainter and not wider.
float inside(float away, float depth) { return inside(away) - inside(away + 2.0 * depth); }

// How much of a pixel a stretch from -reach to reach covers.
float across(float place, float reach) { return clamp(place + reach + 0.5, 0.0, 1.0) - clamp(place - reach + 0.5, 0.0, 1.0); }

vec4 over(vec4 top, vec4 below) { return top + below * (1.0 - top.a); }

// A piece of the texture at a place from 0 to 1. It never takes a pixel of its neighbor.
vec4 sprite(vec4 where, vec2 place)
{
    vec2 pixel = where.xy + clamp(place * where.zw, vec2(0.5), where.zw - 0.5);
    return textureLod(picture, pixel / vec2(textureSize(picture, 0)), 0.0);
}

ivec4 bytes(ivec2 texel) { return ivec4(texelFetch(picture, ivec2(piece.xy) + texel, 0) * 255.0 + 0.5); }

// One pixel of a display, straight from the memory that the sketch wrote.
vec3 memory(int kind, ivec2 spot)
{
    spot = clamp(spot, ivec2(0), ivec2(piece.zw) - 1);
    if (kind == 6) {  // RGB565, two bytes for a pixel and the low one first
        if (shape.z > 0.5)
            spot.x = int(piece.z) - 1 - spot.x;
        ivec4 two = bytes(ivec2(spot.x / 2, spot.y));
        ivec2 word = (spot.x & 1) == 0 ? two.xy : two.zw;
        vec3 light = vec3(float(word.y >> 3) / 31.0, float((word.y & 7) << 3 | word.x >> 5) / 63.0, float(word.x & 31) / 31.0);
        return shape.y > 0.5 ? 1.0 - light : light;
    }
    int bits = bytes(ivec2(spot.x / 4, spot.y / 8))[spot.x & 3];  // eight pixels in a byte, from the top down
    return ((bits >> (spot.y & 7) & 1) == 1) != (shape.y > 0.5) ? ink.rgb : line.rgb;
}

vec4 screen(int kind)
{
    vec2 place = (at / box.zw * 0.5 + 0.5) * piece.zw;
    vec2 first = floor(place - 0.5), part = place - 0.5 - first;
    ivec2 spot = ivec2(first);
    vec3 light = mix(mix(memory(kind, spot), memory(kind, spot + ivec2(1, 0)), part.x),
                     mix(memory(kind, spot + ivec2(0, 1)), memory(kind, spot + ivec2(1, 1)), part.x), part.y);
    return vec4(light, 1.0) * ink.a * across(at.x * unit, box.z * unit) * across(at.y * unit, box.w * unit);
}

// The charges on a straight piece of a wire. They need no word from the processor to move on.
vec4 charges()
{
    float gap = ink.x, way = ink.z;
    float moved = ink.y + way * map.w, turns = floor(moved / gap);
    float start = ink.w + moved - turns * gap;  // where the first one of the whole wire is
    float nearest = floor((axes.z + dot(at, axes.xy) - start) / gap + 0.5);
    vec4 result = vec4(0.0);
    for (int step = -1; step <= 1; ++step) {
        float number = nearest + float(step), place = start + number * gap;
        if (place < axes.z || place >= axes.w)
            continue;
        vec2 spot = (at - axes.xy * (place - axes.z)) / box.zw * 0.5 + 0.5;
        if (spot != clamp(spot, 0.0, 1.0))
            continue;
        vec4 badge = piece;
        if (shape.y > 0.5) {  // the bits of a data wire: each charge keeps the sign of its own
            int bit = int(floor(line.w * (turns - number) - line.x + 0.5));
            if (bit < 0 || bit > 47 || (int(bit < 24 ? line.y : line.z) >> bit % 24 & 1) == 0)
                badge.xy = shape.zw;
        }
        result = over(sprite(badge, spot), result);
    }
    return result;
}

void main()
{
    int kind = int(shape.x + 0.5);
    if (kind == 0 || kind == 10) {  // a picture, in a tint or as it is
        color = sprite(piece, at / box.zw * 0.5 + 0.5) * ink * across(at.x * unit, box.z * unit) * across(at.y * unit, box.w * unit);
    } else if (kind == 1 || kind == 2) {  // a rectangle with round corners or an ellipse, with a line around it
        float edge, reach = shape.z * 0.5 * unit, filled;
        vec2 half_size = box.zw * unit, spot = at * unit;
        float depth = min(half_size.x, half_size.y);
        if (kind == 1) {
            float radius = shape.y * unit;
            vec2 corner = abs(spot) - half_size + radius;
            edge = length(max(corner, 0.0)) + min(max(corner.x, corner.y), 0.0) - radius;
            filled = radius > 0.0 ? inside(edge, depth) : across(spot.x, half_size.x) * across(spot.y, half_size.y);
        } else {
            vec2 flat_spot = spot / half_size, slope = flat_spot / half_size;
            float far = length(flat_spot);
            edge = far > 0.0 ? far * (far - 1.0) / max(length(slope), 1e-6) : -depth;
            filled = inside(max(edge, -depth), depth);
        }
        color = ink * filled;
        if (reach > 0.0)
            color = over(line * (inside(edge - reach) - inside(edge + reach)), color);
    } else if (kind == 3) {  // light that fades towards its rim
        float far = length(at) / box.z, middle = shape.y;
        float strong = far < middle ? mix(ink.a, line.x, far / middle) : mix(line.x, line.y, min(1.0, (far - middle) / (1.0 - middle)));
        strong *= inside((length(at) - box.z) * unit);
        color = vec4(ink.rgb * strong, strong);
    } else if (kind == 4) {  // the dots of the map, a tile that goes on without an end
        // A little more than half a pixel, or a dot between two pixels of the screen would flicker.
        vec2 tile = fract((box.xy + axes.xy * at.x + axes.zw * at.y) / shape.y) * piece.zw + 0.503;
        color = texelFetch(picture, ivec2(piece.xy) + ivec2(mod(floor(tile), piece.zw)), 0);
    } else if (kind == 5) {  // the dots of one character: five across, and eight down
        vec2 spot = at + box.zw;
        ivec2 own = ivec2(floor(spot / shape.y));
        float lit = 0.0;
        for (int row = max(0, own.y - 1); row <= min(7, own.y + 1); ++row)
            for (int column = max(0, own.x - 1); column <= min(4, own.x + 1); ++column) {
                if ((int(row < 4 ? piece.x : piece.y) >> (row & 3) * 5 + column & 1) == 1) {
                    vec2 away = (spot - vec2(column, row) * shape.y - shape.z * 0.5) * unit;
                    lit += across(away.x, shape.z * 0.5 * unit) * across(away.y, shape.z * 0.5 * unit);
                }
            }
        color = ink * min(lit, 1.0);
    } else if (kind == 6 || kind == 7) {
        color = screen(kind);
    } else if (kind == 8) {
        color = charges();
    } else {  // a piece of a ring, with round ends. Its middle is to the right
        float angle = shape.w, reach = shape.z * 0.5 * unit;
        vec2 spot = vec2(at.x, abs(at.y)), end = shape.y * vec2(cos(angle), sin(angle));
        float away = atan(spot.y, spot.x) <= angle ? abs(length(spot) - shape.y) : length(spot - end);
        color = ink * inside(away * unit - reach, reach);
    }
}
