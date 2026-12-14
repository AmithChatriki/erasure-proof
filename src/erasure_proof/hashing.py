"""An embedder that needs no download: a hashed bag of tokens.

The tests use it, and so can the evaluation where the pinned model cannot be
fetched. Retrieval quality is far below the real model's, which changes which
chunk a cached answer quotes but not what the eraser must delete. Results
produced with it say so in their header.
"""

import hashlib

import numpy as np
from retrieval_ci.retrieval import tokenize


class HashingEmbedder:
    dims = 64
    model_id = "erasure-proof/hashing-64"

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dims), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in tokenize(text):
                bucket = int(hashlib.md5(token.encode()).hexdigest(), 16) % self.dims
                out[row, bucket] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)
