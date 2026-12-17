#version 330 core
// 来源：7f9f74dd91ec79e582770b7dfa55b21f.bundle / Shader "PostEffects/glitch"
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
uniform 	float _GlitchRange;
uniform sampler2D _GlitchTex;
uniform sampler2D _MainTex;
in vec2 vs_TEXCOORD0;
in vec2 vs_TEXCOORD1;
in vec4 vs_TEXCOORD2;
in vec2 vs_TEXCOORD3;
in vec3 vs_TEXCOORD4;
layout(location = 0) out vec4 SV_Target0;
vec2 mirUV(vec2 x){ vec2 y = mod(x, 2.0); return mix(y, 2.0 - y, step(1.0, y)); }
vec3 u_xlat0;
vec4 u_xlat16_0;
vec4 u_xlat1;
vec2 u_xlat4;
void main()
{
    u_xlat16_0.xyz = texture(_GlitchTex, mirUV(vs_TEXCOORD1.xy)).xyz;
    u_xlat0.xyz = u_xlat16_0.xyz + vec3(-0.5, -0.5, -0.5);
    u_xlat0.xyz = u_xlat0.xyz * vec3(_GlitchRange);
    u_xlat1 = u_xlat0.xxyy * vs_TEXCOORD2;
    u_xlat0.xy = u_xlat0.zz * vs_TEXCOORD3.xy;
    u_xlat4.xy = u_xlat1.xy * vs_TEXCOORD4.xx + vs_TEXCOORD0.xy;
    u_xlat4.xy = u_xlat1.zw * vs_TEXCOORD4.yy + u_xlat4.xy;
    u_xlat0.xy = u_xlat0.xy * vs_TEXCOORD4.zz + u_xlat4.xy;
    u_xlat16_0 = texture(_MainTex, u_xlat0.xy);
    SV_Target0 = u_xlat16_0;
    return;
}
