"""[mm:ss] citations: parsing, validation against retrieved chunks, prompt labels, /ask."""

import json

import pytest
from fakes import FakeLLM, FakeTranscriber
from helpers import ingest_pending_video, upload_video
from test_ask import parse_sse

from omnilens_api.ingest.transcribe import Segment
from omnilens_api.prompting import (
    SYSTEM_PROMPT,
    build_user_prompt,
    check_time_citations,
    cited_pages,
    cited_times,
)
from omnilens_api.retrieval import Hit


def hit(start, end, page=None):
    return Hit(1, 1, "m.mp4", page, 0, "text", 0.1, "transcript", None, start, end)


@pytest.mark.parametrize(
    ("answer", "seconds"),
    [
        ("Moves in March [02:15].", [135]),
        ("A [00:07] B [00:07] C [01:00].", [7, 60]),
        ("Long meeting [1:02:05].", [3725]),
        ("Short form [1:30].", [90]),
        ("Not a time [12:75] or [page 3] or [ab:cd] or 12:30 bare.", []),
        ("Both [page 2] and [03:10].", [190]),
        # What Gemini really wrote for a two-moment answer: several times in one bracket.
        ("Budget is $200,000 [00:25, 00:45].", [25, 45]),
        ("Range [00:25 - 00:45] and [01:00 and 01:30] and [00:05; 00:06].", [5, 6, 25, 45, 60, 90]),
        ("Mixed [1:02:05, 00:10].", [10, 3725]),
        ("Half-bad list [00:10, soon].", []),
    ],
)
def test_cited_times_parsing(answer, seconds):
    assert cited_times(answer) == seconds


def test_time_citations_do_not_disturb_page_citations_and_vice_versa():
    answer = "A [page 4] and B [02:15]."
    assert cited_pages(answer) == [4]
    assert cited_times(answer) == [135]


def test_a_time_inside_a_retrieved_chunk_is_valid_and_one_outside_is_flagged():
    hits = [hit(30.0, 60.0), hit(120.0, 150.0)]
    cited, invalid = check_time_citations("a [00:45] b [02:10] c [01:30] d [05:00]", hits)
    assert cited == [45, 90, 130, 300]
    assert invalid == [90, 300]  # 01:30 falls in the gap between chunks; 05:00 is past both


def test_the_start_of_a_chunk_is_valid_even_though_the_prompt_rounds_it_down():
    assert check_time_citations("[00:29]", [hit(29.9, 60.0)]) == ([29], [])


def test_pdf_hits_never_make_a_time_valid():
    pdf = Hit(1, 1, "a.pdf", 1, 0, "text", 0.1)  # no start_s/end_s
    assert check_time_citations("[00:05]", [pdf]) == ([5], [5])


def test_prompt_labels_video_sources_by_time_and_documents_by_page():
    user = build_user_prompt("q", [hit(92.4, 120.0), Hit(2, 1, "a.pdf", 4, 0, "txt", 0.2)])
    assert 'time="01:32"' in user and 'page="4"' in user
    assert "None" not in user
    assert "[01:30]" in SYSTEM_PROMPT and "[page N]" in SYSTEM_PROMPT


SEGMENTS = [
    Segment(i * 10.0, (i + 1) * 10.0, text)
    for i, text in enumerate(
        [
            "Welcome to the meeting.",
            "Our refund policy lets customers return items within thirty days.",
            "Now the shipping update, standard delivery takes five business days.",
            "Express shipping takes two business days.",
            "Finally we are moving offices on the first of March.",
            "Questions from the team.",
        ]
    )
]


@pytest.fixture
def video_client(make_client):
    client = make_client(llm=FakeLLM(["Express takes two days ", "[00:30]."]))
    upload_video(client)
    ingest_pending_video(client, FakeTranscriber(SEGMENTS))
    return client


def ask(client, question="how long does express shipping take"):
    resp = client.post("/ask", json={"question": question})
    return parse_sse(resp.text)


def test_a_source_is_the_parent_but_remembers_which_small_chunk_matched(video_client):
    # The 60 s talk is cut into topic parents; several small children of one parent match the
    # question, and they come back as ONE source (the LLM must not read the same minute twice).
    sources = ask(video_client)[0][1]["sources"]
    assert 1 <= len(sources) <= 3 and {s["kind"] for s in sources} == {"transcript"}
    assert len({s["parent_id"] for s in sources}) == len(sources)  # no parent twice
    for source in sources:
        assert (
            source["end_s"] - source["start_s"]
            > source["matched_end_s"] - source["matched_start_s"]
        )
        assert (
            source["start_s"]
            <= source["matched_start_s"]
            < source["matched_end_s"]
            <= source["end_s"]
        )
        assert source["matched_end_s"] - source["matched_start_s"] <= 12
        assert source["page_number"] is None and len(source["segments"]) >= 2


def test_ask_over_a_video_reports_the_cited_time(video_client):
    done = ask(video_client)[-1][1]
    assert done["cited_times"] == [30]
    assert done["invalid_times"] == []
    assert done["cited_pages"] == []


def test_an_invented_time_is_flagged_in_the_done_event(make_client):
    client = make_client(llm=FakeLLM(["It happens at [59:59]."]))
    upload_video(client)
    ingest_pending_video(client, FakeTranscriber(SEGMENTS))
    done = ask(client)[-1][1]
    assert done["cited_times"] == [3599] and done["invalid_times"] == [3599]


def test_the_llm_is_given_time_labels_not_none(video_client):
    llm = video_client.app.state.llm
    ask(video_client)
    _, user = llm.calls[0]
    assert 'time="' in user and "page=" not in user and "None" not in user


def test_empty_answers_still_include_the_new_fields(make_client):
    done = parse_sse(make_client(llm=FakeLLM()).post("/ask", json={"question": "x"}).text)[-1][1]
    assert done["cited_times"] == [] and done["invalid_times"] == []
    json.dumps(done)
