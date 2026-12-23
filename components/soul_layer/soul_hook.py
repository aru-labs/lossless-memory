"""Read the selected persona and return a UserPromptSubmit hook response."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys


def additional_context(event, document):
    if not isinstance(event, dict) or event.get("agent_id") or event.get("agent_type"):
        return ""
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    try:
        persona = document.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        persona = ""
    return "\n".join(part for part in (f"[NOW] {now}", persona) if part)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--document", type=Path, default=Path(__file__).with_name("soul_layer.md"))
    args = parser.parse_args()
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        event = json.load(sys.stdin)
    except (ValueError, UnicodeError):
        event = {}
    try:
        context = additional_context(event, args.document)
    except Exception:
        context = ""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit", "additionalContext": context,
    }}, ensure_ascii=False))


if __name__ == "__main__":
    main()
