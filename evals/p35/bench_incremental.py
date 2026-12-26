"""ADR 0036 benchmark: real Docling, full parse vs page-level incremental parse.

Treats pages 1..n-1 of a PDF as version 1 and the whole PDF as version 2 (one page appended),
then times: a full v1 parse, the incremental v2 (fingerprint both + Docling on changed pages
only, heading seeded), and a full v2 parse as ground truth. Also checks that the changed
page's blocks, heading included, are identical to the full parse.

    cd apps/api && uv run --group docling python ../../evals/p35/bench_incremental.py <file.pdf>

One run on one machine is an observation, not a benchmark: repeat it before citing numbers.
"""

import sys
import time

from omnilens_api.ingest.incremental import (
    changed_runs,
    fingerprint_pages,
    headings_after,
    match_pages,
    place_run,
    sub_pdf,
)
from omnilens_api.ingest.layout import DoclingParser

full = open(sys.argv[1], "rb").read()
n = len(fingerprint_pages(full))
v1 = sub_pdf(full, list(range(1, n)))  # pages 1..n-1
v2 = full  # pages 1..n: one page appended
parser = DoclingParser.load()
parser.parse(sub_pdf(full, [1]))  # warm-up: model load not counted

t = time.perf_counter()
p1 = parser.parse(v1)
t_v1 = time.perf_counter() - t
heads_v1 = headings_after(p1.blocks, list(range(1, n)), None)

t = time.perf_counter()
fp1, fp2 = fingerprint_pages(v1), fingerprint_pages(v2)
mapping = match_pages(fp2, fp1)
runs = changed_runs(mapping)
inc_blocks = []
for run in runs:
    before = run[0] - 1
    seed = heads_v1.get(mapping[before - 1]) if before >= 1 else None
    inc_blocks += place_run(parser.parse(sub_pdf(v2, run)).blocks, run, seed)
t_inc = time.perf_counter() - t

t = time.perf_counter()
p2 = parser.parse(v2)
t_v2 = time.perf_counter() - t
truth = [(b.kind, b.text[:60], b.heading) for b in p2.blocks if b.page_number == n]
got = [(b.kind, b.text[:60], b.heading) for b in inc_blocks if b.page_number == n]

print(f"pages v1={n - 1} v2={n}; reused={sum(m is not None for m in mapping)} runs={runs}")
print(f"full v1 parse: {t_v1:.1f} s ({t_v1 / (n - 1):.2f} s/page)")
print(f"incremental v2 (fingerprint both + parse changed): {t_inc:.1f} s")
print(f"full v2 parse: {t_v2:.1f} s")
print(
    f"page {n} blocks identical to full parse: {got == truth} ({len(got)} vs {len(truth)} blocks)"
)
print("headings incremental:", sorted({h for *_, h in got}, key=str))
print("headings full parse :", sorted({h for *_, h in truth}, key=str))
