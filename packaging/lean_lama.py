"""The LaMa model of the dust repair written to run quicker: python packaging/lean_lama.py [lama_fp32.onnx [lama_lean.onnx]]

Makes local/models/lama_lean.onnx from local/models/lama_fp32.onnx (Carve/LaMa-ONNX). Needs onnx and onnxruntime; the
editor and the application need only the file it makes. The idea is tsaijack's (issue 32).

The original writes the 36 Fourier transforms and as many inverse ones of the network as thousands of small steps on
five-dimensional tensors. Here the batch is fixed to one, the piece stays 512 pixels a side, and each transform is a few
products with matrices of cosines and sines, so a graphics chip can take the whole network (app/scans/dust.py, session_of). The
weights are the original's. The values are the same within 0.002 of 255, measured 2026-12-25 on five pieces of real film
with holes. Before the file is written, one piece of made-up picture is given to both, and a file that differs is refused.
"""

import os
import sys
from pathlib import Path

import numpy as np

MODELS = Path(__file__).resolve().parents[1] / "local" / "models"
SIZE = 64          # a side of what the Fourier blocks see: an eighth of the piece
MOST = 0.05        # of 255: the most the two models may differ by
BLOCK = "/fu/conv_layer/Conv_output_0"  # how the name of the convolution between a transform and its inverse ends
BLOCKS = 36


def matrices() -> dict:
    """The transforms of SIZE values, orthonormal: whole ones for the lines, and for the pixels the half that a real
    signal has, with (for the way back) the halves that are left out counted by taking theirs twice."""
    half = SIZE // 2 + 1
    turn = 2 * np.pi * np.outer(np.arange(SIZE), np.arange(SIZE)) / SIZE
    cos, sin = np.cos(turn) / np.sqrt(SIZE), np.sin(turn) / np.sqrt(SIZE)
    twice = np.r_[1, np.full(half - 2, 2), 1]
    return {k: v.astype(np.float32) for k, v in {
        "dft/cos": cos, "dft/sin": sin, "dft/there_cos": cos[:, :half], "dft/there_sin": -sin[:, :half],
        "dft/back_cos": (cos[:, :half] * twice).T, "dft/back_sin": (sin[:, :half] * twice).T}.items()}


