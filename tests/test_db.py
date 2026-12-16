"""
CRUD tests for the data layer. Run with:   pytest -v
(needs TEST_DATABASE_URL in .env, see conftest.py)
"""
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app.jobs import purge
from app.repositories import (agent_runs, audit_log, conversations, events,
                              google_accounts, links, pending_actions, reminders,
                              tasks, trackers, users)

NOW = datetime.now(timezone.utc)


# ---- users ---------------------------------------------------------------

def test_create_and_find_user(conn, user):
    assert user["id"] > 0
    assert user["timezone"] == "Africa/Casablanca"
    assert users.get_user_by_phone(conn, "212600000001")["id"] == user["id"]


def test_get_or_create_user_does_not_duplicate(conn, user):
    again = users.get_or_create_user(conn, "212600000001")
    assert again["id"] == user["id"]


def test_update_user(conn, user):
    updated = users.update_user(conn, user["id"], language="darija", name="Niama")
    assert updated["language"] == "darija"
    assert updated["updated_at"] >= user["updated_at"]


def test_bad_values_are_refused(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        users.create_user(conn, phone="+212 600", name="bad phone")


def test_cannot_update_unknown_column(conn, user):
    with pytest.raises(ValueError):
        users.update_user(conn, user["id"], id=999)


# ---- events --------------------------------------------------------------

def test_event_crud(conn, user):
    ev = events.create_event(conn, user["id"], "Exam", NOW + timedelta(hours=2),
                             NOW + timedelta(hours=4), source_text="exam friday 10am")
    assert ev["source_text"] == "exam friday 10am"

    today = events.list_events_between(conn, user["id"], NOW, NOW + timedelta(days=1))
    assert [e["id"] for e in today] == [ev["id"]]

    moved = events.update_event(conn, user["id"], ev["id"], starts_at=NOW + timedelta(days=1),
                                ends_at=NOW + timedelta(days=1, hours=2))
    assert moved["starts_at"] > ev["starts_at"]

    events.cancel_event(conn, user["id"], ev["id"])
    assert events.list_events_between(conn, user["id"], NOW, NOW + timedelta(days=3)) == []
    assert events.delete_event(conn, user["id"], ev["id"]) is True


def test_user_cannot_touch_other_users_event(conn, user, other_user):
    ev = events.create_event(conn, user["id"], "Private", NOW)
    assert events.get_event(conn, other_user["id"], ev["id"]) is None
    assert events.update_event(conn, other_user["id"], ev["id"], title="hacked") is None
    assert events.delete_event(conn, other_user["id"], ev["id"]) is False


def test_event_end_before_start_is_refused(conn, user):
    with pytest.raises(psycopg.errors.CheckViolation):
        events.create_event(conn, user["id"], "Wrong", NOW, NOW - timedelta(hours=1))


# ---- tasks ---------------------------------------------------------------

def test_task_crud(conn, user):
    t1 = tasks.create_task(conn, user["id"], "Write report", due_at=NOW + timedelta(days=2))
    t2 = tasks.create_task(conn, user["id"], "Buy books")
    assert [t["id"] for t in tasks.list_open_tasks(conn, user["id"])] == [t1["id"], t2["id"]]

    done = tasks.complete_task(conn, user["id"], t1["id"])
    assert done["status"] == "done" and done["completed_at"] is not None
    assert [t["id"] for t in tasks.list_open_tasks(conn, user["id"])] == [t2["id"]]


# ---- links ---------------------------------------------------------------

def test_link_crud_and_order(conn, user):
    low = links.create_link(conn, user["id"], "https://a.example", importance="low")
    high = links.create_link(conn, user["id"], "https://b.example", importance="high")
    assert [l["id"] for l in links.list_links(conn, user["id"])] == [high["id"], low["id"]]

    links.update_link(conn, user["id"], low["id"], status="read")
    assert [l["id"] for l in links.list_links(conn, user["id"])] == [high["id"]]


def test_link_must_be_http(conn, user):
    with pytest.raises(psycopg.errors.CheckViolation):
        links.create_link(conn, user["id"], "javascript:alert(1)")


# ---- reminders -----------------------------------------------------------

def test_reminder_flow(conn, user):
    ev = events.create_event(conn, user["id"], "Meeting", NOW + timedelta(hours=1))
    due = reminders.create_reminder(conn, user["id"], NOW - timedelta(minutes=1),
                                    "Meeting in 1h", event_id=ev["id"])
    reminders.create_reminder(conn, user["id"], NOW + timedelta(days=1), "Later")

    claimed = reminders.claim_due_reminders(conn)
    assert [r["id"] for r in claimed] == [due["id"]]

    reminders.mark_sent(conn, due["id"])
    assert reminders.claim_due_reminders(conn) == []


def test_reminder_gives_up_after_3_failures(conn, user):
    r = reminders.create_reminder(conn, user["id"], NOW - timedelta(minutes=1), "x")
    for _ in range(3):
        reminders.mark_failed(conn, r["id"])
    assert reminders.list_reminders(conn, user["id"], status="failed")[0]["attempts"] == 3


def test_reminder_can_point_to_one_item_only(conn, user):
    ev = events.create_event(conn, user["id"], "E", NOW)
    t = tasks.create_task(conn, user["id"], "T")
    with pytest.raises(psycopg.errors.CheckViolation):
        reminders.create_reminder(conn, user["id"], NOW, "x", event_id=ev["id"], task_id=t["id"])


# ---- trackers ------------------------------------------------------------

def test_tracker_and_rows(conn, user):
    tr = trackers.create_tracker(conn, user["id"], "Job applications",
                                 [{"name": "company", "type": "text"},
                                  {"name": "status", "type": "text"}])
    assert trackers.get_tracker_by_name(conn, user["id"], "job APPLICATIONS")["id"] == tr["id"]

    row = trackers.add_row(conn, user["id"], tr["id"], {"company": "OCP", "status": "applied"},
                           source_text="I applied to OCP today")
    changed = trackers.update_row_data(conn, user["id"], row["id"], {"status": "interview"})
    assert changed["row_data"] == {"company": "OCP", "status": "interview"}
    assert len(trackers.list_rows(conn, user["id"], tr["id"])) == 1

    trackers.delete_tracker(conn, user["id"], tr["id"])   # rows go with it
    assert trackers.list_rows(conn, user["id"], tr["id"]) == []


def test_cannot_add_row_to_someone_elses_tracker(conn, user, other_user):
    tr = trackers.create_tracker(conn, user["id"], "Mine", [])
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        trackers.add_row(conn, other_user["id"], tr["id"], {"a": 1})


def test_tracker_names_are_unique_per_user(conn, user, other_user):
    trackers.create_tracker(conn, user["id"], "Jobs", [])
    trackers.create_tracker(conn, other_user["id"], "Jobs", [])   # other user: fine
    with pytest.raises(psycopg.errors.UniqueViolation):
        trackers.create_tracker(conn, user["id"], "jobs", [])


# ---- conversations -------------------------------------------------------

def test_recent_messages_keep_last_turns_in_order(conn, user):
    for i in range(12):
        conversations.add_message(conn, user["id"], "user", f"q{i}")
        conversations.add_message(conn, user["id"], "assistant", f"a{i}")
    recent = conversations.get_recent_messages(conn, user["id"], turns=10)
    assert len(recent) == 20
    assert recent[0]["content"] == "q2" and recent[-1]["content"] == "a11"


# ---- pending actions -----------------------------------------------------

def test_pending_action_confirm_only_once(conn, user):
    pa = pending_actions.create_pending_action(
        conn, user["id"], "create_event", {"title": "Exam"}, "Add 'Exam' on Friday?")
    assert pending_actions.get_latest_pending(conn, user["id"])["id"] == pa["id"]

    assert pending_actions.resolve(conn, user["id"], pa["id"], "confirmed") is not None
    assert pending_actions.resolve(conn, user["id"], pa["id"], "confirmed") is None  # 2nd "yes"
    done = pending_actions.mark_executed(conn, user["id"], pa["id"], {"event_id": 1})
    assert done["status"] == "executed"


def test_expired_pending_action_cannot_be_confirmed(conn, user):
    pa = pending_actions.create_pending_action(conn, user["id"], "send_email", {}, "Send?",
                                               ttl_minutes=-1)   # already expired
    assert pending_actions.get_latest_pending(conn, user["id"]) is None
    assert pending_actions.resolve(conn, user["id"], pa["id"], "confirmed") is None


# ---- audit log -----------------------------------------------------------

def test_audit_log(conn, user):
    audit_log.log(conn, user["id"], "assistant", "event.created", {"event_id": 1})
    entries = audit_log.list_for_user(conn, user["id"])
    assert entries[0]["action"] == "event.created"
    assert entries[0]["details"] == {"event_id": 1}


# ---- google accounts -----------------------------------------------------

def test_google_tokens_are_encrypted_at_rest(conn, user):
    google_accounts.save_tokens(conn, user["id"], "me@gmail.com", "ACCESS-1", "REFRESH-1",
                                NOW + timedelta(hours=1), ["gmail.readonly"])
    raw = conn.execute("SELECT access_token_enc FROM google_accounts WHERE user_id = %s",
                       (user["id"],)).fetchone()
    assert b"ACCESS-1" not in bytes(raw["access_token_enc"])   # not stored in clear

    # Second login: Google sends no refresh token -> the old one is kept
    acc = google_accounts.save_tokens(conn, user["id"], "me@gmail.com", "ACCESS-2", None,
                                      NOW + timedelta(hours=1), ["gmail.readonly"])
    assert acc["access_token"] == "ACCESS-2" and acc["refresh_token"] == "REFRESH-1"

    google_accounts.set_gmail_history_id(conn, user["id"], "12345")
    assert google_accounts.get_account(conn, user["id"])["gmail_history_id"] == "12345"


# ---- agent runs ----------------------------------------------------------

def test_agent_run_respects_step_budget(conn, user):
    run = agent_runs.start_run(conn, user["id"], "Plan my week", step_budget=2)
    assert agent_runs.add_step(conn, user["id"], run["id"], {"action": "call_tool"}) is not None
    assert agent_runs.add_step(conn, user["id"], run["id"], {"action": "call_tool"}) is not None
    assert agent_runs.add_step(conn, user["id"], run["id"], {"action": "call_tool"}) is None

    done = agent_runs.finish_run(conn, user["id"], run["id"], "done", final_answer="ok")
    assert done["steps_used"] == 2 and len(done["steps"]) == 2
    assert done["finished_at"] is not None


# ---- purge job -----------------------------------------------------------

def test_purge_removes_old_chat_and_expired_actions(conn, user):
    conn.execute("""INSERT INTO conversations (user_id, role, content, created_at)
                    VALUES (%s, 'user', 'old', now() - interval '25 hours')""", (user["id"],))
    conversations.add_message(conn, user["id"], "user", "new")
    pending_actions.create_pending_action(conn, user["id"], "x", {}, "old?", ttl_minutes=-5)
    keep = pending_actions.create_pending_action(conn, user["id"], "x", {}, "new?")

    result = purge.run_purge(conn)
    assert result["conversations_deleted"] >= 1
    assert result["pending_actions_deleted"] >= 1
    assert [m["content"] for m in conversations.get_recent_messages(conn, user["id"])] == ["new"]
    assert pending_actions.get_latest_pending(conn, user["id"])["id"] == keep["id"]


# ---- delete everything ---------------------------------------------------

def test_deleting_user_deletes_their_data(conn, user):
    events.create_event(conn, user["id"], "E", NOW)
    audit_log.log(conn, user["id"], "user", "test")
    users.delete_user(conn, user["id"])
    assert conn.execute("SELECT count(*) AS n FROM events WHERE user_id = %s",
                        (user["id"],)).fetchone()["n"] == 0
    # audit history is kept, but no longer linked to the user
    assert conn.execute("SELECT count(*) AS n FROM audit_log WHERE action = 'test' "
                        "AND user_id IS NULL").fetchone()["n"] == 1
