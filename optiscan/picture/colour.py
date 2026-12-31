"""Colour spaces for the exported TIFF: a minimal ICC matrix profile builder and the
conversion from the sRGB-encoded picture of the chain to ProPhoto RGB. numpy and
struct only; the matrices are computed here from the primaries."""

from __future__ import annotations

import struct

import numpy as np

SRGB_PRIMARIES = ((0.64, 0.33), (0.30, 0.60), (0.15, 0.06))
D65 = (0.3127, 0.3290)
D50 = (0.3457, 0.3585)
# ProPhoto RGB (ROMM): the linear toe of the standard (a straight piece near black)
# is left out, in the encoding below and in the profile alike, so that the two agree:
# a pure gamma of 1.8.
PROPHOTO_PRIMARIES = ((0.7347, 0.2653), (0.1596, 0.8404), (0.0366, 0.0001))
PROPHOTO_GAMMA = 1.8
BRADFORD = np.array([[0.8951, 0.2664, -0.1614], [-0.7502, 1.7135, 0.0367], [0.0389, -0.0685, 1.0296]])


def xyz_of(xy) -> np.ndarray:
    """XYZ with Y = 1 of a chromaticity."""
    x, y = xy
    return np.array([x / y, 1.0, (1 - x - y) / y])


def rgb_to_xyz(primaries, white_xy) -> np.ndarray:
    """The matrix from linear RGB to XYZ (white = RGB 1,1,1 at the white point)."""
    cols = np.array([xyz_of(p) for p in primaries]).T
    scale = np.linalg.solve(cols, xyz_of(white_xy))
    return cols * scale


def bradford(src_xy, dst_xy) -> np.ndarray:
    """The Bradford chromatic adaptation matrix between two white points."""
    gain = (BRADFORD @ xyz_of(dst_xy)) / (BRADFORD @ xyz_of(src_xy))
    return np.linalg.inv(BRADFORD) @ np.diag(gain) @ BRADFORD


def colorants(primaries, white_xy) -> np.ndarray:
    """The matrix from linear RGB to XYZ adapted to D50 (what an ICC profile holds)."""
    return bradford(white_xy, D50) @ rgb_to_xyz(primaries, white_xy)


SRGB_TO_XYZ50 = colorants(SRGB_PRIMARIES, D65)
PROPHOTO_TO_XYZ50 = colorants(PROPHOTO_PRIMARIES, D50)
SRGB_TO_PROPHOTO = np.linalg.inv(PROPHOTO_TO_XYZ50) @ SRGB_TO_XYZ50


def srgb_to_prophoto(v: np.ndarray) -> np.ndarray:
    """sRGB-encoded 0..1 (..., 3) -> ProPhoto-encoded 0..1, float32."""
    v = np.asarray(v, dtype=np.float64)
    lin = np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
    out = np.clip(lin @ SRGB_TO_PROPHOTO.T, 0.0, 1.0) ** (1.0 / PROPHOTO_GAMMA)
    return out.astype(np.float32)


def _s15(v: float) -> bytes:
    return struct.pack(">i", int(round(v * 65536)))


def _xyz_tag(xyz) -> bytes:
    return b"XYZ \x00\x00\x00\x00" + b"".join(_s15(v) for v in xyz)


def _text(text: str) -> bytes:
    return b"text\x00\x00\x00\x00" + text.encode("ascii") + b"\x00"


def _desc(text: str) -> bytes:
    raw = text.encode("ascii") + b"\x00"
    return b"desc\x00\x00\x00\x00" + struct.pack(">L", len(raw)) + raw + struct.pack(">LL", 0, 0) + struct.pack(">HB", 0, 0) + b"\x00" * 67


def _curve(gamma: float | None) -> bytes:
    """A power, or (None) the curve of sRGB as a table."""
    if gamma is None:
        table = np.round(65535 * linear(np.linspace(0.0, 1.0, 1024))).astype(">u2")
        return b"curv\x00\x00\x00\x00" + struct.pack(">L", len(table)) + table.tobytes()
    return b"curv\x00\x00\x00\x00" + struct.pack(">LH", 1, int(round(gamma * 256))) + b"\x00\x00"


