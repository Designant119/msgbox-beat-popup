#version 330 core
// 把桌面抓屏转正（Windows 抓屏位图是 BGRA），并乘上《ハテ》谱面背景黑幕：rgb *= 1 - bgAlpha
uniform sampler2D _MainTex;
uniform float _BlackAlpha;
uniform int _SwapRGB;
in vec2 vs_TEXCOORD0;
out vec4 SV_Target0;
void main(){
    vec4 c = texture(_MainTex, vs_TEXCOORD0);
    vec3 rgb = (_SwapRGB == 1) ? c.bgr : c.rgb;
    rgb = rgb * (1.0 - _BlackAlpha);
    SV_Target0 = vec4(rgb, 1.0);
}
