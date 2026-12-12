#ifdef VERTEX
#version 300 es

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
uniform 	vec4 _Time;
uniform 	vec4 _CosTime;
uniform 	vec4 hlslcc_mtx4x4unity_ObjectToWorld[4];
uniform 	vec4 hlslcc_mtx4x4unity_MatrixV[4];
uniform 	vec4 hlslcc_mtx4x4unity_MatrixVP[4];
uniform 	vec2 _Layer1Strength;
uniform 	vec2 _Layer2Strength;
uniform 	vec2 _Layer3Strength;
uniform 	float _Layer1Speed;
uniform 	float _Layer2Speed;
uniform 	float _Layer3Speed;
in highp vec4 in_POSITION0;
in highp vec4 in_COLOR0;
out highp vec2 vs_TEXCOORD0;
highp  vec4 phase0_Output0_0;
out highp vec2 vs_TEXCOORD1;
out highp vec4 vs_COLOR0;
out highp vec4 vs_TEXCOORD2;
out highp vec2 vs_TEXCOORD3;
out mediump vec3 vs_TEXCOORD4;
vec4 u_xlat0;
vec4 u_xlat1;
vec4 u_xlat2;
vec2 u_xlat6;
vec2 u_xlat7;
void main()
{
    u_xlat0 = in_POSITION0.yyyy * hlslcc_mtx4x4unity_ObjectToWorld[1];
    u_xlat0 = hlslcc_mtx4x4unity_ObjectToWorld[0] * in_POSITION0.xxxx + u_xlat0;
    u_xlat0 = hlslcc_mtx4x4unity_ObjectToWorld[2] * in_POSITION0.zzzz + u_xlat0;
    u_xlat0 = u_xlat0 + hlslcc_mtx4x4unity_ObjectToWorld[3];
    u_xlat1 = u_xlat0.yyyy * hlslcc_mtx4x4unity_MatrixV[1].xyxy;
    u_xlat1 = hlslcc_mtx4x4unity_MatrixV[0].xyxy * u_xlat0.xxxx + u_xlat1;
    u_xlat1 = hlslcc_mtx4x4unity_MatrixV[2].xyxy * u_xlat0.zzzz + u_xlat1;
    phase0_Output0_0 = hlslcc_mtx4x4unity_MatrixV[3].xyxy * u_xlat0.wwww + u_xlat1;
    u_xlat1 = u_xlat0.yyyy * hlslcc_mtx4x4unity_MatrixVP[1];
    u_xlat1 = hlslcc_mtx4x4unity_MatrixVP[0] * u_xlat0.xxxx + u_xlat1;
    u_xlat1 = hlslcc_mtx4x4unity_MatrixVP[2] * u_xlat0.zzzz + u_xlat1;
    gl_Position = hlslcc_mtx4x4unity_MatrixVP[3] * u_xlat0.wwww + u_xlat1;
    vs_COLOR0 = in_COLOR0;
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
vs_TEXCOORD0 = phase0_Output0_0.xy;
vs_TEXCOORD1 = phase0_Output0_0.zw;
    return;
}

#endif
#ifdef FRAGMENT
#version 300 es

precision highp float;
precision highp int;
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
UNITY_LOCATION(0) uniform mediump sampler2D _GlitchTex;
UNITY_LOCATION(1) uniform mediump sampler2D _MainTex;
in highp vec2 vs_TEXCOORD0;
in highp vec2 vs_TEXCOORD1;
in highp vec4 vs_TEXCOORD2;
in highp vec2 vs_TEXCOORD3;
in mediump vec3 vs_TEXCOORD4;
layout(location = 0) out mediump vec4 SV_Target0;
vec3 u_xlat0;
mediump vec3 u_xlat16_0;
vec4 u_xlat1;
vec2 u_xlat4;
mediump float u_xlat16_4;
void main()
{
    u_xlat16_0.xyz = texture(_GlitchTex, vs_TEXCOORD1.xy).xyz;
    u_xlat0.xyz = u_xlat16_0.xyz + vec3(-0.5, -0.5, -0.5);
    u_xlat0.xyz = u_xlat0.xyz * vec3(_GlitchRange);
    u_xlat4.xy = u_xlat0.zz * vs_TEXCOORD3.xy;
    u_xlat1 = u_xlat0.xxyy * vs_TEXCOORD2;
    u_xlat0.xy = u_xlat1.xy * vs_TEXCOORD4.xx + vs_TEXCOORD0.xy;
    u_xlat1.xy = u_xlat1.zw * vs_TEXCOORD4.yy + u_xlat0.xy;
    u_xlat16_0.x = texture(_MainTex, u_xlat0.xy).x;
    SV_Target0.x = u_xlat16_0.x;
    u_xlat0.xy = u_xlat4.xy * vs_TEXCOORD4.zz + u_xlat1.xy;
    u_xlat16_4 = texture(_MainTex, u_xlat1.xy).y;
    SV_Target0.y = u_xlat16_4;
    u_xlat16_0.x = texture(_MainTex, u_xlat0.xy).z;
    SV_Target0.z = u_xlat16_0.x;
    SV_Target0.w = 1.0;
    return;
}

