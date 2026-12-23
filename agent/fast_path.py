"""Understand common first questions with rules instead of Claude (saves ~2 s and one call).

Used only when it is safe:
- the first question of a conversation (follow-ups need the earlier turns, so Claude rewrites them);
- every word is known: sales terms, periods, states, countries, customer short names (APSPDCL...);
  any other word (a full customer name, a product description, a misheard word) goes to Claude;
- at most one period, and no comparison ("vs last year"): those need Claude's reading;
- nothing about data we do not hold (margin, orders, stock...): Claude explains that better.

Returns the same Understanding object Claude would, so the rest of the graph is unchanged.
"""
import re
from datetime import date
from functools import lru_cache
from typing import Optional

from . import db, prompts
from .periods import PeriodSpec

MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
          "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sep": 9,
          "sept": 9, "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12}

# Words that carry no entity: question words, sales terms, period words, product classes.
KNOWN = set("""
a an the of in on for by to from and or with without into as at per each every all any its it this that
what whats what's was were is are be been has have had did do does how much many which who whom where when
s our we us me my i you can could please show give list tell want see know get find display
total totals overall wise split break breakdown down up only including excluding included excluded incl excl
last previous prev current this year years yearly annual financial fiscal fy month months monthly quarter quarters
quarterly week weekly day days daily date till so far ever time since start
trend trends top bottom biggest largest highest lowest smallest best worst most least
average avg mean number count value values amount amounts share shares percentage percent contribution mix
sold sell sale sales selling revenue revenues billing billed bills bill turnover business net gross gst tax taxes
customer customers client clients buyer buyers party parties
state states region regions area areas zone zones country countries geography location
export exports exported domestic overseas international foreign local
unit units quantity qty nos shipped shipment shipments dispatched dispatch supplied supply delivered
transformer transformers trafo trafos kva mva rating ratings capacity size sizes type types category categories
product products class classes item items material materials
invoice invoices invoiced debit credit note notes memo memos scrap service services return returns rebill
spare spares part parts accessory accessories
solar power distribution amorphous crgo star copper aluminium aluminum cu al dtr ptr csp pv padmount pad mounted
price prices variation rate rates penalty penalties
rank ranked ranking sorted highest lowest
segment segments kadapa kdp plant
buy bought paid pay billed came come brought bring brings earn earned made make generate generated
ship ships shipping issue issued issuing raise raised given gave give receive received got achieve achieved
q h first second half figure figures data detail details summary report reports worth happen happened
""".split())

DATA_WORDS = set("""revenue revenues sales sale sold selling billing billed turnover business customers customer clients
units unit shipped transformers transformer mva kva invoice invoices invoiced debit credit scrap service services export
exports domestic returns price value quantity gst segment""".split())

# Need Claude: comparisons, references to earlier turns, data we do not hold.
NEEDS_CLAUDE = set("""vs versus compare compared comparison against growth grew grow change changed increase increased
decrease decreased decline than same also again instead those them that's previously
margin margins profit profits profitability cost costs stock stocks inventory order orders pending open backlog
delivery deliveries production produced manufacture purchase purchases procurement payment payments outstanding
receivable receivables collection collections forecast forecasts target targets budget budgets salary employee employees
why predict prediction""".split())

GREETING = re.compile(r"^\s*(hi|hello|hey|hii+|good (morning|afternoon|evening)|namaste)[\s!.,]*$", re.I)
THANKS = re.compile(r"^\s*(thanks|thank you|thank you so much|thx|ok thanks|okay thanks|great thanks)[\s!.,]*$", re.I)

