"""SessionStart hook: tells Claude to write full PDF paths, so the mod draws its buttons under them.

Until 0.24.0 this text was a `prompt.compose` section in register.tsx. In Claude Code's mod chain a built-in
mod (cc-plugin-sec-default) runs before ours on prompt.compose and sends the event past it, so the section
never reached the model. A SessionStart hook is not part of that chain: Claude Code adds its
additionalContext at every start, resume, /clear and compaction.
"""
import json
import sys

TEXT = (
    "When you mention a PDF file to the user, write its full absolute path "
    "(for example I:\\Shared drives\\...\\file.pdf), one per line, not just the file name: "
    "the pdf-sign mod shows Preview / Open / Sign buttons under every full PDF path. "
    "This applies to lists of PDFs too."
)


def main() -> None:
    try:
        sys.stdin.read()  # the hook input; nothing in it changes the text
    except Exception:
        pass
    out = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": TEXT}}
    sys.stdout.write(json.dumps(out, ensure_ascii=True))


if __name__ == "__main__":
    main()
