"""ADR 0036: how long page fingerprinting (pypdf) takes on a PDF, and its peak memory.

cd apps/api && uv run python ../../evals/p35/bench_fingerprint.py <file.pdf>
"""

import resource
import sys
import time

from omnilens_api.ingest.incremental import fingerprint_pages

data = open(sys.argv[1], "rb").read()
t = time.perf_counter()
fps = fingerprint_pages(data)
dt = time.perf_counter() - t
name = sys.argv[1].rsplit("/", 1)[-1]
per_page = dt / len(fps) * 1000
print(f"{name}: {len(fps)} pages, {dt:.1f} s, {per_page:.1f} ms/page, distinct={len(set(fps))}")
print("peak RSS", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024, "MB")
