"""gmail_sniper — safe, scriptable Gmail inbox cleanup via the Gmail API.

Design rules (mirror the interactive workflow):
- Destructive actions go to Trash (recoverable 30 days), never permanent delete.
- `trash` is dry-run by default; it only executes with explicit --yes.
- Senders are reported with read/unread split so you never blindly nuke unread mail.
"""

__all__ = ["auth", "client"]
