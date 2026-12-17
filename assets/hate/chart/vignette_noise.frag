#version 330 core
// 来源：7f9f74dd91ec79e582770b7dfa55b21f.bundle / Shader "PostEffects/vignette"
// 仅做桌面 OpenGL 3.3 兼容改写（版本号/去精度限定/location 由程序指定），公式逐行未动


#define HLSLCC_ENABLE_UNIFORM_BUFFERS 1
#if HLSLCC_ENABLE_UNIFORM_BUFFERS
#define UNITY_UNIFORM
#else
#define UNITY_UNIFORM uniform
#endif
#define UNITY_SUPPORTS_UNIFORM_LOCATION 1
#if UNITY_SUPPORTS_UNIFORM_LOCATION
#define UNITY_LOCATION(x) layout(location = x)
#define UNITY_BINDING(x) layout(binding = x, std140)
#else
#define UNITY_LOCATION(x)
#define UNITY_BINDING(x) layout(std140)
#endif
uniform 	vec4 _SinTime;
uniform 	float _NoiseSaturation;
uniform 	float _NoiseBrightness;
layout(location = 0) out vec4 SV_Target0;
vec4 u_xlat0;
vec4 u_xlat1;
vec4 u_xlat16_1;
vec4 u_xlat2;
vec4 u_xlat16_2;
vec4 u_xlat16_3;
vec3 u_xlat16_4;
float u_xlat5;
bool u_xlatb5;
vec2 u_xlat6;
float u_xlat16_8;
float u_xlat10;
float u_xlat11;
bool u_xlatb11;
float u_xlat16_18;
void main()
{
vec4 hlslcc_FragCoord = vec4(gl_FragCoord.xyz, 1.0/gl_FragCoord.w);
    u_xlat0 = hlslcc_FragCoord.xyyx * _SinTime.xyyx;
    u_xlat1 = u_xlat0 * vec4(0.103100002, 0.103100002, 0.103100002, 0.103100002) + vec4(6.09623432, 8.60783958, 8.60783958, 6.09623432);
    u_xlat0 = u_xlat0.wzwz * vec4(0.103100002, 0.103100002, 0.103100002, 0.103100002) + vec4(1.52148008, 7.41844368, 4.41411209, 2.25424623);
    u_xlat0 = fract(u_xlat0);
    u_xlat1 = fract(u_xlat1);
    u_xlat1 = u_xlat1 + vec4(0.322998047, 0.322998047, 33.6529999, 33.6529999);
    u_xlat11 = dot(u_xlat1.xyx, u_xlat1.zww);
    u_xlat1.xy = vec2(u_xlat11) + u_xlat1.xy;
    u_xlat6.x = u_xlat1.y + u_xlat1.x;
    u_xlat1.x = u_xlat1.x * u_xlat6.x;
    u_xlat2 = u_xlat0.zwwz + vec4(0.374389648, 0.374389648, 33.7043915, 33.7043915);
    u_xlat0 = u_xlat0.xyyx + vec4(0.124023438, 0.124023438, 33.4540253, 33.4540253);
    u_xlat6.x = dot(u_xlat2.xyx, u_xlat2.zww);
    u_xlat6.xy = u_xlat6.xx + u_xlat2.xy;
    u_xlat11 = u_xlat6.y + u_xlat6.x;
    u_xlat1.y = u_xlat6.x * u_xlat11;
    u_xlat1.xy = fract(u_xlat1.xy);
    u_xlat16_3.x = (-u_xlat1.y) + u_xlat1.x;
    u_xlatb11 = u_xlat1.y>=u_xlat1.x;
    u_xlat16_8 = (u_xlatb11) ? 1.0 : 0.0;
    u_xlat16_2.y = u_xlat16_8 * u_xlat16_3.x + u_xlat1.y;
    u_xlat16_3.x = (-u_xlat1.x) + u_xlat1.y;
    u_xlat16_2.x = u_xlat16_8 * u_xlat16_3.x + u_xlat1.x;
    u_xlat16_3.x = float(1.0);
    u_xlat16_3.z = float(-1.0);
    u_xlat16_2.zw = vec2(u_xlat16_8) * u_xlat16_3.xz + vec2(-1.0, 0.666666687);
    u_xlat16_1.xyz = (-u_xlat16_2.xyw);
    u_xlat10 = dot(u_xlat0.xyx, u_xlat0.zww);
    u_xlat0.xy = vec2(u_xlat10) + u_xlat0.xy;
    u_xlat5 = u_xlat0.y + u_xlat0.x;
    u_xlat0.x = u_xlat0.x * u_xlat5;
    u_xlat0.x = fract(u_xlat0.x);
    u_xlat16_1.w = (-u_xlat0.x);
    u_xlat16_3.yzw = u_xlat16_1.yzw + u_xlat16_2.yzx;
    u_xlat16_3.x = u_xlat16_1.x + u_xlat0.x;
    u_xlatb5 = u_xlat0.x>=u_xlat16_2.x;
    u_xlat16_4.x = (u_xlatb5) ? 1.0 : 0.0;
    u_xlat16_3.xyz = u_xlat16_4.xxx * u_xlat16_3.xyz + u_xlat16_2.xyw;
    u_xlat16_18 = u_xlat16_4.x * u_xlat16_3.w + u_xlat0.x;
    u_xlat16_4.x = min(u_xlat16_3.y, u_xlat16_18);
    u_xlat16_8 = (-u_xlat16_3.y) + u_xlat16_18;
    u_xlat16_18 = u_xlat16_3.x + (-u_xlat16_4.x);
    u_xlat0.x = u_xlat16_18 * 6.0 + 1.00000001e-10;
    u_xlat0.x = u_xlat16_8 / u_xlat0.x;
    u_xlat0.x = u_xlat0.x + u_xlat16_3.z;
    u_xlat16_4.xyz = abs(u_xlat0.xxx) + vec3(1.0, 0.666666687, 0.333333343);
    u_xlat16_4.xyz = fract(u_xlat16_4.xyz);
    u_xlat16_4.xyz = u_xlat16_4.xyz * vec3(6.0, 6.0, 6.0) + vec3(-3.0, -3.0, -3.0);
    u_xlat16_4.xyz = abs(u_xlat16_4.xyz) + vec3(-1.0, -1.0, -1.0);
    u_xlat16_4.xyz = clamp(u_xlat16_4.xyz, 0.0, 1.0);
    u_xlat16_4.xyz = u_xlat16_4.xyz + vec3(-1.0, -1.0, -1.0);
    u_xlat0.x = u_xlat16_3.x + 1.00000001e-10;
    u_xlat5 = u_xlat16_3.x * _NoiseBrightness;
    u_xlat0.x = u_xlat16_18 / u_xlat0.x;
    u_xlat0.x = u_xlat0.x * _NoiseSaturation;
    u_xlat16_3.xyz = u_xlat0.xxx * u_xlat16_4.xyz + vec3(1.0, 1.0, 1.0);
    SV_Target0.xyz = vec3(u_xlat5) * u_xlat16_3.xyz;
    SV_Target0.xyz = clamp(SV_Target0.xyz, 0.0, 1.0);
    SV_Target0.w = 1.0;
    return;
}
