import asyncio
import json

import pytest
from fakes import FakeLLM
from helpers import upload_and_ingest as upload
from pdf_factory import make_pdf

from omnilens_api.llm.gemini import GeminiProvider
from omnilens_api.prompting import SYSTEM_PROMPT, cited_pages

REFUND = "Refund policy. Customers may return any item within 30 days for a full refund."
SHIPPING = "Shipping takes five business days. Express shipping takes two business days."


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """Split an SSE body into (event name, parsed data) pairs."""
    events = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


@pytest.fixture
def llm():
    return FakeLLM(["Returns take ", "30 days ", "[page 1]."])


@pytest.fixture
def ask_client(make_client, llm):
    client = make_client(llm=llm)
    assert upload(client, make_pdf([REFUND, SHIPPING]), "policies.pdf").status_code == 202
    return client


def ask(client, question="how many days to return an item for a refund", **extra):
    resp = client.post("/ask", json={"question": question, **extra})
    return resp, parse_sse(resp.text)


def test_streams_sources_then_tokens_then_done(ask_client):
    resp, events = ask(ask_client)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-accel-buffering"] == "no"
    names = [n for n, _ in events]
    assert names == ["sources", "token", "token", "token", "done"]
    assert "".join(d["text"] for n, d in events if n == "token") == "Returns take 30 days [page 1]."


def test_sources_event_carries_page_filename_and_text(ask_client):
    _, events = ask(ask_client)
    sources = events[0][1]["sources"]
    assert sources[0]["n"] == 1
    assert sources[0]["page_number"] == 1
    assert sources[0]["filename"] == "policies.pdf"
    # Location fields for the viewer (pypdf baseline: no box).
    assert sources[0]["kind"] == "text"
    assert sources[0]["bbox"] is None
    assert "Refund policy" in sources[0]["content"]
    assert len(sources) == 2  # only two chunks exist, k=5 returns what there is


def test_done_reports_cited_pages_and_timings(ask_client):
    _, events = ask(ask_client)
    done = events[-1][1]
    assert done["cited_pages"] == [1]
    assert done["invalid_citations"] == []
    t = done["timings_ms"]
    assert 0 <= t["retrieve"] <= t["ttft"] <= t["total"]


def test_prompt_given_to_the_llm_is_grounded(ask_client, llm):
    ask(ask_client, "how many days to return an item for a refund")
    system, user = llm.calls[0]
    assert system == SYSTEM_PROMPT
    assert 'page="1"' in user and 'page="2"' in user
    assert "Refund policy" in user and "Shipping takes" in user
    assert user.endswith("Question: how many days to return an item for a refund")
    # nearest chunk comes first
    assert user.index("Refund policy") < user.index("Shipping takes")


def test_citation_to_a_page_that_was_not_retrieved_is_flagged(make_client):
    client = make_client(llm=FakeLLM(["See [page 1] and [page 9]."]))
    upload(client, make_pdf([REFUND, SHIPPING]), "policies.pdf")
    done = ask(client)[1][-1][1]
    assert done["cited_pages"] == [1, 9]
    assert done["invalid_citations"] == [9]


def test_document_filter_limits_sources(make_client, llm):
    client = make_client(llm=llm)
    a = upload(client, make_pdf([REFUND]), "a.pdf").json()["id"]
    upload(client, make_pdf([SHIPPING]), "b.pdf")
    sources = ask(client, document_id=a)[1][0][1]["sources"]
    assert {s["filename"] for s in sources} == {"a.pdf"}


def test_no_documents_answers_without_calling_the_llm(make_client):
    llm = FakeLLM()
    resp, events = ask(make_client(llm=llm))
    assert [n for n, _ in events] == ["sources", "token", "done"]
    assert events[0][1]["sources"] == []
    assert "No documents" in events[1][1]["text"]
    assert llm.calls == []
    assert events[-1][1]["timings_ms"]["ttft"] is None


def test_llm_failure_mid_stream_sends_error_event_without_leaking_details(make_client):
    client = make_client(llm=FakeLLM(["Partial ", "answer"], fail_after=1))
    upload(client, make_pdf([REFUND]), "a.pdf")
    resp, events = ask(client)
    assert resp.status_code == 200  # headers were already sent when the failure happened
    assert [n for n, _ in events] == ["sources", "token", "error"]
    assert "RuntimeError" in events[-1][1]["message"]
    assert "secret-detail" not in resp.text


def test_unknown_model_404_gets_an_actionable_message(make_client):
    class NotFound(Exception):
        code = 404  # same attribute google-genai's ClientError carries

    client = make_client(llm=FakeLLM(fail_after=0, error=NotFound("models/x is not found")))
    upload(client, make_pdf([REFUND]), "a.pdf")
    _, events = ask(client)
    assert "GEMINI_MODEL" in events[-1][1]["message"]
    assert "models/x" not in events[-1][1]["message"]


def test_without_an_llm_ask_is_503_with_a_clear_message(make_client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    resp = make_client().post("/ask", json={"question": "hi"})
    assert resp.status_code == 503
    assert "GEMINI_API_KEY" in resp.json()["detail"]


@pytest.mark.parametrize(
    "body", [{"question": ""}, {"question": "x" * 1001}, {"question": "x", "k": 0}, {}]
)
def test_invalid_requests_are_422(make_client, body):
    client = make_client(llm=FakeLLM())
    assert client.post("/ask", json=body).status_code == 422


@pytest.mark.parametrize(
    ("answer", "pages"),
    [
        ("A [page 3].", [3]),
        ("A [Page 3] B [page 3] C [page 12].", [3, 12]),
        ("A [pages 2, 4].", [2, 4]),
        ("A [pages 2 and 4].", [2, 4]),
        ("A [page 5-7].", [5, 6, 7]),
        ("No citations here, page 4 mentioned loosely.", []),
        ("[page ] [page x] [pages]", []),
    ],
)
def test_cited_pages_parsing(answer, pages):
    assert cited_pages(answer) == pages


class _Chunk:
    def __init__(self, text):
        self.text = text


class _FakeGenai:
    """Mimics client.aio.models.generate_content_stream without any network."""

    def __init__(self):
        self.seen = None
        self.aio = self
        self.models = self

    async def generate_content_stream(self, *, model, contents, config):
        self.seen = (model, contents, config)

        async def gen():
            for t in ["Hi ", None, "", "there"]:  # metadata-only chunks have no text
                yield _Chunk(t)

        return gen()


def test_gemini_provider_maps_sdk_stream_to_text_fragments():
    async def collect(provider):
        return [t async for t in provider.stream("SYS", "USER")]

    fake = _FakeGenai()
    provider = GeminiProvider("unused", "some-model", client=fake)
    out = asyncio.run(collect(provider))
    assert out == ["Hi ", "there"]
    model, contents, config = fake.seen
    assert (model, contents) == ("some-model", "USER")
    assert config.system_instruction == "SYS"
