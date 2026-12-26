"""Retrieval eval for PDFs AND videos: does the top-k contain the place where the answer lives?

Usage (stack running):
    python evals/p3/run_eval.py --mode rerank --label baseline-rerank
    python evals/p3/run_eval.py --mode hybrid --scope doc          # search inside one document

Golden file (evals/p3/golden.jsonl), one JSON object per line:
    {"id", "question", "category",
     "expected": [{"doc": "<filename substring>", "pages": [4, 5]},
                  {"doc": "<filename substring>", "ranges": [[26.4, 46.0]]}]}
`expected` lists EVERY place that answers the question (the same topic may be taught in the
PDF and in the video). Empty `expected` = unanswerable: skipped here, used by answer evals.

A returned chunk is a HIT when
  - PDF: it is in an expected document and on an expected page;
  - video: it is in an expected document and its time window covers at least `--coverage`
    (default 50%) of an expected time range. Touching the range by one sentence of overlap
    does not count: the chunk must actually contain most of the answer.

Metrics (answerable questions only; hit@k is recall@k here because each question has one
"answer place", however many chunks fall inside it):
  hit@1, hit@k  share of questions whose top-1 / top-k contain a hit
  MRR           mean of 1/rank of the first hit (0 if none in top-k)
With parent-child chunking each result has TWO places, so two scores are printed:
  context  where the text the LLM READS sits (the parent): "can it answer from this?"
  matched  where the small chunk that MATCHED sits: "did search pinpoint the answer?" (the
           overlap must be half of the SHORTER of chunk and answer, so a small chunk inside a
           long answer counts)
Without parents (old documents, --no-expand) the two are the same.
Context size: mean characters and mean video seconds per returned source, and how many sources
come back per question. Reported because returning bigger text gets easier "context" hits:
read the context score next to these numbers.
Latency: median and p95 of embed + search time reported by the server.

With --label the per-question outcome is saved to evals/p3/results/<label>.json so two runs
can be diffed. Standard library only.
"""

import argparse
import json
import os
import statistics
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent


def log_in(base: str) -> None:
    """The API needs a session (ADR 0037): log in and keep the cookie for later requests."""
    email, password = os.environ.get("EVAL_EMAIL"), os.environ.get("EVAL_PASSWORD")
    if not email or not password:
        raise SystemExit("set EVAL_EMAIL and EVAL_PASSWORD to an existing account")
    urllib.request.install_opener(
        urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
    )
    body = json.dumps({"email": email, "password": password}).encode()
    req = urllib.request.Request(  # noqa: S310 - localhost
        f"{base}/auth/login", body, {"content-type": "application/json"}, method="POST"
    )
    urllib.request.urlopen(req, timeout=30).close()  # noqa: S310


def get_json(base: str, path: str):
    with urllib.request.urlopen(f"{base}{path}", timeout=120) as r:  # noqa: S310 - localhost
        return json.load(r)


def overlap_fraction(window: tuple[float, float], answer: tuple[float, float]) -> float:
    """Share of the answer range [a0, a1] that the window [w0, w1] covers (0..1)."""
    w0, w1 = window
    a0, a1 = answer
    if a1 <= a0:
        return 0.0
    return max(0.0, min(w1, a1) - max(w0, a0)) / (a1 - a0)


def on_answer(window: tuple[float, float], answer: tuple[float, float], coverage: float) -> bool:
    """True when the overlap is at least `coverage` of the shorter of window and answer."""
    shorter = min(window[1] - window[0], answer[1] - answer[0])
    if shorter <= 0:
        return False
    overlap = max(0.0, min(window[1], answer[1]) - max(window[0], answer[0]))
    return overlap / shorter >= coverage


def is_hit(hit: dict, expected: list[dict], coverage: float, matched: bool = False) -> bool:
    """`matched=True` judges the small chunk that matched; False judges the text returned."""
    name = hit["filename"].lower()
    for e in expected:
        if e["doc"].lower() not in name:
            continue
        if hit["page_number"] is not None and hit["page_number"] in e.get("pages", []):
            return True
        if hit["start_s"] is not None:
            window = (hit["start_s"], hit["end_s"])
            if matched and hit.get("matched_start_s") is not None:
                window = (hit["matched_start_s"], hit["matched_end_s"])
            if matched:
                # Did search land ON the answer? A small chunk inside a long answer range is a
                # right pinpoint even though it holds only part of the answer, so judge the
                # overlap against the SMALLER of the two lengths.
                if any(on_answer(window, tuple(r), coverage) for r in e.get("ranges", [])):
                    return True
            elif any(overlap_fraction(window, tuple(r)) >= coverage for r in e.get("ranges", [])):
                return True
    return False


def pct(values: list[float], p: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, round(p * (len(values) - 1)))]


