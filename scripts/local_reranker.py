"""Run a local Hugging Face sequence classifier for SystemOne candidate scoring."""
import math
import os
import sys
from collections import OrderedDict
from pathlib import Path

# Initialize NumPy before torch's optional C-API probes can hide a first failure.
import numpy  # noqa: F401
import torch


def configure_cpu_backend():
    """Avoid fused CPU kernels for explicitly selected compatibility runtimes."""
    if sys.platform != "win32" and os.environ.get("SAG_CPU_BASELINE") != "1":
        return
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.backends.mkldnn.enabled = False
    print("BGE: CPU compatibility v3: float32, eager attention, MKLDNN disabled, threads=1; "
          f"CPU capability={torch.backends.cpu.get_cpu_capability()}", file=sys.stderr, flush=True)


configure_cpu_backend()
from transformers import AutoModelForSequenceClassification, AutoTokenizer


class LocalReranker:
    def __init__(self, model_dir):
        model_path = Path(model_dir).resolve(strict=True)
        if not model_path.is_dir():
            raise ValueError("Reranker model path must be a local directory")
        device = "cpu"
        dtype = torch.float32
        if torch.cuda.is_available():
            device = "cuda"
            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        elif torch.backends.mps.is_available():
            device = "mps"
            dtype = torch.bfloat16

        self.device = device
        self.tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
        self.model = AutoModelForSequenceClassification.from_pretrained(
            model_path, local_files_only=True, dtype=dtype,
            **({"attn_implementation": "eager"} if device == "cpu" else {}),
        ).eval().to(device)
        if self.model.config.num_labels != 1:
            raise ValueError("Reranker must return one relevance logit per query-passage pair")
        self.max_tokens = min(self.tokenizer.model_max_length, self.model.config.max_position_embeddings)
        self.scores = OrderedDict()

    @torch.inference_mode()
    def rank(self, query, passages):
        cache = self.scores.setdefault(query, {})
        self.scores.move_to_end(query)
        if len(self.scores) > 8:
            self.scores.popitem(last=False)
        if len(cache) > 512:
            cache.clear()
        pending = [text for text in dict.fromkeys(passages) if text not in cache]
        # Eager attention materializes attention weights; keep CPU batches small.
        batch_size = 2 if self.device == "cpu" else 8
        for start in range(0, len(pending), batch_size):
            batch = pending[start:start + batch_size]
            inputs = self.tokenizer(
                [query] * len(batch), batch, padding=True, truncation=False,
                return_tensors="pt",
            )
            if inputs.input_ids.shape[1] > self.max_tokens:
                raise ValueError("Query and candidate exceed the reranker context window")
            logits = self.model(**inputs.to(self.device)).logits.reshape(-1)
            scores = logits.float().sigmoid().cpu().tolist()
            if any(not math.isfinite(score) for score in scores):
                raise ValueError("Reranker returned a non-finite score")
            cache.update(zip(batch, scores, strict=True))
        return [cache[text] for text in passages]
