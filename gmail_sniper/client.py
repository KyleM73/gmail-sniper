"""High-level Gmail helpers built on the raw API service.

Everything here is query-driven: you pass a Gmail search query (the same syntax
as the Gmail search box) and operate on the matching messages.
"""
from __future__ import annotations

import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from email.utils import parseaddr

# Headers we pull for triage. List-Unsubscribe(-Post) drive the unsubscribe flow.
TRIAGE_HEADERS = ("From", "Subject", "List-Unsubscribe", "List-Unsubscribe-Post")


def list_message_ids(service, query: str, *, max_results: int | None = None) -> list[str]:
    """Return ALL message IDs matching `query` (exact — paginates fully)."""
    ids: list[str] = []
    page_token = None
    while True:
        resp = (
            service.users()
            .messages()
            .list(userId="me", q=query, pageToken=page_token, maxResults=500)
            .execute()
        )
        ids.extend(m["id"] for m in resp.get("messages", []))
        page_token = resp.get("nextPageToken")
        if not page_token or (max_results and len(ids) >= max_results):
            break
    return ids[:max_results] if max_results else ids


def count(service, query: str) -> int:
    return len(list_message_ids(service, query))


def _header(msg: dict, name: str) -> str | None:
    for h in msg.get("payload", {}).get("headers", []):
        if h["name"].lower() == name.lower():
            return h["value"]
    return None


def fetch_metadata(service, ids: list[str], headers=TRIAGE_HEADERS) -> dict[str, dict]:
    """Batch-fetch message metadata (headers + labelIds). 100 per HTTP round-trip."""
    out: dict[str, dict] = {}

    def cb(request_id, response, exception):
        if exception is None:
            out[request_id] = response

    for i in range(0, len(ids), 100):
        batch = service.new_batch_http_request(callback=cb)
        for mid in ids[i : i + 100]:
            batch.add(
                service.users().messages().get(
                    userId="me", id=mid, format="metadata", metadataHeaders=list(headers)
                ),
                request_id=mid,
            )
        batch.execute()
    return out


@dataclass
class SenderStat:
    address: str
    total: int = 0
    unread: int = 0
    has_unsubscribe: bool = False
    sample_subject: str = ""


def sender_histogram(service, query: str, *, limit: int | None = None) -> tuple[list[SenderStat], int]:
    """Group matching messages by sender. Returns (stats sorted desc, total scanned)."""
    ids = list_message_ids(service, query, max_results=limit)
    metas = fetch_metadata(service, ids)
    stats: dict[str, SenderStat] = {}
    for msg in metas.values():
        frm = _header(msg, "From") or "(unknown)"
        _, addr = parseaddr(frm)
        addr = (addr or frm).lower()
        s = stats.setdefault(addr, SenderStat(address=addr))
        s.total += 1
        if "UNREAD" in msg.get("labelIds", []):
            s.unread += 1
        if _header(msg, "List-Unsubscribe"):
            s.has_unsubscribe = True
        if not s.sample_subject:
            s.sample_subject = _header(msg, "Subject") or ""
    ranked = sorted(stats.values(), key=lambda s: s.total, reverse=True)
    return ranked, len(ids)


def trash_ids(service, ids: list[str], *, progress=None, chunk: int = 1000) -> tuple[int, list]:
    """Move messages to Trash (recoverable 30 days).

    Uses batchModify (adds the TRASH label, which removes INBOX and starts the
    30-day auto-purge clock) — up to 1000 ids per single request. This avoids the
    per-user *concurrent request* limit that the per-message trash endpoint trips.
    """
    done = 0
    errors: list = []
    for i in range(0, len(ids), chunk):
        batch_ids = ids[i : i + chunk]
        try:
            service.users().messages().batchModify(
                userId="me", body={"ids": batch_ids, "addLabelIds": ["TRASH"]}
            ).execute()
            done += len(batch_ids)
        except Exception as e:  # noqa: BLE001 — record and continue
            errors.append((batch_ids[0], e))
        if progress:
            progress(done, len(ids))
    return done, errors


