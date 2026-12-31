// Procedural geometry: object 0 is the ground quad, 1 is cube_a, 2 is cube_b.
layout(push_constant) uniform Push { int object; } push;

void sceneVertex(int index, out vec3 world, out vec3 normal, out vec2 uv) {
    vec2 q = kQuad[index % 6];
    uv = q * 0.5 + 0.5;
    if (push.object == 0) {
        world = vec3(q.x * 4.0, 0.0, -q.y * 4.0);
        normal = vec3(0, 1, 0);
        return;
    }
    int face = index / 6;
    vec3 n = vec3(0);
    n[face / 2] = face % 2 == 0 ? 1.0 : -1.0;
    vec3 u = n.yzx;
    vec3 local = n + u * q.x + cross(n, u) * q.y;
    if (push.object == 1) {
        world = local * 0.6 + vec3(-1.2, 0.6, 0.0);
        normal = n;
        return;
    }
    float c = cos(frame.animation.x), s = sin(frame.animation.x);
    mat3 turn = mat3(c, 0, -s, 0, 1, 0, s, 0, c);
    world = turn * local * 0.75 + vec3(1.2, 0.75, -0.4);
    normal = turn * n;
}
