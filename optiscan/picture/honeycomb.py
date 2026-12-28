"""The picture of a Frontier SP-500 from the shots of its sensor, and the light for a scan from the preview.

Needs numpy; not imported by the driver. The sensor is a honeycomb: a sample of an even column lies at (x, 2 row), one of an
odd column at (x, 2 row - 1). Between shots the sensor is moved by one step: of four shots the first lies up, the second
left, the third down and the fourth right of the same point, half a step of the finished picture each. One or four shots leave
every pixel between four samples on a diagonal, which are weighed (-1, 9, 9, -1) / 16; two shots give each pixel its own sample.

The arithmetic is that of Fujifilm's SCcore.dll as rewritten in sp500-native 1.6.0 (src/packed.rs, src/expcorr.rs; MIT,
THIRD_PARTY_NOTICES.md), here for all four channels. What sp500-native adds to it, moving the shots against each other and
painting over dust, is not here. A picture is an array (4, height, width) of red, green, blue, infrared, 10 bits, larger
where the film is denser (docs/sp500.md, "What is doubtful", 1)."""

from __future__ import annotations

import numpy as np

TOP = 1023
PLANES = [3, 2, 1, 0]                # red, green, blue, infrared among the planes of a shot: infrared, blue, green, red
PREVIEW_SIZE = (241, 384)
PREVIEW_INSIDE = (11, 28, 218, 326)  # x, y, width, height of the frame in a preview; around it is the mask for whole 135 frames


