"""Match customer and material names in a question to rows in the dimensions.

Order: alias table (APSPDCL -> Southern Power in Andhra Pradesh), exact name, then trigram similarity.
A name that fits several customers (one company billed in two states) comes back ambiguous, so the
graph asks the user instead of guessing.
"""
from dataclasses import dataclass, field

from . import db

MIN_SIMILARITY = 0.45


@dataclass
class EntityMatch:
    mention: str
    entity_type: str                       # customer | material
    matches: list[dict] = field(default_factory=list)
    how: str = ""                          # alias | exact | fuzzy | none
    ambiguous: bool = False

    def as_dict(self):
        return {"mention": self.mention, "type": self.entity_type, "how": self.how,
                "ambiguous": self.ambiguous, "matches": self.matches}


def resolve_customer(mention: str, state: str | None = None) -> EntityMatch:
    m = EntityMatch(mention, "customer")
    alias = db.query("SELECT customer_group, state FROM meta.entity_alias WHERE alias = upper(%s)",
                     (mention.strip(),))
    if alias:
        state = state or alias[0]["state"]
        rows = _customers_in_group(alias[0]["customer_group"], state)
        m.how = "alias"
    else:
        rows = db.query(
            "SELECT customer_id, customer_name, customer_group, state, country FROM core.dim_customer "
            "WHERE customer_group = upper(%s) AND (%s::text IS NULL OR state = %s)",
            (mention.strip(), state, state))
        m.how = "exact"
        if not rows:
            rows = db.query(
                "SELECT customer_id, customer_name, customer_group, state, country, "
                "       word_similarity(upper(%s), customer_group) AS sim "
                "FROM core.dim_customer "
                "WHERE word_similarity(upper(%s), customer_group) >= %s "
                "  AND (%s::text IS NULL OR state = %s) "
                "ORDER BY sim DESC LIMIT 8",
                (mention, mention, MIN_SIMILARITY, state, state))
            m.how = "fuzzy"
            if rows:                       # keep only the best-scoring company
                top = rows[0]["customer_group"]
                rows = [r for r in rows if r["customer_group"] == top]
    m.matches = [{k: db.to_plain(v) for k, v in r.items() if k != "sim"} for r in rows]
    m.ambiguous = len(m.matches) > 1
    if not m.matches:
        m.how = "none"
    return m


def _customers_in_group(group: str, state: str | None) -> list[dict]:
    return db.query(
        "SELECT customer_id, customer_name, customer_group, state, country FROM core.dim_customer "
        "WHERE customer_group = %s AND (%s::text IS NULL OR state = %s) ORDER BY state",
        (group, state, state))


def resolve_material(mention: str) -> EntityMatch:
    m = EntityMatch(mention, "material")
    rows = db.query(
        "SELECT material_id, description, product_class, kva, "
        "       word_similarity(upper(%s), upper(description)) AS sim "
        "FROM core.dim_material WHERE word_similarity(upper(%s), upper(description)) >= %s "
        "ORDER BY sim DESC LIMIT 5", (mention, mention, MIN_SIMILARITY))
    m.matches = [{k: db.to_plain(v) for k, v in r.items() if k != "sim"} for r in rows]
    m.how = "fuzzy" if rows else "none"
    return m                               # several materials are a valid filter, not ambiguity
