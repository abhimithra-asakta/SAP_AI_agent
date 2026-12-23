"""Chat with the sales agent in the terminal (no server needed).

    python scripts/chat.py                       # interactive; type 'exit' to quit
    python scripts/chat.py "Top 5 customers last FY"   # one question
    python scripts/chat.py --sql ...             # also print the SQL used
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    sys.stdout.reconfigure(encoding="utf-8")     # show ₹ in Windows cmd
except Exception:
    pass

from agent.graph import ask  # noqa: E402


def show(result, with_sql):
    print("\n" + (result["answer"] or ""))
    if with_sql and result.get("sql"):
        print("\nSQL:\n" + result["sql"])
    for i, s in enumerate(result.get("suggestions") or [], 1):
        print(f"  [{i}] {s}")
    print()


def main():
    args = sys.argv[1:]
    with_sql = "--sql" in args
    args = [a for a in args if a != "--sql"]
    session = str(uuid.uuid4())
    if args:
        show(ask(" ".join(args), session_id=session), with_sql)
        return
    print("Sales assistant. Ask a question; a number picks a suggestion; 'exit' quits.\n")
    suggestions = []
    while True:
        try:
            q = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in ("exit", "quit"):
            break
        if q.isdigit() and 0 < int(q) <= len(suggestions):
            q = suggestions[int(q) - 1]
            print(f"You: {q}")
        if not q:
            continue
        print("...working")
        r = ask(q, session_id=session)
        suggestions = r.get("suggestions") or []
        show(r, with_sql)


if __name__ == "__main__":
    main()
