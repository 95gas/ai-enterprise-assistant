"""Send one message to the chat API and print its raw JSON response.

Example:
    $env:CHAT_API_EMAIL = "user@example.com"
    $env:CHAT_API_PASSWORD = "..."
    py server\scripts\send_chat_message.py --message "hello"

Alternatively, set CHAT_API_COOKIE to an existing Flask session cookie.
"""

import argparse
import getpass
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any


DEFAULT_BASE_URL = "http://localhost:8080"
REQUEST_TIMEOUT_SECONDS = 180


def decode_body(body: bytes) -> Any:
    """Decode JSON responses, preserving non-JSON bodies for diagnosis."""
    text = body.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}


def post_json(
    opener: urllib.request.OpenerDirector,
    url: str,
    payload: dict[str, Any],
) -> tuple[int, Any]:
    """POST JSON and return the HTTP status and decoded response body."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=UTF-8"},
        method="POST",
    )
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.status, decode_body(response.read())
    except urllib.error.HTTPError as error:
        return error.code, decode_body(error.read())


def build_opener(cookie: str | None) -> urllib.request.OpenerDirector:
    """Create an opener that retains the Flask login cookie."""
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )
    if cookie:
        opener.addheaders.append(("Cookie", cookie))
    return opener


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Send a message directly to the local chat API."
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("CHAT_API_URL", DEFAULT_BASE_URL),
        help="Flask server URL (default: %(default)s)",
    )
    parser.add_argument(
        "--message",
        required=True,
        help="Message text to send",
    )
    parser.add_argument(
        "--chat-id",
        help="Existing chat ID; a new chat is created if omitted",
    )
    parser.add_argument(
        "--language",
        choices=("en", "it", "zh"),
        default="en",
        help="Response language (default: %(default)s)",
    )
    parser.add_argument(
        "--no-internal-knowledge",
        action="store_true",
        help="Disable internal document search",
    )
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    cookie = os.getenv("CHAT_API_COOKIE")
    opener = build_opener(cookie)

    if not cookie:
        email = os.getenv("CHAT_API_EMAIL")
        if not email:
            parser.error("Set CHAT_API_COOKIE or CHAT_API_EMAIL to authenticate.")
        password = os.getenv("CHAT_API_PASSWORD") or getpass.getpass(
            "Chat API password: "
        )
        status, login_response = post_json(
            opener,
            f"{base_url}/login",
            {"email": email, "password": password},
        )
        if status != 200:
            print(
                json.dumps(
                    {"stage": "login", "http_status": status, "response": login_response},
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 1

    chat_id = args.chat_id
    if not chat_id:
        status, chat_response = post_json(
            opener,
            f"{base_url}/general/v0/chats",
            {"chat_name": "Direct API test"},
        )
        chat_id = chat_response.get("id") if isinstance(chat_response, dict) else None
        if status != 200 or not isinstance(chat_id, str):
            print(
                json.dumps(
                    {
                        "stage": "create_chat",
                        "http_status": status,
                        "response": chat_response,
                    },
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 1

    status, response = post_json(
        opener,
        f"{base_url}/general/v0/chats/{chat_id}/invoke",
        {
            "invoke": "chat",
            "selected_language": args.language,
            "user_question": args.message,
            "internal_knowledge": not args.no_internal_knowledge,
            "checkpoint": None,
            "assistant_answer": None,
            "chat_name": "Direct API test",
            "socket_id": None,
            "workspace_files": {},
            "uploaded_files": [],
            "approval_id": None,
        },
    )
    complete_response = (
        status == 200
        and isinstance(response, dict)
        and isinstance(response.get("answer"), str)
        and bool(response["answer"].strip())
    )
    print(
        json.dumps(
            {
                "http_status": status,
                "chat_id": chat_id,
                "complete_response": complete_response,
                "response": response,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0 if complete_response else 1


if __name__ == "__main__":
    raise SystemExit(main())
