#version 330 core
// 来源：7f9f74dd91ec79e582770b7dfa55b21f.bundle / Shader "PostEffects/rgb"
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
uniform 	float _Deform;
uniform 	float _Radius;
uniform 	vec2 _Center;
uniform sampler2D _MainTex;
in vec2 vs_TEXCOORD0;
layout(location = 0) out vec4 SV_Target0;
vec4 u_xlat0;
vec2 u_xlat16_0;
float u_xlat1;
float u_xlat3;
void main()
{
    u_xlat0 = vs_TEXCOORD0.xyxy + (-vec4(_Center.x, _Center.y, _Center.x, _Center.y));
    u_xlat1 = dot(u_xlat0.zw, u_xlat0.zw);
    u_xlat3 = sqrt(u_xlat1);
    u_xlat1 = inversesqrt(u_xlat1);
    u_xlat0 = u_xlat0 * vec4(u_xlat1);
    u_xlat1 = u_xlat3 * _Deform;
    u_xlat1 = log2(u_xlat1);
    u_xlat1 = u_xlat1 * _Radius;
    u_xlat1 = exp2(u_xlat1);
    u_xlat0 = u_xlat0 * vec4(u_xlat1);
    u_xlat0 = (-u_xlat0) * vec4(0.330000013, 0.330000013, 0.660000026, 0.660000026) + vs_TEXCOORD0.xyxy;
    u_xlat16_0.x = texture(_MainTex, u_xlat0.xy).y;
    u_xlat16_0.y = texture(_MainTex, u_xlat0.zw).z;
    SV_Target0.yz = u_xlat16_0.xy;
    u_xlat16_0.x = texture(_MainTex, vs_TEXCOORD0.xy).x;
    SV_Target0.x = u_xlat16_0.x;
    SV_Target0.w = 0.0;
    return;
}
