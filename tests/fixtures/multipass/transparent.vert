#version 450
#extension GL_GOOGLE_include_directive : require
#include "common.glsl"

void main() {
    vec2 q = kQuad[gl_VertexIndex];
    vec2 shift = vec2(0.006, 0.003) * float(gl_InstanceIndex);
    gl_Position = frame.view_proj * vec4(vec3(q * vec2(0.8, 0.55) + shift, 0.0) + vec3(-0.2, 0.9, 1.5), 1.0);
}
