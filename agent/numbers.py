"""All arithmetic for answers happens here, in Python, so the model only copies numbers.

Indian money style: Rs 1,731.37 Cr / Rs 4.52 lakh / Rs 12,345; Indian digit grouping (1,23,45,678).
"""
from decimal import Decimal

MONEY_HINTS = ("revenue", "value", "price", "amount", "net", "gross", "tax", "billing", "sales")
NON_MONEY_HINTS = ("units", "mva", "kva", "count", "lines", "customers", "documents", "rank", "pct",
                   "share", "qty", "quantity", "year", "period", "id", "number")


def group_indian(n: int) -> str:
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if n < 0 else "") + s


def inr(value) -> str:
    v = float(value)
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 1e7:
        return f"{sign}₹{a / 1e7:,.2f} Cr"          # crore amounts are written 1,731.37 Cr
    if a >= 1e5:
        return f"{sign}₹{a / 1e5:.2f} lakh"
    return f"{sign}₹{group_indian(round(a))}"


def plain_number(value) -> str:
    v = float(value)
    if v == int(v):
        return group_indian(int(v))
    return f"{v:,.2f}"


def is_money(column: str) -> bool:
    c = column.lower()
    if any(h in c for h in NON_MONEY_HINTS):
        return False
    return any(h in c for h in MONEY_HINTS)


def format_cell(column: str, value):
    if value is None:
        return "-"
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        if column.lower().endswith("pct") or "share" in column.lower():
            return f"{float(value):.1f}%"
        return inr(value) if is_money(column) else plain_number(value)
    return str(value)


LABEL_WORDS = {"kva": "kVA", "mva": "MVA", "fy": "FY", "gst": "GST", "pct": "%", "avg": "Avg", "qty": "Qty",
               "no": "No.", "num": "No.", "inr": "INR", "usd": "USD"}


def label(column: str) -> str:
    """customer_name -> Customer, net_revenue -> Net revenue, mva_shipped -> MVA shipped."""
    words = column.lower().split("_")
    if len(words) > 1 and words[-1] == "name":
        words = words[:-1]
    out = [LABEL_WORDS.get(w, w) for w in words if w]
    return (out[0][:1].upper() + out[0][1:] + (" " + " ".join(out[1:]) if out[1:] else "")) if out else column


def table_columns(columns: list[str]) -> list[str]:
    """Columns worth showing: ids are for the query, not for people."""
    shown = [c for c in columns if not (c.lower() == "id" or c.lower().endswith("_id"))]
    return shown or columns


def markdown_table(columns: list[str], rows: list[dict], limit: int = 10) -> str:
    """The result as a markdown table with numbers in Indian style; '' for a single value (the text says it)."""
    cols = table_columns(columns)
    if not rows or (len(rows) == 1 and len(cols) <= 2):
        return ""
    cell = lambda c, v: str(format_cell(c, v)).replace("|", "/").replace("\n", " ")  # noqa: E731
    lines = ["| " + " | ".join(label(c) for c in cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(cell(c, r.get(c)) for c in cols) + " |" for r in rows[:limit]]
    if len(rows) > limit:
        lines.append("")
        lines.append(f"*Showing the first {limit} of {len(rows)} rows; all rows are under \"Data and how it was calculated\".*")
    return "\n".join(lines)


def facts(columns: list[str], rows: list[dict]) -> list[str]:
    """Computed observations the answer may quote: totals and shares of the first money column."""
    out = []
    money = [c for c in columns if is_money(c)]
    if not rows or not money:
        return out
    col = money[0]
    vals = [float(r[col]) for r in rows if r.get(col) is not None]
    if len(vals) > 1:
        total = sum(vals)
        out.append(f"Total {col} over the {len(vals)} rows shown: {inr(total)}")
        if total > 0 and vals[0] > 0:
            out.append(f"First row is {vals[0] / total * 100:.1f}% of that total")
            if len(vals) >= 3:
                top3 = sum(sorted(vals, reverse=True)[:3])
                out.append(f"Top 3 rows together: {top3 / total * 100:.1f}% of that total")
    return out


def change(new, old) -> str:
    if old in (None, 0):
        return "no comparison value"
    pct = (float(new) - float(old)) / abs(float(old)) * 100
    return f"{'+' if pct >= 0 else ''}{pct:.1f}%"
