#!/usr/bin/env python3
"""Files a reader's letter: reads the issue that triggered .github/workflows/letters.yml and adds it
to data/letters.json as plain, escaped text. scripts/build.py prints the latest five in README.md.

To take a letter down, delete it from data/letters.json and run the "Daily edition" workflow.
"""
import datetime as dt
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LETTERS = ROOT / "data" / "letters.json"
MAX_CHARS = 280


def plain(text: str) -> str:
    """Reduce untrusted issue text to one line of inert text: no HTML, links, images or Markdown."""
    text = re.sub(r"<[^>]*>", " ", text)              # HTML tags and comments
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # Markdown links and images keep their label only
    text = re.sub(r"https?://\S+", "", text)            # bare URLs
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > MAX_CHARS:
        text = text[: MAX_CHARS - 1].rsplit(" ", 1)[0] + "…"
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_{}\[\]()#+\-!|~@])", r"\\\1", text)


def main() -> None:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    issue = event["issue"]
    title = re.sub(r"^\s*letter\s*:?\s*", "", issue["title"], flags=re.I)
    body = (issue.get("body") or "").replace("Dear editor,", "").strip()
    text = plain(body or title)
    if len(text) < 3:
        print("Empty letter, not printed.")
        return
    letters = json.loads(LETTERS.read_text(encoding="utf-8")) if LETTERS.exists() else []
    if any(l["issue"] == issue["number"] for l in letters):
        return
    when = dt.datetime.fromisoformat(issue["created_at"].replace("Z", "+00:00"))
    letters.append(dict(issue=issue["number"], login=issue["user"]["login"], text=text,
                        date=f"{when.day} {when:%b %Y}"))
    LETTERS.write_text(json.dumps(letters[-50:], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Filed letter #{issue['number']} from @{issue['user']['login']}.")


if __name__ == "__main__":
    main()
