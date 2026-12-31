#version 450

layout(set = 0, binding = 1) uniform sampler2D object_texture;
layout(location = 0) in vec3 in_normal;
layout(location = 1) in vec2 in_uv;
layout(location = 2) flat in float in_id;
layout(location = 0) out vec4 out_albedo;
layout(location = 1) out vec4 out_normal;

void main() {
    out_albedo = texture(object_texture, in_uv);
    out_normal = vec4(normalize(in_normal), in_id);  // alpha: object id, 1 ground, 2 cube_a, 3 cube_b
}