def label_of(hit: dict) -> str:
    where = (
        f"p{hit['page_number']}"
        if hit["page_number"] is not None
        else f"{hit['start_s']:.0f}-{hit['end_s']:.0f}s"
    )
    return f"{hit['filename'][:14]}:{where}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", default=str(HERE / "golden.jsonl"))
    ap.add_argument("--mode", default="rerank", choices=["dense", "keyword", "hybrid", "rerank"])
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--coverage", type=float, default=0.5)
    ap.add_argument(
        "--scope",
        default="all",
        choices=["all", "doc"],
        help="all = search every document (realistic); doc = only the expected document",
    )
    ap.add_argument(
        "--no-expand",
        action="store_true",
        help="return the small matched chunks, not their parents (what search sees)",
    )
    ap.add_argument("--label", help="save results to results/<label>.json")
    ap.add_argument("--base", default="http://localhost:8080/api")
    args = ap.parse_args()

    log_in(args.base)
    docs = get_json(args.base, "/documents")
    rows = [json.loads(line) for line in open(args.golden) if line.strip()]
    answerable = [r for r in rows if r["expected"]]

    results, ret_ms, chars, secs, counts = [], [], [], [], []
    for row in answerable:
        params = {"q": row["question"], "k": args.k, "mode": args.mode}
        if args.no_expand:
            params["expand"] = "false"
        if args.scope == "doc":
            ids = {
                d["id"]
                for d in docs
                if any(e["doc"].lower() in d["filename"].lower() for e in row["expected"])
            }
            if len(ids) != 1:
                raise SystemExit(f"--scope doc needs exactly one expected document: {row['id']}")
            params["document_id"] = ids.pop()
        res = get_json(args.base, "/search?" + urllib.parse.urlencode(params))
        ret_ms.append(res["timings_ms"]["embed_query"] + res["timings_ms"]["search"])
        hits = res["hits"]
        rank = next(
            (i + 1 for i, h in enumerate(hits) if is_hit(h, row["expected"], args.coverage)), None
        )
        rank_matched = next(
            (
                i + 1
                for i, h in enumerate(hits)
                if is_hit(h, row["expected"], args.coverage, matched=True)
            ),
            None,
        )
        counts.append(len(hits))
        chars += [len(h["content"]) for h in hits]
        secs += [h["end_s"] - h["start_s"] for h in hits if h["start_s"] is not None]
        results.append(
            {
                "id": row["id"],
                "category": row["category"],
                "rank": rank,
                "rank_matched": rank_matched,
                "got": [label_of(h) for h in hits],
            }
        )

    n = len(results)
    hit1 = sum(r["rank"] == 1 for r in results)
    hitk = sum(r["rank"] is not None for r in results)
    mrr = sum(1 / r["rank"] for r in results if r["rank"]) / n
    print(f"mode={args.mode} k={args.k} scope={args.scope} coverage={args.coverage}")
    print(f"questions: {len(rows)} ({n} answerable, {len(rows) - n} unanswerable skipped)")
    m1 = sum(r["rank_matched"] == 1 for r in results)
    mk = sum(r["rank_matched"] is not None for r in results)
    mmrr = sum(1 / r["rank_matched"] for r in results if r["rank_matched"]) / n
    print(f"context  hit@1 {hit1 / n:.3f}   hit@{args.k} {hitk / n:.3f}   MRR {mrr:.3f}   (n={n})")
    print(f"matched  hit@1 {m1 / n:.3f}   hit@{args.k} {mk / n:.3f}   MRR {mmrr:.3f}")
    print(
        f"returned text per source: {statistics.mean(chars):.0f} chars"
        + (f", {statistics.mean(secs):.1f} s of video" if secs else "")
        + f"; {statistics.mean(counts):.2f} sources per question"
    )
    print(
        f"retrieve ms (embed+search): median {statistics.median(ret_ms):.0f}"
        f"  p95 {pct(ret_ms, 0.95):.0f}"
    )

    by_cat: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r)
    print("\nby category:   n  hit@1  hit@k")
    for cat, rs in sorted(by_cat.items()):
        h1 = sum(r["rank"] == 1 for r in rs) / len(rs)
        hk = sum(r["rank"] is not None for r in rs) / len(rs)
        print(f"  {cat:<13}{len(rs):>3}  {h1:.2f}   {hk:.2f}")

    print("\nmisses (expected place not in top-k):")
    for r in results:
        if r["rank"] is None:
            q = next(x for x in rows if x["id"] == r["id"])
            print(f"  {r['id']} {q['question'][:70]!r}\n      got: {', '.join(r['got'])}")

    if args.label:
        out = HERE / "results" / f"{args.label}.json"
        out.parent.mkdir(exist_ok=True)
        summary = {
            "mode": args.mode,
            "expand": not args.no_expand,
            "k": args.k,
            "scope": args.scope,
            "coverage": args.coverage,
            "n": n,
            "hit@1": hit1 / n,
            f"hit@{args.k}": hitk / n,
            "mrr": mrr,
            "matched_hit@1": m1 / n,
            f"matched_hit@{args.k}": mk / n,
            "matched_mrr": mmrr,
            "mean_sources": statistics.mean(counts),
            "mean_chars": statistics.mean(chars),
            "mean_video_s": statistics.mean(secs) if secs else None,
            "retrieve_ms_median": statistics.median(ret_ms),
            "retrieve_ms_p95": pct(ret_ms, 0.95),
        }
        out.write_text(json.dumps({"summary": summary, "questions": results}, indent=1))
        print(f"\nsaved {out.relative_to(HERE.parent.parent)}", file=sys.stderr)


if __name__ == "__main__":
    main()
