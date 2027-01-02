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


def test_portrait_opt_in_revision_retry_and_history_isolation():
    db = sqlite3.connect(":memory:")
    library = {"revision": 3, "files": {"profile.md": "# Profile\nPersonal background fixture",
               "knowledge/writing.md": "# Writing\nVietnamese writing preference fixture",
               "knowledge/fleet.md": "# Fleet\nVehicle fixture"}}
    owner = dict(portrait_library=lambda: library)
    payload = dict(action="create", id="a" * 32, target="pc", agent="codex",
                   prompt="Viết thành bài blog theo giọng tao", due=0, minutes=1, portrait=3)
    state = dispatch.request(db, payload, {"pc"}, **owner)
    assert state["jobs"][0]["portrait"] == 3
    assert state["jobs"][0]["prompt"] == payload["prompt"]
    job = finish(db, "Personal background derived answer")
    assert "Personal background fixture" in job["prompt"]
    assert "Vietnamese writing preference fixture" in job["prompt"]
    assert "Vehicle fixture" not in job["prompt"] and len(job["prompt"]) <= 4000
    library["revision"] = 4
    dispatch.request(db, payload, {"pc"}, **owner)
    with pytest.raises(ValueError):
        dispatch.request(db, dict(payload, portrait=4), {"pc"}, **owner)
    for fields, scope in [(dict(id="b" * 32), {}),
                          (dict(id="b" * 32, target="hub", agent="claude"), owner),
                          (dict(id="b" * 32, portrait=True), owner),
                          (dict(id="b" * 32, portrait=0), owner),
                          (dict(id="b" * 32), owner),
                          (dict(id="b" * 32), dict(owner, project="scratch"))]:
        with pytest.raises(ValueError):
            dispatch.request(db, dict(payload, **fields), {"pc", "hub"}, **scope)
    create(db, 2, thread=payload["id"], after=payload["id"])
    plain = dispatch.worker(db, "pc", CLAIM)["job"]
    assert "Personal background" not in plain["prompt"]
    assert "portrait" not in dispatch.request(db, {"action": "list"}, {"pc"})["jobs"][0]
    assert dispatch.request(db, {"action": "list"}, {"pc"}, **owner)["jobs"][0]["portrait"] is None


def test_portrait_keeps_prompt_and_recent_dialogue_bounded():
    db = sqlite3.connect(":memory:")
    first = create(db, 1, prompt="Useful previous question")
    finish(db, "Useful previous answer")
    payload = dict(action="create", id="b" * 32, target="pc", agent="codex", prompt="Engineering request",
                   due=0, minutes=1, portrait=1, thread=first["id"], after=first["id"])
    library = lambda: {"revision": 1, "files": {"profile.md": "# Profile\n" + "p" * 3900,
                       "knowledge/engineering.md": "# Engineering\n" + "e" * 3900}}
    dispatch.request(db, payload, {"pc"}, portrait_library=library)
    job = dispatch.worker(db, "pc", CLAIM)["job"]
    assert len(job["prompt"]) <= 4000 and "Engineering request" in job["prompt"]
    assert "Useful previous answer" in job["prompt"]
    dispatch.worker(db, "pc", dict(action="finish", id=job["id"], lease=job["lease"],
                                    status="done", output="Portrait answer"))
    reply = dict(payload, id="c" * 32, after=job["id"], prompt="Continue engineering")
    dispatch.request(db, reply, {"pc"}, portrait_library=library)
    prompt = dispatch.worker(db, "pc", CLAIM)["job"]["prompt"]
    assert "Portrait answer" in prompt and "Engineering request" in prompt
    assert not dispatch.request(db, dict(action="list", thread=first["id"]), {"pc"}, project="scratch")["jobs"]


