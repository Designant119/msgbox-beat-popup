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
uniform 	float _Smooth;
uniform 	float _Radius;
uniform 	vec2 _Center;
uniform 	float _Darkness;
uniform 	float _LineOpacity;
uniform 	float _NoiseBrightness;
uniform sampler2D _MainTex;
uniform sampler2D _NoiseCol;
in vec2 vs_TEXCOORD0;
layout(location = 0) out vec4 SV_Target0;
vec4 u_xlat16_0;
vec2 u_xlat1;
vec3 u_xlat16_1;
bool u_xlatb1;
vec3 u_xlat16_2;
float u_xlat4;
void main()
{
    u_xlat16_0 = texture(_MainTex, vs_TEXCOORD0.xy);
    u_xlatb1 = 0.0<_NoiseBrightness;
    if(u_xlatb1){
        u_xlat16_1.xyz = texture(_NoiseCol, vs_TEXCOORD0.xy).xyz;
        u_xlat16_2.xyz = u_xlat16_1.xyz * vec3(0.400000006, 0.400000006, 0.400000006);
        u_xlat16_2.xyz = max(u_xlat16_0.xyz, u_xlat16_2.xyz);
    } else {
        u_xlat16_2.xyz = u_xlat16_0.xyz;
    }
    u_xlat1.x = vs_TEXCOORD0.y * 850.0;
    u_xlat1.x = sin(u_xlat1.x);
    u_xlat1.x = u_xlat1.x * 0.5 + -0.25;
    u_xlat1.x = u_xlat1.x * 4.0;
    u_xlat1.x = max(u_xlat1.x, 0.0);
    u_xlat4 = u_xlat1.x * -2.0 + 3.0;
    u_xlat1.x = u_xlat1.x * u_xlat1.x;
    u_xlat1.x = u_xlat1.x * u_xlat4;
    u_xlat16_2.xyz = u_xlat1.xxx * vec3(vec3(_LineOpacity, _LineOpacity, _LineOpacity)) + u_xlat16_2.xyz;
    u_xlat1.xy = vs_TEXCOORD0.xy + (-vec2(_Center.x, _Center.y));
    u_xlat1.x = dot(u_xlat1.xy, u_xlat1.xy);
    u_xlat1.x = sqrt(u_xlat1.x);
    u_xlat1.x = u_xlat1.x + (-_Radius);
    u_xlat4 = float(1.0) / _Smooth;
    u_xlat1.x = u_xlat4 * u_xlat1.x;
    u_xlat1.x = clamp(u_xlat1.x, 0.0, 1.0);
    u_xlat4 = u_xlat1.x * -2.0 + 3.0;
    u_xlat1.x = u_xlat1.x * u_xlat1.x;
    u_xlat1.x = u_xlat1.x * u_xlat4;
    u_xlat1.x = (-u_xlat1.x) * _Darkness + 1.0;
    u_xlat16_0.xyz = abs(u_xlat1.xxx) * u_xlat16_2.xyz;
    SV_Target0 = u_xlat16_0;
    return;
}
