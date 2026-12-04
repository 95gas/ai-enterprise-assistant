import re


def normalize_chat_name(candidate: str | None, user_query: str) -> str:
    """Normalize a generated title or derive a concise fallback from the query."""
    fallback = re.sub(
        r"\s+", " ", user_query.splitlines()[0] if user_query else ""
    ).strip()
    if not fallback:
        fallback = "New conversation"
    fallback = re.split(r"(?<=[.!?])\s+", fallback, maxsplit=1)[0].strip()
    fallback = " ".join(fallback.split()[:8]).rstrip(" ,;:-.!?")
    if len(fallback) > 64:
        fallback = fallback[:64].rsplit(" ", 1)[0].rstrip(" ,;:-") or fallback[:64]
    fallback = fallback or "New conversation"

    lines = [
        line.strip(" \t\r\n\"'`*#:-")
        for line in (candidate or "").strip().splitlines()
        if line.strip()
    ]
    for line in lines:
        title = re.sub(
            r"^(?:here(?:'s| is) )?(?:(?:the|a) )?(?:concise )?(?:conversation|chat)?\s*(?:title|name)\s*:\s*",
            "",
            line,
            flags=re.IGNORECASE,
        )
        title = re.sub(r"\s+", " ", title).strip()
        is_label = re.fullmatch(
            r"(?:creating\s+(?:a\s+)?)?(?:concise\s+)?(?:(?:conversation|chat)\s+)?(?:title|name)(?:\s+generation)?(?:\s+request)?",
            title,
            flags=re.IGNORECASE,
        )
        if title and not is_label:
            if len(title.split()) > 8:
                return fallback
            return title.rstrip(" .,:;!?-") or fallback
    return fallback
