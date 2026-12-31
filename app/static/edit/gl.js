// The renderer: one fragment-shader pass draws the centre circle and the wedges
// round it or the whole frame, and the background. The picture maths is the same as optiscan/picture/chain.py (render_wide).

const VERT = `#version 300 es
in vec2 a;
void main() { gl_Position = vec4(a, 0.0, 1.0); }`;

const FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_tex;
uniform vec2 u_res, u_origin, u_size, u_dx, u_dy;
uniform vec4 u_sq;  // middle of the working rectangle (x, y), its half sides
uniform float u_r0;  // radius of the centre circle
uniform vec2 u_off[8];
uniform float u_lod, u_px, u_gap;
uniform int u_rot, u_cells, u_hover, u_n, u_tiles, u_fine;
uniform vec2 u_tile, u_side;  // half the sides of the middle tile and of the others
uniform float u_scale, u_round;  // the scale of the others against the middle one; the radius of the corners
uniform vec3 u_fly;    // the middle tile while a chosen one flies there: how far it still is, and its size against its own
uniform sampler2D u_prev;  // the canvas as it was before the last change of the whole picture...
uniform float u_mix;   // ...and how far it has given way to the new one (1: gone)
uniform vec3 u_accent; // the outline of the cell under the pointer
uniform sampler2D u_fineTex;
uniform vec4 u_fineRect;  // the part of the source picture the full-size texture holds (u0, v0, u1, v1)
uniform vec3 u_cmy[9], u_rd[27];
uniform sampler2D u_curves;
uniform int u_curved, u_out;
uniform mat3 u_p3;
uniform vec3 u_lumaS, u_lumaP3;
uniform float u_br[9], u_con[9];
uniform sampler2D u_light;  // the light map of the frame (optiscan/picture/lights.py): two numbers a pixel
uniform vec2 u_lit;  // Highlights and Shadows, in units of the brightness
uniform float u_sat, u_exposure, u_black, u_white, u_pivot, u_range, u_purity;
out vec4 o;
const float PI = 3.14159265358979;
const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);
const float CONTRAST = 1.8, RELIT_FLOOR = 0.002;
const vec2 LIGHTS_AT = vec2(0.45, 0.95), DARKS_AT = vec2(0.0, 0.5);