def unpack(shot: bytes, width: int, height: int) -> np.ndarray:
    """A block of a fine scan as the sensor's samples, (4, height, width)."""
    across = -(-width // 3)
    if len(shot) != 16 * across * height:
        raise ValueError(f"{len(shot)} bytes in a shot of {width} x {height}")
    words = np.frombuffer(shot, "<u4").reshape(4, height, across)[PLANES]
    out = np.empty((4, height, across * 3), np.uint16)
    for place in range(3):
        out[:, :, place::3] = words >> (10 * place) & TOP
    return out[:, :, :width]


def pack(samples: np.ndarray) -> bytes:
    """The other way round, for the simulated scanner."""
    _, height, width = samples.shape
    across = -(-width // 3)
    whole = np.zeros((4, height, across * 3), np.uint32)
    whole[:, :, :width] = samples[PLANES]  # its own reverse
    return (whole[:, :, 0::3] | whole[:, :, 1::3] << 10 | whole[:, :, 2::3] << 20).astype("<u4").tobytes()


def join(shots: list[np.ndarray]) -> np.ndarray:
    """The picture from one, two or four shots in the order they came."""
    if len(shots) == 1:
        return _from_one(shots[0])
    if len(shots) == 2:
        return _grid(shots[1], shots[0])
    if len(shots) == 4:
        return _compose(_grid(shots[1], shots[3]), _grid_down(shots[0], shots[2]))
    raise ValueError(f"no picture is made from {len(shots)} shots")


def picture(shots: list[bytes], width: int, height: int) -> np.ndarray:
    return join([unpack(shot, width, height) for shot in shots])


def _between(a, b, c, d) -> np.ndarray:
    a, b, c, d = (part.astype(np.int16) for part in (a, b, c, d))
    return np.clip((9 * (b + c) - (a + d)) >> 4, 0, TOP)


def _from_one(p: np.ndarray) -> np.ndarray:
    """(w - 1) x (2 h - 1). Pixel (x, y) lies at (x + 1/2, y - 1/2) between the samples."""
    _, h, w = p.shape
    out = np.empty((4, 2 * h - 1, w - 1), np.uint16)
    y, x = np.arange(2 * h - 1), np.arange(w - 1)

    def edge(y, x):
        row = [y >> 1, (y + 1) >> 1]  # of the sample in an even and in an odd column
        left, right = np.where(x & 1, row[1], row[0]), np.where(x & 1, row[0], row[1])
        return (p[:, left, x] + p[:, right, x + 1]) >> 1

    for at in (0, 2 * h - 2):
        out[:, at] = edge(np.full_like(x, at), x)
    for at in (0, w - 2):
        out[:, :, at] = edge(y, np.full_like(y, at))
    # rows of the four samples from left to right, counted from r = (y - 1) >> 1
    for odd_y, odd_x, rows in ((1, 1, (1, 1, 0, 0)), (1, 0, (0, 0, 1, 1)), (0, 1, (0, 1, 1, 2)), (0, 0, (2, 1, 1, 0))):
        first_y, first_x = 1 if odd_y else 2, 1 if odd_x else 2
        r = np.arange((first_y - 1) >> 1, h - (1 if odd_y else 2))
        target = out[:, first_y:2 * h - 2:2, first_x:w - 2:2]
        n = target.shape[2]
        samples = [p[:, r[0] + down:r[-1] + 1 + down, first_x - 1 + i::2][:, :, :n] for i, down in enumerate(rows)]
        target[:] = _between(*samples)
    return out


def _grid(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    """(w - 1) x 2 h, every pixel a sample, from two shots a whole pixel apart across: pixel (x, y) from column x + 1 of
    `left` or column x of `right`."""
    _, h, w = left.shape
    out = np.empty((4, 2 * h, w - 1), np.uint16)
    out[:, 0::2, 0::2] = left[:, :, 1::2][:, :, :w // 2]
    out[:, 0::2, 1::2] = right[:, :, 1:w - 1:2]
    out[:, 1::2, 0::2] = right[:, :, 0:w - 1:2]
    out[:, 1::2, 1::2] = left[:, :, 2::2]
    return out


def _grid_down(up: np.ndarray, down: np.ndarray) -> np.ndarray:
    """w x (2 h - 1), the same from two shots a whole pixel apart along the film."""
    _, h, w = up.shape
    out = np.empty((4, 2 * h - 1, w), np.uint16)
    out[:, 0::2, 0::2] = up[:, :, 0::2]
    out[:, 0::2, 1::2] = down[:, :, 1::2]
    out[:, 1::2, 0::2] = down[:, :-1, 0::2]
    out[:, 1::2, 1::2] = up[:, 1:, 1::2]
    return out


def _compose(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """(2 w - 2) x (4 h - 2) from the two grids: a pixel of `a` lies at (2 x + 1, 2 y), one of `b` at (2 x, 2 y + 1), a pixel of
    the picture at (x + 1/2, y + 1/2)."""
    width, height = 2 * a.shape[2], 2 * b.shape[1]
    out = np.empty((4, height, width), np.uint16)
    y, x = np.arange(height), np.arange(width)

    def edge(y, x):
        return (a[:, (y >> 1) + (y & 1), x >> 1] + b[:, y >> 1, (x >> 1) + (x & 1)]) >> 1

    for at in (0, height - 1):
        out[:, at] = edge(np.full_like(x, at), x)
    for at in (0, width - 1):
        out[:, :, at] = edge(y, np.full_like(y, at))
    # odd or even row and column; then the four samples along the diagonal: grid, rows and columns from (y >> 1, x >> 1)
    for odd_y, odd_x, places in (
        (1, 1, ((a, 0, 1), (b, 0, 1), (a, 1, 0), (b, 1, 0))),
        (1, 0, ((a, 0, -1), (b, 0, 0), (a, 1, 0), (b, 1, 1))),
        (0, 1, ((b, -1, 0), (a, 0, 0), (b, 0, 1), (a, 1, 1))),
        (0, 0, ((b, -1, 1), (a, 0, 0), (b, 0, 0), (a, 1, -1))),
    ):
        first_y, first_x = 1 if odd_y else 2, 1 if odd_x else 2
        target = out[:, first_y:height - 1:2, first_x:width - 1:2]
        k, j = first_y >> 1, first_x >> 1
        rows, columns = target.shape[1:]
        target[:] = _between(*(grid[:, k + dy:k + dy + rows, j + dx:j + dx + columns] for grid, dy, dx in places))
    return out


def preview(data: bytes) -> np.ndarray:
    """The picture of a frame previewed, (3, 384, 241): red, green, blue of a pixel stand together there."""
    width, height = PREVIEW_SIZE
    if len(data) != 6 * width * height:
        raise ValueError(f"{len(data)} bytes in a preview of {width} x {height}")
    return np.frombuffer(data, "<u2").reshape(height, width, 3).transpose(2, 0, 1)


def light_for(previewed: np.ndarray) -> tuple[int, int, int]:
    """The light Fujifilm's program asks for, red, green, blue: that by which the thinnest 0.08 % of the frame come to 0.12 D."""
    x, y, width, height = PREVIEW_INSIDE
    across, down = round(width * 0.95), round(height * 0.95)
    x, y = x + (width - across) // 2, y + (height - down) // 2
    inside = np.sort(previewed[:3, y:y + down, x:x + across].reshape(3, -1), axis=1)
    thinnest = inside[:, max(round(inside.shape[1] * 0.0008), 1) - 1]
    red, green, blue = (round(min(max(float(code) / 256 - 0.12, 0), 4) * 1000) for code in thinnest)
    return red, green, blue
