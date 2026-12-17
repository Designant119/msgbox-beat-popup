#version 330 core
// 来源：7f9f74dd91ec79e582770b7dfa55b21f.bundle / Shader "PostEffects/esc"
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
uniform 	float _Brightness;
uniform 	float _Saturation;
uniform 	float _Contrast;
uniform 	vec3 _AverageColor;
uniform sampler2D _MainTex;
in vec2 vs_TEXCOORD0;
layout(location = 0) out vec4 SV_Target0;
vec4 u_xlat16_0;
float u_xlat16_1;
vec3 u_xlat2;
void main()
{
    u_xlat16_0 = texture(_MainTex, vs_TEXCOORD0.xy);
    u_xlat16_1 = dot(u_xlat16_0.xyz, vec3(0.212500006, 0.715399981, 0.0720999986));
    u_xlat2.xyz = u_xlat16_0.xyz + (-vec3(u_xlat16_1));
    u_xlat2.xyz = vec3(vec3(_Saturation, _Saturation, _Saturation)) * u_xlat2.xyz + vec3(u_xlat16_1);
    u_xlat2.xyz = u_xlat2.xyz + (-_AverageColor.xyz);
    u_xlat2.xyz = vec3(vec3(_Contrast, _Contrast, _Contrast)) * u_xlat2.xyz + _AverageColor.xyz;
    u_xlat16_0.xyz = u_xlat2.xyz * vec3(_Brightness);
    SV_Target0 = u_xlat16_0;
    return;
}