def icc_matrix_profile(description: str, primaries_xy, white_xy, gamma: float | None) -> bytes:
    """A minimal ICC v2.1 display profile (header, desc, cprt, wtpt, rXYZ, gXYZ, bXYZ
    adapted to D50 with Bradford, and r/g/bTRC as 'curv': one gamma, or (None) the curve of sRGB)."""
    m = colorants(primaries_xy, white_xy)
    tags = [(b"desc", _desc(description)), (b"cprt", _text("No copyright, made by NordicLab OptiScan 135")),
            (b"wtpt", _xyz_tag(xyz_of(D50))),
            (b"rXYZ", _xyz_tag(m[:, 0])), (b"gXYZ", _xyz_tag(m[:, 1])), (b"bXYZ", _xyz_tag(m[:, 2])),
            (b"rTRC", _curve(gamma)), (b"gTRC", _curve(gamma)), (b"bTRC", _curve(gamma))]
    at = 128 + 4 + 12 * len(tags)
    table, body = b"", b""
    for sig, data in tags:
        data += b"\x00" * (-len(data) % 4)
        table += sig + struct.pack(">LL", at + len(body), len(data))
        body += data
    size = at + len(body)
    header = struct.pack(">L4sL4s4s4s", size, b"\x00" * 4, 0x02100000, b"mntr", b"RGB ", b"XYZ ")
    header += struct.pack(">6H", 2026, 12, 8, 0, 0, 0) + b"acsp" + b"APPL" + struct.pack(">L", 0) + b"\x00" * 4 + b"\x00" * 4 + b"\x00" * 8
    header += struct.pack(">L", 0) + b"".join(_s15(v) for v in xyz_of(D50)) + b"\x00" * 4 + b"\x00" * 16 + b"\x00" * 28
    assert len(header) == 128, len(header)
    return header + struct.pack(">L", len(tags)) + table + body


def prophoto_profile() -> bytes:
    return icc_matrix_profile("ProPhoto RGB (gamma 1.8)", PROPHOTO_PRIMARIES, D50, PROPHOTO_GAMMA)


# ---- the output conversions ("burning"): from extended sRGB-encoded values, which the working
# chain (chain.render_wide) lets go below 0 and above 1, into a file's or a screen's space ----
DISPLAY_P3_PRIMARIES = ((0.680, 0.320), (0.265, 0.690), (0.150, 0.060))
SRGB_LUMA = np.array([0.2126, 0.7152, 0.0722])  # the weights chain.LUMA has (D65 sRGB, Y row)
SRGB_TO_P3 = np.linalg.inv(rgb_to_xyz(DISPLAY_P3_PRIMARIES, D65)) @ rgb_to_xyz(SRGB_PRIMARIES, D65)
P3_LUMA = rgb_to_xyz(DISPLAY_P3_PRIMARIES, D65)[1]
PROPHOTO_LUMA = PROPHOTO_TO_XYZ50[1]


def display_p3_profile() -> bytes:
    """Of a picture as to_display_p3 gives it."""
    return icc_matrix_profile("Display P3", DISPLAY_P3_PRIMARIES, D65, None)


def prophoto_light() -> np.ndarray:
    """A table: the 16-bit word of ProPhoto RGB as the TIFFs have it -> the word of its linear light (a DNG's)."""
    return np.round((np.arange(65536) / 65535.0) ** PROPHOTO_GAMMA * 65535).astype("<u2")


def linear(v: np.ndarray) -> np.ndarray:
    """Extended sRGB-encoded -> linear light, decoded with odd symmetry."""
    v = np.asarray(v, dtype=np.float32)
    a = np.abs(v)
    return (np.sign(v) * np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)).astype(np.float32)


def encode(lin: np.ndarray) -> np.ndarray:
    """Linear light 0..1 -> sRGB-encoded."""
    a = np.clip(lin, 0.0, 1.0)
    return np.where(a <= 0.0031308, a * 12.92, 1.055 * np.maximum(a, 1e-9) ** (1 / 2.4) - 0.055).astype(np.float32)


# Smooth compression into 0..1, no hard limit (applied to linear light in the target space)
TOE = 0.002  # shadows: brightness below this is bent so that nothing reaches 0
THRESHOLD = 0.9  # chroma: distance from the grey axis (0 grey, 1 gamut surface) kept up to here
KNEE = 0.95  # highlights: brightness kept up to here, then a shoulder that never reaches 1
_TINY = 1e-20


def compress(lin: np.ndarray, matrix=None) -> np.ndarray:
    """Linear light, optionally put through a 3x3 matrix into other primaries, then pressed into
    the open range (0, 1) in three steps, each the identity inside its core and smooth at its edge:
    1. shadows: a = max(r, g, b) below TOE becomes TOE exp((a - TOE) / TOE), added to all three;
    2. chroma: d = (a - c) / a per channel; above THRESHOLD, d' = THRESHOLD + (1 - THRESHOLD) x / (1 + x)
       with x = (d - THRESHOLD) / (1 - THRESHOLD) (slope 1 at the knee, tends to 1, never reaches it);
    3. highlights: m = max(r, g, b) above KNEE becomes KNEE + (1 - KNEE) y / (1 + y), the pixel scaled by m' / m.
    Distinct inputs stay distinct; hue direction (order of the channels) is kept by steps 2 and 3."""
    rgb = np.nan_to_num(np.asarray(lin, dtype=np.float32), nan=0.0, posinf=1e6, neginf=-1e6)
    if matrix is not None:
        rgb = rgb @ np.asarray(matrix, dtype=np.float32).T
    a = rgb.max(axis=-1, keepdims=True)
    low = a < TOE
    if low.any():
        bent = np.maximum(TOE * np.exp((np.minimum(a, TOE) - TOE) / TOE), _TINY)
        rgb = np.where(low, (rgb - a) + bent, rgb).astype(np.float32)  # the largest channel becomes `bent` exactly
    a = np.maximum(rgb.max(axis=-1, keepdims=True), _TINY)
    d = (a - rgb) / a
    if (d > THRESHOLD).any():
        x = np.maximum(d - THRESHOLD, 0.0) / (1.0 - THRESHOLD)
        squeezed = a * (1.0 - THRESHOLD) / (1.0 + x)  # = a - d' a, without the cancellation
        rgb = np.where(d > THRESHOLD, squeezed, rgb).astype(np.float32)
    m = rgb.max(axis=-1, keepdims=True)
    if (m > KNEE).any():
        y = np.maximum(m - KNEE, 0.0) / (1.0 - KNEE)
        shoulder = np.where(m > KNEE, (KNEE + (1.0 - KNEE) * y / (1.0 + y)) / np.maximum(m, _TINY), 1.0)
        rgb = rgb * shoulder.astype(np.float32)
    return np.clip(rgb, 0.0, 1.0).astype(np.float32)


