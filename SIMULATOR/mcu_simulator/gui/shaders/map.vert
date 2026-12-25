#version 440
// A textured rectangle for every instance. Build with: pyside6-qsb --glsl "300 es,150" --hlsl 50 --msl 12 -o map.vert.qsb map.vert
layout(location = 0) in vec2 corner;  // 0 or 1 across and down
layout(location = 1) in vec4 place;   // where it goes: x, y, width and height in pixels
layout(location = 2) in vec4 piece;   // which part of the texture it shows, from 0 to 1
layout(location = 0) out vec2 at;
layout(std140, binding = 0) uniform Screen { mat4 pixels; };

void main()
{
    at = piece.xy + corner * piece.zw;
    gl_Position = pixels * vec4(place.xy + corner * place.zw, 0.0, 1.0);
}
