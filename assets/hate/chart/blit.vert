#version 330 core
// Graphics.Blit 全屏三角带顶点；vs_TEXCOORD0/1 都是屏幕 UV（左下原点，和 Unity 一致）
in vec2 in_pos;
uniform vec4 uC2;
uniform vec2 uC3;
uniform vec3 uC4;
out vec2 vs_TEXCOORD0;
out vec2 vs_TEXCOORD1;
out vec4 vs_TEXCOORD2;
out vec2 vs_TEXCOORD3;
out vec3 vs_TEXCOORD4;
void main(){
    vec2 uv = in_pos * 0.5 + 0.5;
    vs_TEXCOORD0 = uv;
    vs_TEXCOORD1 = uv;
    vs_TEXCOORD2 = uC2;
    vs_TEXCOORD3 = uC3;
    vs_TEXCOORD4 = uC4;
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
