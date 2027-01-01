import sqlite3

import pytest

import dispatch


CLAIM = dict(action="claim", projects=["scratch"], agents=["codex"])


def create(db, n, **fields):
    payload = dict(action="create", id=f"{n:032x}", target="pc", agent="codex",
                   project="scratch", prompt="Current request", due=0, minutes=1)
    payload.update(fields)
    dispatch.request(db, payload, {"pc"})
    return payload


def finish(db, output="Answer"):
    job = dispatch.worker(db, "pc", CLAIM)["job"]
    dispatch.worker(db, "pc", dict(action="finish", id=job["id"], lease=job["lease"],
                                    status="done", output=output))
    return job


@pytest.mark.parametrize("mode,limit", [("ask", 3800), ("plan", 3600), ("task", 4000)])
def test_modes_and_limits(mode, limit):
    db = sqlite3.connect(":memory:")
    with pytest.raises(ValueError):
        create(db, 1, mode=mode, prompt="x" * (limit + 1))
    create(db, 1, mode=mode, prompt="x" * limit)
    job = dispatch.worker(db, "pc", CLAIM)["job"]
    assert job["mode"] == mode and job["thread"] == job["id"]
    assert job["prompt"] == dispatch.MODES[mode] + "x" * limit
    assert len(job["prompt"]) <= 4000


def test_replies_are_serial_and_retry_survives_newer_turns():
    db = sqlite3.connect(":memory:")
    first = create(db, 1, mode="ask", prompt="First question")
    reply = dict(thread=first["id"], after=first["id"], mode="plan")
    with pytest.raises(ValueError, match="active"):
        create(db, 2, **reply)
    finish(db, "First answer")
    second = create(db, 2, **reply)
    with pytest.raises(ValueError, match="route"):
        create(db, 3, **dict(reply, agent="gemini"))
    with pytest.raises(ValueError, match="newer"):
        create(db, 3, **reply)
    claimed = finish(db, "1. Build a thing\n2. Check it\n3.  \nOther prose")
    assert "First question" in claimed["prompt"] and "First answer" in claimed["prompt"]
    third = create(db, 3, thread=first["id"], after=second["id"])
    state = dispatch.request(db, second, {"pc"})
    assert len(state["jobs"]) == 3 and state["jobs"][0]["id"] == third["id"]
    assert state["jobs"][1]["suggestions"] == ["Build a thing", "Check it"]
    with pytest.raises(ValueError):
        dispatch.request(db, dict(second, mode="ask"), {"pc"})


def test_context_is_thread_isolated_and_bounded():
    db = sqlite3.connect(":memory:")
    unrelated = create(db, 1, prompt="Unrelated question")
    finish(db, "Unrelated answer")
    first = create(db, 2, prompt="Thread question")
    finish(db, "x" * 12000)
    create(db, 3, thread=first["id"], after=first["id"], prompt="Keep this intact")
    job = dispatch.worker(db, "pc", CLAIM)["job"]
    assert len(job["prompt"]) <= 4000 and "Keep this intact" in job["prompt"]
    assert "Thread question" in job["prompt"] and len(job["prompt"]) == 4000
    assert "Unrelated" not in job["prompt"] and unrelated["id"] != job["thread"]


def test_long_prompt_leaves_space_for_the_answer():
    db = sqlite3.connect(":memory:")
    first = create(db, 1, prompt="x" * 4000)
    finish(db, "Short reply")
    create(db, 2, mode="ask", thread=first["id"], after=first["id"])
    prompt = dispatch.worker(db, "pc", CLAIM)["job"]["prompt"]
    assert len(prompt) <= 4000 and "Short reply" in prompt


@pytest.mark.parametrize("legacy", [True, False])
def test_notes_turns_are_excluded_and_idempotent(monkeypatch, legacy):
    db = sqlite3.connect(":memory:")
    monkeypatch.setattr(dispatch.inventory, "context", lambda *args: "Note attachment")
    payload = dict(action="create", id="a" * 32, target="pc", agent="codex", project="scratch",
                   prompt="Attached request", due=0, minutes=1, notes=["note"], mode="ask")
    dispatch.request(db, payload, {"pc"}, inventory_root="unused")
    finish(db, "Note-derived response")
    reply = create(db, 2, thread=payload["id"], after=payload["id"])
    dispatch.request(db, payload, {"pc"}, inventory_root="unused")
    if legacy:
        db.execute("DELETE FROM dispatch_notes")
    job = dispatch.worker(db, "pc", CLAIM)["job"]
    assert job["id"] == reply["id"] and "Note" not in job["prompt"]
    assert "Attached request" not in job["prompt"]


def test_older_active_turn_remains_controllable():
    db = sqlite3.connect(":memory:")
    first = create(db, 1)
    for n in range(2, 53):
        turn = create(db, n)
        dispatch.request(db, dict(action="cancel", id=turn["id"]), {"pc"})
    state = dispatch.request(db, dict(action="list"), {"pc"})
    assert state["jobs"][0]["id"] == first["id"]


def test_legacy_jobs_are_replyable_and_reply_ids_required():
    db = sqlite3.connect(":memory:")
    first = create(db, 1)
    finish(db)
    db.execute("DELETE FROM dispatch_turns")
    db.commit()
    for fields in [dict(thread=first["id"]), dict(after=first["id"]), dict(mode="bad")]:
        with pytest.raises(ValueError):
            create(db, 2, **fields)
    create(db, 2, thread=first["id"], after=first["id"])
    assert "Answer" in dispatch.worker(db, "pc", CLAIM)["job"]["prompt"]


def test_selected_conversation_outlives_clock_changes_and_recent_window():
    db = sqlite3.connect(":memory:")
    first = create(db, 1)["id"]
    finish(db)
    second = create(db, 2, thread=first, after=first)["id"]
    finish(db)
    db.execute("UPDATE dispatch_jobs SET created=0 WHERE id=?", (second,))
    with pytest.raises(ValueError, match="newer"):
        create(db, 3, thread=first, after=first)
    for n in range(3, 54):
        job = create(db, n)
        dispatch.request(db, dict(action="cancel", id=job["id"]), {"pc"})
    selected = dict(action="list", thread=first)
    assert not dispatch.request(db, selected, {"pc"}, project="other")["jobs"]
    assert dispatch.request(db, selected, {"pc"})["jobs"][-1]["id"] == second
    turn = create(db, 54, thread=first, after=second)
    dispatch.request(db, dict(action="cancel", id=turn["id"]), {"pc"})
    visible = dispatch.request(db, selected, {"pc"})["jobs"]
    assert [job["id"] for job in visible if job["thread"] == first] == [turn["id"], second]
    assert not dispatch.request(db, selected, {"pc"}, project="other")["jobs"]
