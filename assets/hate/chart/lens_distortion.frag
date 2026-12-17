#version 330 core
// 来源：7f9f74dd91ec79e582770b7dfa55b21f.bundle / Shader "PostEffects/lens"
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
uniform 	vec2 _Center;
uniform 	float _Size;
uniform 	float _Convergence;
uniform 	float _Aspect;
uniform 	float _EdgeSmoothness;
uniform sampler2D _MainTex;
in vec2 vs_TEXCOORD0;
layout(location = 0) out vec4 SV_Target0;
vec4 u_xlat0;
vec3 u_xlat1;
vec4 u_xlat16_1;
float u_xlat2;
vec2 u_xlat4;
void main()
{
    u_xlat0.xy = (-_Center.xy) + vec2(1.0, 1.0);
    u_xlat0.yz = max(u_xlat0.xy, _Center.xy);
    u_xlat0.x = u_xlat0.y * _Aspect;
    u_xlat0.x = dot(u_xlat0.xz, u_xlat0.xz);
    u_xlat0.x = sqrt(u_xlat0.x);
    u_xlat0.x = u_xlat0.x * _Size;
    u_xlat0.x = max(u_xlat0.x, 9.99999975e-06);
    u_xlat1.yz = vs_TEXCOORD0.xy + (-_Center.xy);
    u_xlat1.x = u_xlat1.y * _Aspect;
    u_xlat2 = dot(u_xlat1.xz, u_xlat1.xz);
    u_xlat2 = sqrt(u_xlat2);
    u_xlat0.x = u_xlat2 / u_xlat0.x;
    u_xlat0.x = u_xlat0.x * u_xlat0.x;
    u_xlat0.x = (-u_xlat0.x) * _Convergence + 1.0;
    u_xlat0.xy = u_xlat1.yz * u_xlat0.xx + _Center.xy;
    u_xlat4.xy = (-u_xlat0.xy) + vec2(1.0, 1.0);
    u_xlat4.xy = min(u_xlat4.xy, u_xlat0.xy);
    u_xlat16_1 = texture(_MainTex, u_xlat0.xy);
    u_xlat0.x = min(u_xlat4.y, u_xlat4.x);
    u_xlat2 = max(_EdgeSmoothness, 9.99999975e-06);
    u_xlat2 = float(1.0) / u_xlat2;
    u_xlat0.x = u_xlat2 * u_xlat0.x;
    u_xlat0.x = clamp(u_xlat0.x, 0.0, 1.0);
    u_xlat2 = u_xlat0.x * -2.0 + 3.0;
    u_xlat0.x = u_xlat0.x * u_xlat0.x;
    u_xlat0.x = u_xlat0.x * u_xlat2;
    u_xlat0 = u_xlat0.xxxx * u_xlat16_1;
    SV_Target0 = u_xlat0;
    return;
}
