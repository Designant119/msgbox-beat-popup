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
uniform 	vec4 hlslcc_mtx4x4unity_ObjectToWorld[4];
uniform 	vec4 hlslcc_mtx4x4unity_MatrixVP[4];
uniform 	float _Scale;
uniform 	float _Aspect;
in highp vec4 in_POSITION0;
in highp vec2 in_TEXCOORD0;
out highp vec2 vs_TEXCOORD0;
out highp vec2 vs_TEXCOORD1;
vec4 u_xlat0;
vec4 u_xlat1;
void main()
{
    u_xlat0.x = max(_Scale, 9.99999975e-06);
    u_xlat1.xw = in_TEXCOORD0.xy + vec2(-0.5, -0.5);
    u_xlat1.z = u_xlat1.x * _Aspect;
    u_xlat0.xy = u_xlat1.zw / u_xlat0.xx;
    vs_TEXCOORD1.xy = u_xlat0.xy + vec2(0.5, 0.5);
    vs_TEXCOORD0.xy = in_TEXCOORD0.xy;
    u_xlat0 = in_POSITION0.yyyy * hlslcc_mtx4x4unity_ObjectToWorld[1];
    u_xlat0 = hlslcc_mtx4x4unity_ObjectToWorld[0] * in_POSITION0.xxxx + u_xlat0;
    u_xlat0 = hlslcc_mtx4x4unity_ObjectToWorld[2] * in_POSITION0.zzzz + u_xlat0;
    u_xlat0 = u_xlat0 + hlslcc_mtx4x4unity_ObjectToWorld[3];
    u_xlat1 = u_xlat0.yyyy * hlslcc_mtx4x4unity_MatrixVP[1];
    u_xlat1 = hlslcc_mtx4x4unity_MatrixVP[0] * u_xlat0.xxxx + u_xlat1;
    u_xlat1 = hlslcc_mtx4x4unity_MatrixVP[2] * u_xlat0.zzzz + u_xlat1;
    gl_Position = hlslcc_mtx4x4unity_MatrixVP[3] * u_xlat0.wwww + u_xlat1;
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
uniform 	vec4 _Time;
uniform 	vec4 _WireNoiseArray_TexelSize;
uniform 	float _NoiseFrameCount;
uniform 	float _NoiseMoveSpeed;
uniform 	float _NoiseEvolveSpeed;
uniform 	vec2 _NoiseScale;
uniform 	vec2 _NoiseOffset;
uniform 	float _SeamBlend;
uniform 	float _CenterMaskRadius;
uniform 	float _CenterMaskSmoothness;
uniform 	float _EdgeMaskRadius;
uniform 	float _EdgeMaskSmoothness;
uniform 	float _DisplaceStrength;
uniform 	vec2 _DisplaceMapOffset;
uniform 	vec2 _DisplaceMapScale;
uniform 	float _DisplaceSpeed;
uniform 	float _GlitchMapBrightness;
uniform 	float _GlitchMapContrast;
uniform 	vec2 _GlitchMapOffset;
uniform 	vec2 _GlitchMapScale;
uniform 	vec3 _CenterColor;
uniform 	vec3 _EdgeColor;
uniform 	float _ColorBlend;
UNITY_LOCATION(0) uniform mediump sampler2D _MainTex;
UNITY_LOCATION(1) uniform mediump sampler2D _DisplaceMap;
UNITY_LOCATION(2) uniform mediump sampler2D _GlitchMap;
UNITY_LOCATION(3) uniform mediump sampler2DArray _WireNoiseArray;
in highp vec2 vs_TEXCOORD0;
in highp vec2 vs_TEXCOORD1;
layout(location = 0) out mediump vec4 SV_Target0;
vec4 u_xlat0;
mediump float u_xlat16_0;
vec2 u_xlat1;
mediump vec4 u_xlat16_1;
bvec2 u_xlatb1;
vec4 u_xlat2;
mediump float u_xlat16_2;
vec2 u_xlat3;
vec2 u_xlat4;
mediump vec3 u_xlat16_5;
vec2 u_xlat6;
bool u_xlatb7;
vec2 u_xlat12;
mediump float u_xlat16_12;
bool u_xlatb12;
vec2 u_xlat13;
bvec2 u_xlatb13;
float u_xlat18;
mediump float u_xlat16_18;
bool u_xlatb18;
mediump float u_xlat16_23;
void main()
{
    u_xlat0.xy = vs_TEXCOORD1.yx + vec2(-0.5, -0.5);
    u_xlat12.x = max(abs(u_xlat0.y), abs(u_xlat0.x));
    u_xlat12.x = float(1.0) / u_xlat12.x;
    u_xlat18 = min(abs(u_xlat0.y), abs(u_xlat0.x));
    u_xlat12.x = u_xlat12.x * u_xlat18;
    u_xlat18 = u_xlat12.x * u_xlat12.x;
    u_xlat1.x = u_xlat18 * 0.0208350997 + -0.0851330012;
    u_xlat1.x = u_xlat18 * u_xlat1.x + 0.180141002;
    u_xlat1.x = u_xlat18 * u_xlat1.x + -0.330299497;
    u_xlat18 = u_xlat18 * u_xlat1.x + 0.999866009;
    u_xlat1.x = u_xlat18 * u_xlat12.x;
    u_xlat1.x = u_xlat1.x * -2.0 + 1.57079637;
    u_xlatb7 = abs(u_xlat0.y)<abs(u_xlat0.x);
    u_xlat1.x = u_xlatb7 ? u_xlat1.x : float(0.0);
    u_xlat12.x = u_xlat12.x * u_xlat18 + u_xlat1.x;
    u_xlatb18 = u_xlat0.y<(-u_xlat0.y);
    u_xlat18 = u_xlatb18 ? -3.14159274 : float(0.0);
    u_xlat12.x = u_xlat18 + u_xlat12.x;
    u_xlat18 = min(u_xlat0.y, u_xlat0.x);
    u_xlatb18 = u_xlat18<(-u_xlat18);
    u_xlat1.x = max(u_xlat0.y, u_xlat0.x);
    u_xlat0.x = dot(u_xlat0.xy, u_xlat0.xy);
    u_xlat0.x = sqrt(u_xlat0.x);
    u_xlatb1.x = u_xlat1.x>=(-u_xlat1.x);
    u_xlatb18 = u_xlatb18 && u_xlatb1.x;
    u_xlat0.y = (u_xlatb18) ? (-u_xlat12.x) : u_xlat12.x;
    u_xlat12.xy = _Time.xx * vec2(_DisplaceSpeed) + _DisplaceMapOffset.xy;
    u_xlat12.xy = u_xlat12.xy + u_xlat0.xy;
    u_xlat12.xy = u_xlat12.xy + vec2(-0.5, -0.5);
    u_xlat12.xy = u_xlat12.xy * vec2(_DisplaceMapScale.x, _DisplaceMapScale.y) + vec2(0.5, 0.5);
    u_xlat12.xy = abs(u_xlat12.xy) * vec2(0.5, 0.5);
    u_xlatb1.xy = greaterThanEqual(u_xlat12.xyxx, (-u_xlat12.xyxx)).xy;
    u_xlat12.xy = fract(u_xlat12.xy);
    {
        vec2 hlslcc_movcTemp = u_xlat12;
        hlslcc_movcTemp.x = (u_xlatb1.x) ? u_xlat12.x : (-u_xlat12.x);
        hlslcc_movcTemp.y = (u_xlatb1.y) ? u_xlat12.y : (-u_xlat12.y);
        u_xlat12 = hlslcc_movcTemp;
    }
    u_xlat12.xy = u_xlat12.xy * vec2(2.0, 2.0) + vec2(-1.0, -1.0);
    u_xlat12.xy = -abs(u_xlat12.xy) + vec2(1.0, 1.0);
    u_xlat16_12 = texture(_DisplaceMap, u_xlat12.xy).x;
    u_xlat16_2 = u_xlat16_12 + -0.5;
    u_xlat12.x = u_xlat16_2 * _DisplaceStrength;
    u_xlat1.xy = vec2(u_xlat16_2) * vec2(vec2(_DisplaceStrength, _DisplaceStrength)) + u_xlat0.xy;
    u_xlat13.xy = _Time.xx * vec2(vec2(_NoiseMoveSpeed, _NoiseMoveSpeed)) + vec2(_NoiseOffset.x, _NoiseOffset.y);
    u_xlat0.xw = u_xlat0.xy + u_xlat13.xy;
    u_xlat0.xw = u_xlat0.xw + vec2(-0.5, -0.5);
    u_xlat0.xz = u_xlat0.xw * _NoiseScale.xy + u_xlat12.xx;
    u_xlat0.xz = u_xlat0.xz + vec2(0.5, 0.5);
    u_xlat0.xz = abs(u_xlat0.xz) * vec2(0.5, 0.5);
    u_xlatb13.xy = greaterThanEqual(u_xlat0.xzxz, (-u_xlat0.xzxz)).xy;
    u_xlat0.xz = fract(u_xlat0.xz);
    {
        vec4 hlslcc_movcTemp = u_xlat0;
        hlslcc_movcTemp.x = (u_xlatb13.x) ? u_xlat0.x : (-u_xlat0.x);
        hlslcc_movcTemp.z = (u_xlatb13.y) ? u_xlat0.z : (-u_xlat0.z);
        u_xlat0 = hlslcc_movcTemp;
    }
    u_xlat0.xz = u_xlat0.xz * vec2(2.0, 2.0) + vec2(-1.0, -1.0);
    u_xlat0.xyz = -abs(u_xlat0.xyz) + vec3(1.0, 3.14159274, 1.0);
    u_xlat13.xy = _WireNoiseArray_TexelSize.xy * vec2(0.5, 0.5);
    u_xlat3.xy = (-_WireNoiseArray_TexelSize.xy) + vec2(1.0, 1.0);
    u_xlat2.xy = u_xlat0.xz * u_xlat3.xy + u_xlat13.xy;
    u_xlat0.x = _Time.y * _NoiseEvolveSpeed;
    u_xlat0.x = u_xlat0.x / _NoiseFrameCount;
    u_xlatb12 = u_xlat0.x>=(-u_xlat0.x);
    u_xlat0.x = fract(abs(u_xlat0.x));
    u_xlat0.x = (u_xlatb12) ? u_xlat0.x : (-u_xlat0.x);
    u_xlat0.x = u_xlat0.x * _NoiseFrameCount;
    u_xlat2.z = floor(u_xlat0.x);
    u_xlat0.x = fract(u_xlat0.x);
    u_xlat12.x = u_xlat2.z + 1.0;
    u_xlat16_18 = texture(_WireNoiseArray, u_xlat2.xyz).x;
    u_xlatb13.x = u_xlat12.x>=_NoiseFrameCount;
    u_xlat13.x = u_xlatb13.x ? 1.0 : float(0.0);
    u_xlat2.w = (-_NoiseFrameCount) * u_xlat13.x + u_xlat12.x;
    u_xlat16_12 = texture(_WireNoiseArray, u_xlat2.xyw).x;
    u_xlat12.x = (-u_xlat16_18) + u_xlat16_12;
    u_xlat0.x = u_xlat0.x * u_xlat12.x + u_xlat16_18;
    u_xlat12.x = _SeamBlend * 3.14159274;
    u_xlat12.x = float(1.0) / u_xlat12.x;
    u_xlat6.x = u_xlat12.x * u_xlat0.y;
    u_xlat6.x = clamp(u_xlat6.x, 0.0, 1.0);
    u_xlat12.x = u_xlat6.x * -2.0 + 3.0;
    u_xlat6.x = u_xlat6.x * u_xlat6.x;
    u_xlat6.x = u_xlat6.x * u_xlat12.x;
    u_xlat0.x = u_xlat6.x * u_xlat0.x;
    u_xlat3.x = sin(u_xlat1.y);
    u_xlat4.x = cos(u_xlat1.y);
    u_xlat4.y = u_xlat3.x;
    u_xlat6.xy = u_xlat1.xx * u_xlat4.xy;
    u_xlat6.x = dot(u_xlat6.xy, u_xlat6.xy);
    u_xlat6.x = sqrt(u_xlat6.x);
    u_xlat6.y = u_xlat6.x + (-_CenterMaskRadius);
    u_xlat6.x = u_xlat6.x + (-_EdgeMaskRadius);
    u_xlat1.xy = max(vec2(_CenterMaskSmoothness, _EdgeMaskSmoothness), vec2(9.99999975e-06, 9.99999975e-06));
    u_xlat1.xy = vec2(1.0, 1.0) / u_xlat1.xy;
    u_xlat6.xy = u_xlat6.xy * u_xlat1.yx;
    u_xlat6.xy = clamp(u_xlat6.xy, 0.0, 1.0);
    u_xlat18 = u_xlat6.y * -2.0 + 3.0;
    u_xlat12.x = u_xlat6.y * u_xlat6.y;
    u_xlat6.y = u_xlat12.x * u_xlat18;
    u_xlat18 = u_xlat6.x * -2.0 + 3.0;
    u_xlat6.x = u_xlat6.x * u_xlat6.x;
    u_xlat6.x = u_xlat6.x * u_xlat18;
    u_xlat6.xy = min(u_xlat6.xy, vec2(1.0, 1.0));
    u_xlat16_5.x = u_xlat0.x * u_xlat6.y + u_xlat6.x;
    u_xlat16_5.x = clamp(u_xlat16_5.x, 0.0, 1.0);
    u_xlat0.xyz = (-_CenterColor.xyz) + _EdgeColor.xyz;
    u_xlat0.xyz = vec3(vec3(_ColorBlend, _ColorBlend, _ColorBlend)) * u_xlat0.xyz + _CenterColor.xyz;
    u_xlat0.xyz = u_xlat16_5.xxx * u_xlat0.xyz + (-u_xlat16_5.xxx);
    u_xlat18 = _ColorBlend;
    u_xlat18 = clamp(u_xlat18, 0.0, 1.0);
    u_xlat0.xyz = vec3(u_xlat18) * u_xlat0.xyz + u_xlat16_5.xxx;
    u_xlat16_1 = texture(_MainTex, vs_TEXCOORD0.xy);
    u_xlat16_5.xyz = (-u_xlat0.xyz) + u_xlat16_1.xyz;
    u_xlat16_5.xyz = (-u_xlat16_1.xyz) + abs(u_xlat16_5.xyz);
    u_xlat0.xy = vs_TEXCOORD0.xy + _GlitchMapOffset.xy;
    u_xlat0.xy = u_xlat0.xy + vec2(-0.5, -0.5);
    u_xlat0.xy = u_xlat0.xy * vec2(_GlitchMapScale.x, _GlitchMapScale.y) + vec2(0.5, 0.5);
    u_xlat16_0 = texture(_GlitchMap, u_xlat0.xy).x;
    u_xlat16_23 = u_xlat16_0 + -0.5;
    u_xlat0.x = u_xlat16_23 * _GlitchMapContrast + 0.5;
    u_xlat16_23 = u_xlat0.x * _GlitchMapBrightness;
    u_xlat16_23 = clamp(u_xlat16_23, 0.0, 1.0);
    SV_Target0.xyz = vec3(u_xlat16_23) * u_xlat16_5.xyz + u_xlat16_1.xyz;
    SV_Target0.w = u_xlat16_1.w;
    return;
}

#endif
