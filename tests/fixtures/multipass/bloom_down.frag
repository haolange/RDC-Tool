#version 450

layout(set = 0, binding = 0) uniform sampler2D source;
layout(location = 0) in vec2 in_uv;
layout(location = 0) out vec4 out_color;

void main() {
    vec2 texel = 1.0 / vec2(textureSize(source, 0));
    out_color = 0.25 * (texture(source, in_uv + texel * vec2(-1, -1)) + texture(source, in_uv + texel * vec2(1, -1)) +
                        texture(source, in_uv + texel * vec2(-1, 1)) + texture(source, in_uv + texel * vec2(1, 1)));
}
