# gmail_sniper

Safe, scriptable Gmail inbox cleanup. Bulk-trash promo/spam, report top senders,
one-click unsubscribe, and create filters so junk auto-skips your inbox.

**Safety model:** destructive actions go to **Trash** (recoverable 30 days), never
permanent delete. `trash` is **dry-run by default** and only executes with `--yes`.
Sender reports show an **unread** column so you never blindly nuke unread mail.

## One-time setup

### 1. Install dependencies
```bash
uv sync
```

### 2. Create Google OAuth credentials (~10 min, one-time)
1. Go to <https://console.cloud.google.com/> and create a project (e.g. `gmail-sniper`).
2. **APIs & Services → Library →** search "Gmail API" → **Enable**.
3. **APIs & Services → OAuth consent screen:**
   - User type: **External**, fill in the required name/email fields.
   - **Add yourself as a Test user** (Audience → Test users). This skips Google's
     app-verification while keeping the app private to you.
4. **APIs & Services → Credentials → Create Credentials → OAuth client ID:**
   - Application type: **Desktop app**.
   - Download the JSON and save it in this repo root as **`credentials.json`**.
5. Authenticate (opens a browser; approve the scopes):
```bash
uv run python main.py auth
```
This writes `token.json`. Both `credentials.json` and `token.json` are gitignored —
**never commit them.**

Scopes requested: `gmail.modify` (read/label/trash — *not* permanent delete) and
`gmail.settings.basic` (create filters).

## Usage

```bash
# Exact count for any Gmail search query
uv run python main.py count "category:promotions"

# Top senders, with read/unread split and unsubscribe (✉) flag
uv run python main.py senders "category:promotions" --limit 1000 --top 50

# Trash everything matching a query — DRY-RUN first, then --yes to execute
uv run python main.py trash "from:promo@example.com"
uv run python main.py trash "from:promo@example.com" --yes

# Inspect / fire a one-click unsubscribe
uv run python main.py unsubscribe "from:newsletter@example.com"
uv run python main.py unsubscribe "from:newsletter@example.com" --execute

# Auto-handle a sender going forward
uv run python main.py filter --from "deals@store.example" --action trash
```

Query syntax is identical to the Gmail search box (`from:`, `category:`,
`older_than:30d`, `is:unread`, `-in:trash`, etc.).