EXPAND_CHROMA = 2.0  # expand(): the furthest from the grey axis a channel is taken back to (in frames of film 0.07 % of the pixels lie further, none beyond 2.9) ...
EXPAND_LIGHT = 2.0   # ... and the brightest the largest channel is taken back to (frames reach 1.2)


def expand(rgb: np.ndarray) -> np.ndarray:
    """compress() without a matrix, backwards: linear light in (0, 1) -> the linear light it was pressed from, float64;
    the three steps undone, the last first. Where compress runs flat its way back is steep without end: a channel at 0
    under a bright one, or the largest at 1, would come back as a colour no frame has. There the answer is held at
    EXPAND_CHROMA and EXPAND_LIGHT, so that a value the burn never gave (a repaired pixel with grain put on it, cut
    off at 0 or 1) reads as the nearest one it does give."""
    rgb = np.asarray(rgb, dtype=np.float64)
    m = rgb.max(axis=-1, keepdims=True)  # 3. highlights
    y = (EXPAND_LIGHT - KNEE) / (1.0 - KNEE)
    held = np.minimum(m, KNEE + (1.0 - KNEE) * y / (1.0 + y))
    was = KNEE + (1.0 - KNEE) * np.maximum(held - KNEE, 0.0) / (1.0 - held)
    rgb = rgb * np.where(m > KNEE, was / np.maximum(m, _TINY), 1.0)
    a = np.maximum(rgb.max(axis=-1, keepdims=True), _TINY)  # 2. chroma
    d = (a - rgb) / a
    x = (EXPAND_CHROMA - THRESHOLD) / (1.0 - THRESHOLD)
    held = np.minimum(d, THRESHOLD + (1.0 - THRESHOLD) * x / (1.0 + x))
    was = THRESHOLD + (1.0 - THRESHOLD) * np.maximum(held - THRESHOLD, 0.0) / (1.0 - held)
    rgb = np.where(d > THRESHOLD, a * (1.0 - was), rgb)
    return np.where(a < TOE, rgb - a + TOE + TOE * np.log(a / TOE), rgb)  # 1. shadows


def from_srgb(x: np.ndarray) -> np.ndarray:
    """sRGB-encoded 0..1 as to_srgb gives it -> the extended sRGB-encoded values it came from (float32): the burn to
    sRGB taken back, for a picture worked on after the burn (the editor's dust repair) that is to be burned into
    another space. Within the limits of expand()."""
    x = np.asarray(x, dtype=np.float64)
    lin = expand(np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4))
    a = np.abs(lin)
    return (np.sign(lin) * np.where(a <= 0.0031308, a * 12.92, 1.055 * a ** (1 / 2.4) - 0.055)).astype(np.float32)


def to_srgb(v: np.ndarray) -> np.ndarray:
    """Extended sRGB-encoded -> sRGB-encoded 0..1 (the burn to sRGB: JPEGs, TIFF sRGB, previews)."""
    return encode(compress(linear(v)))


def to_prophoto(v: np.ndarray) -> np.ndarray:
    """Extended sRGB-encoded -> ProPhoto-encoded 0..1 (gamma 1.8)."""
    return (compress(linear(v), SRGB_TO_PROPHOTO) ** (1.0 / PROPHOTO_GAMMA)).astype(np.float32)


def to_display_p3(v: np.ndarray) -> np.ndarray:
    """Extended sRGB-encoded -> Display P3-encoded 0..1 (the sRGB transfer curve)."""
    return encode(compress(linear(v), SRGB_TO_P3))


def srgb_proof_in_p3(v: np.ndarray) -> np.ndarray:
    """What the sRGB file looks like on a P3 screen: burned to sRGB, then re-expressed in P3."""
    return encode(linear(to_srgb(v)) @ SRGB_TO_P3.T.astype(np.float32))
