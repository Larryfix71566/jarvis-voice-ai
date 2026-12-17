"""Read-only, payload-free inventory. Absence of a job is not proof of failure."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from jarvis.memory_admission import exchange_recorded


def inventory(path: Path, *, user_id: str, limit: int = 200) -> dict[str, int]:
    """Count recent pairs behind the cursor. Never infer or enqueue historical failures.

    Only complete pairs inside the bounded window count. An initial orphaned
    assistant row may belong to a user turn before the window.
    """
    if type(limit) is not int or not 1 <= limit <= 500 or not user_id:
        raise ValueError("a user and a window of 1 to 500 rows are required")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        cursor = conn.execute(
            "SELECT last_processed_conversation_id FROM memory_extraction_cursor WHERE id=1"
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT id,session_id,role,user_id FROM conversations WHERE id<=? "
            "ORDER BY id DESC LIMIT ?", (cursor, limit),
        ).fetchall()
        pending = {}
        recorded = untracked = 0
        for turn, session, role, owner in reversed(rows):
            if role == "user":
                pending[session] = (turn, owner)
            elif role == "assistant" and session in pending:
                first, original = pending.pop(session)
                if owner != user_id or original != owner:
                    continue
                if exchange_recorded(conn, user_id=owner, session_id=session,
                                     user_turn_id=first, assistant_turn_id=turn,
                                     policy_version="b1"):
                    recorded += 1
                else:
                    untracked += 1
        unanswered = conn.execute(
            "SELECT COUNT(*) FROM memory_extraction_pending p JOIN conversations c "
            "ON c.id=p.user_turn_id AND c.session_id=p.session_id "
            "WHERE c.user_id=? AND c.role='user'", (user_id,),
        ).fetchone()[0]
        return {"recorded_pairs": recorded, "untracked_pairs": untracked,
                "pending_user_turns": unanswered}