def block(helper, name: str, start: str, end: str, weight: np.ndarray, bias: np.ndarray) -> tuple[list, dict]:
    """The nodes from the tensor `start` to the tensor `end` of one Fourier block, and the constants of its own."""
    nodes = []

    def op(kind, inputs, out, **more):
        out = f"{name}/lean/{out}"
        nodes.append(helper.make_node(kind, inputs, [out], name=out, **more))
        return out

    def product(a, b, out):
        return op("MatMul", [a, b], out)

    # there: the pixels, then the lines, (cos - i sin) (a + ib)
    a, b = product(start, "dft/there_cos", "a"), product(start, "dft/there_sin", "b")
    real = op("Add", [product("dft/cos", a, "ca"), product("dft/sin", b, "sb")], "real")
    imaginary = op("Sub", [product("dft/cos", b, "cb"), product("dft/sin", a, "sa")], "imaginary")
    # the original has the real and the imaginary part of each channel side by side; here all the real ones come first
    n = len(bias)
    order = np.r_[0:n:2, 1:n:2]
    own = {f"{name}/lean/weight": weight[order][:, order], f"{name}/lean/bias": bias[order]}
    y = op("Conv", [op("Concat", [real, imaginary], "both", axis=1), *own], "conv",
           kernel_shape=[1, 1], pads=[0, 0, 0, 0], strides=[1, 1], dilations=[1, 1], group=1)  # all written out: CoreML asks for them
    own["dft/halves"] = np.array([n // 2, n // 2], dtype=np.int64)
    parts = [f"{name}/lean/y_real", f"{name}/lean/y_imaginary"]
    nodes.append(helper.make_node("Split", [op("Relu", [y], "relu"), "dft/halves"], parts, name=f"{name}/lean/split", axis=1))
    # back: the lines, (cos + i sin) (y + iz), then the real part of the pixels
    y, z = parts
    real = op("Sub", [product("dft/cos", y, "cy"), product("dft/sin", z, "sz")], "back_real")
    imaginary = op("Add", [product("dft/cos", z, "cz"), product("dft/sin", y, "sy")], "back_imaginary")
    nodes.append(helper.make_node("Sub", [product(real, "dft/back_cos", "u"), product(imaginary, "dft/back_sin", "v")], [end], name=f"{name}/lean/out"))
    return nodes, own


def lean(source: Path, fixed: Path):
    """The model of `source` rewritten; `fixed` is a file this may write and removes."""
    import onnx
    import onnxruntime
    from onnx import helper, numpy_helper

    options = onnxruntime.SessionOptions()
    options.log_severity_level = 3
    options.add_free_dimension_override_by_name("batch", 1)
    options.graph_optimization_level = onnxruntime.GraphOptimizationLevel.ORT_ENABLE_BASIC  # works out all that hangs on sizes alone
    options.optimized_model_filepath = str(fixed)
    try:
        onnxruntime.InferenceSession(str(source), options, providers=["CPUExecutionProvider"])
        model = onnx.load(str(fixed))
    finally:
        fixed.unlink(missing_ok=True)
    graph = model.graph
    constants = {i.name: i for i in graph.initializer}
    made = {x for n in graph.node for x in n.output}
    new, instead = matrices(), {}
    for n in graph.node:
        if n.op_type == "Conv" and n.output[0].endswith(BLOCK):
            name = n.output[0][:-len(BLOCK)]
            start, end = name + "/conv1/conv1.2/Relu_output_0", name + "/fu/Transpose_10_output_0"
            if start not in made or end not in made:
                raise SystemExit(f"{source}: {name} is not laid out as expected")
            nodes, own = block(helper, name, start, end, *(numpy_helper.to_array(constants[x]) for x in n.input[1:3]))
            instead[end] = nodes
            new.update(own)
    if len(instead) != BLOCKS:
        raise SystemExit(f"{source}: {len(instead)} Fourier blocks found, not {BLOCKS}")
    nodes = [x for n in graph.node for x in instead.get(n.output[0], [n])]
    maker, need, keep = {x: n for n in nodes for x in n.output}, [x.name for x in graph.output], set()
    while need:  # only what the output still asks for
        n = maker.get(need.pop())
        if n is not None and n.name not in keep:
            keep.add(n.name)
            need += n.input
    nodes = [n for n in nodes if n.name in keep]
    used = {x for n in nodes for x in n.input}
    values = [i for i in graph.initializer if i.name in used] + [numpy_helper.from_array(v, k) for k, v in new.items()]
    del graph.node[:], graph.initializer[:], graph.value_info[:]
    graph.node.extend(nodes)
    graph.initializer.extend(values)
    onnx.checker.check_model(model)
    return model


def apart(one: Path, other: Path) -> float:
    """The most two models differ by, of 255, on a made-up piece with holes."""
    import onnxruntime

    y, x = np.mgrid[0:512, 0:512] / 512
    piece = np.stack([0.5 + 0.4 * np.sin(20 * x + 9 * y * y), 0.3 + 0.6 * x * y, (x + y > 1) * 0.7], -1)
    piece = np.clip(piece + 0.02 * np.random.default_rng(1).normal(size=piece.shape), 0, 1).astype(np.float32)
    hidden = np.zeros((512, 512), dtype=np.float32)
    for k in range(30):
        hidden[(k * 97) % 480:(k * 97) % 480 + 6 + k, (k * 61) % 480:(k * 61) % 480 + 12] = 1
    asked = {"image": piece.transpose(2, 0, 1)[None], "mask": hidden[None, None]}
    a, b = (onnxruntime.InferenceSession(str(p), providers=["CPUExecutionProvider"]).run(None, asked)[0] for p in (one, other))
    return float(np.abs(a - b).max())


def main(argv=None) -> int:
    import onnx

    args = [Path(a) for a in (sys.argv[1:] if argv is None else argv)]
    source = args[0] if args else MODELS / "lama_fp32.onnx"
    out = args[1] if len(args) > 1 else source.with_name("lama_lean.onnx")
    new = out.with_name(out.name + ".new")
    try:
        onnx.save(lean(source, out.with_name(out.name + ".fixed")), str(new))
        off = apart(source, new)
        if not off <= MOST:
            raise SystemExit(f"the rewritten model differs from {source} by {off:.3f} of 255: not kept")
        os.replace(new, out)
    finally:
        new.unlink(missing_ok=True)
    print(f"{out}: {out.stat().st_size >> 20} MB, at most {off:.4f} of 255 from {source.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
