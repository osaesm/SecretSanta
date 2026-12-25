#!/usr/bin/env python3
"""Zero-dependency HTTP server for the Secret Santa web app."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import mimetypes
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import secret_santa

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_HISTORY_PATH = BASE_DIR / "history.json"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_BODY_BYTES = 2 * 1024 * 1024

logger = logging.getLogger("secret_santa.server")


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, indent=2).encode("utf-8")


def _validate_email(addr: str) -> bool:
    return bool(EMAIL_RE.match(addr.strip()))


def make_handler(history_path: Path = DEFAULT_HISTORY_PATH, static_dir: Path = STATIC_DIR):
    """Create a request handler class bound to the given history file and static directory."""

    resolved_static = static_dir.resolve()

    class SecretSantaHandler(BaseHTTPRequestHandler):
        server_version = "SecretSantaHTTP/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            logger.info("%s - %s", self.address_string(), format % args)

        def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
            body = _json_bytes(payload)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length_header = self.headers.get("Content-Length", "0")
            try:
                length = int(length_header)
            except ValueError as err:
                raise ValueError("Invalid Content-Length header.") from err
            if length < 0 or length > MAX_BODY_BYTES:
                raise ValueError("Request body is too large.")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError as err:
                raise ValueError("Request body must be valid JSON.") from err
            if not isinstance(data, dict):
                raise ValueError("Request JSON must be an object.")
            return data

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/history":
                self._handle_get_history()
                return
            self._serve_static(parsed.path)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/assign":
                self._handle_assign()
                return
            if parsed.path == "/api/history":
                self._handle_add_history()
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found."})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/history":
                self._handle_delete_history(parse_qs(parsed.query))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found."})

        def _handle_get_history(self) -> None:
            try:
                history = secret_santa.load_history_file(history_path)
            except (ValueError, json.JSONDecodeError) as err:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(err)})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "history": history})

        def _handle_add_history(self) -> None:
            try:
                payload = self._read_json_body()
                mapping = payload.get("mapping")
                if not isinstance(mapping, dict) or not mapping:
                    raise ValueError("Provide a non-empty 'mapping' object of giver -> recipient pairs.")
                cleaned_mapping: dict[str, str] = {}
                for k, v in mapping.items():
                    giver = str(k).strip()
                    recipient = str(v).strip()
                    if not giver or not recipient:
                        raise ValueError("Giver and recipient names cannot be blank.")
                    if giver.casefold() == recipient.casefold():
                        raise ValueError(f"Invalid previous match: {giver} cannot gift to themselves.")
                    cleaned_mapping[giver] = recipient
                year_raw = payload.get("year")
                year = int(year_raw) if year_raw not in (None, "") else dt.datetime.now().year - 1
                entry = {
                    "year": year,
                    "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "mapping": cleaned_mapping,
                    "source": "manual",
                }
                history = secret_santa.save_history_entry(history_path, entry)
            except (ValueError, TypeError) as err:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(err)})
                return
            self._send_json(HTTPStatus.CREATED, {"ok": True, "entry": entry, "history": history})

        def _handle_delete_history(self, query: dict[str, list[str]]) -> None:
            try:
                if "index" in query:
                    idx = int(query["index"][0])
                    history = secret_santa.load_history_file(history_path)
                    if idx < 0 or idx >= len(history):
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "History entry not found."})
                        return
                    history.pop(idx)
                    history_path.parent.mkdir(parents=True, exist_ok=True)
                    history_path.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")
                else:
                    if history_path.exists():
                        history_path.unlink()
                    history = []
            except (ValueError, TypeError) as err:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(err)})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "history": history})

        def _handle_assign(self) -> None:
            try:
                payload = self._read_json_body()
                participants = payload.get("participants")
                matrix = payload.get("matrix")
                dry_run = bool(payload.get("dry_run", True))
                use_saved_history = bool(payload.get("use_saved_history", True))
                save_to_history = bool(payload.get("save_to_history", False))
                extra_previous = payload.get("extra_previous_years") or []
                year_raw = payload.get("year")
                year = int(year_raw) if year_raw not in (None, "") else dt.datetime.now().year

                if not isinstance(participants, list):
                    raise ValueError("'participants' must be a list of { name, email } objects.")
                names: list[str] = []
                emails: dict[str, str] = {}
                for idx, item in enumerate(participants):
                    if not isinstance(item, dict):
                        raise ValueError(f"Participant #{idx + 1} must be an object.")
                    name = str(item.get("name", "")).strip()
                    email = str(item.get("email", "")).strip()
                    if not name:
                        raise ValueError(f"Participant #{idx + 1} is missing a name.")
                    if not email:
                        raise ValueError(f"Please enter an email address for {name}.")
                    if not _validate_email(email):
                        raise ValueError(f"Invalid email address for {name}: {email!r}.")
                    names.append(name)
                    emails[name] = email

                previous_years: list[Any] = []
                if use_saved_history:
                    previous_years.extend(secret_santa.load_history_file(history_path))
                if isinstance(extra_previous, list):
                    previous_years.extend(extra_previous)

                result = secret_santa.assign_secret_santas(
                    matrix,
                    names=names,
                    emails=emails,
                    previous_years=previous_years,
                )
                messages = secret_santa.build_email_messages(result["assignments"], year=year)
                delivery = secret_santa.deliver_emails(messages, dry_run=dry_run)

                saved_history = None
                if save_to_history:
                    saved_history = secret_santa.save_history_entry(
                        history_path,
                        {
                            "year": year,
                            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                            "mapping": result["mapping"],
                            "source": "draw",
                        },
                    )
            except secret_santa.NoValidAssignmentError as err:
                logger.warning("FLAGGED - IMPOSSIBLE: %s", err)
                self._send_json(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    {
                        "ok": False,
                        "flagged": True,
                        "code": err.code,
                        "error": str(err),
                        "details": err.details,
                    },
                )
                return
            except ValueError as err:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(err)})
                return
            except RuntimeError as err:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(err)})
                return

            response: dict[str, Any] = {
                "ok": True,
                "participant_count": result["participant_count"],
                "blocked_previous_edges": result["blocked_previous_edges"],
                "delivery": delivery,
                "year": year,
            }
            if dry_run:
                # Include cycle & assignments only in test mode so the organizer can verify the draw.
                response["cycle"] = result["cycle"]
                response["assignments"] = result["assignments"]
            if saved_history is not None:
                response["history"] = saved_history
            self._send_json(HTTPStatus.OK, response)

        def _serve_static(self, raw_path: str) -> None:
            rel = raw_path.lstrip("/")
            if not rel:
                rel = "index.html"
            target = (resolved_static / rel).resolve()
            if not target.is_relative_to(resolved_static) or not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "File not found."})
                return
            content_type, _ = mimetypes.guess_type(str(target))
            if not content_type:
                content_type = "application/octet-stream"
            if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
                content_type = f"{content_type}; charset=utf-8"
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

    return SecretSantaHandler


def run_server(host: str = "127.0.0.1", port: int = 8000, history_path: Path = DEFAULT_HISTORY_PATH) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    handler_cls = make_handler(history_path=history_path, static_dir=STATIC_DIR)
    httpd = ThreadingHTTPServer((host, port), handler_cls)
    logger.info("Secret Santa server running at http://%s:%d", host, port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logger.info("\nShutting down Secret Santa server.")
    finally:
        httpd.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Secret Santa web server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000).")
    parser.add_argument("--history", type=Path, default=DEFAULT_HISTORY_PATH, help="Path to previous-years history JSON file.")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port, history_path=args.history)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
