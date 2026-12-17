#version 330 core
// 来源：PostEffects/Glitch 顶点程序（7f9f74dd...bundle）。vs4/layer 偏移哈希逐行照搬，
// 只把 Unity 的矩阵变换换成 Graphics.Blit 的全屏三角带。
uniform vec4 _Time;
uniform vec4 _CosTime;
uniform vec2 _Layer1Strength;
uniform vec2 _Layer2Strength;
uniform vec2 _Layer3Strength;
uniform float _Layer1Speed;
uniform float _Layer2Speed;
uniform float _Layer3Speed;
in vec2 in_pos;
out vec2 vs_TEXCOORD0;
out vec2 vs_TEXCOORD1;
out vec4 vs_TEXCOORD2;
out vec2 vs_TEXCOORD3;
out vec3 vs_TEXCOORD4;
void main()
{
    vec2 uv = in_pos * 0.5 + 0.5;
    vs_TEXCOORD0 = uv;
    vs_TEXCOORD1 = uv;

    vec4 u_xlat0;
    vec4 u_xlat1;
    vec4 u_xlat2;
    vec2 u_xlat6;
    vec2 u_xlat7;
    u_xlat0.xyz = _Time.yzw * vec3(_Layer1Speed, _Layer2Speed, _Layer3Speed);
    u_xlat1 = u_xlat0.xxyy * vec4(0.103100002, 0.103100002, 0.103100002, 0.103100002) + vec4(0.546000004, 0.152999997, 0.546000004, 0.152999997);
    u_xlat0 = u_xlat0.zzzz * vec4(0.103100002, 0.103100002, 0.103100002, 0.103100002) + vec4(0.546000004, 0.546000004, 0.152999997, 0.152999997);
    u_xlat0 = fract(u_xlat0);
    u_xlat0 = u_xlat0 + vec4(0.224023432, 33.5540237, 0.474389642, 33.80439);
    u_xlat0.xy = u_xlat0.yw * u_xlat0.xz;
    u_xlat1 = fract(u_xlat1);
    u_xlat2 = u_xlat1.xxyy + vec4(0.224023432, 33.5540237, 0.474389642, 33.80439);
    u_xlat1 = u_xlat1.zzww + vec4(0.224023432, 33.5540237, 0.474389642, 33.80439);
    u_xlat6.xy = u_xlat1.yw * u_xlat1.xz;
    u_xlat1.xy = u_xlat2.yw * u_xlat2.xz;
    u_xlat1.x = dot(u_xlat1.xx, u_xlat1.xx);
    u_xlat1.y = dot(u_xlat1.yy, u_xlat1.yy);
    u_xlat2.xy = fract(u_xlat1.xy);
    u_xlat1.xy = u_xlat2.xy * _CosTime.ww;
    u_xlat7.x = dot(u_xlat1.xy, u_xlat1.xy);
    u_xlat7.x = inversesqrt(u_xlat7.x);
    u_xlat1.xy = u_xlat7.xx * u_xlat1.xy;
    vs_TEXCOORD2.xy = u_xlat1.xy * vec2(_Layer1Strength.x, _Layer1Strength.y);
    u_xlat6.x = dot(u_xlat6.xx, u_xlat6.xx);
    u_xlat6.y = dot(u_xlat6.yy, u_xlat6.yy);
    u_xlat7.xy = fract(u_xlat6.xy);
    u_xlat6.xy = u_xlat7.xy * _CosTime.ww;
    u_xlat1.x = dot(u_xlat6.xy, u_xlat6.xy);
    u_xlat1.x = inversesqrt(u_xlat1.x);
    u_xlat6.xy = u_xlat6.xy * u_xlat1.xx;
    vs_TEXCOORD2.zw = u_xlat6.xy * _Layer2Strength.xy;
    u_xlat0.x = dot(u_xlat0.xx, u_xlat0.xx);
    u_xlat0.y = dot(u_xlat0.yy, u_xlat0.yy);
    u_xlat1.xy = fract(u_xlat0.xy);
    u_xlat0.xy = u_xlat1.xy * _CosTime.ww;
    u_xlat6.x = dot(u_xlat0.xy, u_xlat0.xy);
    u_xlat6.x = inversesqrt(u_xlat6.x);
    u_xlat0.xy = u_xlat6.xx * u_xlat0.xy;
    vs_TEXCOORD3.xy = u_xlat0.xy * vec2(_Layer3Strength.x, _Layer3Strength.y);
    u_xlat0.xyz = _Time.yzw * vec3(0.103100002, 0.103100002, 0.103100002) + vec3(0.1919, 0.810000002, 0.114500001);
    u_xlat0.xyz = fract(u_xlat0.xyz);
    u_xlat6.xy = u_xlat0.zz + vec2(0.730783105, 34.0607834);
    u_xlat1 = u_xlat0.xxyy + vec4(0.16393432, 33.4939346, 0.948907495, 34.2789078);
    u_xlat0.xy = u_xlat1.yw * u_xlat1.xz;
    u_xlat6.x = u_xlat6.y * u_xlat6.x;
    u_xlat0.z = dot(u_xlat6.xx, u_xlat6.xx);
    u_xlat0.x = dot(u_xlat0.xx, u_xlat0.xx);
    u_xlat0.y = dot(u_xlat0.yy, u_xlat0.yy);
    u_xlat1.xyz = fract(u_xlat0.xyz);
    vs_TEXCOORD4.xyz = u_xlat1.xyz;
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