vec2 src(vec2 uv) {
  if (u_rot == 90) return vec2(uv.y, 1.0 - uv.x);
  if (u_rot == 180) return vec2(1.0 - uv.x, 1.0 - uv.y);
  if (u_rot == 270) return vec2(1.0 - uv.y, uv.x);
  return uv;
}
// The working chain is the extended-range one of chain.render_wide: channels may go below 0 and above 1,
// every curve continued outside by point reflections; nothing is clipped until the output conversion.
vec3 f01(vec3 v, float con) {
  v = clamp(v, 0.0, 1.0);
  vec3 below = u_pivot * pow(clamp(v, 0.0, u_pivot) / u_pivot, vec3(con));
  vec3 above = 1.0 - (1.0 - u_pivot) * pow((1.0 - clamp(v, u_pivot, 1.0)) / (1.0 - u_pivot), vec3(con));
  return mix(above, below, lessThan(v, vec3(u_pivot)));
}
vec3 contrastWide(vec3 v, float con) {
  vec3 r = mix(f01(v, con), 2.0 - f01(2.0 - v, con), greaterThan(v, vec3(1.0)));
  r = mix(r, -f01(-v, con), lessThan(v, vec3(0.0)));
  r = mix(r, v, greaterThan(v, vec3(2.0)));
  return mix(r, v, lessThan(v, vec3(-1.0)));
}
float tab(float x, int c) { return texture(u_curves, vec2((clamp(x, 0.0, 1.0) * 255.0 + 0.5) / 256.0, 0.5))[c]; }
float curveWide(float v, int c) {
  float f0 = tab(0.0, c), f1 = tab(1.0, c);
  float r = v > 1.0 ? 2.0 * f1 - tab(2.0 - v, c) : (v < 0.0 ? 2.0 * f0 - tab(-v, c) : tab(v, c));
  if (v > 2.0) r = 2.0 * f1 - f0 + (v - 2.0);
  if (v < -1.0) r = 2.0 * f0 - f1 + (v + 1.0);
  return r;
}
// chain.plain: the value of a grey place in an untouched frame
float plain(float d) {
  float fl = pow(10.0, -u_range), x = u_exposure * (pow(10.0, u_range * (d - 1.0)) - fl) / (1.0 - fl);
  x = clamp((x * (1.0 + x / (u_exposure * u_exposure)) / (1.0 + x) - u_black) / (u_white - u_black), 0.0, 1.0);
  return f01(vec3(x <= 0.0031308 ? x * 12.92 : 1.055 * pow(x, 1.0 / 2.4) - 0.055), CONTRAST).r;
}
vec3 toned(vec3 d, vec3 cmy, float br, float con) {
  d = d + 3.0 * u_purity * (d - vec3((d.r + d.g + d.b) / 3.0));
  float fl = pow(10.0, -u_range);
  vec3 x = (pow(vec3(10.0), u_range * (d - 1.0)) - fl) / (1.0 - fl);
  vec3 g = pow(vec3(10.0), cmy / 100.0);
  x *= g / dot(g, LUMA);
  float e = u_exposure * pow(10.0, br / 100.0);
  x = max(x * e, vec3(-0.5));
  x = x * (1.0 + x / (e * e)) / (1.0 + x);
  x = (x - u_black) / (u_white - u_black);
  float grey = dot(x, LUMA);
  x = grey + u_sat * (x - grey);
  vec3 a = abs(x);
  vec3 v = sign(x) * mix(1.055 * pow(max(a, vec3(1e-9)), vec3(1.0 / 2.4)) - 0.055, a * 12.92, lessThanEqual(a, vec3(0.0031308)));
  return contrastWide(v, con);
}
// s: the place in the source picture, for the light map
vec3 pipeline(vec3 d, vec3 cmy, float br, float con, int slot, vec2 s) {
  vec3 v = toned(d, cmy, br, con);
  if (u_lit != vec2(0.0)) {  // printed darker or lighter where it is light, or dark, round this place: its luminance alone (chain._relit)
    vec2 ab = textureLod(u_light, s, 0.0).rg;
    float b = clamp(ab.x * plain(dot(d, LUMA)) + ab.y, 0.0, 1.0);
    float more = u_lit.x * smoothstep(LIGHTS_AT.x, LIGHTS_AT.y, b) + u_lit.y * (1.0 - smoothstep(DARKS_AT.x, DARKS_AT.y, b));
    v *= (dot(max(toned(d, cmy, br + more, con), 0.0), LUMA) + RELIT_FLOOR) / (dot(max(v, 0.0), LUMA) + RELIT_FLOOR);
  }
  // the tonal ranges: smooth weights of the luminance, each with its own delta in this cell
  float t = clamp(dot(v, LUMA), 0.0, 1.0);
  float ws = 1.0 - smoothstep(0.0, 0.5, t), wh = smoothstep(0.5, 1.0, t);
  v = v + ws * u_rd[slot * 3] + (1.0 - ws - wh) * u_rd[slot * 3 + 1] + wh * u_rd[slot * 3 + 2];
  // the curves: the channel's own, then the master (tables of 256 in one texture, rgb and a)
  if (u_curved == 1) {
    vec3 c = vec3(curveWide(v.r, 0), curveWide(v.g, 1), curveWide(v.b, 2));
    v = vec3(curveWide(c.r, 3), curveWide(c.g, 3), curveWide(c.b, 3));
  }
  return v;
}
// the output conversions (colour.py): extended sRGB-encoded in, display colour out
vec3 decodeSym(vec3 v) {
  vec3 a = abs(v);
  return sign(v) * mix(pow((a + 0.055) / 1.055, vec3(2.4)), a / 12.92, lessThanEqual(a, vec3(0.04045)));
}
vec3 encodeSrgb(vec3 l) {
  vec3 a = clamp(l, 0.0, 1.0);
  return mix(1.055 * pow(max(a, vec3(1e-9)), vec3(1.0 / 2.4)) - 0.055, a * 12.92, lessThanEqual(a, vec3(0.0031308)));
}
const float TOE = 0.002, THRESHOLD = 0.9, KNEE = 0.95;
// smooth compression into (0, 1), no hard limit (colour.py compress): shadows, chroma, highlights
vec3 compress(vec3 rgb) {
  rgb = clamp(rgb, vec3(-1e6), vec3(1e6));
  float a = max(max(rgb.r, rgb.g), rgb.b);
  if (a < TOE) rgb = (rgb - a) + max(TOE * exp((a - TOE) / TOE), 1e-20);
  a = max(max(max(rgb.r, rgb.g), rgb.b), 1e-20);
  vec3 d = (a - rgb) / a;
  vec3 x = max(d - THRESHOLD, 0.0) / (1.0 - THRESHOLD);
  rgb = mix(rgb, a * (1.0 - THRESHOLD) / (1.0 + x), greaterThan(d, vec3(THRESHOLD)));
  float m = max(max(rgb.r, rgb.g), rgb.b);
  if (m > KNEE) {
    float y = (m - KNEE) / (1.0 - KNEE);
    rgb *= (KNEE + (1.0 - KNEE) * y / (1.0 + y)) / m;
  }
  return clamp(rgb, 0.0, 1.0);
}
// u_out 0: sRGB; 1: Display P3 canvas; 2: P3 canvas showing the sRGB burn (the proof)
vec3 output_(vec3 v) {
  vec3 lin = decodeSym(v);
  if (u_out == 1) return encodeSrgb(compress(u_p3 * lin));
  vec3 s = compress(lin);
  if (u_out == 2) return encodeSrgb(u_p3 * s);
  return encodeSrgb(s);
}
// uv: a place in the displayed frame; zoom: how large the cell is drawn against the middle one
vec3 shade(vec2 uv, int which, float zoom) {
  // beyond the frame the picture is mirrored (a wedge reaches past it), the derivatives stay those of the unmirrored coordinate
  vec2 f = mod(uv, 2.0);
  uv = mix(f, 2.0 - f, greaterThan(f, vec2(1.0)));
  vec2 s = src(uv);
  vec3 d;
  // a close view: the full-size part where it covers the place
  if (u_fine == 1 && all(greaterThanEqual(s, u_fineRect.xy)) && all(lessThanEqual(s, u_fineRect.zw))) d = texture(u_fineTex, (s - u_fineRect.xy) / (u_fineRect.zw - u_fineRect.xy)).rgb;
  else d = u_lod >= 0.0 ? textureLod(u_tex, s, u_lod).rgb : textureGrad(u_tex, s, u_dx / zoom, u_dy / zoom).rgb;
  return output_(pipeline(d, u_cmy[which], u_br[which], u_con[which], which, s));
}
// How far inside a tile a point is (e: its place against the tile's middle), negative outside: the same test as depthIn()
// in ring.js.
float tileDepth(vec2 e, vec2 half_) {
  vec2 c = abs(e) - half_ + u_round;
  return u_round - length(max(c, 0.0)) - min(max(c.x, c.y), 0.0);
}
vec3 before() { return texture(u_prev, gl_FragCoord.xy / u_res).rgb; }
void main() {
  vec2 p = vec2(gl_FragCoord.x, u_res.y - gl_FragCoord.y);
  vec3 ground = vec3(0.251), col = ground;
  // the same tests as cellOf() in ring.js; q: against the middle of the working rectangle, y up
  vec2 q = vec2(p.x - u_sq.x, u_sq.y - p.y);
  vec2 t = (p - u_origin) / u_size;
  if (u_tiles == 1) {
    // the same tests as cellAt() in ring.js: the tile of each sector, then the middle tile over them (it may still be on its way)
    vec2 d = p - u_sq.xy, mid = (u_sq.xy - u_origin) / u_size;
    for (int k = 0; k < 8; k++) {
      if (k >= u_n) break;
      vec2 e = d - u_off[k];
      float m = tileDepth(e, u_side);
      if (m > -0.5) {
        vec3 c = shade(mid + e / (u_size * u_scale), k, u_scale);
        if (k == u_hover && m < 2.0 * u_px) c = u_accent;
        col = mix(ground, c, clamp(m + 0.5, 0.0, 1.0));
        break;
      }
    }
    // the picture that stood in the middle stays there until the new one has covered it
    if (u_mix < 1.0) col = mix(before(), col, u_fly.z > 0.0 && tileDepth(d, u_tile) > -0.5 ? 0.0 : u_mix);
    float z = u_fly.z > 0.0 ? u_fly.z : 1.0;
    vec2 e = d - u_fly.xy;
    float m = tileDepth(e, u_tile * z);
    if (m > -0.5) {
      vec3 c = shade(mid + e / (u_size * z), 8, z);
      if (u_mix < 1.0 && u_fly.z <= 0.0) c = mix(before(), c, u_mix);
      col = mix(col, c, clamp(m + 0.5, 0.0, 1.0));
    }
    o = vec4(col, 1.0);
    return;
  }
  if (abs(q.x) > u_sq.z || abs(q.y) > u_sq.w) { o = vec4(u_mix < 1.0 ? mix(before(), col, u_mix) : col, 1.0); return; }
  if (u_cells == 0) { col = shade(t, 8, 1.0); o = vec4(u_mix < 1.0 ? mix(before(), col, u_mix) : col, 1.0); return; }
  col = vec3(0.135);  // the gaps
  float rho = length(q);
  float sec = 2.0 * PI / float(u_n);
  float a = atan(q.y, q.x);
  if (a < 0.0) a += 2.0 * PI;
  int k = int(floor(a / sec + 0.5));
  if (k >= u_n) k = 0;
  float da = a - float(k) * sec;
  if (da > PI) da -= 2.0 * PI;
  if (rho <= u_r0 - u_gap * 0.5) {
    col = shade(t, 8, 1.0);
  } else if (rho >= u_r0 + u_gap * 0.5) {
    float ray = rho * sin(sec * 0.5 - abs(da)) - u_gap * 0.5;
    if (ray >= 0.0) {
      col = shade(t - u_off[k] / u_size, k, 1.0);
      // the outline of the hovered wedge, along its edges (and the arc round the circle)
      float edge = min(ray, min(rho - u_r0 - u_gap * 0.5, min(u_sq.z - abs(q.x), u_sq.w - abs(q.y))));
      if (k == u_hover && edge < 2.0 * u_px) col = u_accent;
    }
  }
  o = vec4(u_mix < 1.0 ? mix(before(), col, u_mix) : col, 1.0);
}`;

export function createRenderer(canvas) {
  const gl = canvas.getContext("webgl2", { antialias: false, preserveDrawingBuffer: true });
  if (!gl) throw new Error("WebGL2 is not available");
  // a wide-gamut screen gets a Display P3 buffer; anything else sRGB
  let space = "srgb";
  if ("drawingBufferColorSpace" in gl && window.matchMedia("(color-gamut: p3)").matches) {
    try { gl.drawingBufferColorSpace = "display-p3"; if (gl.drawingBufferColorSpace === "display-p3") space = "p3"; } catch (e) { /* stays sRGB */ }
  }
  const compile = (type, text) => {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, text);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh));
    return sh;
  };
  const prog = gl.createProgram();
  gl.attachShader(prog, compile(gl.VERTEX_SHADER, VERT));
  gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, FRAG));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
  gl.useProgram(prog);
  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(prog, "a");
  gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  const u = {};
  for (let i = 0; i < gl.getProgramParameter(prog, gl.ACTIVE_UNIFORMS); i++) {
    const name = gl.getActiveUniform(prog, i).name.replace("[0]", "");
    u[name] = gl.getUniformLocation(prog, name + (gl.getActiveUniform(prog, i).size > 1 ? "[0]" : ""));
  }

  // levels: [{w, h, data: Float32Array RGB}], from the full size down
  function makeTexture(levels) {
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    levels.forEach((l, i) => gl.texImage2D(gl.TEXTURE_2D, i, gl.RGB16F, l.w, l.h, 0, gl.RGB, gl.FLOAT, l.data));
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_BASE_LEVEL, 0);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAX_LEVEL, levels.length - 1);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return tex;
  }

  // one level, for a part of the frame at full size
  function makePlain(w, h, data) {
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB16F, w, h, 0, gl.RGB, gl.FLOAT, data);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    return tex;
  }

  // the light map of a frame, two numbers a pixel
  function makeLight(w, h, data) {
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG16F, w, h, 0, gl.RG, gl.FLOAT, data);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    return tex;
  }

  // the curves: tables of 256 for red, green, blue and the master (alpha), as 256 x 1 RGBA16F
  const curveTex = gl.createTexture();
  function setCurves(data) {
    gl.bindTexture(gl.TEXTURE_2D, curveTex);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, 256, 1, 0, gl.RGBA, gl.FLOAT, data);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  }
  setCurves(new Float32Array(256 * 4));

  // The canvas as it is now, kept in a texture: the next picture is laid over it little by little (u_mix).
  const prevTex = gl.createTexture();
  function keep() {
    gl.activeTexture(gl.TEXTURE3);
    gl.bindTexture(gl.TEXTURE_2D, prevTex);
    gl.copyTexImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 0, 0, canvas.width, canvas.height, 0);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    gl.activeTexture(gl.TEXTURE0);
  }
  keep();

  // v: everything in device pixels
  function draw(v) {
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, v.tex);
    gl.uniform1i(u.u_tex, 0);
    gl.uniform2f(u.u_res, canvas.width, canvas.height);
    gl.uniform2f(u.u_origin, v.frame.x, v.frame.y);
    gl.uniform2f(u.u_size, v.frame.w, v.frame.h);
    gl.uniform2f(u.u_dx, ...v.dx);
    gl.uniform2f(u.u_dy, ...v.dy);
    gl.uniform1f(u.u_lod, v.lod);
    gl.uniform1f(u.u_px, v.px);
    gl.uniform1i(u.u_rot, v.rot);
    gl.uniform1i(u.u_cells, v.cells ? 1 : 0);
    gl.uniform4f(u.u_sq, ...v.sq);
    gl.uniform1f(u.u_r0, v.r0);
    gl.uniform2fv(u.u_off, v.off);
    gl.uniform1f(u.u_gap, v.gap);
    gl.uniform1i(u.u_n, v.n);
    gl.uniform1i(u.u_hover, v.hover);
    gl.uniform3fv(u.u_cmy, v.cmy);
    gl.uniform3fv(u.u_rd, v.rd);
    gl.uniform1i(u.u_curved, v.curved ? 1 : 0);
    gl.uniform1i(u.u_out, v.out);
    gl.uniformMatrix3fv(u.u_p3, true, v.toP3);   // row-major from the server
    gl.uniform3fv(u.u_lumaS, v.lumaS);
    gl.uniform3fv(u.u_lumaP3, v.lumaP3);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, curveTex);
    gl.uniform1i(u.u_curves, 1);
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, v.fine ? v.fine.tex : curveTex);  // a sampler must have a texture even when it is not read
    gl.uniform1i(u.u_fineTex, 2);
    gl.uniform1i(u.u_fine, v.fine ? 1 : 0);
    gl.uniform4f(u.u_fineRect, ...(v.fine ? v.fine.rect : [0, 0, 0, 0]));
    gl.uniform1i(u.u_tiles, v.tiles ? 1 : 0);
    gl.uniform2f(u.u_tile, ...(v.tile || [0, 0]));
    gl.uniform2f(u.u_side, ...(v.side || [0, 0]));
    gl.uniform1f(u.u_scale, v.scale || 1);
    gl.uniform1f(u.u_round, v.round || 0);
    gl.uniform3f(u.u_fly, ...(v.fly || [0, 0, 0]));
    gl.uniform1f(u.u_mix, v.mix ?? 1);
    gl.uniform3f(u.u_accent, ...v.accent);
    gl.activeTexture(gl.TEXTURE3);
    gl.bindTexture(gl.TEXTURE_2D, prevTex);
    gl.uniform1i(u.u_prev, 3);
    gl.activeTexture(gl.TEXTURE4);
    gl.bindTexture(gl.TEXTURE_2D, v.light);
    gl.uniform1i(u.u_light, 4);
    gl.uniform2f(u.u_lit, ...v.lit);
    gl.activeTexture(gl.TEXTURE0);
    gl.uniform1fv(u.u_br, v.br);
    gl.uniform1fv(u.u_con, v.con);
    gl.uniform1f(u.u_sat, v.sat);
    gl.uniform1f(u.u_exposure, v.exposure);
    gl.uniform1f(u.u_black, v.black);
    gl.uniform1f(u.u_white, v.white);
    gl.uniform1f(u.u_pivot, v.pivot);
    gl.uniform1f(u.u_range, v.range);
    gl.uniform1f(u.u_purity, v.purity);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  const free = (tex) => gl.deleteTexture(tex);
  const read = (x, y) => {
    const px = new Uint8Array(4);
    gl.readPixels(x, canvas.height - 1 - y, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
    return Array.from(px.slice(0, 3));
  };
  // The pixels of a rectangle of the canvas (device pixels, y down), RGBA, rows from the bottom: for the histogram.
  const readRect = (x, y, w, h) => {
    const px = new Uint8Array(w * h * 4);
    gl.readPixels(x, canvas.height - y - h, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
    return px;
  };
  return { gl, makeTexture, makePlain, makeLight, draw, keep, free, read, readRect, setCurves, space };
}