@pytest.mark.parametrize("mode,limit", [("ask", 3800), ("plan", 3600), ("write", 3500), ("task", 4000)])
def test_modes_and_limits(mode, limit):
    db = sqlite3.connect(":memory:")
    with pytest.raises(ValueError):
        create(db, 1, mode=mode, prompt="x" * (limit + 1))
    create(db, 1, mode=mode, prompt="x" * limit)
    job = dispatch.worker(db, "pc", CLAIM)["job"]
    assert job["mode"] == mode and job["thread"] == job["id"]
    assert job["prompt"] == dispatch.MODES[mode] + "x" * limit
    assert len(job["prompt"]) <= 4000


@pytest.mark.parametrize("prompt,note", [
    ("Viết thành bài blog theo giọng tao", "writing"),
    ("Review software architecture", "engineering"),
    ("Agent fleet orchestration", "fleet"),
    ("Help research paper", "research"),
    ("/write", "writing"),
])
def test_portrait_relevant_tail_and_category_priority(prompt, note):
    files = {"profile.md": "# Profile\n" + "General background\n" * 100 +
             "Writing engineering fleet research personal background tail",
             "knowledge/general.md": "# General\nThis request help theo thanh minh giup",
             "knowledge/" + note + ".md": "# Note\n" + "General text\n" * 100 +
             note + " relevant tail preference"}
    context = dispatch._portrait(files, prompt, "write" if prompt == "/write" else "task")
    assert len(context) <= 1100
    assert "personal background tail" in context and "relevant tail preference" in context
    assert "This request help" not in context


def test_write_mode_prefers_writing_note_and_instructions():
    files = {"profile.md": "# Profile\nBackground",
             "knowledge/writing.md": "# Writing\nPreferred voice",
             "knowledge/research.md": "# Research\n" + "research " * 100}
    context = dispatch._portrait(files, "Research this subject", "write")
    assert context.index("Preferred voice") < context.index("# Research")
    assert "# title" in dispatch.MODES["write"] and "personal details" in dispatch.MODES["write"]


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


def test_private_conversations_do_not_displace_visible_activity():
    db = sqlite3.connect(":memory:")
    public = create(db, 1)
    finish(db)
    for n in range(2, 53):
        payload = dict(public, id=f"{n:032x}", portrait=1)
        dispatch.request(db, payload, {"pc"}, portrait_library=lambda: {"revision": 1, "files": {"profile.md": "Background"}})
        dispatch.request(db, dict(action="cancel", id=payload["id"]), {"pc"})
    result = dispatch.request(db, dict(action="list", thread=payload["id"]), {"pc"}, project="scratch")
    assert [job["id"] for job in result["jobs"]] == [public["id"]]


def test_older_active_turn_remains_controllable():
    db = sqlite3.connect(":memory:")
    first = create(db, 1)
    for n in range(2, 53):
        turn = create(db, n)
        dispatch.request(db, dict(action="cancel", id=turn["id"]), {"pc"})
    state = dispatch.request(db, dict(action="list"), {"pc"})
    assert state["jobs"][0]["id"] == first["id"]


def test_selected_chat_keeps_task_and_answer_outside_recent_window():
    db = sqlite3.connect(":memory:")
    first = create(db, 1)["id"]
    finish(db, "Review this task")
    second = create(db, 2, mode="ask", thread=first, after=first)["id"]
    finish(db, "A newer answer")
    library = lambda: {"revision": 1, "files": {"profile.md": "Personal context"}}
    after = second
    for n in range(3, 55):
        payload = dict(action="create", id=f"{n:032x}", target="pc", agent="codex", prompt="Ask again",
                       due=0, minutes=1, mode="ask", thread=first, after=after, portrait=1)
        dispatch.request(db, payload, {"pc"}, portrait_library=library)
        after = payload["id"]
        if n == 3:
            finish(db, "Personalized answer")
            continue
        dispatch.request(db, dict(action="cancel", id=after), {"pc"})
    selected = dict(action="list", thread=first)
    result = dispatch.request(db, selected, {"pc"}, portrait_library=library)["jobs"]
    assert [job["id"] for job in result if job["status"] == "done"] == [f"{3:032x}", second, first]
    assert next(job for job in result if job["id"] == second)["portrait"] is None
    assert not dispatch.request(db, selected, {"pc"}, project="other")["jobs"]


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
