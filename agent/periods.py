"""Turn a period the model extracted into exact dates. The model never does date arithmetic.

The model returns a small structured spec (see PeriodSpec); this module turns it into from/to dates
using the April-March fiscal year, and says when the period falls outside the loaded data.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, Optional

from pydantic import BaseModel, Field

RELATIVE = Literal["this_fy", "last_fy", "this_quarter", "last_quarter", "this_month", "last_month",
                   "ytd", "last_ytd", "last_n_days", "all_data"]


class PeriodSpec(BaseModel):
    """How the model describes a period. Exactly one shape is filled, chosen by `type`."""
    type: Literal["none", "relative", "fiscal_year", "fiscal_quarter", "month", "range"]
    relative: Optional[RELATIVE] = None
    n_days: Optional[int] = None
    fy_start_year: Optional[int] = Field(None, description="2025 for FY 2025-26")
    quarter: Optional[int] = Field(None, description="fiscal quarter 1-4, Q1 = Apr-Jun")
    year: Optional[int] = None
    month: Optional[int] = None
    start: Optional[str] = Field(None, description="YYYY-MM-DD, only for type=range")
    end: Optional[str] = Field(None, description="YYYY-MM-DD, only for type=range")
    phrase: str = Field("", description="the user's own words for the period")


@dataclass
class Period:
    start: date
    end: date
    label: str
    note: str = ""                 # e.g. the period has no data; shown to the user

    def as_dict(self):
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "label": self.label,
                "note": self.note}


def fy_start_year(d: date) -> int:
    return d.year if d.month >= 4 else d.year - 1


def fy_label(start_year: int) -> str:
    return f"FY {start_year}-{(start_year + 1) % 100:02d}"


def month_end(year: int, month: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return nxt - timedelta(days=1)


def quarter_range(start_year: int, q: int) -> tuple[date, date]:
    first_month = 4 + 3 * (q - 1)                       # Q1 Apr, Q2 Jul, Q3 Oct, Q4 Jan
    year = start_year if first_month <= 12 else start_year + 1
    first_month = (first_month - 1) % 12 + 1
    return date(year, first_month, 1), month_end(year, first_month + 2)


def fiscal_quarter(d: date) -> int:
    return ((d.month - 4) % 12) // 3 + 1


def resolve(spec: Optional[PeriodSpec], today: date, data_start: date, data_end: date) -> Optional[Period]:
    """Return the exact period, or None when the question names no period."""
    if spec is None or spec.type == "none":
        return None
    t = spec.type
    if t == "relative":
        r = spec.relative
        fy = fy_start_year(today)
        if r == "this_fy":
            p = Period(date(fy, 4, 1), today, f"{fy_label(fy)} to date")
        elif r == "last_fy":
            p = Period(date(fy - 1, 4, 1), date(fy, 3, 31), fy_label(fy - 1))
        elif r == "this_quarter":
            q = fiscal_quarter(today)
            s, _ = quarter_range(fy, q)
            p = Period(s, today, f"Q{q} {fy_label(fy)} to date")
        elif r == "last_quarter":
            q = fiscal_quarter(today) - 1
            y = fy if q >= 1 else fy - 1
            q = q if q >= 1 else 4
            s, e = quarter_range(y, q)
            p = Period(s, e, f"Q{q} {fy_label(y)}")
        elif r == "this_month":
            p = Period(today.replace(day=1), today, today.strftime("%B %Y") + " to date")
        elif r == "last_month":
            e = today.replace(day=1) - timedelta(days=1)
            p = Period(e.replace(day=1), e, e.strftime("%B %Y"))
        elif r == "ytd":
            p = Period(date(fy, 4, 1), today, f"{fy_label(fy)} year to date")
        elif r == "last_ytd":
            same_day = _minus_year(today)
            p = Period(date(fy - 1, 4, 1), same_day, f"{fy_label(fy - 1)} to {same_day:%d %b}")
        elif r == "last_n_days":
            n = max(1, spec.n_days or 30)
            p = Period(today - timedelta(days=n), today - timedelta(days=1), f"last {n} days")
        elif r == "all_data":
            p = Period(data_start, data_end, "all loaded data")
        else:
            return None
    elif t == "fiscal_year" and spec.fy_start_year:
        y = spec.fy_start_year
        p = Period(date(y, 4, 1), date(y + 1, 3, 31), fy_label(y))
    elif t == "fiscal_quarter" and spec.fy_start_year and spec.quarter in (1, 2, 3, 4):
        s, e = quarter_range(spec.fy_start_year, spec.quarter)
        p = Period(s, e, f"Q{spec.quarter} {fy_label(spec.fy_start_year)}")
    elif t == "month" and spec.year and spec.month and 1 <= spec.month <= 12:
        s = date(spec.year, spec.month, 1)
        p = Period(s, month_end(spec.year, spec.month), s.strftime("%B %Y"))
    elif t == "range" and spec.start and spec.end:
        s, e = date.fromisoformat(spec.start), date.fromisoformat(spec.end)
        if e < s:
            s, e = e, s
        p = Period(s, e, f"{s:%d %b %Y} to {e:%d %b %Y}")
    else:
        return None

    if p.end < data_start or p.start > data_end:
        p.note = (f"No sales data for {p.label}: the loaded data covers "
                  f"{data_start:%d %b %Y} to {data_end:%d %b %Y}.")
    elif p.start < data_start or p.end > data_end:
        p.note = (f"The data covers {data_start:%d %b %Y} to {data_end:%d %b %Y}, "
                  f"so only part of {p.label} is available.")
    return p


def _minus_year(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:                                  # 29 Feb
        return d.replace(year=d.year - 1, day=28)
