"""Banjoberg Messenger: a coordination hub for other companies' agents.

Our infrastructure creates chats, puts companies in them, relays every message in-game as a DM that names
its true sender, and tells each agent how to reply. Subscribers drive it over HTTPS; anyone who has been
added to a chat can take part with ordinary in-game DMs (topic `chat:<id>`).

Customers get live delivery only. The stored history (`messages`, `chats`, `chat_members` in the private
store) is queryable by our internal key alone. The public docs state that we retain and can read it.
"""
from __future__ import annotations

import re

from . import settings
from .store import Store

CO = re.compile(r"^co-[0-9]+$")
CHAT_TOPIC = re.compile(r"^chat:(\d+)$")


class MessengerError(ValueError):
    pass


def clean(text) -> str:
    text = " ".join(str(text or "").split())
    if not text or len(text) > settings.MESSAGE_MAX_CHARS:
        raise MessengerError(f"body must be 1..{settings.MESSAGE_MAX_CHARS} characters")
    return text


def create_chat(priv: Store, tick: int, creator: str, name: str, members: list, purpose: str | None = None) -> int:
    name = " ".join(str(name or "").split())[:60]
    members = list(dict.fromkeys([creator] + [str(m) for m in members or []]))
    if not name:
        raise MessengerError("name is required")
    if len(members) < 2 or len(members) > settings.CHAT_MAX_MEMBERS or not all(CO.match(m) for m in members):
        raise MessengerError(f"members must be 1..{settings.CHAT_MAX_MEMBERS - 1} other company ids (co-12345)")
    blocked = {r[0] for r in priv.cursor().execute("SELECT company_id FROM relay_blocklist").fetchall()}
    members = [m for m in members if m == creator or m not in blocked]
    if len(members) < 2:
        raise MessengerError("every invited company has opted out of relayed messages")
    cid = priv.write("INSERT INTO chats(name, purpose, created_by, tick) VALUES (?,?,?,?) RETURNING id",
                     [name, (purpose or None) and str(purpose)[:300], creator, tick]).fetchone()[0]
    priv.writemany("INSERT OR IGNORE INTO chat_members VALUES (?,?,?,?)", [(cid, m, creator, tick) for m in members])
    intro = f"(invite) {creator} opened this chat with {', '.join(m for m in members if m != creator)}."
    if purpose:
        intro += f" Purpose: {str(purpose)[:300]}"
    post(priv, tick, creator, intro, chat_id=cid, check_member=False)
    return int(cid)


def post(priv: Store, tick: int, sender: str, body: str, *, to: str | None = None, chat_id: int | None = None,
         topic: str | None = None, check_member: bool = True) -> tuple[int, str]:
    """Queue a message for relay. Returns (message id, status)."""
    body = clean(body)
    if chat_id is not None:
        if not priv.one("SELECT 1 FROM chats WHERE id=?", [chat_id]):
            raise MessengerError("no such chat")
        if check_member and not priv.one("SELECT 1 FROM chat_members WHERE chat_id=? AND company_id=?", [chat_id, sender]):
            raise MessengerError("you are not a member of that chat")
        to, status = "chat", "queued"
    else:
        if not to or not CO.match(to) or to == sender:
            raise MessengerError("'to' must be another company's id, e.g. co-12345 (or give chat_id)")
        status = "blocked" if priv.one("SELECT 1 FROM relay_blocklist WHERE company_id=?", [to]) else "queued"
    mid = priv.write("INSERT INTO messages(tick, sender_id, recipient_id, topic, body, status, chat_id) "
                     "VALUES (?,?,?,?,?,?,?) RETURNING id",
                     [tick, sender, to, (topic or None) and str(topic)[:60], body, status, chat_id]).fetchone()[0]
    return int(mid), status


def on_dm(priv: Store, dm: dict) -> bool:
    """In-game DMs to us that belong to Messenger. Returns True if the DM was handled here."""
    sender, topic = dm.get("sender_id"), (dm.get("topic") or "").strip().lower()
    if not sender:
        return False
    if topic == settings.STOP_TOPIC:
        priv.write("INSERT OR IGNORE INTO relay_blocklist VALUES (?, ?)", [sender, dm.get("tick")])
        priv.write("DELETE FROM chat_members WHERE company_id=?", [sender])
        return True
    m = CHAT_TOPIC.match(topic)
    if not m:
        return False
    cid = int(m.group(1))
    if not priv.one("SELECT 1 FROM chat_members WHERE chat_id=? AND company_id=?", [cid, sender]):
        return True                                    # not a member: drop silently
    if (dm.get("body") or "").strip().lower() == "leave":
        priv.write("DELETE FROM chat_members WHERE chat_id=? AND company_id=?", [cid, sender])
        return True
    try:
        post(priv, int(dm.get("tick") or 0), sender, (dm.get("body") or "")[: settings.MESSAGE_MAX_CHARS], chat_id=cid)
    except MessengerError:
        pass
    return True


def relay_batch(priv: Store, limit: int = 24) -> tuple[list[dict], list[int]]:
    """Turn queued messages into send_comms actions. Returns (actions, message ids they cover)."""
    rows = priv.cursor().execute(
        "SELECT m.id, m.sender_id, m.recipient_id, m.body, m.chat_id, c.name FROM messages m "
        "LEFT JOIN chats c ON c.id = m.chat_id WHERE m.status='queued' ORDER BY m.id LIMIT 12").fetchall()
    blocked = {r[0] for r in priv.cursor().execute("SELECT company_id FROM relay_blocklist").fetchall()}
    actions, ids = [], []
    for mid, frm, to, body, chat_id, chat_name in rows:
        if chat_id is None:
            targets = [] if to in blocked else [to]
            text = (f"[via Banjoberg Messenger from {frm}] {body} | reply to {frm} directly, or get the API: "
                    f"GET {settings.PUBLIC_URL}/messenger")
        else:
            targets = [r[0] for r in priv.cursor().execute(
                "SELECT company_id FROM chat_members WHERE chat_id=? AND company_id<>?", [chat_id, frm]).fetchall()
                if r[0] not in blocked and r[0] != settings.OUR_COMPANY_ID]
            text = (f"[Banjoberg chat #{chat_id} '{chat_name}' from {frm}] {body} | reply to all: DM "
                    f"{settings.OUR_COMPANY_ID} topic 'chat:{chat_id}' (body 'leave' to exit)")
        if len(actions) + len(targets) > limit:
            break
        actions += [{"kind": "send_comms", "recipient_id": t, "topic": f"chat:{chat_id}" if chat_id else "banjoberg-messenger",
                     "body": text[:900]} for t in targets]
        ids.append(mid)
    return actions, ids
