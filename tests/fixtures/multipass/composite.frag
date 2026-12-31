#version 450

layout(set = 0, binding = 0) uniform sampler2D hdr_color;
layout(set = 0, binding = 1) uniform sampler2D bloom;
layout(set = 0, binding = 2) uniform sampler2D history;
layout(location = 0) in vec2 in_uv;
layout(location = 0) out vec4 out_color;

void main() {
    vec3 color = texture(hdr_color, in_uv).rgb + 0.08 * texture(bloom, in_uv).rgb;
    color = color / (1.0 + color);
    out_color = vec4(mix(color, texture(history, in_uv).rgb, 0.2), 1.0);
}
