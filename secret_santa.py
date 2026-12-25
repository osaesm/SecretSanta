#!/usr/bin/env python3
"""Secret Santa monocyclic assignment solver and email dispatcher.

Input:
  An N x N matrix where participant i (1..N) corresponds to row/column i-1.
  matrix[x][y] is True / 1 if person x may gift to person y, and False / 0 otherwise.
  Optionally accepts previous years' assignments so matches are not repeated.

Output:
  Finds a single directed cycle (Hamiltonian cycle) A -> B -> C -> ... -> A
  covering every participant exactly once. Emails each giver their assigned
  recipient, or logs the emails when running in test mode (dry_run=True).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import random
import re
import smtplib
import ssl
import sys
import unicodedata
from collections import deque
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Sequence

logger = logging.getLogger("secret_santa")


class NoValidAssignmentError(Exception):
    """Raised when no valid monocyclic Secret Santa assignment exists."""

    def __init__(self, message: str, code: str = "impossible", details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def validate_matrix(matrix: Sequence[Sequence[Any]]) -> list[list[bool]]:
    """Validate and normalize an N x N matrix of bool / 0 / 1 values."""
    if not isinstance(matrix, (list, tuple)):
        raise ValueError("Matrix must be a list of rows.")
    n = len(matrix)
    normalized: list[list[bool]] = []
    for i, row in enumerate(matrix):
        if not isinstance(row, (list, tuple)) or len(row) != n:
            raise ValueError(f"Matrix must be square (N x N). Row {i + 1} has length {len(row) if isinstance(row, (list, tuple)) else 'invalid'}, expected {n}.")
        norm_row: list[bool] = []
        for j, val in enumerate(row):
            if isinstance(val, bool):
                allowed = val
            elif isinstance(val, int) and val in (0, 1):
                allowed = bool(val)
            else:
                raise ValueError(f"Invalid value at row {i + 1}, column {j + 1}: {val!r}. Expected True/False or 1/0.")
            if i == j and allowed:
                raise ValueError(f"Identity diagonal entry ({i + 1}, {j + 1}) must be False/0 (a participant cannot be their own Secret Santa).")
            norm_row.append(allowed)
        normalized.append(norm_row)
    return normalized


def _canonical_name(raw: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(raw)).strip())


def normalize_names(n: int, names: Sequence[str] | None) -> list[str]:
    """Return N unique participant names (defaults to '1'..'N' if omitted)."""
    if names is None:
        return [str(i + 1) for i in range(n)]
    if len(names) != n:
        raise ValueError(f"Expected {n} participant names to match the {n} x {n} matrix, got {len(names)}.")
    cleaned: list[str] = []
    seen_lower: set[str] = set()
    for i, raw in enumerate(names):
        name = _canonical_name(raw)
        if not name:
            raise ValueError(f"Participant name at position {i + 1} cannot be blank.")
        key = name.casefold()
        if key in seen_lower:
            raise ValueError(f"Duplicate participant name detected: {name!r}.")
        seen_lower.add(key)
        cleaned.append(name)
    return cleaned


def apply_previous_years(
    matrix: list[list[bool]],
    names: Sequence[str],
    previous_years: Sequence[Any] | None,
) -> tuple[list[list[bool]], list[tuple[str, str]]]:
    """Return a copy of matrix with previous years' (giver -> recipient) edges disallowed.

    Supports entries formatted as:
      - dict mapping giver_name -> recipient_name
      - dict containing an "assignments" dict or list of {"giver": ..., "recipient": ...}
      - list of [giver, recipient] pairs (by name or 1-based participant index)
    """
    working = [row[:] for row in matrix]
    if not previous_years:
        return working, []

    name_to_idx = {name.casefold(): i for i, name in enumerate(names)}
    removed_edges: list[tuple[str, str]] = []
    seen_edges: set[tuple[int, int]] = set()

    def block_pair(giver_ref: Any, recipient_ref: Any) -> None:
        g_idx = _resolve_participant(giver_ref, name_to_idx, len(names))
        r_idx = _resolve_participant(recipient_ref, name_to_idx, len(names))
        if g_idx is None or r_idx is None or g_idx == r_idx:
            return
        if working[g_idx][r_idx]:
            working[g_idx][r_idx] = False
        if (g_idx, r_idx) not in seen_edges:
            seen_edges.add((g_idx, r_idx))
            removed_edges.append((names[g_idx], names[r_idx]))

    for entry in previous_years:
        if isinstance(entry, dict):
            if "assignments" in entry:
                inner = entry["assignments"]
                if isinstance(inner, dict):
                    for g, r in inner.items():
                        block_pair(g, r)
                elif isinstance(inner, list):
                    for item in inner:
                        if isinstance(item, dict) and "giver" in item and "recipient" in item:
                            block_pair(item["giver"], item["recipient"])
                        elif isinstance(item, (list, tuple)) and len(item) == 2:
                            block_pair(item[0], item[1])
            elif "mapping" in entry and isinstance(entry["mapping"], dict):
                for g, r in entry["mapping"].items():
                    block_pair(g, r)
            elif "giver" in entry and "recipient" in entry:
                block_pair(entry["giver"], entry["recipient"])
            else:
                for g, r in entry.items():
                    block_pair(g, r)
        elif isinstance(entry, (list, tuple)):
            if len(entry) == 2 and not isinstance(entry[0], (list, tuple, dict)):
                block_pair(entry[0], entry[1])
            else:
                for item in entry:
                    if isinstance(item, (list, tuple)) and len(item) == 2:
                        block_pair(item[0], item[1])
                    elif isinstance(item, dict) and "giver" in item and "recipient" in item:
                        block_pair(item["giver"], item["recipient"])

    return working, removed_edges


def _resolve_participant(ref: Any, name_to_idx: dict[str, int], n: int) -> int | None:
    if isinstance(ref, bool):
        return None
    if isinstance(ref, int):
        if 1 <= ref <= n:
            return ref - 1
        return None
    if isinstance(ref, str):
        return name_to_idx.get(_canonical_name(ref).casefold())
    return None


def _bfs_reachable(start: int, adj: list[list[int]], allowed_mask: list[bool]) -> int:
    """Count how many allowed nodes (excluding start) are reachable from start."""
    seen = [False] * len(adj)
    queue = deque([start])
    count = 0
    while queue:
        node = queue.popleft()
        for nxt in adj[node]:
            if allowed_mask[nxt] and not seen[nxt]:
                seen[nxt] = True
                count += 1
                queue.append(nxt)
    return count


def _check_preconditions(
    matrix: list[list[bool]],
    names: Sequence[str],
    *,
    label: str = "current rules",
) -> tuple[list[list[int]], list[list[int]]]:
    n = len(matrix)
    if n < 2:
        raise NoValidAssignmentError(
            "At least 2 participants are required to form a Secret Santa cycle.",
            code="too_few_participants",
        )

    adj = [[j for j in range(n) if i != j and matrix[i][j]] for i in range(n)]
    rev_adj = [[i for i in range(n) if i != j and matrix[i][j]] for j in range(n)]

    no_outgoing = [names[i] for i in range(n) if not adj[i]]
    if no_outgoing:
        joined = ", ".join(no_outgoing)
        raise NoValidAssignmentError(
            f"No valid Secret Santa assignment under {label}: {joined} cannot gift to anyone.",
            code="no_outgoing_edge",
            details={"participants": no_outgoing},
        )

    no_incoming = [names[j] for j in range(n) if not rev_adj[j]]
    if no_incoming:
        joined = ", ".join(no_incoming)
        raise NoValidAssignmentError(
            f"No valid Secret Santa assignment under {label}: {joined} cannot receive a gift from anyone.",
            code="no_incoming_edge",
            details={"participants": no_incoming},
        )

    all_other = [i != 0 for i in range(n)]
    fwd_count = _bfs_reachable(0, adj, all_other)
    bwd_count = _bfs_reachable(0, rev_adj, all_other)
    if fwd_count < n - 1 or bwd_count < n - 1:
        raise NoValidAssignmentError(
            f"No valid Secret Santa assignment under {label}: everyone cannot fit into a single gift exchange circle.",
            code="not_strongly_connected",
        )

    return adj, rev_adj


def find_monocyclic_assignment(
    matrix: Sequence[Sequence[Any]],
    *,
    names: Sequence[str] | None = None,
    rng: random.Random | None = None,
    max_steps: int = 500_000,
    label: str = "current rules",
) -> list[int]:
    """Find a Hamiltonian directed cycle in the validated N x N preference matrix.

    Returns a list `next_of` where `next_of[x] = y` means person x gifts to person y.
    Raises NoValidAssignmentError if no monocyclic assignment exists.
    """
    norm_matrix = validate_matrix(matrix)
    n = len(norm_matrix)
    norm_names = normalize_names(n, names)
    adj, rev_adj = _check_preconditions(norm_matrix, norm_names, label=label)

    if rng is None:
        rng = random.SystemRandom()

    adj_sets = [set(neighbors) for neighbors in adj]
    # Anchor the cycle at the most constrained giver to eliminate rotational symmetry.
    start = min(range(n), key=lambda u: len(adj[u]))
    visited = [False] * n
    visited[start] = True
    next_of = [-1] * n
    steps = 0
    limit_hit = False

    def remaining_can_close(curr: int, remaining: int) -> bool:
        if remaining == 0:
            return start in adj_sets[curr]
        unvisited = [not visited[i] for i in range(n)]
        # Every unvisited node must be reachable from curr using only unvisited nodes.
        if _bfs_reachable(curr, adj, unvisited) < remaining:
            return False
        # Start must be reachable from every unvisited node using only unvisited nodes.
        if _bfs_reachable(start, rev_adj, unvisited) < remaining:
            return False
        return True

    def backtrack(curr: int, visited_count: int) -> bool:
        nonlocal steps, limit_hit
        steps += 1
        if steps > max_steps:
            limit_hit = True
            return False

        remaining = n - visited_count
        if remaining == 0:
            if start in adj_sets[curr]:
                next_of[curr] = start
                return True
            return False

        candidates = [v for v in adj[curr] if not visited[v]]
        if not candidates:
            return False

        if n > 14:
            # Prefer tighter unvisited nodes with random tie-breaking for larger sparse graphs.
            scored = []
            for v in candidates:
                deg = sum(1 for w in adj[v] if not visited[w])
                scored.append((deg, rng.random(), v))
            scored.sort()
            candidates = [item[2] for item in scored]
        else:
            rng.shuffle(candidates)

        next_remaining = remaining - 1
        for nxt in candidates:
            visited[nxt] = True
            if remaining_can_close(nxt, next_remaining):
                next_of[curr] = nxt
                if backtrack(nxt, visited_count + 1):
                    return True
                next_of[curr] = -1
            visited[nxt] = False
            if limit_hit:
                return False
        return False

    if not backtrack(start, 1):
        if limit_hit:
            raise NoValidAssignmentError(
                f"Could not find a valid Secret Santa assignment under {label} within the search limit.",
                code="search_limit_exceeded",
            )
        raise NoValidAssignmentError(
            f"No valid Secret Santa assignment exists under {label}. Remove one or more exclusions and try again.",
            code="no_hamiltonian_cycle",
        )

    _verify_monocyclic(next_of, norm_matrix)
    return next_of


def _verify_monocyclic(next_of: Sequence[int], matrix: Sequence[Sequence[bool]]) -> None:
    """Assert that next_of is a single directed cycle of length N using only allowed edges."""
    n = len(next_of)
    seen: set[int] = set()
    curr = 0
    for _ in range(n):
        if curr in seen:
            raise RuntimeError("Internal error: produced cycle is not monocyclic.")
        seen.add(curr)
        nxt = next_of[curr]
        if nxt < 0 or nxt >= n or not matrix[curr][nxt]:
            raise RuntimeError("Internal error: produced assignment violates matrix constraints.")
        curr = nxt
    if curr != 0 or len(seen) != n:
        raise RuntimeError("Internal error: produced graph does not visit all participants in one cycle.")


def assign_secret_santas(
    matrix: Sequence[Sequence[Any]],
    *,
    names: Sequence[str] | None = None,
    emails: dict[str, str] | Sequence[str] | None = None,
    previous_years: Sequence[Any] | None = None,
    rng: random.Random | None = None,
    max_steps: int = 500_000,
) -> dict[str, Any]:
    """Solve Secret Santa with optional previous-year exclusions and return detailed results."""
    norm_matrix = validate_matrix(matrix)
    n = len(norm_matrix)
    norm_names = normalize_names(n, names)

    email_lookup: dict[str, str] = {}
    if isinstance(emails, dict):
        for k, v in emails.items():
            email_lookup[_canonical_name(k).casefold()] = str(v).strip()
    elif isinstance(emails, (list, tuple)):
        if len(emails) != n:
            raise ValueError(f"Expected {n} email addresses, got {len(emails)}.")
        for i, addr in enumerate(emails):
            email_lookup[norm_names[i].casefold()] = str(addr).strip()

    working_matrix, removed_edges = apply_previous_years(norm_matrix, norm_names, previous_years)
    label = "the current matrix and previous-year exclusions" if removed_edges else "the current matrix"

    try:
        next_of = find_monocyclic_assignment(
            working_matrix,
            names=norm_names,
            rng=rng,
            max_steps=max_steps,
            label=label,
        )
    except NoValidAssignmentError as err:
        if removed_edges:
            # Helpful diagnostic: check if the problem *is* solvable without previous years.
            try:
                find_monocyclic_assignment(norm_matrix, names=norm_names, rng=rng, max_steps=max_steps)
                err = NoValidAssignmentError(
                    "No valid Secret Santa assignment is possible without repeating a match from previous years. "
                    "It is possible with the current preferences alone, so previous-year exclusions caused the conflict.",
                    code="previous_years_conflict",
                    details={"blocked_edges": [{"giver": g, "recipient": r} for g, r in removed_edges]},
                )
            except NoValidAssignmentError:
                pass
        raise err

    assignments = []
    mapping: dict[str, str] = {}
    for i in range(n):
        j = next_of[i]
        giver = norm_names[i]
        recipient = norm_names[j]
        mapping[giver] = recipient
        assignments.append(
            {
                "giver_index": i + 1,
                "giver": giver,
                "giver_email": email_lookup.get(giver.casefold(), ""),
                "recipient_index": j + 1,
                "recipient": recipient,
            }
        )

    cycle: list[str] = []
    curr = 0
    for _ in range(n):
        cycle.append(norm_names[curr])
        curr = next_of[curr]
    cycle.append(norm_names[0])

    return {
        "participant_count": n,
        "assignments": assignments,
        "mapping": mapping,
        "cycle": cycle,
        "blocked_previous_edges": [{"giver": g, "recipient": r} for g, r in removed_edges],
    }


def build_email_messages(
    assignments: Sequence[dict[str, Any]],
    *,
    year: int | None = None,
) -> list[dict[str, str]]:
    """Build individualized email payloads for each giver."""
    display_year = year or dt.datetime.now().year
    messages: list[dict[str, str]] = []
    for item in assignments:
        giver = item["giver"]
        recipient = item["recipient"]
        to_addr = item.get("giver_email", "")
        subject = f"Your {display_year} Secret Santa Assignment"
        body = (
            f"Hi {giver},\n\n"
            f"You are the Secret Santa for: {recipient}!\n\n"
            f"Happy gifting!"
        )
        messages.append(
            {
                "to": to_addr,
                "giver": giver,
                "recipient": recipient,
                "subject": subject,
                "body": body,
            }
        )
    return messages


def deliver_emails(
    messages: Sequence[dict[str, str]],
    *,
    dry_run: bool = True,
    smtp_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Log email payloads in test mode, or send them via SMTP when dry_run=False."""
    if dry_run:
        logger.info("=== Secret Santa Email Output (Test Mode — No Emails Sent) ===")
        for msg in messages:
            to_display = msg["to"] or "(no email provided)"
            logger.info(
                "TO: %s <%s> | SUBJECT: %s | BODY: %s",
                msg["giver"],
                to_display,
                msg["subject"],
                msg["body"].replace("\n", " "),
            )
        logger.info("=== End Email Output (%d messages logged) ===", len(messages))
        return {
            "mode": "logged",
            "sent_count": 0,
            "logged_count": len(messages),
            "messages": list(messages),
        }

    cfg = smtp_config or {}
    host = cfg.get("host") or os.environ.get("SMTP_HOST", "")
    port = int(cfg.get("port") or os.environ.get("SMTP_PORT", "587"))
    username = cfg.get("username") or os.environ.get("SMTP_USER", "")
    password = cfg.get("password") or os.environ.get("SMTP_PASSWORD", "")
    sender = cfg.get("from_addr") or os.environ.get("SMTP_FROM", username)
    use_tls = str(cfg.get("use_tls", os.environ.get("SMTP_USE_TLS", "true"))).lower() not in ("0", "false", "no")

    if not host or not sender:
        raise RuntimeError(
            "SMTP is not configured. Set SMTP_HOST and SMTP_FROM (plus SMTP_PORT, SMTP_USER, SMTP_PASSWORD as needed), "
            "or run in test mode to log emails instead."
        )

    missing_emails = [m["giver"] for m in messages if not m["to"]]
    if missing_emails:
        raise ValueError(f"Cannot send emails; missing email address for: {', '.join(missing_emails)}.")

    context = ssl.create_default_context()
    with smtplib.SMTP(host, port, timeout=30) as server:
        if use_tls:
            server.starttls(context=context)
        if username and password:
            server.login(username, password)
        for msg in messages:
            email_obj = EmailMessage()
            email_obj["From"] = sender
            email_obj["To"] = msg["to"]
            email_obj["Subject"] = msg["subject"]
            email_obj.set_content(msg["body"])
            server.send_message(email_obj)

    return {
        "mode": "sent",
        "sent_count": len(messages),
        "logged_count": 0,
        "messages": [],
    }