def get_unsubscribe(service, query: str) -> dict | None:
    """Pull the unsubscribe info from the most recent message matching `query`."""
    ids = list_message_ids(service, query, max_results=1)
    if not ids:
        return None
    msg = next(iter(fetch_metadata(service, ids).values()))
    raw = _header(msg, "List-Unsubscribe")
    if not raw:
        return None
    https = [p.strip("<> ") for p in raw.split(",") if "http" in p]
    mailto = [p.strip("<> ") for p in raw.split(",") if "mailto:" in p]
    one_click = (_header(msg, "List-Unsubscribe-Post") or "").lower().find("one-click") >= 0
    return {
        "from": _header(msg, "From"),
        "https": https[0] if https else None,
        "mailto": mailto[0] if mailto else None,
        "one_click": one_click,
    }


def one_click_unsubscribe(url: str) -> int:
    """Fire an RFC 8058 one-click unsubscribe POST. Returns HTTP status."""
    data = b"List-Unsubscribe=One-Click"
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status


def list_labels(service) -> list[dict]:
    return service.users().labels().list(userId="me").execute().get("labels", [])


def ensure_label(service, name: str) -> str:
    """Return the id of label `name`, creating it (visible) if it doesn't exist."""
    for lbl in list_labels(service):
        if lbl["name"] == name:
            return lbl["id"]
    created = (
        service.users()
        .labels()
        .create(
            userId="me",
            body={
                "name": name,
                "labelListVisibility": "labelShow",
                "messageListVisibility": "show",
            },
        )
        .execute()
    )
    return created["id"]


def create_filter(
    service,
    *,
    from_addr: str | None = None,
    query: str | None = None,
    negated_query: str | None = None,
    add_labels: list[str] | None = None,
    remove_labels: list[str] | None = None,
) -> dict:
    """Create a Gmail filter on incoming mail.

    Criterion: at least one of `from_addr` / `query` / `negated_query`.
    Action: `add_labels` and/or `remove_labels` (e.g. add a folder label,
    remove 'INBOX' to skip the inbox, remove 'UNREAD' to mark read).
    """
    criteria: dict = {}
    if from_addr:
        criteria["from"] = from_addr
    if query:
        criteria["query"] = query
    if negated_query:
        criteria["negatedQuery"] = negated_query
    if not criteria:
        raise ValueError("need at least one of from_addr / query / negated_query")
    action: dict = {}
    if add_labels:
        action["addLabelIds"] = list(add_labels)
    if remove_labels:
        action["removeLabelIds"] = list(remove_labels)
    if not action:
        raise ValueError("need add_labels and/or remove_labels")
    body = {"criteria": criteria, "action": action}
    return service.users().settings().filters().create(userId="me", body=body).execute()


def modify_query(
    service,
    query: str,
    *,
    add_labels: list[str] | None = None,
    remove_labels: list[str] | None = None,
    progress=None,
) -> tuple[int, int, list]:
    """Backfill: apply label/inbox/read changes to ALL existing mail matching query.

    Returns (modified, matched, errors). Batched 1000 ids per request.
    """
    ids = list_message_ids(service, query)
    body: dict = {}
    if add_labels:
        body["addLabelIds"] = list(add_labels)
    if remove_labels:
        body["removeLabelIds"] = list(remove_labels)
    done = 0
    errors: list = []
    for i in range(0, len(ids), 1000):
        chunk = ids[i : i + 1000]
        try:
            service.users().messages().batchModify(
                userId="me", body={"ids": chunk, **body}
            ).execute()
            done += len(chunk)
        except Exception as e:  # noqa: BLE001
            errors.append((chunk[0], e))
        if progress:
            progress(done, len(ids))
    return done, len(ids), errors
