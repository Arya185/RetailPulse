"""Independent pandas reference for the warehouse analytics.

Four results: monthly revenue, country sales, top products and customer RFM. This is the Python
answer that the Hive results are compared against (docs/hive.md). It makes no claim of Hive
equivalence on its own.

Input is the cleaned dataset (``clean_dataframe(...).clean`` or the cleaned CSV). The cleaning
flags are reused unchanged; nothing here redefines what a valid sale is.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import pandas as pd

DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

MONTHLY_INPUT_COLUMNS = (
    "invoice_no",
    "quantity",
    "invoice_date",
    "customer_id",
    "line_revenue",
    "is_cancellation",
    "is_negative_quantity",
    "is_nonpositive_price",
    "is_valid_sale",
)

MONTHLY_COLUMNS = [
    "month",
    "gross_revenue",
    "valid_invoices",
    "valid_units",
    "known_customers",
    "avg_order_value",
    "cancellation_revenue",
    "cancellation_invoices",
    "gross_plus_cancellations",
    "negative_quantity_noncancel_rows",
    "nonpositive_price_rows",
    "is_partial_month",
]

COUNTRY_INPUT_COLUMNS = (
    "invoice_no",
    "quantity",
    "customer_id",
    "country",
    "line_revenue",
    "is_valid_sale",
)

COUNTRY_COLUMNS = [
    "country",
    "gross_revenue",
    "valid_invoices",
    "valid_units",
    "known_customers",
    "revenue_share_pct",
]

MISSING_COUNTRY = "(missing)"

PRODUCT_INPUT_COLUMNS = (
    "invoice_no",
    "stock_code",
    "description",
    "quantity",
    "line_revenue",
    "is_valid_sale",
)

PRODUCT_COLUMNS = [
    "stock_code",
    "description",
    "gross_revenue",
    "valid_units",
    "valid_invoices",
    "revenue_rank",
    "unit_rank",
    "is_alpha_only_code",
]

_ALPHA_ONLY = r"[A-Za-z]+"

RFM_INPUT_COLUMNS = (
    "invoice_no",
    "invoice_date",
    "customer_id",
    "line_revenue",
    "is_valid_sale",
)

RFM_COLUMNS = [
    "customer_id",
    "recency_days",
    "frequency",
    "monetary",
    "r_score",
    "f_score",
    "m_score",
]

SCORE_LEVELS = 5

_CENT = Decimal("0.01")
_PCT = Decimal("0.0001")


def line_revenue_to_cents(s: pd.Series) -> pd.Series:
    """Exact integer cents from the stored ``line_revenue``; never re-rounds.

    Raises ValueError (listing a few offending rows) if any value is null or is not a whole
    number of cents, instead of silently correcting it.
    """
    if pd.api.types.is_integer_dtype(s):
        return (s * 100).astype("int64")
    values = pd.to_numeric(s, errors="raise") if s.dtype == object else s
    scaled = (values * 100).round()
    bad = values.isna() | ((values * 100) - scaled).abs().gt(1e-6)
    if bad.any():
        examples = values[bad].head(3).tolist()
        raise ValueError(
            f"{int(bad.sum())} line_revenue value(s) are null or not whole cents, "
            f"e.g. {examples} (rows {values[bad].head(3).index.tolist()})"
        )
    return scaled.astype("int64")


def cents_to_decimal(cents: int) -> Decimal:
    """Whole cents -> exact two-decimal currency units (output only)."""
    return Decimal(int(cents)).scaleb(-2)


def _average(total_cents: int, count: int) -> Decimal | None:
    """total / count, rounded half-up to cents once, at output. None if count is 0."""
    if count == 0:
        return None
    return (Decimal(int(total_cents)) / Decimal(count) / 100).quantize(
        _CENT, rounding=ROUND_HALF_UP
    )


def _partial_months(months: list[str], ts: pd.Series) -> dict[str, bool]:
    """Partial-month rule, derived from the data's own coverage (all rows, any type).

    * The first month is partial if the earliest invoice *date* is after the month's first day.
    * The last month is partial if the latest invoice *date* is before the month's last day.
    * Months in between are complete.

    For the UCI dataset (2010-12-01 .. 2011-12-09) this marks only 2011-12 as partial.
    Limitation: it compares calendar dates only, so a final month whose last calendar day had
    no trading (for example a Saturday) would be flagged partial.
    """
    flags = dict.fromkeys(months, False)
    first, last = months[0], months[-1]
    if ts.min().normalize() > pd.Period(first).start_time.normalize():
        flags[first] = True
    if ts.max().normalize() < pd.Period(last).end_time.normalize():
        flags[last] = True
    return flags


def monthly_revenue(df: pd.DataFrame) -> pd.DataFrame:
    """One row per calendar month present in the data (YYYY-MM), ascending.

    Column definitions:

    * ``gross_revenue``: sum of stored ``line_revenue`` over rows with ``is_valid_sale``.
    * ``valid_invoices``: distinct invoice numbers among valid-sale rows.
    * ``valid_units``: sum of ``quantity`` over valid-sale rows.
    * ``known_customers``: distinct non-missing customer ids among valid-sale rows. Rows with
      no customer id stay in revenue/units/invoices but are not counted here.
    * ``avg_order_value``: ``gross_revenue / valid_invoices``. The denominator is the number of
      distinct invoices that have at least one valid-sale line; cancellations are not part of it,
      and an invoice's invalid lines contribute nothing to its value. Rounded half-up to cents
      once, at output; None when the month has no valid invoices.
    * ``cancellation_revenue``: sum of ``line_revenue`` over ``is_cancellation`` rows (normally
      negative), counted in the month of the cancellation row itself.
    * ``cancellation_invoices``: distinct invoice numbers among cancellation rows.
    * ``gross_plus_cancellations``: ``gross_revenue + cancellation_revenue``. This is arithmetic
      only, NOT exact economic net revenue: cancellations are not linked to the invoice they
      reverse and may fall in a later month than the original sale.
    * ``negative_quantity_noncancel_rows``: rows with ``is_negative_quantity`` that are not
      cancellations (``is_negative_quantity`` is ``quantity < 0``).
    * ``nonpositive_price_rows``: rows with ``is_nonpositive_price`` (``unit_price <= 0``),
      over all row types. Counts overlap with the previous column and are not additive.
    * ``is_partial_month``: see ``_partial_months``.

    Money columns are ``decimal.Decimal`` with two decimals, computed from integer cents.
    """
    missing = [c for c in MONTHLY_INPUT_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"cleaned data is missing column(s): {', '.join(missing)}")
    if df.empty:
        return pd.DataFrame(columns=MONTHLY_COLUMNS)

    ts = df["invoice_date"]
    if not pd.api.types.is_datetime64_any_dtype(ts):
        ts = pd.to_datetime(ts, format=DATE_FORMAT)
    work = pd.DataFrame(
        {
            "month": ts.dt.strftime("%Y-%m"),
            "invoice_no": df["invoice_no"],
            "quantity": df["quantity"].astype("int64"),
            "customer_id": df["customer_id"].astype("string").mask(lambda s: s.str.strip() == ""),
            "cents": line_revenue_to_cents(df["line_revenue"]),
            "is_cancellation": df["is_cancellation"].astype(bool),
            "is_negative_quantity": df["is_negative_quantity"].astype(bool),
            "is_nonpositive_price": df["is_nonpositive_price"].astype(bool),
            "is_valid_sale": df["is_valid_sale"].astype(bool),
        }
    )
    months = sorted(work["month"].unique())
    index = pd.Index(months, name="month")

    valid = work[work["is_valid_sale"]]
    canc = work[work["is_cancellation"]]
    sales = valid.groupby("month").agg(
        gross_cents=("cents", "sum"),
        valid_invoices=("invoice_no", "nunique"),
        valid_units=("quantity", "sum"),
        known_customers=("customer_id", "nunique"),
    )
    cancels = canc.groupby("month").agg(
        cancel_cents=("cents", "sum"), cancellation_invoices=("invoice_no", "nunique")
    )
    flags = work.groupby("month").agg(nonpositive_price_rows=("is_nonpositive_price", "sum"))
    flags["negative_quantity_noncancel_rows"] = (
        work[work["is_negative_quantity"] & ~work["is_cancellation"]].groupby("month").size()
    )
    t = pd.DataFrame(index=index).join([sales, cancels, flags]).fillna(0).astype("int64")

    partial = _partial_months(months, ts)
    out = pd.DataFrame(
        {
            "month": months,
            "gross_revenue": [cents_to_decimal(c) for c in t["gross_cents"]],
            "valid_invoices": t["valid_invoices"].to_numpy(),
            "valid_units": t["valid_units"].to_numpy(),
            "known_customers": t["known_customers"].to_numpy(),
            "avg_order_value": [
                _average(c, n) for c, n in zip(t["gross_cents"], t["valid_invoices"], strict=True)
            ],
            "cancellation_revenue": [cents_to_decimal(c) for c in t["cancel_cents"]],
            "cancellation_invoices": t["cancellation_invoices"].to_numpy(),
            "gross_plus_cancellations": [
                cents_to_decimal(g + c)
                for g, c in zip(t["gross_cents"], t["cancel_cents"], strict=True)
            ],
            "negative_quantity_noncancel_rows": t["negative_quantity_noncancel_rows"].to_numpy(),
            "nonpositive_price_rows": t["nonpositive_price_rows"].to_numpy(),
            "is_partial_month": [partial[m] for m in months],
        }
    )
    return out[MONTHLY_COLUMNS]


def _share_pct(part_cents: int, total_cents: int) -> Decimal | None:
    """100 * part / total, rounded half-up to 4 decimals once, at output. None if total is 0."""
    if total_cents == 0:
        return None
    return (Decimal(int(part_cents)) * 100 / Decimal(int(total_cents))).quantize(
        _PCT, rounding=ROUND_HALF_UP
    )


def country_sales(df: pd.DataFrame) -> pd.DataFrame:
    """One row per country present in the data, sorted by revenue (desc), then country (asc).

    Column definitions (valid sales are rows with ``is_valid_sale``, nothing else):

    * ``gross_revenue``: sum of stored ``line_revenue`` over valid-sale rows, from integer cents.
    * ``valid_invoices``: distinct invoice numbers among valid-sale rows of that country. An
      invoice number that appears under two countries counts once in each, so the column can
      add up to more than the global distinct-invoice count.
    * ``valid_units``: sum of ``quantity`` over valid-sale rows.
    * ``known_customers``: distinct non-missing customer ids among valid-sale rows. Rows with
      no customer id stay in revenue, invoices and units but are not counted here.
    * ``revenue_share_pct``: ``100 * gross_revenue / total valid-sale revenue`` over all
      countries, rounded half-up to 4 decimals once at output (so rounded shares may not add up
      to exactly 100). None for every row when total valid-sale revenue is 0.

    Country handling: values are used exactly as stored ('Unspecified' and 'European Community'
    are ordinary countries; nothing is renamed, trimmed or case-folded). A null or blank
    (whitespace-only) country is reported under ``(missing)`` rather than dropped, so totals
    reconcile. The cleaned UCI data currently has none. A country whose rows contain no valid
    sale (for example only cancellations) still appears, with zero revenue.

    Money columns are ``decimal.Decimal`` with two decimals, computed from integer cents.
    """
    missing = [c for c in COUNTRY_INPUT_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"cleaned data is missing column(s): {', '.join(missing)}")
    if df.empty:
        return pd.DataFrame(columns=COUNTRY_COLUMNS)

    country = df["country"].astype("string").fillna(MISSING_COUNTRY)
    work = pd.DataFrame(
        {
            "country": country.mask(country.str.strip() == "", MISSING_COUNTRY),
            "invoice_no": df["invoice_no"],
            "quantity": df["quantity"].astype("int64"),
            "customer_id": df["customer_id"].astype("string").mask(lambda s: s.str.strip() == ""),
            "cents": line_revenue_to_cents(df["line_revenue"]),
            "is_valid_sale": df["is_valid_sale"].astype(bool),
        }
    )
    countries = pd.Index(sorted(work["country"].unique()), name="country")
    t = (
        work[work["is_valid_sale"]]
        .groupby("country")
        .agg(
            gross_cents=("cents", "sum"),
            valid_invoices=("invoice_no", "nunique"),
            valid_units=("quantity", "sum"),
            known_customers=("customer_id", "nunique"),
        )
        .reindex(countries)
        .fillna(0)
        .astype("int64")
        .reset_index()
        .sort_values(["gross_cents", "country"], ascending=[False, True])
        .reset_index(drop=True)
    )
    total = int(t["gross_cents"].sum())
    out = pd.DataFrame(
        {
            "country": t["country"],
            "gross_revenue": [cents_to_decimal(c) for c in t["gross_cents"]],
            "valid_invoices": t["valid_invoices"],
            "valid_units": t["valid_units"],
            "known_customers": t["known_customers"],
            "revenue_share_pct": [_share_pct(c, total) for c in t["gross_cents"]],
        }
    )
    return out[COUNTRY_COLUMNS]


def representative_descriptions(valid: pd.DataFrame) -> pd.Series:
    """Most frequent non-missing description per stock code, from the given valid-sale rows.

    Descriptions are compared exactly as stored: case-sensitive and without whitespace
    normalisation, so 'MUG' and 'Mug' count as different descriptions (in the UCI data 5 codes
    differ only that way). Only null or whitespace-only values are treated as missing. Ties for
    the highest count go to the alphabetically smallest string (plain code-point order, so
    uppercase sorts before lowercase). Codes with no usable description are absent from the
    result.
    """
    desc = valid["description"].astype("string")
    usable = valid.assign(description=desc)[desc.notna() & (desc.str.strip() != "")]
    if usable.empty:
        return pd.Series(dtype="object")
    counts = usable.groupby(["stock_code", "description"]).size().reset_index(name="n")
    counts = counts.sort_values(["stock_code", "n", "description"], ascending=[True, False, True])
    return counts.drop_duplicates("stock_code").set_index("stock_code")["description"]


def top_products(df: pd.DataFrame, limit: int | None = None) -> pd.DataFrame:
    """One row per stock code with at least one valid sale, ordered by ``revenue_rank``.

    The ranking is inclusive: every code is kept, including alphabetic-only codes such as POST,
    DOT or M. They are marked with ``is_alpha_only_code`` but not excluded or reclassified.

    Column definitions (valid sales are rows with ``is_valid_sale``, nothing else):

    * ``stock_code``: used exactly as stored. The source is case-sensitive, so '85123a' and
      '85123A' are different codes; they are not merged.
    * ``description``: see ``representative_descriptions``; None if the code has no usable one.
    * ``gross_revenue``: sum of stored ``line_revenue`` over valid-sale rows, from integer cents.
    * ``valid_units``: sum of ``quantity``. ``valid_invoices``: distinct invoice numbers.
    * ``revenue_rank``: 1 = highest ``gross_revenue``. Ties are broken by ``stock_code``
      ascending (plain code-point order), never by row order.
    * ``unit_rank``: 1 = most ``valid_units``, with the same tie-break. Ranks are unique
      positions 1..n, not shared "competition" ranks, so they are always a permutation of 1..n.
      Many codes tie on units, so ``unit_rank`` among tied codes is effectively alphabetical.
    * ``is_alpha_only_code``: the whole code matches ``[A-Za-z]+`` (ASCII letters only). Codes
      with spaces, digits or punctuation (for example 'BANK CHARGES') are False.

    ``limit`` keeps only the first N rows after ranking; ranks are still computed over all codes.
    A valid-sale row with a null or blank stock code raises ValueError rather than being dropped.
    """
    missing = [c for c in PRODUCT_INPUT_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"cleaned data is missing column(s): {', '.join(missing)}")
    if limit is not None and limit < 0:
        raise ValueError("limit must be >= 0")
    if df.empty:
        return pd.DataFrame(columns=PRODUCT_COLUMNS)

    work = pd.DataFrame(
        {
            "stock_code": df["stock_code"].astype("string"),
            "description": df["description"].astype("string"),
            "invoice_no": df["invoice_no"],
            "quantity": df["quantity"].astype("int64"),
            "cents": line_revenue_to_cents(df["line_revenue"]),
            "is_valid_sale": df["is_valid_sale"].astype(bool),
        }
    )
    valid = work[work["is_valid_sale"]]
    bad = valid["stock_code"].isna() | (valid["stock_code"].str.strip() == "")
    if bad.any():
        raise ValueError(f"{int(bad.sum())} valid-sale row(s) have a null or blank stock_code")
    if valid.empty:
        return pd.DataFrame(columns=PRODUCT_COLUMNS)

    t = valid.groupby("stock_code").agg(
        gross_cents=("cents", "sum"),
        valid_units=("quantity", "sum"),
        valid_invoices=("invoice_no", "nunique"),
    )
    t = t.reset_index()
    descriptions = representative_descriptions(valid)
    by_rev = t.sort_values(["gross_cents", "stock_code"], ascending=[False, True])
    by_units = t.sort_values(["valid_units", "stock_code"], ascending=[False, True])
    t["revenue_rank"] = pd.Series(range(1, len(t) + 1), index=by_rev.index, dtype="int64")
    t["unit_rank"] = pd.Series(range(1, len(t) + 1), index=by_units.index, dtype="int64")
    t = t.sort_values("revenue_rank").reset_index(drop=True)
    out = pd.DataFrame(
        {
            "stock_code": t["stock_code"].astype(object),
            "description": [descriptions.get(code) for code in t["stock_code"]],
            "gross_revenue": [cents_to_decimal(c) for c in t["gross_cents"]],
            "valid_units": t["valid_units"],
            "valid_invoices": t["valid_invoices"],
            "revenue_rank": t["revenue_rank"],
            "unit_rank": t["unit_rank"],
            "is_alpha_only_code": t["stock_code"].str.fullmatch(_ALPHA_ONLY).astype(bool),
        }
    )
    out = out[PRODUCT_COLUMNS]
    return out.head(limit) if limit is not None else out


def alpha_only_summary(products: pd.DataFrame) -> dict:
    """Separate summary of the alphabetic-only codes in a ``top_products`` result.

    Informational only: it does not say these codes are non-products. ``codes`` follows revenue
    rank. ``revenue_share_pct`` is relative to the revenue in ``products`` (the whole valid-sale
    total when ``products`` was not truncated with ``limit``); None if that total is 0.
    """
    flagged = products[products["is_alpha_only_code"]] if len(products) else products
    revenue = sum((r for r in flagged["gross_revenue"]), Decimal("0.00"))
    total = sum((r for r in products["gross_revenue"]), Decimal("0.00"))
    return {
        "codes": flagged["stock_code"].tolist(),
        "count": int(len(flagged)),
        "gross_revenue": revenue,
        "valid_units": int(flagged["valid_units"].sum()) if len(flagged) else 0,
        "revenue_share_pct": _share_pct(int(revenue * 100), int(total * 100)),
    }


def _as_timestamps(s: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(s):
        return s
    return pd.to_datetime(s, format=DATE_FORMAT)


def _require(df: pd.DataFrame, columns: tuple[str, ...]) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise ValueError(f"cleaned data is missing column(s): {', '.join(missing)}")


def rfm_snapshot_date(df: pd.DataFrame) -> pd.Timestamp | None:
    """Snapshot date: the latest valid-sale invoice timestamp plus one calendar day, at midnight.

    Taken over *all* valid sales, including those with no customer id. Cancellations and invalid
    rows never move it, and neither does the machine's current date. For the UCI data the latest
    valid sale is 2011-12-09 12:50:00, so the snapshot date is 2011-12-10. None if there is no
    valid sale.
    """
    _require(df, ("invoice_date", "is_valid_sale"))
    valid = df["is_valid_sale"].astype(bool)
    if df.empty or not valid.any():
        return None
    latest = _as_timestamps(df["invoice_date"])[valid].max()
    return latest.normalize() + pd.DateOffset(days=1)


def rank_score(
    values: pd.Series, *, higher_is_better: bool, levels: int = SCORE_LEVELS
) -> pd.Series:
    """Score 1..``levels`` (``levels`` = best) from the share of customers strictly worse.

    ``score = 1 + floor(levels * strictly_worse / n)``, where ``strictly_worse`` is the number of
    customers with a strictly worse value (``rank(method='min') - 1`` ordered worst to best) and
    ``n`` the number of customers. It uses integer arithmetic only.

    * Customers with equal values always get equal scores, whatever their id or row position.
    * Without ties it gives (near) equal-sized groups, like ``ntile``.
    * The worst-valued group always scores 1. Score ``levels`` needs more than
      ``(levels - 1) / levels`` of customers strictly worse, so with few customers the top score
      may not be reached.
    * Compromise for heavy ties: groups are not equal-sized. A value shared by more than
      ``n / levels`` customers fills a whole score level (and can leave a level unused).
    """
    n = len(values)
    if n == 0:
        return pd.Series(dtype="int64", index=values.index)
    worse = values.rank(method="min", ascending=higher_is_better).astype("int64") - 1
    return (worse * levels // n + 1).astype("int64")


def customer_rfm(df: pd.DataFrame) -> pd.DataFrame:
    """Recency, frequency, monetary and 1..5 scores per known customer, ordered by customer_id.

    Population: customers with a non-missing, non-blank ``customer_id`` and at least one valid
    sale (``is_valid_sale``, the only source of purchases). Rows with no customer id are never
    assigned to anyone; see ``rfm_reconciliation`` for their revenue. Customers whose rows are
    all cancellations or invalid rows are not included. ``customer_id`` is kept as stored text.

    Columns:

    * ``recency_days``: calendar days from the date of the customer's latest valid sale to
      ``rfm_snapshot_date`` (so the minimum is 1). Dates, not 24-hour periods.
    * ``frequency``: distinct invoice numbers among the customer's valid-sale rows.
    * ``monetary``: sum of stored ``line_revenue`` over the customer's valid-sale rows, from
      integer cents, as ``Decimal``. Cancellations are not netted.
    * ``r_score``: 1..5, 5 = most recent (lower ``recency_days`` is better).
    * ``f_score``: 1..5, 5 = most frequent. ``m_score``: 1..5, 5 = highest monetary.

    Scores use ``rank_score`` (share of customers strictly worse, ties share one score). No
    segment labels are assigned here.
    """
    _require(df, RFM_INPUT_COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=RFM_COLUMNS)
    work = pd.DataFrame(
        {
            "customer_id": df["customer_id"].astype("string").mask(lambda s: s.str.strip() == ""),
            "invoice_no": df["invoice_no"],
            "ts": _as_timestamps(df["invoice_date"]),
            "cents": line_revenue_to_cents(df["line_revenue"]),
            "is_valid_sale": df["is_valid_sale"].astype(bool),
        }
    )
    valid = work[work["is_valid_sale"]]
    known = valid[valid["customer_id"].notna()]
    if known.empty:
        return pd.DataFrame(columns=RFM_COLUMNS)
    snapshot = valid["ts"].max().normalize() + pd.DateOffset(days=1)

    g = known.groupby("customer_id").agg(
        last_ts=("ts", "max"),
        frequency=("invoice_no", "nunique"),
        cents=("cents", "sum"),
    )
    g = g.sort_index()
    recency = (snapshot - g["last_ts"].dt.normalize()).dt.days.astype("int64")
    return pd.DataFrame(
        {
            "customer_id": g.index.astype(object),
            "recency_days": recency.to_numpy(),
            "frequency": g["frequency"].to_numpy(),
            "monetary": [cents_to_decimal(c) for c in g["cents"]],
            "r_score": rank_score(recency, higher_is_better=False).to_numpy(),
            "f_score": rank_score(g["frequency"], higher_is_better=True).to_numpy(),
            "m_score": rank_score(g["cents"], higher_is_better=True).to_numpy(),
        }
    )[RFM_COLUMNS]


def rfm_reconciliation(df: pd.DataFrame, rfm: pd.DataFrame) -> dict:
    """Check ``known-customer monetary + unattributed revenue == valid-sale revenue``.

    ``unattributed_*`` is the valid-sale revenue of rows with a null or blank ``customer_id``.
    It is reported here only and is never added to a customer. ``rfm`` is the result of
    ``customer_rfm(df)``. Amounts are ``Decimal``; the equality is tested in integer cents.
    """
    _require(df, RFM_INPUT_COLUMNS)
    cents =line_revenue_to_cents(df["line_revenue"]) if len(df) else pd.Series(dtype="int64")
    valid = df["is_valid_sale"].astype(bool) if len(df) else pd.Series(dtype=bool)
    customer = df["customer_id"].astype("string")
    unknown = customer.isna() | (customer.str.strip() == "")
    un = valid & unknown
    total = int(cents[valid].sum())
    unattributed = int(cents[un].sum())
    attributed = sum((int(m * 100) for m in rfm["monetary"]), 0)
    return {
        "valid_sale_revenue": cents_to_decimal(total),
        "known_customer_revenue": cents_to_decimal(attributed),
        "unattributed_revenue": cents_to_decimal(unattributed),
        "unattributed_rows": int(un.sum()),
        "unattributed_invoices": int(df.loc[un, "invoice_no"].nunique()) if len(df) else 0,
        "customers": int(len(rfm)),
        "snapshot_date": rfm_snapshot_date(df),
        "reconciles": attributed + unattributed == total,
    }