def load_history_file(path: Path) -> list[dict[str, Any]]:
    """Load saved previous-year draws from a JSON file."""
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return raw
    raise ValueError(f"History file {path} must contain a JSON list.")


def save_history_entry(path: Path, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Append a new draw entry to the history JSON file and return the updated list."""
    history = load_history_file(path)
    history.append(entry)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")
    return history


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Assign Secret Santas as a single directed cycle (Hamiltonian cycle) without repeating previous years."
    )
    parser.add_argument("input_file", nargs="?", help="Path to JSON input containing 'matrix' (and optional 'names', 'emails', 'previous_years').")
    parser.add_argument("--stdin", action="store_true", help="Read JSON input from stdin instead of a file.")
    parser.add_argument("--history", type=Path, help="Optional JSON file of previous years' assignments to avoid repeating.")
    parser.add_argument("--save-history", action="store_true", help="Append the resulting draw to --history if successful.")
    parser.add_argument("--send", action="store_true", help="Actually send emails via SMTP instead of logging them (test mode is default).")
    parser.add_argument("--year", type=int, help="Year label to include in emails and history entries.")
    parser.add_argument("--seed", type=int, help="Optional random seed for reproducible testing.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = _parse_args(argv)

    if args.stdin:
        payload = json.load(sys.stdin)
    elif args.input_file:
        payload = json.loads(Path(args.input_file).read_text(encoding="utf-8"))
    else:
        print("Error: provide an input JSON file path or --stdin.", file=sys.stderr)
        return 1

    if isinstance(payload, list):
        payload = {"matrix": payload}

    matrix = payload.get("matrix")
    names = payload.get("names")
    emails = payload.get("emails")
    previous_years = list(payload.get("previous_years") or [])

    if args.history:
        previous_years.extend(load_history_file(args.history))

    rng = random.Random(args.seed) if args.seed is not None else None
    year = args.year or dt.datetime.now().year

    try:
        result = assign_secret_santas(
            matrix,
            names=names,
            emails=emails,
            previous_years=previous_years,
            rng=rng,
        )
        messages = build_email_messages(result["assignments"], year=year)
        delivery = deliver_emails(messages, dry_run=not args.send)
    except NoValidAssignmentError as err:
        logger.error("FLAGGED - IMPOSSIBLE: %s", err)
        return 2
    except (ValueError, RuntimeError) as err:
        logger.error("ERROR: %s", err)
        return 1

    if args.save_history and args.history:
        save_history_entry(
            args.history,
            {
                "year": year,
                "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "mapping": result["mapping"],
            },
        )
        logger.info("Saved %d assignments to history file: %s", result["participant_count"], args.history)

    logger.info("Cycle: %s", " -> ".join(result["cycle"]))
    logger.info("Delivery mode: %s", delivery["mode"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
