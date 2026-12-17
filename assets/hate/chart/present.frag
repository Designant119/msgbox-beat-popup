#version 330 core
// 最终输出：alpha 固定 1；需要写回 Windows 32 位 DIB（BGRA）时把 R/B 换回去
uniform sampler2D _MainTex;
uniform int _SwapOut;
in vec2 vs_TEXCOORD0;
out vec4 SV_Target0;
void main(){
    vec4 c = texture(_MainTex, vs_TEXCOORD0);
    SV_Target0 = (_SwapOut == 1) ? vec4(c.bgr, 1.0) : vec4(c.rgb, 1.0);
}
