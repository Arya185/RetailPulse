"""RetailPulse dashboard: the Python reference baseline, not Hive output.

Run from the project root:  streamlit run dashboard/app.py   (or: make dashboard)

All loading, validation, exact-decimal parsing and chart preparation live in
``retailpulse.dashboard_data``; this file only lays the results out. Money stays ``Decimal``
in every table and is converted to float only inside the chart frames that module builds.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

import retailpulse.dashboard_data as dd
from retailpulse.dashboard_data import ReferenceData, ReferenceDataError

BASELINE = (
    "**Python reference baseline - not Hive output.** Every figure here was computed by the "
    "project's pandas reference code from the cleaned UCI Online Retail CSV. Hive and HDFS have "
    "not produced any of these numbers."
)
CURRENCY_NOTE = (
    "Amounts are in the dataset's own currency units. The source does not state the currency, "
    "so no currency symbol is shown."
)
EXPORT_COMMAND = "retailpulse analytics export-reference"
PERIODS = ["Complete month", "Partial month"]
BLUE, AMBER = "#3b6ea5", "#e39b3b"
SPECIAL_COUNTRIES = ("Unspecified", "European Community", "(missing)")

MONTHLY_LABELS = {
    "month": "Month",
    "gross_revenue": "Gross revenue",
    "valid_invoices": "Valid invoices",
    "valid_units": "Valid units",
    "known_customers": "Known customers",
    "avg_order_value": "Avg order value",
    "cancellation_revenue": "Cancellation revenue",
    "cancellation_invoices": "Cancellation invoices",
    "gross_plus_cancellations": "Gross + cancellations (arithmetic, not net revenue)",
    "negative_quantity_noncancel_rows": "Negative-quantity non-cancellation rows",
    "nonpositive_price_rows": "Non-positive price rows",
    "is_partial_month": "Partial month",
}
COUNTRY_LABELS = {
    "country": "Country",
    "gross_revenue": "Gross revenue",
    "valid_invoices": "Valid invoices",
    "valid_units": "Valid units",
    "known_customers": "Known customers",
    "revenue_share_pct": "Revenue share (%)",
}
PRODUCT_LABELS = {
    "stock_code": "Stock code",
    "description": "Description",
    "gross_revenue": "Gross revenue",
    "valid_units": "Valid units",
    "valid_invoices": "Valid invoices",
    "revenue_rank": "Revenue rank",
    "unit_rank": "Unit rank",
    "is_alpha_only_code": "Alphabetic-only code",
}
CUSTOMER_LABELS = {
    "customer_id": "Customer ID",
    "recency_days": "Recency (days)",
    "frequency": "Frequency (invoices)",
    "monetary": "Monetary",
    "r_score": "R score",
    "f_score": "F score",
    "m_score": "M score",
}
CODE_MODES = ["All codes", "Hide alphabetic-only codes", "Only alphabetic-only codes"]


# --------------------------------------------------------------------------- formatting


def money(value: Decimal | None) -> str:
    """Display only: 2 decimals with thousands separators. The data itself is never rounded."""
    return "-" if value is None else format(value, ",.2f")


def whole(value: int) -> str:
    return f"{int(value):,}"


# --------------------------------------------------------------------------- loading


def _signature(directory: Path) -> tuple:
    """File stamps, so the cache is refreshed when the exports are regenerated."""
    stamps = []
    for name in ("manifest.json", *(filename for filename, _, _ in dd.EXPORTS.values())):
        try:
            stat = (directory / name).stat()
            stamps.append((name, stat.st_mtime_ns, stat.st_size))
        except OSError:
            stamps.append((name, None, None))
    return tuple(stamps)


@st.cache_data(show_spinner="Verifying the reference exports...")
def _load(directory: str, signature: tuple) -> ReferenceData:
    return dd.load_reference(Path(directory))


def stop_with_problem(exc: Exception, directory: Path) -> None:
    st.error(f"Reference data problem: {exc}")
    st.markdown("Create or refresh the exports from the cleaned dataset, then reload this page:")
    st.code(EXPORT_COMMAND, language="bash")
    st.caption(f"Looked in: {directory}")
    st.stop()


# --------------------------------------------------------------------------- small widgets


def pick_count(label: str, total: int, default: int, low: int = 3) -> int:
    """A 'how many to chart' slider that also copes with very small tables."""
    if total <= low:
        return total
    return st.slider(label, low, total, min(default, total))


def with_period(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    out["Period"] = out["is_partial_month"].map({False: PERIODS[0], True: PERIODS[1]})
    return out


def month_bars(frame: pd.DataFrame, column: str, title: str, fmt: str) -> alt.Chart:
    return (
        alt.Chart(with_period(frame))
        .mark_bar()
        .encode(
            x=alt.X("label:N", sort=None, title=None, axis=alt.Axis(labelAngle=-45)),
            y=alt.Y(f"{column}:Q", title=title),
            color=alt.Color(
                "Period:N",
                scale=alt.Scale(domain=PERIODS, range=[BLUE, AMBER]),
                legend=alt.Legend(title=None, orient="top"),
            ),
            tooltip=[
                alt.Tooltip("label:N", title="Month"),
                alt.Tooltip(f"{column}:Q", title=title, format=fmt),
            ],
        )
        .properties(height=300)
    )


def horizontal_bars(frame: pd.DataFrame, label: str, value: str, title: str,
                    color: str | None = None) -> alt.Chart:
    encode = {
        "y": alt.Y(f"{label}:N", sort=None, title=None),
        "x": alt.X(f"{value}:Q", title=title),
        "tooltip": [alt.Tooltip(f"{label}:N", title="Item"),
                    alt.Tooltip(f"{value}:Q", title=title, format=",.2f")],
    }
    if color:
        encode["color"] = alt.Color(
            f"{color}:N", legend=alt.Legend(title=color, orient="top"),
            scale=alt.Scale(domain=["No", "Yes"], range=[BLUE, AMBER]),
        )
    height = 26 * max(len(frame), 1) + 60
    return alt.Chart(frame).mark_bar().encode(**encode).properties(height=height)


def show_table(frame: pd.DataFrame, labels: dict[str, str]) -> None:
    # Decimal columns keep their exact number of decimals (the grid would print 549.10 as 549.1).
    config = {
        labels.get(column, column): st.column_config.NumberColumn(format=f"%.{places}f")
        for column, places in dd.decimal_places(frame).items()
    }
    st.dataframe(frame.rename(columns=labels), hide_index=True, width="stretch",
                 column_config=config)


# --------------------------------------------------------------------------- sections


def render_overview(data: ReferenceData) -> None:
    summary, derived = data.manifest["summary"], data.derived
    st.subheader("Overview")
    row = st.columns(3)
    row[0].metric(
        "Valid-sale revenue", money(derived.valid_sale_revenue), border=True,
        help="Sum of line revenue over valid-sale rows (is_valid_sale) in the manifest summary.",
    )
    row[1].metric(
        "Valid-sale rows", whole(summary["valid_sale_rows"]), border=True,
        help="Rows that are ordinary sales with quantity > 0 and unit price > 0.",
    )
    row[2].metric("Valid units", whole(summary["valid_units"]), border=True,
                  help="Sum of quantity over valid-sale rows.")
    row = st.columns(3)
    row[0].metric(
        "Known customers", whole(len(data.customers)), border=True,
        help="Distinct customer ids with at least one valid sale.",
    )
    row[1].metric("Customer-attributed revenue", money(derived.known_customer_revenue),
                  border=True, help="Sum of customer monetary values in the RFM export.")
    row[2].metric("Unattributed revenue (derived)", money(derived.unattributed_revenue),
                  border=True, help=derived.note)
    if derived.valid_sale_revenue > 0:
        share = derived.unattributed_revenue / derived.valid_sale_revenue * 100
        st.caption(
            f"Unattributed revenue is derived, not exported: total valid-sale revenue minus the "
            f"revenue attributed to known customers. It is the valid-sale revenue of rows with "
            f"no customer id ({share:.1f}% of the total), and it is never assigned to a customer."
        )
    st.caption(CURRENCY_NOTE)
    with st.expander("How these figures are defined"):
        st.markdown(
            "- **Valid sale:** `invoice_type` is a sale (not a cancellation or adjustment), "
            "quantity > 0 and unit price > 0.\n"
            "- **Revenue:** the cleaned file's stored `line_revenue`, summed exactly in cents.\n"
            "- **Known customer:** a row with a customer id; blanks are never imputed.\n"
            f"- **Reconciliation:** known customers + unattributed = valid-sale revenue "
            f"({money(derived.known_customer_revenue)} + {money(derived.unattributed_revenue)} "
            f"= {money(derived.valid_sale_revenue)})."
        )


def render_monthly(data: ReferenceData) -> None:
    st.subheader("Monthly revenue")
    frame = dd.monthly_chart_frame(data.monthly)
    if frame.empty:
        st.info("The monthly export has no rows.")
        return
    partial = frame.loc[frame["is_partial_month"], "month"].tolist()
    if partial:
        latest = data.manifest["summary"].get("rfm_snapshot_date")
        detail = ""
        if latest:
            last_sale = date.fromisoformat(latest) - timedelta(days=1)
            detail = f" The latest valid sale is dated {last_sale.isoformat()}."
        st.warning(
            f"Partial month: {', '.join(partial)}. The data does not cover the whole month, "
            f"so its totals are not comparable with complete months and a lower figure is not "
            f"a decline.{detail}"
        )
    st.altair_chart(
        month_bars(frame, "gross_revenue", "Gross valid-sale revenue", ",.2f"), width="stretch"
    )
    frame["valid_invoices"] = data.monthly["valid_invoices"].to_numpy()
    frame["valid_units"] = data.monthly["valid_units"].to_numpy()
    left, right = st.columns(2)
    left.altair_chart(month_bars(frame, "valid_invoices", "Valid invoices", ",.0f"),
                      width="stretch")
    right.altair_chart(month_bars(frame, "valid_units", "Valid units", ",.0f"), width="stretch")
    show_table(data.monthly, MONTHLY_LABELS)
    st.caption(
        "Gross revenue counts valid sales only. Cancellations are reported separately, counted in "
        "the month of the cancellation row. 'Gross + cancellations' is plain addition and is "
        "**not** net revenue: cancellations are not linked to the invoices they reverse and can "
        "fall in a later month. Average order value = gross revenue / valid invoices."
    )


def render_countries(data: ReferenceData) -> None:
    st.subheader("Country sales")
    countries = data.countries
    if countries.empty:
        st.info("The country export has no rows.")
        return
    count = pick_count("Countries in the chart", len(countries), 10)
    frame = dd.country_chart_frame(countries, count)
    st.altair_chart(
        horizontal_bars(frame, "country", "gross_revenue", "Gross valid-sale revenue"),
        width="stretch",
    )
    show_table(countries, COUNTRY_LABELS)
    special = [c for c in SPECIAL_COUNTRIES if c in set(countries["country"].astype(str))]
    if special:
        st.caption(
            f"Special values are listed like any other country and are not dropped or renamed: "
            f"{', '.join(special)}."
        )
    st.caption(
        "Revenue share is a percentage (0-100) of total valid-sale revenue, rounded to 4 "
        "decimals in the export, so the shares may not add up to exactly 100. Click a column "
        "header to sort."
    )


def render_products(data: ReferenceData) -> None:
    st.subheader("Products")
    products = data.products
    if products.empty:
        st.info("The product export has no rows.")
        return
    mode = st.radio("Stock codes", CODE_MODES, horizontal=True)
    flagged = products["is_alpha_only_code"]
    pool = {CODE_MODES[0]: products, CODE_MODES[1]: products[~flagged],
            CODE_MODES[2]: products[flagged]}[mode]
    query = st.text_input("Search stock code or description", "").strip()
    if query:
        match = pool["stock_code"].str.contains(query, case=False, regex=False, na=False) | pool[
            "description"
        ].str.contains(query, case=False, regex=False, na=False)
        pool = pool[match]
    if pool.empty:
        st.info("No stock codes match the current filter.")
    else:
        count = pick_count("Products in the chart", len(pool), 15, low=3)
        chart = dd.top_products_chart_frame(pool, count)
        chart["Alphabetic-only"] = chart["is_alpha_only_code"].map({False: "No", True: "Yes"})
        st.altair_chart(
            horizontal_bars(chart, "label", "gross_revenue", "Gross valid-sale revenue",
                            color="Alphabetic-only"),
            width="stretch",
        )
        st.caption(f"Showing {len(pool):,} of {len(products):,} stock codes, by revenue rank.")
        show_table(pool.sort_values("revenue_rank"), PRODUCT_LABELS)
    codes = data.manifest["summary"].get("alpha_only_codes", [])
    st.caption(
        f"Alphabetic-only codes ({len(codes)}): {', '.join(codes) or 'none'}. They are kept in "
        f"the ranking by default. The flag only means the code is made of ASCII letters; it does "
        f"not decide whether something is a product (for example 'BANK CHARGES' contains a "
        f"space and is not flagged). Ranks are global: ties are broken by stock code."
    )


def rf_heatmap(matrix: pd.DataFrame) -> alt.LayerChart:
    long = matrix.stack().rename("Customers").reset_index()
    long.columns = ["R score", "F score", "Customers"]
    top = max(int(long["Customers"].max()), 1)
    base = alt.Chart(long).encode(
        x=alt.X("F score:O", title="F score (5 = most frequent)"),
        y=alt.Y("R score:O", sort="descending", title="R score (5 = most recent)"),
    )
    cells = base.mark_rect().encode(
        color=alt.Color("Customers:Q", scale=alt.Scale(scheme="blues"), legend=None),
        tooltip=["R score:O", "F score:O", alt.Tooltip("Customers:Q", format=",")],
    )
    text = base.mark_text().encode(
        text=alt.Text("Customers:Q", format=","),
        color=alt.condition(alt.datum.Customers > top / 2, alt.value("white"),
                            alt.value("black")),
    )
    return (cells + text).properties(height=300)


def render_customers(data: ReferenceData) -> None:
    st.subheader("Customers (RFM)")
    snapshot = data.manifest["summary"].get("rfm_snapshot_date") or "the snapshot date"
    st.markdown(
        f"- **Recency:** days from a customer's latest valid sale to the snapshot date "
        f"({snapshot}, the day after the latest valid sale). Lower is better, so **R score 5 = "
        f"most recent**.\n"
        "- **Frequency:** distinct valid invoices. Higher is better, so **F score 5 = most "
        "frequent**.\n"
        "- **Monetary:** sum of valid-sale revenue. Cancellations are not netted. Higher is "
        "better, so **M score 5 = highest spend**.\n"
        "- **Scores 1-5:** based on the share of customers with a strictly worse value. Equal "
        "values always share a score, so when many customers tie (for example, one-invoice "
        "customers) the score groups are not equal in size."
    )
    st.info("No customer segments are defined yet. This view shows raw metrics and scores only.")
    if data.customers.empty:
        st.info("The RFM export has no rows.")
        return
    counts = dd.rfm_score_counts(data.customers)
    columns = st.columns(3)
    for column, letter, name in zip(columns, "RFM", ("Recency", "Frequency", "Monetary"),
                                    strict=True):
        frame = counts[[letter]].reset_index().rename(columns={letter: "Customers"})
        frame["score"] = frame["score"].astype(str)
        chart = (
            alt.Chart(frame).mark_bar(color=BLUE).encode(
                x=alt.X("score:N", title=f"{letter} score (5 = best)"),
                y=alt.Y("Customers:Q", title="Customers"),
                tooltip=["score:N", alt.Tooltip("Customers:Q", format=",")],
            ).properties(title=f"{name} score distribution", height=240)
        )
        column.altair_chart(chart, width="stretch")
    st.markdown("**Customers by R and F score**")
    st.altair_chart(rf_heatmap(dd.rfm_rf_matrix(data.customers)), width="stretch")
    query = st.text_input("Find a customer id", "").strip()
    table = data.customers
    if query:
        table = table[table["customer_id"].str.contains(query, regex=False, na=False)]
    if table.empty:
        st.info("No customer id matches the search.")
    else:
        st.caption(f"Showing {len(table):,} of {len(data.customers):,} customers.")
        show_table(table, CUSTOMER_LABELS)
    st.caption(
        f"Customers with no customer id are not scored. Their revenue "
        f"({money(data.derived.unattributed_revenue)}, derived) is reported on the Overview tab."
    )


def render_provenance(data: ReferenceData) -> None:
    manifest, source = data.manifest, data.manifest["source"]
    st.subheader("Data provenance")
    st.caption(f"Loaded from `{data.directory}`. The files were checked against the manifest's "
               "SHA-256 hashes, headers and row counts before use.")
    st.markdown(
        f"- **Source dataset:** `{source['path']}` ({whole(source['rows'])} rows)\n"
        f"- **Source SHA-256:** `{source['sha256']}`\n"
        f"- **Generated (UTC):** `{manifest['generated_at_utc']}`\n"
        f"- **Reference module:** `{manifest.get('reference_module', 'unknown')}`\n"
        f"- **Regenerate with:** `{manifest.get('regenerate', EXPORT_COMMAND)}`"
    )
    exports = pd.DataFrame(
        [
            {"File": name, "Reference function": info.get("reference_function"),
             "Rows": info["rows"], "Columns": len(info["columns"]), "SHA-256": info["sha256"]}
            for name, info in manifest["exports"].items()
        ]
    )
    st.markdown("**Export files**")
    st.dataframe(exports, hide_index=True, width="stretch")
    checks = pd.DataFrame(
        [
            {"Check": c["name"], "Expected": c["expected"], "Actual": c["actual"],
             "Result": "pass" if c["passed"] else "FAIL"}
            for c in manifest["checks"]
        ]
    )
    st.markdown(f"**Validation checks recorded at export** ({len(checks)})")
    st.dataframe(checks, hide_index=True, width="stretch")
    with st.expander("Package versions at export"):
        st.json(manifest.get("package_versions", {}))
    st.markdown("**Source freshness**")
    st.caption("Hashes the cleaned CSV once and compares it with the recorded hash. It is not "
               "run automatically because the file is large.")
    if st.button("Check source freshness"):
        st.session_state["source_status"] = dd.source_status(manifest)
    status = st.session_state.get("source_status")
    if status == "matches":
        st.success("The cleaned CSV still matches the hash recorded in the manifest.")
    elif status == "changed":
        st.warning(
            "The cleaned CSV has changed since these exports were made, so they are stale. "
            f"Run `{EXPORT_COMMAND}`, then use Reload data in the sidebar."
        )
    elif status == "unavailable":
        st.info(f"The source file `{source['path']}` was not found, so freshness cannot be "
                "checked.")


def render_sidebar(data: ReferenceData) -> None:
    with st.sidebar:
        st.markdown("### RetailPulse")
        st.caption("Python reference baseline - not Hive output.")
        st.markdown(f"**Exports generated (UTC)**  \n`{data.manifest['generated_at_utc']}`")
        st.markdown(f"**Reference directory**  \n`{data.directory}`")
        if st.button("Reload data", help="Clear the cache and re-verify the exports."):
            st.cache_data.clear()
            st.session_state.pop("source_status", None)
            st.rerun()


# --------------------------------------------------------------------------- app


def main() -> None:
    st.set_page_config(page_title="RetailPulse", layout="wide")
    st.title("RetailPulse")
    st.caption("Retail analytics on the UCI Online Retail dataset")
    st.info(BASELINE)
    directory = dd.default_reference_dir()
    try:
        data = _load(str(directory), _signature(directory))
    except (ReferenceDataError, OSError) as exc:
        stop_with_problem(exc, directory)
        return
    render_sidebar(data)
    tabs = st.tabs(["Overview", "Monthly", "Countries", "Products", "Customers (RFM)",
                    "Data provenance"])
    for tab, render in zip(
        tabs,
        (render_overview, render_monthly, render_countries, render_products, render_customers,
         render_provenance),
        strict=True,
    ):
        with tab:
            render(data)


main()
