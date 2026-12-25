#version 440
// Build with: pyside6-qsb --glsl "300 es,150" --hlsl 50 --msl 12 -o map.frag.qsb map.frag
layout(location = 0) in vec2 at;
layout(location = 0) out vec4 color;
layout(binding = 1) uniform sampler2D picture;

void main()
{
    color = texture(picture, at);
}
