#version 450
#extension GL_GOOGLE_include_directive : require
#include "common.glsl"
#include "scene.glsl"

void main() {
    vec3 world, normal;
    vec2 uv;
    sceneVertex(gl_VertexIndex, world, normal, uv);
    gl_Position = frame.light_view_proj * vec4(world, 1.0);
}
