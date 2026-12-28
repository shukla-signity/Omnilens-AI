"""Does cutting a PDF into batches change what Docling finds? (ADR 0039)

Parses the first `--pages` pages in one go and again in batches of `--batch`, and compares every
block: page, kind, text and section path. Needs the `docling` dependency group.

    cd apps/api && uv run --group docling python ../../evals/ram/compare_batches.py file.pdf
"""

import argparse
import time

from omnilens_api.ingest.incremental import batches, headings_after, place_run, sub_pdf
from omnilens_api.ingest.layout import DoclingParser

p = argparse.ArgumentParser()
p.add_argument("pdf")
p.add_argument("--pages", type=int, default=8)
p.add_argument("--batch", type=int, default=3)
args = p.parse_args()

pages = list(range(1, args.pages + 1))
with open(args.pdf, "rb") as f:
    data = sub_pdf(f.read(), pages)
parser = DoclingParser.load()
parser.parse(sub_pdf(data, [1]))  # warm-up: loading the models is not counted

t = time.perf_counter()
whole = parser.parse(data).blocks
whole_s = time.perf_counter() - t

t = time.perf_counter()
split, heading = [], {}
for batch in batches([pages], args.batch):
    seed = heading.get(batch[0] - 1)
    placed = place_run(parser.parse(sub_pdf(data, batch)).blocks, batch, seed)
    heading |= headings_after(placed, batch, seed)
    split += placed
split_s = time.perf_counter() - t


def key(b):
    return (b.page_number, b.kind, b.text, b.heading)


a, b = [key(x) for x in whole], [key(x) for x in split]
print(f"{len(a)} blocks in one go ({whole_s:.0f} s), {len(b)} in batches ({split_s:.0f} s)")
print("headings:", sum(x.is_heading for x in whole), "levels:", {x.heading_level for x in whole})
print("identical:", a == b)
for x in [x for x in a if x not in b][:8]:
    print("  only in one go:", str(x)[:160])
for x in [x for x in b if x not in a][:8]:
    print("  only in batches:", str(x)[:160])
