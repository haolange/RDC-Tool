// Declarations shared by the sample's shaders; the layouts mirror the structs in multipass.cpp.
layout(set = 0, binding = 0, std140) uniform FrameUbo {
    mat4 view_proj;
    mat4 light_view_proj;
    vec4 light_dir;
    vec4 animation;  // x: cube_b rotation angle in radians
} frame;

struct Light {
    vec4 position_radius;
    vec4 color;
};

const int kLightCount = 8;
const vec2 kQuad[6] = vec2[](vec2(-1, -1), vec2(1, -1), vec2(1, 1), vec2(-1, -1), vec2(1, 1), vec2(-1, 1));
