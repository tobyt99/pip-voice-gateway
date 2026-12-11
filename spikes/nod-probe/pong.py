"""Phase 0 throwaway probe: send one harmless text turn to Nod and capture the SSE stream.

Runs on the Nod host with the system python3 (stdlib only). Reads NOD_TOKEN and NOD_HOST
from the environment; never prints them. Writes a JSON report to stdout.

Records for every SSE line: milliseconds since the POST was sent (monotonic clock), the
event type, and for events belonging to our turn the payload (text is "pong"). Events
for other turns are reduced to type + timestamp so no other conversation content is kept.
"""

import http.client
import json
import os
import sys
import threading
import time
import uuid

TOKEN = os.environ["NOD_TOKEN"]
HOST = os.environ["NOD_HOST"]
TEXT = "Reply with just the word pong"
TIMEOUT_S = 120

hdr = {"Authorization": f"Bearer {TOKEN}", "Host": HOST}
events = []
t_post = None
turn_id = None
done = threading.Event()


def conn():
    return http.client.HTTPConnection("127.0.0.1", 4310, timeout=TIMEOUT_S)


def get_json(path):
    c = conn()
    c.request("GET", path, headers=hdr)
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"null")


def reader():
    c = conn()
    c.request("GET", "/api/events", headers={**hdr, "Accept": "text/event-stream"})
    r = c.getresponse()
    events.append({"ms": None, "note": f"sse status {r.status} {r.getheader('content-type')}"})
    while not done.is_set():
        line = r.fp.readline()
        if not line:
            break
        now = time.monotonic()
        line = line.decode().rstrip("\n")
        if not line:
            continue
        ms = None if t_post is None else round((now - t_post) * 1000, 1)
        if line.startswith(":"):
            events.append({"ms": ms, "comment": line})
            continue
        if not line.startswith("data:"):
            events.append({"ms": ms, "other": line[:80]})
            continue
        ev = json.loads(line[5:])
        rec = {"ms": ms, "type": ev.get("type")}
        if ev.get("type") == "delta":
            if ev.get("turnId") == turn_id:
                rec.update({k: ev.get(k) for k in ("turnId", "streamId", "text", "done")})
            else:
                rec["other_turn"] = True
        elif ev.get("type") == "trace":
            rec["ours"] = ev.get("turnId") == turn_id
        events.append(rec)


def main():
    global t_post, turn_id
    st, state = get_json("/api/state")
    thread_id = state.get("threadId")
    busy = [t["id"] for t in state.get("turns", []) if t.get("status") in ("queued", "running")]
    if busy:
        print(json.dumps({"aborted": "a turn is already queued or running", "count": len(busy)}))
        return

    threading.Thread(target=reader, daemon=True).start()
    time.sleep(1.0)  # let the SSE connection open and deliver its initial refresh

    client_message_id = str(uuid.uuid4())
    body = json.dumps({"text": TEXT, "clientMessageId": client_message_id, "threadId": thread_id})
    c = conn()
    t_post = time.monotonic()
    c.request("POST", "/api/messages", body=body,
              headers={**hdr, "Content-Type": "application/json"})
    r = c.getresponse()
    post_ms = round((time.monotonic() - t_post) * 1000, 1)
    resp = json.loads(r.read())
    turn_id = resp.get("turnId")

    status = None
    deadline = time.monotonic() + TIMEOUT_S
    polls = []
    while time.monotonic() < deadline:
        time.sleep(0.25)
        _, s = get_json("/api/state")
        t = next((t for t in s.get("turns", []) if t["id"] == turn_id), None)
        status = t and t["status"]
        if not polls or polls[-1]["status"] != status:
            polls.append({"ms": round((time.monotonic() - t_post) * 1000, 1), "status": status})
        if status in ("succeeded", "failed", "cancelled", "waiting"):
            break
    time.sleep(0.5)
    done.set()

    reply = [
        {k: m.get(k) for k in ("id", "role", "text", "turnId", "streamId", "createdAt", "replyToMessageId")}
        for m in s.get("messages", [])
        if m.get("turnId") == turn_id or m.get("id") == client_message_id
    ]
    print(json.dumps({
        "sent_text": TEXT,
        "client_message_id": client_message_id,
        "post_status": r.status,
        "post_ms": post_ms,
        "post_response_keys": sorted(resp.keys()),
        "turn_id": turn_id,
        "message_id_equals_client_id": resp.get("messageId") == client_message_id,
        "thread_id_matches_state": resp.get("threadId") == thread_id,
        "status_polls": polls,
        "turn_record": t,
        "messages": reply,
        "sse": events,
    }, indent=1))


if __name__ == "__main__":
    sys.exit(main())