#endif
	�u
�#ifdef VERTEX
#version 300 es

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
uniform 	vec4 _Time;
uniform 	vec4 _CosTime;
uniform 	vec4 hlslcc_mtx4x4unity_ObjectToWorld[4];
uniform 	vec4 hlslcc_mtx4x4unity_MatrixV[4];
uniform 	vec4 hlslcc_mtx4x4unity_MatrixVP[4];
uniform 	vec2 _Layer1Strength;
uniform 	vec2 _Layer2Strength;
uniform 	vec2 _Layer3Strength;
uniform 	float _Layer1Speed;
uniform 	float _Layer2Speed;
uniform 	float _Layer3Speed;
in highp vec4 in_POSITION0;
in highp vec4 in_COLOR0;
out highp vec2 vs_TEXCOORD0;
highp  vec4 phase0_Output0_0;
out highp vec2 vs_TEXCOORD1;
out highp vec4 vs_COLOR0;
out highp vec4 vs_TEXCOORD2;
out highp vec2 vs_TEXCOORD3;
out mediump vec3 vs_TEXCOORD4;
vec4 u_xlat0;
vec4 u_xlat1;
vec4 u_xlat2;
vec2 u_xlat6;
vec2 u_xlat7;
void main()
{
    u_xlat0 = in_POSITION0.yyyy * hlslcc_mtx4x4unity_ObjectToWorld[1];
    u_xlat0 = hlslcc_mtx4x4unity_ObjectToWorld[0] * in_POSITION0.xxxx + u_xlat0;
    u_xlat0 = hlslcc_mtx4x4unity_ObjectToWorld[2] * in_POSITION0.zzzz + u_xlat0;
    u_xlat0 = u_xlat0 + hlslcc_mtx4x4unity_ObjectToWorld[3];
    u_xlat1 = u_xlat0.yyyy * hlslcc_mtx4x4unity_MatrixV[1].xyxy;
    u_xlat1 = hlslcc_mtx4x4unity_MatrixV[0].xyxy * u_xlat0.xxxx + u_xlat1;
    u_xlat1 = hlslcc_mtx4x4unity_MatrixV[2].xyxy * u_xlat0.zzzz + u_xlat1;
    phase0_Output0_0 = hlslcc_mtx4x4unity_MatrixV[3].xyxy * u_xlat0.wwww + u_xlat1;
    u_xlat1 = u_xlat0.yyyy * hlslcc_mtx4x4unity_MatrixVP[1];
    u_xlat1 = hlslcc_mtx4x4unity_MatrixVP[0] * u_xlat0.xxxx + u_xlat1;
    u_xlat1 = hlslcc_mtx4x4unity_MatrixVP[2] * u_xlat0.zzzz + u_xlat1;
    gl_Position = hlslcc_mtx4x4unity_MatrixVP[3] * u_xlat0.wwww + u_xlat1;
    vs_COLOR0 = in_COLOR0;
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
vs_TEXCOORD0 = phase0_Output0_0.xy;
vs_TEXCOORD1 = phase0_Output0_0.zw;
    return;
}

#endif
#ifdef FRAGMENT
#version 300 es

precision highp float;
precision highp int;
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
UNITY_LOCATION(0) uniform mediump sampler2D _GlitchTex;
UNITY_LOCATION(1) uniform mediump sampler2D _MainTex;
in highp vec2 vs_TEXCOORD0;
in highp vec2 vs_TEXCOORD1;
in highp vec4 vs_TEXCOORD2;
in highp vec2 vs_TEXCOORD3;
in mediump vec3 vs_TEXCOORD4;
layout(location = 0) out mediump vec4 SV_Target0;
vec3 u_xlat0;
mediump vec4 u_xlat16_0;
vec4 u_xlat1;
vec2 u_xlat4;
void main()
{
    u_xlat16_0.xyz = texture(_GlitchTex, vs_TEXCOORD1.xy).xyz;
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

#endif
	