"""P1 eval: how often does retrieval put the right page in the top-k, and how fast is it?

Usage (stack running):  python evals/run_retrieval.py evals/p1/golden.jsonl [--ask]

Golden file: one JSON object per line: {"question", "pages": [expected pages], "filename"}.
Questions with "pages": [] are "unanswerable"; they are skipped for retrieval metrics and,
with --ask, checked that the answer says "I don't know".

Metrics (answerable questions only):
  hit@1 / hit@5  share of questions whose top-1 / top-5 chunks include an expected page
  MRR            mean of 1/rank of the first chunk on an expected page (0 if none in top-5)
Latency: median and p95 of the server-reported retrieve time; with --ask also time to
first token (ttft) and total time from the /ask stream.
Standard library only.
"""

import argparse
import json
import os
import statistics
import urllib.parse
import urllib.request

BASE = "http://localhost:8080/api"
K = 5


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


def get_json(path: str):
    with urllib.request.urlopen(f"{BASE}{path}", timeout=60) as r:
        return json.load(r)


def ask(question: str, document_id: int) -> dict:
    """Consume the SSE stream; return answer text, ttft and total from the `done` event."""
    body = json.dumps({"question": question, "k": K, "document_id": document_id}).encode()
    req = urllib.request.Request(
        f"{BASE}/ask", body, {"content-type": "application/json"}, method="POST"
    )
    answer, event, done, error = [], None, {}, None
    with urllib.request.urlopen(req, timeout=120) as r:
        for raw in r:
            line = raw.decode().rstrip("\n")
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:])
                if event == "token":
                    answer.append(data["text"])
                elif event == "done":
                    done = data
                elif event == "error":
                    error = data["message"]
    return {"answer": "".join(answer), "done": done, "error": error}


def pct(values: list[float], p: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, round(p * (len(values) - 1)))]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("golden")
    ap.add_argument("--ask", action="store_true", help="also call /ask (uses LLM quota)")
    args = ap.parse_args()

    log_in(BASE)
    docs = {d["filename"]: d["id"] for d in get_json("/documents")}
    rows = [json.loads(line) for line in open(args.golden) if line.strip()]
    hit1 = hit5 = 0
    rr, retrieve_ms, ttft, total = [], [], [], []
    answerable = idk_ok = unanswerable = 0
    misses = []
    for row in rows:
        doc_id = docs.get(row["filename"])
        if doc_id is None:
            raise SystemExit(f"document not ingested: {row['filename']}")
        expected = set(row["pages"])
        if expected:
            qs = urllib.parse.urlencode({"q": row["question"], "k": K, "document_id": doc_id})
            res = get_json(f"/search?{qs}")
            retrieve_ms.append(res["timings_ms"]["embed_query"] + res["timings_ms"]["search"])
            pages = [h["page_number"] for h in res["hits"]]
            rank = next((i + 1 for i, p in enumerate(pages) if p in expected), None)
            answerable += 1
            hit1 += rank == 1
            hit5 += rank is not None
            rr.append(1 / rank if rank else 0.0)
            if rank is None:
                misses.append((row["question"], sorted(expected), pages))
        else:
            unanswerable += 1
        if args.ask:
            out = ask(row["question"], doc_id)
            if out["error"]:
                print("ask error:", out["error"])
                continue
            t = out["done"].get("timings_ms", {})
            if t.get("ttft") is not None:
                ttft.append(t["ttft"])
            total.append(t.get("total", 0))
            if not expected:
                idk_ok += "i don't know" in out["answer"].lower()

    n = answerable or 1
    print(f"questions: {len(rows)} ({answerable} answerable, {unanswerable} unanswerable)")
    print(f"hit@1 {hit1 / n:.2f}   hit@{K} {hit5 / n:.2f}   MRR {sum(rr) / n:.3f}")
    if retrieve_ms:
        print(
            f"retrieve ms (embed+search) median {statistics.median(retrieve_ms):.0f} "
            f"p95 {pct(retrieve_ms, 0.95):.0f}"
        )
    if args.ask and total:
        print(f"ttft ms median {statistics.median(ttft):.0f} p95 {pct(ttft, 0.95):.0f}")
        print(f"total ms median {statistics.median(total):.0f} p95 {pct(total, 0.95):.0f}")
        if unanswerable:
            print(f"unanswerable answered 'I don't know': {idk_ok}/{unanswerable}")
    for q, exp, got in misses:
        print(f"MISS: {q!r} expected pages {exp}, retrieved pages {got}")


if __name__ == "__main__":
    main()
