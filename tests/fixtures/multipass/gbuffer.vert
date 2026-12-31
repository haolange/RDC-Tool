#version 450
#extension GL_GOOGLE_include_directive : require
#include "common.glsl"
#include "scene.glsl"

layout(location = 0) out vec3 out_normal;
layout(location = 1) out vec2 out_uv;
layout(location = 2) flat out float out_id;

void main() {
    vec3 world;
    sceneVertex(gl_VertexIndex, world, out_normal, out_uv);
    out_id = float(push.object + 1);
    gl_Position = frame.view_proj * vec4(world, 1.0);
}