FY_RE = re.compile(r"\b(?:fy|financial year|fiscal year)?\s*'?(20)?(\d{2})\s*[-/–]\s*(20)?(\d{2})\b")
QUARTER_RE = re.compile(r"\bq([1-4])\b")
LAST_N_DAYS_RE = re.compile(r"\b(?:last|past) (\d{1,3}) days\b")
RELATIVE = [
    (re.compile(r"\b(last|previous|prev) (financial |fiscal )?(year|fy)\b"), "last_fy"),
    (re.compile(r"\b(this|current) (financial |fiscal )?(year|fy)\b"), "this_fy"),
    (re.compile(r"\b(ytd|year to date|so far this year)\b"), "ytd"),
    (re.compile(r"\b(last|previous) quarter\b"), "last_quarter"),
    (re.compile(r"\b(this|current) quarter\b"), "this_quarter"),
    (re.compile(r"\b(last|previous) month\b"), "last_month"),
    (re.compile(r"\b(this|current) month\b"), "this_month"),
    (re.compile(r"\b(overall|till date|all time|ever|since (the )?start)\b"), "all_data"),
]
MONTH_RE = re.compile(r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b(?:\s+(20\d{2}))?")


@lru_cache(maxsize=1)
def _lookups() -> tuple[dict, set]:
    """Customer short names (alias -> alias as stored) and words of state and country names."""
    aliases = {r["alias"].lower(): r["alias"] for r in db.query("SELECT alias FROM meta.entity_alias")}
    places = set()
    for r in db.query("SELECT DISTINCT state AS p FROM core.dim_customer WHERE state IS NOT NULL "
                      "UNION SELECT DISTINCT country FROM core.dim_customer WHERE country IS NOT NULL"):
        places.update(re.findall(r"[a-z]+", r["p"].lower()))
    places.update({"india", "andhra", "ap", "ts", "tn", "up", "mp", "usa", "us", "uk"})
    return aliases, places


def _fy_year(m) -> Optional[int]:
    a, b = int(m.group(2)), int(m.group(4))
    return 2000 + a if 15 <= a <= 45 and (b - a) % 100 == 1 else None


def _period(text: str, today: date) -> Optional[PeriodSpec]:
    """The one period named in the text; PeriodSpec(type='none') if none; None if unclear (ask Claude)."""
    found: list[PeriodSpec] = []
    fy_years = [y for y in (_fy_year(m) for m in FY_RE.finditer(text)) if y]
    if len(set(fy_years)) > 1:
        return None
    fy = fy_years[0] if fy_years else None
    text_wo_fy = FY_RE.sub(" ", text)

    q = QUARTER_RE.findall(text)
    if q:
        if fy is None or len(set(q)) > 1:
            return None                                   # "Q2" without a year: Claude decides
        return PeriodSpec(type="fiscal_quarter", fy_start_year=fy, quarter=int(q[0]), phrase=f"Q{q[0]} FY")

    months = [(MONTHS[m.group(1)], m.group(2)) for m in MONTH_RE.finditer(text_wo_fy)
              if m.group(1) != "may" or m.group(2)]       # "may" is usually the verb
    if len({mo for mo, _ in months}) > 1:
        return None
    if months:
        mo, yr = months[0]
        if yr:
            year = int(yr)
        elif fy:
            year = fy if mo >= 4 else fy + 1
        else:                                             # most recent such month that is not in the future
            year = today.year if mo <= today.month else today.year - 1
        found.append(PeriodSpec(type="month", year=year, month=mo, phrase=f"month {mo} {year}"))
    elif fy:
        found.append(PeriodSpec(type="fiscal_year", fy_start_year=fy, phrase=f"FY {fy}"))

    n = LAST_N_DAYS_RE.search(text)
    if n:
        found.append(PeriodSpec(type="relative", relative="last_n_days", n_days=int(n.group(1)), phrase=n.group(0)))
    rel = [name for rx, name in RELATIVE if rx.search(text_wo_fy)]
    if rel:
        rel = [r for r in rel if r != "all_data"] or rel  # "overall revenue last FY" = last FY
        if len(rel) > 1:
            return None
        if not (rel == ["all_data"] and found):
            found.append(PeriodSpec(type="relative", relative=rel[0], phrase=rel[0]))
    if len(found) > 1:
        return None
    return found[0] if found else PeriodSpec(type="none")


def understand(question: str, today: date) -> Optional[prompts.Understanding]:
    """An Understanding for a simple first question, or None when Claude should read it."""
    q = (question or "").strip()
    if not q or len(q) > 200:
        return None
    if GREETING.match(q):
        return prompts.Understanding(intent="smalltalk", standalone_question=q, period=PeriodSpec(type="none"),
                                     reply="Hello! Ask me about revenue, customers, products or units shipped.")
    if THANKS.match(q):
        return prompts.Understanding(intent="smalltalk", standalone_question=q, period=PeriodSpec(type="none"),
                                     reply="You're welcome! Anything else about sales?")

    text = q.lower().replace("’", "'")
    words = re.findall(r"[a-z]+", text)
    if not words or not (set(words) & DATA_WORDS) or set(words) & NEEDS_CLAUDE:
        return None
    aliases, places = _lookups()
    customers = []
    for w in words:
        if w in aliases:
            if aliases[w] not in customers:
                customers.append(aliases[w])
        elif w not in KNOWN and w not in places and w not in MONTHS:
            return None                                   # a word we cannot place: let Claude read it
    period = _period(text, today)
    if period is None:
        return None
    return prompts.Understanding(
        intent="data_question", standalone_question=q, period=period, comparison_period=None,
        customers=[prompts.CustomerMention(mention=c) for c in customers], materials=[], reply=None)
