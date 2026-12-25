# Secret Santa

A lightweight web app and standalone Python script for assigning Secret Santas as a **monocyclic directed graph** (a single cycle visiting every participant once), with gifting exclusions and previous-year repeat protection.

## Requirements

- Python 3.10+ (uses only the Python standard library — no external packages required)

## Run the Web App

```bash
python3 server.py
```

Open `http://127.0.0.1:8000` in your browser.

- **Left column**: Enter participant names one at a time and press **Enter** or click **Add Name**.
- **Right column**: Names are inserted alphabetically with an email input and an **X** button to remove each row.
- **Matrix**: An `(N+1) × (N+1)` table underneath lists gift givers as rows and gift recipients as columns (both alphabetical). The identity diagonal is locked as a red **✕**; click any other cell to toggle between **✓** (allowed) and **✕** (excluded).
- **Previous years** *(optional)*: Expand **Previous Years’ Matches** to view/clear saved draws or paste prior pairings like `Alice -> Bob`.
- **Test mode**: Enabled by default so emails are logged to the server console and displayed in the page instead of sending real emails.

## Run the Assignment Script Directly (CLI)

The solver works standalone with an `N × N` JSON matrix (`True`/`False` or `1`/`0`):

```bash
python3 secret_santa.py input.json --seed 42
```

Example `input.json`:

```json
{
  "names": ["Alex", "Devon", "Maya"],
  "emails": {
    "Alex": "alex@example.com",
    "Devon": "devon@example.com",
    "Maya": "maya@example.com"
  },
  "matrix": [
    [0, 1, 1],
    [1, 0, 1],
    [1, 1, 0]
  ],
  "previous_years": [
    { "Alex": "Devon", "Devon": "Maya", "Maya": "Alex" }
  ]
}
```

Useful flags:

- `--stdin`: Read JSON input from stdin instead of a file
- `--history history.json`: Load saved previous-year matches to avoid repeating
- `--save-history`: Save the new draw to `--history` on success
- `--send`: Send real emails via SMTP instead of logging them (requires `SMTP_HOST` and `SMTP_FROM`, plus optional `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_USE_TLS`)

Exit codes: `0` on success, `2` if no valid monocyclic assignment exists (flagged), `1` on invalid input or SMTP errors.

## Run Tests

```bash
python3 -m unittest -v test_secret_santa.py
```
