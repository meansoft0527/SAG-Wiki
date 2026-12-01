"""Run real numerical kernels before accepting an old-CPU offline runtime.

Invoke with the shipped Python under QEMU's phenom CPU, without networking.
Import-only checks do not exercise runtime-dispatched vector instructions.
"""
import json
import os
import sys

for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
    os.environ[name] = "1"
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

print("PROBE: importing NumPy", flush=True)
import numpy as np
print("PROBE: importing ONNX Runtime", flush=True)
import onnxruntime as ort
print("PROBE: importing PyTorch", flush=True)
import torch
print("PROBE: importing Transformers BERT", flush=True)
from transformers import BertConfig, BertForSequenceClassification

torch.set_num_threads(1)
torch.set_num_interop_threads(1)
torch.backends.mkldnn.enabled = False
matrix = np.arange(64, dtype=np.float32).reshape(8, 8)
print("PROBE: NumPy and Torch matrix operations", flush=True)
assert np.isfinite(matrix @ matrix.T).all()
x = torch.from_numpy(matrix.copy())
assert torch.allclose(x @ x.T, torch.tensor(matrix @ matrix.T))
torch.manual_seed(1)
config = BertConfig(vocab_size=64, hidden_size=32, num_hidden_layers=1,
                    num_attention_heads=2, intermediate_size=64, num_labels=1,
                    attn_implementation="eager")
model = BertForSequenceClassification(config).eval()
print("PROBE: BERT attention and classifier inference", flush=True)
with torch.inference_mode():
    score = model(input_ids=torch.tensor([[1, 2, 3, 0], [1, 4, 0, 0]]),
                  attention_mask=torch.tensor([[1, 1, 1, 0], [1, 1, 0, 0]])).logits
assert score.shape == (2, 1) and torch.isfinite(score).all()

# Exercise the ONNX CPU provider with an actual matrix multiplication graph.
# Minimal protobuf encoding avoids adding an unneeded onnx dependency.
def varint(value):
    result = bytearray()
    while value > 127:
        result.append((value & 127) | 128)
        value >>= 7
    return bytes(result) + bytes([value])

def field(number, value):
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    if isinstance(value, str):
        value = value.encode()
    return varint((number << 3) | 2) + varint(len(value)) + value

def tensor_info(name):
    dimensions = field(1, field(1, 2)) + field(1, field(1, 2))
    tensor_type = field(1, 1) + field(2, dimensions)
    return field(1, name) + field(2, field(1, tensor_type))

node = field(1, "x") + field(1, "x") + field(2, "y") + field(4, "MatMul")
graph = field(1, node) + field(2, "baseline") + field(11, tensor_info("x")) + field(12, tensor_info("y"))
proto = field(1, 8) + field(7, graph) + field(8, field(2, 13))
print("PROBE: ONNX CPU graph session", flush=True)
options = ort.SessionOptions()
options.intra_op_num_threads = 1
options.inter_op_num_threads = 1
session = ort.InferenceSession(proto, sess_options=options, providers=["CPUExecutionProvider"])
values = np.array([[1, 2], [3, 4]], dtype=np.float32)
np.testing.assert_allclose(session.run(None, {"x": values})[0], values @ values)
print(json.dumps({"python": sys.version, "numpy": np.__version__, "torch": torch.__version__,
                  "onnxruntime": ort.__version__, "cpu_capability": torch.backends.cpu.get_cpu_capability(),
                  "status": "numerical-kernels-pass"}), flush=True)
