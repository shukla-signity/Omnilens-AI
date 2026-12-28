"""How much RAM does each container really use while it ingests files? (ADR 0038)

Uploads the given files AT THE SAME TIME, waits until each is ready or failed, deletes them
again, and reports RAM before, at the peak, and `--settle` seconds after the last job.

    EVAL_EMAIL=... EVAL_PASSWORD=... python3 evals/ram/measure.py \
        --project omnilens --api http://localhost:8000 --label before --settle 5 a.pdf b.mp4

Use a stack that holds nothing you care about: a file that is already in the library is not
ingested again (same hash), so the script refuses it.

What is measured: `anon` from the container's cgroup, i.e. memory the processes allocated
(heap, model weights). It leaves out the page cache, which the kernel drops when it needs
room, so it is stricter than `docker stats`. Memory-mapped library files are not in it either.
Sampled 5 times a second: a spike shorter than that can be missed.
"""

import argparse
import json
import mimetypes
import os
import subprocess
import threading
import time
import urllib.request
import uuid
from pathlib import Path

CGROUP = "/sys/fs/cgroup/system.slice/docker-{}.scope/memory.stat"  # Linux, cgroup v2, systemd


def containers(project: str) -> dict[str, str]:
    """{service name: container id} of the running containers of one Compose project."""
    fmt = '{{.Label "com.docker.compose.service"}} {{.ID}}'
    label = f"label=com.docker.compose.project={project}"
    out = subprocess.run(  # noqa: S603 - fixed command
        ["docker", "ps", "--no-trunc", "--filter", label, "--format", fmt],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return dict(line.split() for line in out.splitlines())


def anon_mb(container_id: str) -> float:
    with open(CGROUP.format(container_id)) as f:
        for line in f:
            if line.startswith("anon "):
                return int(line.split()[1]) / 1024**2
    raise RuntimeError("no anon line in memory.stat")


class Sampler(threading.Thread):
    """Records the highest RAM of each container, and of all of them added together."""

    def __init__(self, ids: dict[str, str]) -> None:
        super().__init__(daemon=True)
        self.ids, self.done = ids, threading.Event()
        self.peak = dict.fromkeys([*ids, "total"], 0.0)

    def run(self) -> None:
        while not self.done.wait(0.2):
            now = {name: anon_mb(cid) for name, cid in self.ids.items()}
            now["total"] = sum(now.values())
            for name, mb in now.items():
                self.peak[name] = max(self.peak[name], mb)


class Api:
    def __init__(self, base: str) -> None:
        self.base, self.cookie = base, ""

    def call(self, method: str, path: str, body: bytes | None = None, ctype="application/json"):
        headers = {"content-type": ctype, "cookie": self.cookie}
        req = urllib.request.Request(self.base + path, body, headers, method=method)  # noqa: S310
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
            if cookie := resp.headers.get("set-cookie"):
                self.cookie = cookie.split(";")[0]
            raw = resp.read()
            return resp.status, json.loads(raw) if raw else None

    def upload(self, path: Path) -> int:
        boundary = uuid.uuid4().hex
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        head = (
            f'--{boundary}\r\ncontent-disposition: form-data; name="file"; '
            f'filename="{path.name}"\r\ncontent-type: {ctype}\r\n\r\n'
        )
        body = head.encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        status, doc = self.call(
            "POST", "/documents", body, f"multipart/form-data; boundary={boundary}"
        )
        if status == 200:
            raise SystemExit(f"{path.name} is already in this library: nothing would be measured")
        return doc["id"]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("files", nargs="*", type=Path)
    p.add_argument("--project", default="omnilens")
    p.add_argument("--api", default="http://localhost:8000")
    p.add_argument("--label", required=True, help="e.g. before, after")
    p.add_argument("--settle", type=float, default=5, help="seconds to wait before 'after'")
    p.add_argument("--timeout", type=float, default=1800)
    p.add_argument("--out", type=Path, default=Path(__file__).parent / "results.jsonl")
    args = p.parse_args()

    ids = containers(args.project)
    if not ids:
        raise SystemExit(f"no running containers in project {args.project}")
    api = Api(args.api)
    login = {"email": os.environ["EVAL_EMAIL"], "password": os.environ["EVAL_PASSWORD"]}
    api.call("POST", "/auth/login", json.dumps(login).encode())

    def snapshot() -> dict[str, int]:
        now = {name: round(anon_mb(cid)) for name, cid in ids.items()}
        return now | {"total": sum(now.values())}

    before = snapshot()
    sampler = Sampler(ids)
    sampler.start()
    start = time.perf_counter()
    pending = {api.upload(f): f.name for f in args.files}
    finished: dict[str, dict] = {}
    while pending and time.perf_counter() - start < args.timeout:
        time.sleep(0.5)
        for doc_id, name in list(pending.items()):
            _, doc = api.call("GET", f"/documents/{doc_id}")
            if doc["status"] in ("ready", "failed"):
                finished[name] = {
                    "status": doc["status"],
                    "seconds": round(time.perf_counter() - start, 1),
                    "error": doc["error"],
                }
                api.call("DELETE", f"/documents/{doc_id}")
                del pending[doc_id]
    time.sleep(args.settle)
    sampler.done.set()
    sampler.join()
    row = {
        "label": args.label,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "files": finished | {name: {"status": "timeout"} for name in pending.values()},
        "settle_s": args.settle,
        "before_mb": before,
        "peak_mb": {name: round(mb) for name, mb in sampler.peak.items()},
        "after_mb": snapshot(),
    }
    with args.out.open("a") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps(row))


if __name__ == "__main__":
    main()
