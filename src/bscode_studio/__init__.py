"""bscode-studio: content factory."""

import os

# numpy's OpenBLAS reserves about 30 MB per CPU thread at import (247 MB on 8 threads, more than
# everything else in the panel) for large matrix products, which nothing here does.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
