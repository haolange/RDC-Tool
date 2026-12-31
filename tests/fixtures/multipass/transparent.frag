#version 450

layout(location = 0) out vec4 out_color;

void main() {
#ifdef OVERDRAW
    const float alpha = 0.02;  // 32 layers accumulate to about 0.48
#else
    const float alpha = 0.4;
#endif
    out_color = vec4(0.15, 0.5, 1.2, alpha);
}
