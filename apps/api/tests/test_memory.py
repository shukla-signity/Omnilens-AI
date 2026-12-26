"""P3.5 step 4: follow-ups are rewritten before search; memory stays bounded."""

import pytest
from fakes import FakeLLM
from helpers import upload_and_ingest as upload
from pdf_factory import make_pdf
from test_ask import parse_sse

from omnilens_api.memory import CONDENSE_SYSTEM, SUMMARY_SYSTEM, Memory, Turn, render
from omnilens_api.prompting import SYSTEM_PROMPT

REFUND = "Refund policy. Customers may return any item within 30 days for a full refund."
WARRANTY = "Warranty policy. Laptops carry a two year warranty against hardware faults."
ANSWER = ["Thirty days ", "[page 1]."]


@pytest.fixture
def llm():
    return FakeLLM(ANSWER)


@pytest.fixture
def chat(make_client, llm):
    client = make_client(llm=llm)
    upload(client, make_pdf([REFUND]), "refunds.pdf")
    upload(client, make_pdf([WARRANTY]), "warranty.pdf")
    ids = [d["id"] for d in client.get("/documents").json()]
    cid = client.post("/conversations", json={"document_ids": ids}).json()["id"]
    return client, cid


def ask(client, cid, question):
    resp = client.post("/ask", json={"question": question, "conversation_id": cid})
    assert resp.status_code == 200, resp.text
    return parse_sse(resp.text)


def systems(llm):
    return [s for s, _ in llm.calls]


def test_first_turn_makes_no_rewrite_call(chat, llm):
    client, cid = chat
    done = ask(client, cid, "how many days to return an item for a refund")[-1][1]
    assert systems(llm) == [SYSTEM_PROMPT]  # the answer only
    assert done["condensed_query"] == "how many days to return an item for a refund"
    assert done["timings_ms"]["condense"] is None  # no rewrite ran, so no rewrite time


def test_follow_up_is_searched_with_the_rewrite(chat, llm):
    """'and the other one?' shares no word with either PDF: only the rewrite can find it."""
    client, cid = chat
    ask(client, cid, "how many days to return an item for a refund")
    llm.calls.clear()
    llm.stream_replies = [["laptop warranty years hardware"], ANSWER]

    events = ask(client, cid, "and the other one?")
    assert systems(llm)[:2] == [CONDENSE_SYSTEM, SYSTEM_PROMPT]
    # The rewrite prompt carried the previous turn, so "the other one" could be resolved.
    assert "how many days to return an item for a refund" in llm.calls[0][1]
    assert events[0][1]["sources"][0]["filename"] == "warranty.pdf"
    assert events[-1][1]["condensed_query"] == "laptop warranty years hardware"
    assert events[-1][1]["timings_ms"]["condense"] is not None

    saved = client.get(f"/conversations/{cid}").json()["messages"][2]
    assert (saved["content"], saved["condensed_query"]) == (
        "and the other one?",
        "laptop warranty years hardware",
    )


def test_answer_prompt_shows_the_conversation_and_the_original_question(chat, llm):
    client, cid = chat
    ask(client, cid, "how many days to return an item for a refund")
    llm.stream_replies = [["refund days"], ANSWER]
    ask(client, cid, "shorter please")
    answer_prompt = llm.calls[-1][1]  # condense, then answer (no summary yet)
    assert answer_prompt.startswith("<conversation>")
    assert "User: how many days to return an item for a refund" in answer_prompt
    assert "Assistant: Thirty days [page 1]." in answer_prompt
    assert answer_prompt.endswith("Question: shorter please")


@pytest.mark.parametrize(
    "bad_reply",
    [RuntimeError("quota"), ["line one\nline two"], ["x" * 600], ["  "]],
    ids=["error", "multi-line", "too-long", "blank"],
)
def test_unusable_rewrite_falls_back_to_the_question(chat, llm, bad_reply):
    client, cid = chat
    ask(client, cid, "refund window?")
    llm.stream_replies = [bad_reply, ANSWER]
    events = ask(client, cid, "and laptops warranty?")
    assert events[-1][0] == "done"  # the user still gets an answer
    assert events[-1][1]["condensed_query"] == "and laptops warranty?"


def test_window_bounds_memory_and_old_turns_move_into_the_summary(chat, llm, monkeypatch, db):
    monkeypatch.setenv("MEMORY_WINDOW_TURNS", "1")
    client, cid = chat
    ask(client, cid, "first question about refunds")  # answer only; nothing overflows yet
    assert db.execute("SELECT summary_through FROM conversations").fetchone()[0] is None

    llm.stream_replies = [["refunds"], ANSWER, ["SUMMARY-ONE"]]
    ask(client, cid, "second question about it")  # turn 1 now leaves the window
    assert systems(llm)[-1] == SUMMARY_SYSTEM
    assert "first question about refunds" in llm.calls[-1][1]
    summary, through = db.execute("SELECT summary, summary_through FROM conversations").fetchone()
    assert (summary, through) == ("SUMMARY-ONE", 2)  # messages 1-2 = turn 1

    llm.stream_replies = [["refunds"], ANSWER, ["SUMMARY-TWO"]]
    ask(client, cid, "third question")
    answer_prompt = llm.calls[-2][1]
    assert "SUMMARY-ONE" in answer_prompt  # old turn: only via the summary
    assert "first question about refunds" not in answer_prompt
    assert "User: second question about it" in answer_prompt  # the window: last turn verbatim
    # The summary update merges the OLD summary with only the newly overflowing turn.
    assert "SUMMARY-ONE" in llm.calls[-1][1] and "second question about it" in llm.calls[-1][1]
    assert "first question" not in llm.calls[-1][1]
    assert db.execute("SELECT summary_through FROM conversations").fetchone()[0] == 4


def test_failed_summary_changes_nothing_and_is_retried(chat, llm, monkeypatch, db):
    monkeypatch.setenv("MEMORY_WINDOW_TURNS", "1")
    client, cid = chat
    ask(client, cid, "first question")
    llm.stream_replies = [["q"], ANSWER, RuntimeError("quota")]
    ask(client, cid, "second question")
    assert db.execute("SELECT summary, summary_through FROM conversations").fetchone() == ("", None)

    llm.stream_replies = [["q"], ANSWER, ["CAUGHT-UP"]]
    ask(client, cid, "third question")
    summary_prompt = llm.calls[-1][1]
    assert "first question" in summary_prompt and "second question" in summary_prompt
    assert db.execute("SELECT summary_through FROM conversations").fetchone()[0] == 4


def test_empty_chat_says_so_and_spends_no_llm_call(make_client, llm):
    client = make_client(llm=llm)
    cid = client.post("/conversations", json={}).json()["id"]
    ask(client, cid, "first")
    events = ask(client, cid, "second")
    assert "no documents yet" in events[1][1]["text"]
    assert llm.calls == []


def test_render_clips_long_answers():
    out = render(Memory(summary="S", turns=[Turn("user", "q"), Turn("assistant", "a" * 5000)]))
    assert out.startswith("Summary of earlier conversation:\nS")
    assert len(out) < 1400 and out.endswith("[…]")
