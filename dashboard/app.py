"""RetailPulse dashboard: live Hive query results, or the Python reference baseline.

Run from the project root:  streamlit run dashboard/app.py   (or: make dashboard)

Data source. By default the dashboard queries the existing HiveServer2 (``retailpulse.hive_source``:
one Beeline session, five read-only queries) and says so ("Data source: Live Hive") with the time of
the last refresh. If Hive can not be reached it shows the connection problem and, visibly labelled
"Python reference baseline (fallback)", the reference exports from ``data/reference``; it never
presents those files as Hive results and never switches silently. The sidebar can also select the
Python reference baseline explicitly (default with ``RETAILPULSE_DASHBOARD_SOURCE=python``).

All loading, validation, exact-decimal parsing and chart preparation live in
``retailpulse.dashboard_data`` and ``retailpulse.hive_source``; this file only lays the results
out. Money stays ``Decimal`` in every table and is converted to float only inside the chart frames
that module builds.

The look (light enterprise-BI theme, flat panels, KPI strip, icon navigation) is presentation
only: custom CSS plus a ``[theme]`` block in ``.streamlit/config.toml``. Choosing the source never
changes a value, a calculation or a chart: both sources feed the same frames.
"""

from __future__ import annotations

import dataclasses
import html
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

import retailpulse.dashboard_data as dd
import retailpulse.hive_source as hs
from retailpulse.dashboard_data import ReferenceData, ReferenceDataError

NOTICE = (
    "**Data source: Python reference baseline.** These figures were calculated from the cleaned "
    "retail dataset; they are not Hive query results."
)
SOURCE_ENV = "RETAILPULSE_DASHBOARD_SOURCE"  # "hive" (default) or "python": the sidebar default
LIVE_HIVE, PYTHON_BASELINE = "Live Hive", "Python reference baseline"
SOURCE_CHOICES = [LIVE_HIVE, PYTHON_BASELINE]
START_COMMAND = "docker/stack.sh start"
SEGMENT_NOTE = (
    "Customer segmentation is not implemented in this version. This view shows each customer's "
    "recency, frequency and monetary values with their 1-5 scores, and how many customers fall "
    "at each score."
)
CURRENCY_NOTE = (
    "Amounts are in the dataset's own currency units. The source does not state the currency, "
    "so no currency symbol is shown."
)
EXPORT_COMMAND = "retailpulse analytics export-reference"
PERIODS = ["Complete month", "Partial month"]
SPECIAL_COUNTRIES = ("Unspecified", "European Community", "(missing)")

# One colour per meaning, used by every chart: primary measure, quantities, customers, partial data.
ACCENT, SLATE, GREEN, AMBER = "#356A8A", "#7D93A8", "#3F7D5C", "#C98A1B"
TEXT, MUTED, GRID = "#202938", "#697586", "#E6EAEF"
REVENUE, QUANTITY, CUSTOMERS = ACCENT, SLATE, GREEN
NARROW_PLOT = 260  # plot width (px) below which month tick labels are thinned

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
SECTIONS = ["Overview", "Monthly", "Countries", "Products", "Customers (RFM)", "Data provenance"]


# --------------------------------------------------------------------------- look (CSS only)

# 24x24 line icons, used as CSS masks so they take the tab's text colour.
TAB_ICONS = [
    "<path d='M3 11l9-8 9 8M5 10v10h14V10'/>",
    "<path d='M4 20V10M10 20V4M16 20v-7M22 20H2'/>",
    "<circle cx='12' cy='12' r='9'/><path d='M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18'/>",
    "<path d='M12 3l8 4v10l-8 4-8-4V7zM4 7l8 4 8-4M12 11v10'/>",
    "<circle cx='9' cy='8' r='3.5'/><path d='M2 20c0-4 3-6 7-6s7 2 7 6M17 5a3.5 3.5 0 010 7"
    "M22 20c0-3-2-5-4-5.5'/>",
    "<path d='M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z'/><path d='M8.5 12l2.5 2.5 4.5-5'/>",
]

BASE_CSS = """
:root{--rp-bg:#F5F6F8;--rp-surface:#FFFFFF;--rp-head:#F0F2F5;--rp-text:#202938;
--rp-muted:#697586;--rp-line:#E2E6EB;--rp-line2:#CDD3DB;--rp-accent:#356A8A;
--rp-green:#3F7D5C;--rp-amber:#B7791F;--rp-red:#B4443C;
--rp-font:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}
html,body,.stApp,[class*="st-"],button,input,textarea{font-family:var(--rp-font)}
[data-testid="stIconMaterial"]{font-family:"Material Symbols Rounded"!important}
.stApp{background:var(--rp-bg);color:var(--rp-text)}
[data-testid="stHeader"]{background:var(--rp-bg);height:2rem}
[data-testid="stMainBlockContainer"]{padding:3.3rem 1.6rem 2.5rem;max-width:1600px}
[data-testid="stVerticalBlock"]{gap:.8rem}
.stApp h1{font-size:1.2rem;font-weight:600;letter-spacing:0;line-height:1.3;padding:0;margin:0}
.stApp h2,.stApp h3{font-size:1rem;font-weight:600;letter-spacing:0;padding:0}
[data-testid="stCaptionContainer"]{color:var(--rp-muted);font-size:.82rem}
hr{border:0;height:1px;background:var(--rp-line);opacity:1}

/* sidebar: identity, verification status, reload */
section[data-testid="stSidebar"]{background:var(--rp-surface);border-right:1px solid var(--rp-line)}
section[data-testid="stSidebar"][aria-expanded="true"]{width:13.5rem;min-width:13.5rem}
section[data-testid="stSidebar"] [data-testid="stSidebarHeader"]{height:.6rem;padding:0}
section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"]{padding:.4rem .9rem 1rem}
.rp-brand{display:flex;align-items:center;gap:.5rem;font-size:.95rem;font-weight:600;
padding:.1rem 0}
.rp-sep{height:1px;margin:.7rem 0;background:var(--rp-line)}
.rp-status{display:flex;align-items:center;gap:.45rem;font-weight:500;font-size:.82rem;
margin-bottom:.35rem}
.rp-dot{width:.45rem;height:.45rem;border-radius:50%;background:var(--rp-green)}
.rp-dot.warn{background:var(--rp-amber)}
.rp-meta{color:var(--rp-muted);font-size:.74rem;margin:.2rem 0 0 .9rem;word-break:break-all}

/* page header and the data-source notice (neutral, no coloured edge) */
.st-key-baseline,.st-key-segment_note{margin-top:.1rem}
.st-key-baseline [data-testid="stAlert"],.st-key-segment_note [data-testid="stAlert"]{
background:var(--rp-head);border:1px solid var(--rp-line);border-radius:2px;padding:.25rem .7rem}
.st-key-baseline [data-testid="stAlert"] p,.st-key-segment_note [data-testid="stAlert"] p{
color:var(--rp-muted);font-size:.8rem}
.st-key-baseline [data-testid="stAlert"] strong{color:var(--rp-text);font-weight:600}
.st-key-partial [data-testid="stAlert"],.st-key-source_fallback [data-testid="stAlert"]{
background:#FBF5E8;border:1px solid #E6D3A8;
border-radius:2px;padding:.25rem .7rem}
.st-key-partial [data-testid="stAlert"] p,.st-key-source_fallback [data-testid="stAlert"] p{
color:#6B4A0E;font-size:.8rem}
.st-key-baseline [data-testid="stAlertContainer"],
.st-key-segment_note [data-testid="stAlertContainer"],
.st-key-partial [data-testid="stAlertContainer"],
.st-key-source_fallback [data-testid="stAlertContainer"]{background:transparent;padding:0}
[data-testid="stAlert"] [data-testid="stAlertContainer"] svg{display:none}

/* navigation: a flat bar of sections with small line icons */
.stTabs [data-baseweb="tab-list"]{gap:0;background:var(--rp-surface);
border:1px solid var(--rp-line);border-radius:2px;padding:0 .3rem}
.stTabs [data-testid="stTab"]{height:2.4rem;padding:0 .9rem;color:var(--rp-muted);
font-weight:500;font-size:.86rem;border-radius:0}
.stTabs [data-testid="stTab"]:hover{color:var(--rp-text);background:var(--rp-head)}
.stTabs [data-testid="stTab"][aria-selected="true"]{color:var(--rp-accent);font-weight:600}
.stTabs [data-testid="stTab"]::before{content:"";display:inline-block;width:.95rem;height:.95rem;
margin-right:.45rem;background:currentColor;-webkit-mask:var(--ic) center/contain no-repeat;
mask:var(--ic) center/contain no-repeat;flex:none}
.stTabs [data-baseweb="tab-highlight"]{height:2px;background:var(--rp-accent)}
.stTabs [data-baseweb="tab-border"]{background:transparent}
.stTabs [data-baseweb="tab-panel"]{padding-top:.8rem}
[data-testid="stAppDeployButton"]{display:none}

/* section header */
.rp-section{display:flex;align-items:baseline;gap:.8rem;margin:0 0 .1rem}
.rp-section b{font-size:1rem;font-weight:600}
.rp-section span{color:var(--rp-muted);font-size:.82rem}

/* panels: flat, white, one-pixel border, a thin title bar */
[class*="st-key-card_"]{background:var(--rp-surface);border:1px solid var(--rp-line);
border-radius:2px;box-shadow:none;padding:0 .9rem .6rem}
[class*="st-key-card_"] [data-testid="stVerticalBlock"]{gap:.5rem}
.rp-title{font-weight:600;font-size:.86rem;color:var(--rp-text);padding:.55rem .9rem;
margin:0 -.9rem .1rem;border-bottom:1px solid var(--rp-line);background:var(--rp-head)}
.rp-title small{font-weight:400;color:var(--rp-muted);font-size:.78rem;margin-left:.6rem}
.rp-sub{display:none}

/* KPI strip: six flat metrics in one bordered band, separated by hairlines */
.st-key-kpibar{background:var(--rp-surface);border:1px solid var(--rp-line);border-radius:2px;
padding:.2rem 0}
.st-key-kpibar [data-testid="stHorizontalBlock"]{gap:0}
[class*="st-key-kpi_"]{border-left:1px solid var(--rp-line);padding:.15rem .9rem}
.st-key-kpibar [data-testid="stColumn"]:first-child [class*="st-key-kpi_"]{border-left:0}
[class*="st-key-kpi_"] [data-testid="stCaptionContainer"]{font-size:.74rem;line-height:1.3;
padding:0}
[data-testid="stMetric"]{padding:0}
[data-testid="stMetricLabel"] p{color:var(--rp-muted);font-size:.76rem;font-weight:500;
white-space:normal;line-height:1.25}
[data-testid="stMetricValue"]{font-size:1.3rem;font-weight:600;color:var(--rp-text);
line-height:1.3;font-variant-numeric:tabular-nums}

/* key figures list beside the main chart */
.rp-facts{width:100%;border-collapse:collapse;font-size:.84rem}
.rp-facts td{padding:.5rem 0;border-bottom:1px solid var(--rp-line);vertical-align:top}
.rp-facts tr:last-child td{border-bottom:0}
.rp-facts td:first-child{color:var(--rp-muted);padding-right:.8rem}
.rp-facts td:last-child{text-align:right;font-weight:600;font-variant-numeric:tabular-nums;
white-space:nowrap}
.rp-facts small{display:block;color:var(--rp-muted);font-weight:400;font-size:.74rem}
.rp-chip{display:inline-block;padding:.08rem .5rem;border-radius:2px;font-size:.76rem;
border:1px solid var(--rp-line2);color:var(--rp-text);background:var(--rp-surface);
margin-right:.4rem}
.rp-chip.warn{border-color:var(--rp-amber);color:var(--rp-amber)}

/* inline code (hashes, paths, commands) */
.stApp :not(pre)>code{color:var(--rp-text);background:var(--rp-head);
border:1px solid var(--rp-line);border-radius:2px;padding:.03rem .3rem;font-size:.8em}

/* controls */
.stButton button,.stDownloadButton button{border:1px solid var(--rp-line2);
background:var(--rp-surface);color:var(--rp-text);border-radius:2px;font-weight:500;
font-size:.82rem;min-height:2rem;box-shadow:none}
.stButton button:hover{border-color:var(--rp-accent);color:var(--rp-accent);
background:var(--rp-surface)}
.stButton button:focus-visible{outline:2px solid var(--rp-accent);outline-offset:1px}
[data-testid="stTextInputRootElement"],[data-baseweb="select"]>div{background:var(--rp-surface);
border:1px solid var(--rp-line2);border-radius:2px}
[data-testid="stTextInputRootElement"]:focus-within,[data-baseweb="select"]>div:focus-within{
border-color:var(--rp-accent);box-shadow:none}
.stTextInput label p,.stRadio label p,.stSlider label p{color:var(--rp-muted);font-size:.8rem}
[data-testid="stExpander"]{border:1px solid var(--rp-line);border-radius:2px;
background:var(--rp-surface)}
[data-testid="stDataFrame"]{border:1px solid var(--rp-line);border-radius:2px;overflow:hidden}
@media (max-width:1100px){
[data-testid="stHorizontalBlock"]{flex-wrap:wrap}
[data-testid="stColumn"]{min-width:min(100%,12rem)}
[class*="st-key-kpi_"]{border-left:0;border-top:1px solid var(--rp-line)}}
@media (max-width:900px){
[data-testid="stMainBlockContainer"]{padding:3.3rem .8rem 2rem}
.stTabs [data-baseweb="tab-list"]{overflow-x:auto}}
"""


def _tab_icon_css() -> str:
    rules = []
    for index, body in enumerate(TAB_ICONS, start=1):
        svg = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' "
            "stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'>"
            f"{body}</svg>"
        )
        rules.append(
            f'.stTabs [role="tablist"] [data-testid="stTab"]:nth-of-type({index})'
            f'{{--ic:url("data:image/svg+xml;utf8,{svg}")}}'
        )
    return "\n".join(rules)


def inject_style() -> None:
    st.markdown(f"<style>{BASE_CSS}\n{_tab_icon_css()}</style>", unsafe_allow_html=True)


LOGO = (
    '<svg width="20" height="20" viewBox="0 0 32 32" aria-hidden="true"><rect x="1" y="1" '
    'width="30" height="30" rx="3" fill="#356A8A"/><path d="M6 18h5l3-8 4 13 3-6h5" fill="none" '
    'stroke="#FFFFFF" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


def esc(text: object) -> str:
    return html.escape(str(text))


def separator() -> None:
    st.markdown('<div class="rp-sep"></div>', unsafe_allow_html=True)


@contextmanager
def card(key: str, title: str | None = None, subtitle: str | None = None) -> Iterator[None]:
    """A flat panel; ``key`` becomes the ``st-key-card_<key>`` class the CSS styles."""
    with st.container(border=True, key=f"card_{key}"):
        if title:
            sub = f"<small>{esc(subtitle)}</small>" if subtitle else ""
            st.markdown(f'<div class="rp-title">{esc(title)}{sub}</div>', unsafe_allow_html=True)
        yield


def section(title: str, description: str) -> None:
    st.markdown(f'<div class="rp-section"><b>{esc(title)}</b><span>{esc(description)}</span></div>',
                unsafe_allow_html=True)


def kpi(key: str, label: str, value: str, note: str, help_text: str) -> None:
    with st.container(key=f"kpi_{key}"):
        st.metric(label, value, help=help_text)
        st.caption(note)


def facts(rows: list[tuple[str, str, str]]) -> str:
    """A compact label / value list: (label, value, small explanation)."""
    body = "".join(
        f"<tr><td>{esc(label)}<small>{esc(note)}</small></td><td>{esc(value)}</td></tr>"
        for label, value, note in rows
    )
    return f'<table class="rp-facts">{body}</table>'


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


@st.cache_data(show_spinner="Querying Hive: one connection, five read-only queries...",
               max_entries=2)
def _hive_outcome(key: tuple, nonce: int) -> tuple[str, object]:
    """One Hive load, cached for the session of the dashboard, failures included.

    A failed attempt is cached too, so a rerun (a click on a widget) does not reconnect; the
    Refresh / Retry button clears the cache. ``nonce`` only distinguishes refreshes.
    """
    try:
        return "ok", hs.load_hive_data(hs.HiveConnection(*key))
    except hs.HiveUnavailable as exc:
        return "unavailable", str(exc)
    except (hs.HiveQueryError, OSError) as exc:
        return "error", str(exc)


@dataclasses.dataclass(frozen=True)
class Source:
    """Where the displayed figures come from: ``kind`` is "hive", "python" or "fallback"."""

    data: ReferenceData
    kind: str
    problem: str | None = None  # why Hive was not used (kind == "fallback")


def default_choice() -> str:
    return PYTHON_BASELINE if os.environ.get(SOURCE_ENV, "hive").strip().lower() == "python" \
        else LIVE_HIVE


def load_python(directory: Path, hive_problem: str | None = None) -> ReferenceData:
    try:
        return _load(str(directory), _signature(directory))
    except (ReferenceDataError, OSError) as exc:
        if hive_problem:
            st.error(f"Live Hive is unavailable: {hive_problem}")
        stop_with_problem(exc, directory)
        raise  # unreachable: stop_with_problem stops the script


def resolve_source(choice: str) -> Source:
    directory = dd.default_reference_dir()
    if choice != LIVE_HIVE:
        return Source(load_python(directory), "python")
    conn = hs.HiveConnection.from_settings()
    status, payload = _hive_outcome(dataclasses.astuple(conn), st.session_state.get("nonce", 0))
    if status == "ok":
        return Source(payload, "hive")
    problem = public_message(RuntimeError(payload), directory)
    return Source(load_python(directory, problem), "fallback", problem)


def public_message(exc: Exception, directory: Path) -> str:
    """The error text with local absolute paths replaced, so none reaches the page."""
    text = str(exc)
    for raw, shown in ((str(directory), "<reference dir>"), (str(dd.project_root()), "<project>"),
                       (str(Path.home()), "~")):
        text = text.replace(raw, shown)
    return text


def stop_with_problem(exc: Exception, directory: Path) -> None:
    st.error(f"Reference data problem: {public_message(exc, directory)}")
    st.markdown("Create or refresh the exports from the cleaned dataset, then reload this page:")
    st.code(EXPORT_COMMAND, language="bash")
    st.stop()


# --------------------------------------------------------------------------- charts


def themed(chart: alt.TopLevelMixin) -> alt.TopLevelMixin:
    """Shared chart styling. Presentation only; the encodings are untouched."""
    return (
        chart.configure(background="transparent", font="Inter, -apple-system, Segoe UI, sans-serif")
        .configure_view(stroke=None)
        .configure_axis(labelColor=MUTED, titleColor=MUTED, gridColor=GRID, domainColor="#CDD3DB",
                        tickColor="#CDD3DB", labelFontSize=11, titleFontSize=11,
                        titleFontWeight="normal")
        .configure_axisX(grid=False)
        .configure_legend(labelColor=MUTED, titleColor=MUTED, orient="top", direction="horizontal",
                          labelFontSize=11, symbolType="circle", padding=4)
        .configure_title(color=TEXT, fontSize=12, anchor="start", fontWeight="normal")
    )


def show_chart(chart: alt.TopLevelMixin) -> None:
    st.altair_chart(themed(chart), width="stretch", theme=None)


def pick_count(label: str, total: int, default: int, low: int = 3) -> int:
    """A 'how many to chart' slider that also copes with very small tables."""
    if total <= low:
        return total
    return st.slider(label, low, total, min(default, total))


def with_period(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    out["Period"] = out["is_partial_month"].map({False: PERIODS[0], True: PERIODS[1]})
    return out


def month_bars(frame: pd.DataFrame, column: str, title: str, fmt: str,
               color: str = QUANTITY) -> alt.Chart:
    names = frame["label"].tolist()
    kept = json.dumps(names[::4] + ([names[-1]] if names and (len(names) - 1) % 4 else []))
    thin_labels = f"width < {NARROW_PLOT} && indexof({kept}, datum.value) < 0 ? '' : datum.label"
    return (
        alt.Chart(with_period(frame))
        .mark_bar()
        .encode(
            # On a narrow plot only every 4th month label and the last (partial) one are printed;
            # every bar and its tooltip (exact month) stay. Wider plots print all labels.
            x=alt.X("label:N", sort=None, title=None,
                    axis=alt.Axis(labelAngle=-45, labelOverlap=False, labelExpr=thin_labels)),
            y=alt.Y(f"{column}:Q", title=title),
            color=alt.Color(
                "Period:N",
                scale=alt.Scale(domain=PERIODS, range=[color, AMBER]),
                legend=alt.Legend(title=None),
            ),
            tooltip=[
                alt.Tooltip("label:N", title="Month"),
                alt.Tooltip(f"{column}:Q", title=title, format=fmt),
            ],
        )
        .properties(height=300)
    )


def revenue_trend(frame: pd.DataFrame, height: int = 320) -> alt.LayerChart:
    """Gross revenue per month: straight segments between the real monthly points (no
    smoothing, no fill), with partial months marked in amber."""
    data = with_period(frame)
    x = alt.X("label:N", sort=None, title=None, axis=alt.Axis(labelAngle=-45))
    y = alt.Y("gross_revenue:Q", title="Gross valid-sale revenue", axis=alt.Axis(format="~s"))
    base = alt.Chart(data).encode(x=x, y=y)
    line = base.mark_line(interpolate="linear", color=REVENUE, strokeWidth=1.75)
    points = base.mark_point(filled=True, size=45, opacity=1).encode(
        color=alt.Color(
            "Period:N", scale=alt.Scale(domain=PERIODS, range=[REVENUE, AMBER]),
            legend=alt.Legend(title=None),
        ),
        tooltip=[alt.Tooltip("label:N", title="Month"),
                 alt.Tooltip("gross_revenue:Q", title="Gross revenue", format=",.2f"),
                 alt.Tooltip("Period:N", title="Period")],
    )
    return (line + points).properties(height=height)


def horizontal_bars(frame: pd.DataFrame, label: str, value: str, title: str,
                    color: str | None = None, bar_color: str = REVENUE) -> alt.Chart:
    encode = {
        "y": alt.Y(f"{label}:N", sort=None, title=None),
        "x": alt.X(f"{value}:Q", title=title, axis=alt.Axis(labelFlush=True, titleAnchor="end")),
        "tooltip": [alt.Tooltip(f"{label}:N", title="Item"),
                    alt.Tooltip(f"{value}:Q", title=title, format=",.2f")],
    }
    if color:
        encode["color"] = alt.Color(
            f"{color}:N", legend=alt.Legend(title=color),
            scale=alt.Scale(domain=["No", "Yes"], range=[bar_color, AMBER]),
        )
    height = 26 * max(len(frame), 1) + 60
    # Right padding and flush end labels keep the axis title and last tick inside the card.
    return (alt.Chart(frame).mark_bar(color=bar_color).encode(**encode)
            .properties(height=height, padding={"left": 5, "top": 5, "right": 32, "bottom": 5}))


def score_bars(counts: pd.DataFrame, letter: str, name: str, color: str,
               height: int = 240, titled: bool = True) -> alt.Chart:
    frame = counts[[letter]].reset_index().rename(columns={letter: "Customers"})
    frame["score"] = frame["score"].astype(str)
    return (
        alt.Chart(frame).mark_bar(color=color)
        .encode(
            x=alt.X("score:N", title=f"{letter} score (5 = best)", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("Customers:Q", title="Customers"),
            tooltip=["score:N", alt.Tooltip("Customers:Q", format=",")],
        ).properties(title=f"{name} score distribution" if titled else "", height=height)
    )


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
    section("Overview", "Valid-sale revenue, volume and customer attribution")
    with st.container(key="kpibar"):
        top = st.columns(6, gap="small")
        with top[0]:
            kpi("revenue", "Valid-sale revenue", money(derived.valid_sale_revenue),
                "Line revenue summed over valid sales.",
                "Sum of line revenue over valid-sale rows (is_valid_sale) in the manifest summary.")
        with top[1]:
            kpi("rows", "Valid-sale rows", whole(summary["valid_sale_rows"]),
                "Ordinary sales, quantity and price above zero.",
                "Rows that are ordinary sales with quantity > 0 and unit price > 0.")
        with top[2]:
            kpi("units", "Valid units", whole(summary["valid_units"]),
                "Quantity summed over valid sales.", "Sum of quantity over valid-sale rows.")
        with top[3]:
            kpi("customers", "Known customers", whole(len(data.customers)),
                "Distinct customer ids with a valid sale.",
                "Distinct customer ids with at least one valid sale.")
        with top[4]:
            kpi("attributed", "Customer-attributed revenue", money(derived.known_customer_revenue),
                "Sum of customer monetary values (RFM).",
                "Sum of customer monetary values in the RFM export.")
        with top[5]:
            kpi("unattributed", "Unattributed revenue (derived)",
                money(derived.unattributed_revenue),
                "Valid-sale revenue minus attributed revenue.", derived.note)

    frame = dd.monthly_chart_frame(data.monthly)
    main, side = st.columns([3, 1], gap="medium")
    with main, card("trend", "Monthly gross revenue", "valid sales only, one point per month"):
        if frame.empty:
            st.info("The monthly export has no rows.")
        else:
            show_chart(revenue_trend(frame, height=300))
            st.caption("Amber marks a partial month: it does not cover the whole month, so it "
                       "is not comparable with complete months. Details on the Monthly tab.")
    with side, card("insights", "Key figures"):
        rows = []
        if derived.valid_sale_revenue > 0:
            known = derived.known_customer_revenue / derived.valid_sale_revenue * 100
            unknown = derived.unattributed_revenue / derived.valid_sale_revenue * 100
            rows.append(("Attributed to customers", f"{known:.1f}%",
                         "Share of valid-sale revenue on rows with a customer id."))
            rows.append(("Unattributed (derived)", f"{unknown:.1f}%",
                         "Valid-sale revenue on rows with no customer id."))
        if not frame.empty:
            partial = int(frame["is_partial_month"].sum())
            note = f"{partial} partial" if partial else "all complete"
            rows.append(("Months covered", whole(len(frame)), note + "."))
        st.markdown(facts(rows), unsafe_allow_html=True)
    if derived.valid_sale_revenue > 0:
        share = derived.unattributed_revenue / derived.valid_sale_revenue * 100
        st.caption(
            f"Unattributed revenue is derived, not exported: total valid-sale revenue minus the "
            f"revenue attributed to known customers. It is the valid-sale revenue of rows with "
            f"no customer id ({share:.1f}% of the total), and it is never assigned to a customer."
        )
    st.caption(CURRENCY_NOTE)

    left, middle, right = st.columns(3, gap="medium")
    with left, card("top_countries", "Top countries", "gross valid-sale revenue"):
        if data.countries.empty:
            st.info("The country export has no rows.")
        else:
            top = dd.country_chart_frame(data.countries, min(5, len(data.countries)))
            show_chart(horizontal_bars(top, "country", "gross_revenue", "Gross revenue"))
    with middle, card("top_products", "Top products", "by revenue rank"):
        if data.products.empty:
            st.info("The product export has no rows.")
        else:
            top = dd.top_products_chart_frame(data.products, min(5, len(data.products)))
            top["label"] = top["label"].str.slice(0, 18)
            show_chart(horizontal_bars(top, "label", "gross_revenue", "Gross revenue",
                                       bar_color=SLATE))
    with right, card("spend_scores", "Customer spend scores", "customers per M score"):
        if data.customers.empty:
            st.info("The RFM export has no rows.")
        else:
            counts = dd.rfm_score_counts(data.customers)
            show_chart(score_bars(counts, "M", "Monetary", CUSTOMERS, height=185, titled=False))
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
    section("Monthly revenue", "Gross valid-sale revenue, volume and cancellations by month")
    frame = dd.monthly_chart_frame(data.monthly)
    if frame.empty:
        st.info("The monthly export has no rows.")
        return
    partial = frame.loc[frame["is_partial_month"], "month"].tolist()
    note = ""
    if partial:
        latest = data.manifest["summary"].get("rfm_snapshot_date")
        detail = ""
        if latest:
            last_sale = date.fromisoformat(latest) - timedelta(days=1)
            detail = f" The latest valid sale is dated {last_sale.isoformat()}."
        note = (
            f"Partial month: {', '.join(partial)}. The data does not cover the whole month, so "
            f"its total is not comparable with complete months (a lower figure is not a "
            f"decline).{detail}"
        )
    with card("monthly_revenue", "Gross valid-sale revenue", "one point per month"):
        show_chart(revenue_trend(frame, height=340))
        if note:
            with st.container(key="partial"):
                st.warning(note)
    frame["valid_invoices"] = data.monthly["valid_invoices"].to_numpy()
    frame["valid_units"] = data.monthly["valid_units"].to_numpy()
    left, right = st.columns(2, gap="medium")
    with left, card("monthly_invoices", "Valid invoices"):
        show_chart(month_bars(frame, "valid_invoices", "Valid invoices", ",.0f", QUANTITY))
    with right, card("monthly_units", "Valid units"):
        show_chart(month_bars(frame, "valid_units", "Valid units", ",.0f", QUANTITY))
    with card("monthly_table", "Monthly table"):
        show_table(data.monthly, MONTHLY_LABELS)
    st.caption(
        "Gross revenue counts valid sales only. Cancellations are reported separately, counted in "
        "the month of the cancellation row. 'Gross + cancellations' is plain addition and is "
        "**not** net revenue: cancellations are not linked to the invoices they reverse and can "
        "fall in a later month. Average order value = gross revenue / valid invoices."
    )


def render_countries(data: ReferenceData) -> None:
    section("Country sales", "Revenue and volume by country")
    countries = data.countries
    if countries.empty:
        st.info("The country export has no rows.")
        return
    with card("country_chart", "Revenue by country", "ranked by gross valid-sale revenue"):
        count = pick_count("Countries in the chart", len(countries), 10)
        frame = dd.country_chart_frame(countries, count)
        show_chart(horizontal_bars(frame, "country", "gross_revenue", "Gross valid-sale revenue"))
    with card("country_table", "All countries"):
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
    section("Products", "Revenue and units by stock code")
    products = data.products
    if products.empty:
        st.info("The product export has no rows.")
        return
    with card("product_filters", "Filters"):
        radio_col, search_col = st.columns([3, 2], gap="medium")
        with radio_col:
            mode = st.radio("Stock codes", CODE_MODES, horizontal=True)
        with search_col:
            query = st.text_input("Search stock code or description", "").strip()
    flagged = products["is_alpha_only_code"]
    pool = {CODE_MODES[0]: products, CODE_MODES[1]: products[~flagged],
            CODE_MODES[2]: products[flagged]}[mode]
    if query:
        match = pool["stock_code"].str.contains(query, case=False, regex=False, na=False) | pool[
            "description"
        ].str.contains(query, case=False, regex=False, na=False)
        pool = pool[match]
    if pool.empty:
        st.info("No stock codes match the current filter.")
    else:
        with card("product_chart", "Top products", "ranked by gross valid-sale revenue"):
            count = pick_count("Products in the chart", len(pool), 15, low=3)
            chart = dd.top_products_chart_frame(pool, count)
            chart["Alphabetic-only"] = chart["is_alpha_only_code"].map({False: "No", True: "Yes"})
            show_chart(horizontal_bars(chart, "label", "gross_revenue",
                                       "Gross valid-sale revenue", color="Alphabetic-only"))
        st.caption(f"Showing {len(pool):,} of {len(products):,} stock codes, by revenue rank.")
        with card("product_table", "Product table"):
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
        x=alt.X("F score:O", title="F score (5 = most frequent)", axis=alt.Axis(labelAngle=0)),
        y=alt.Y("R score:O", sort="descending", title="R score (5 = most recent)"),
    )
    cells = base.mark_rect(stroke="#FFFFFF", strokeWidth=1).encode(
        color=alt.Color("Customers:Q", legend=None,
                        scale=alt.Scale(range=["#EAF0F5", "#9DB7CA", ACCENT])),
        tooltip=["R score:O", "F score:O", alt.Tooltip("Customers:Q", format=",")],
    )
    text = base.mark_text().encode(
        text=alt.Text("Customers:Q", format=","),
        color=alt.condition(alt.datum.Customers > top / 2, alt.value("#FFFFFF"),
                            alt.value(TEXT)),
    )
    return (cells + text).properties(height=300)


def render_customers(data: ReferenceData) -> None:
    section("Customers (RFM)", "Recency, frequency and monetary scores per customer")
    snapshot = data.manifest["summary"].get("rfm_snapshot_date") or "the snapshot date"
    with card("rfm_guide", "How the scores work"):
        st.markdown(
            f"- **Recency:** days from a customer's latest valid sale to the snapshot date "
            f"({snapshot}, the day after the latest valid sale). Lower is better, so **R score 5 "
            f"= most recent**.\n"
            "- **Frequency:** distinct valid invoices. Higher is better, so **F score 5 = most "
            "frequent**.\n"
            "- **Monetary:** sum of valid-sale revenue. Cancellations are not netted. Higher is "
            "better, so **M score 5 = highest spend**.\n"
            "- **Scores 1-5:** based on the share of customers with a strictly worse value. "
            "Equal values always share a score, so when many customers tie (for example, "
            "one-invoice customers) the score groups are not equal in size."
        )
    with st.container(key="segment_note"):
        st.info(SEGMENT_NOTE)
    if data.customers.empty:
        st.info("The RFM export has no rows.")
        return
    counts = dd.rfm_score_counts(data.customers)
    columns = st.columns(3, gap="medium")
    for column, letter, name, color in zip(
        columns, "RFM", ("Recency", "Frequency", "Monetary"), (ACCENT, SLATE, GREEN), strict=True
    ):
        with column, card(f"rfm_{letter.lower()}"):
            show_chart(score_bars(counts, letter, name, color))
    with card("rfm_matrix", "Customers by R and F score", "customers in each cell"):
        show_chart(rf_heatmap(dd.rfm_rf_matrix(data.customers)))
    with card("rfm_table", "Customer table"):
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


def render_provenance_hive(data: ReferenceData) -> None:
    info = data.hive or {}
    section("Data provenance", "Where these figures come from and how they were produced")
    st.caption("Every figure on this dashboard is the result of a read-only query run against "
               "HiveServer2 at the time shown. No Python reference file is read in this mode.")
    st.markdown(
        f'<span class="rp-chip">Live Hive query results</span>'
        f'<span class="rp-chip">{len(info.get("rows", {}))} result sets and a summary query</span>',
        unsafe_allow_html=True,
    )
    left, right = st.columns(2, gap="medium")
    with left, card("prov_hive_source", "Query source"):
        st.markdown(
            f"- **Last successful refresh (UTC):** `{info.get('queried_at_utc')}`\n"
            f"- **HiveServer2:** `{info.get('endpoint')}` (read-only queries as user "
            f"`{info.get('user')}`, no password)\n"
            f"- **Database:** `{info.get('database')}`\n"
            f"- **Base table:** `{info.get('table')}` ({whole(info.get('table_rows', 0))} rows)\n"
            f"- **Tool:** Beeline, one session for all queries"
        )
    with right, card("prov_hive_checks", "Checks applied to this load"):
        st.dataframe(
            pd.DataFrame([{"Check": name, "Result": "pass" if ok else "FAIL"}
                          for name, ok in info.get("load_checks", [])]),
            hide_index=True, width="stretch",
        )
        st.caption("The 27 reconciliation checks against the Python reference are run separately "
                   "with `retailpulse hive compare` (see docs/hive.md); the dashboard does not "
                   "run them.")
    views = info.get("views", {})
    result_sets = pd.DataFrame(
        [{"Result set": key, "Hive view": view, "Rows": info.get("rows", {}).get(key)}
         for view, key in views.items()]
    )
    with card("prov_hive_results", "Result sets and the queries that produced them"):
        st.dataframe(result_sets, hide_index=True, width="stretch")
        st.markdown("Queries: " + ", ".join(f"`{q}`" for q in info.get("queries", [])))
        with st.expander("Summary query (read-only)"):
            st.code(info.get("summary_sql", ""), language="sql")


def render_provenance(data: ReferenceData) -> None:
    if data.source == "hive":
        render_provenance_hive(data)
        return
    manifest, source = data.manifest, data.manifest["source"]
    section("Data provenance", "Where these figures come from and how they were verified")
    st.caption("The files were checked against the manifest's SHA-256 hashes, headers and row "
               "counts before use.")
    checks = pd.DataFrame(
        [
            {"Check": c["name"], "Expected": c["expected"], "Actual": c["actual"],
             "Result": "pass" if c["passed"] else "FAIL"}
            for c in manifest["checks"]
        ]
    )
    passed = int((checks["Result"] == "pass").sum())
    chip = "" if passed == len(checks) else " warn"
    st.markdown(
        f'<span class="rp-chip">{len(manifest["exports"])} export files verified</span>'
        f'<span class="rp-chip{chip}">{passed} of {len(checks)} recorded checks pass</span>',
        unsafe_allow_html=True,
    )
    left, right = st.columns(2, gap="medium")
    with left, card("prov_source", "Source dataset"):
        st.markdown(
            f"- **Source dataset:** `{source['path']}` ({whole(source['rows'])} rows)\n"
            f"- **Source SHA-256:** `{source['sha256']}`\n"
            f"- **Generated (UTC):** `{manifest['generated_at_utc']}`\n"
            f"- **Reference module:** `{manifest.get('reference_module', 'unknown')}`\n"
            f"- **Regenerate with:** `{manifest.get('regenerate', EXPORT_COMMAND)}`"
        )
    with right, card("prov_fresh", "Source freshness"):
        st.caption("Hashes the cleaned CSV once and compares it with the recorded hash. It is "
                   "not run automatically because the file is large.")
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
    exports = pd.DataFrame(
        [
            {"File": name, "Reference function": info.get("reference_function"),
             "Rows": info["rows"], "Columns": len(info["columns"]), "SHA-256": info["sha256"]}
            for name, info in manifest["exports"].items()
        ]
    )
    with card("prov_exports", "Export files"):
        st.dataframe(exports, hide_index=True, width="stretch")
    with card("prov_checks", f"Validation checks recorded at export ({len(checks)})"):
        st.dataframe(checks, hide_index=True, width="stretch")
    with st.expander("Diagnostics: tool versions used for the export", expanded=False):
        st.json(manifest.get("package_versions", {}))


def sidebar_head() -> str:
    """Brand and the data-source choice; returns the chosen source (rendered before loading)."""
    with st.sidebar:
        st.markdown(f'<div class="rp-brand">{LOGO}<span>RetailPulse</span></div>',
                    unsafe_allow_html=True)
        separator()
        choice = st.radio(
            "Data source", SOURCE_CHOICES, index=SOURCE_CHOICES.index(default_choice()),
            key="source_choice",
            help="Live Hive runs read-only queries against HiveServer2. The Python reference "
                 "baseline reads the exports in data/reference; those are not Hive results.",
        )
    return choice


def refresh_hive() -> None:
    st.cache_data.clear()
    st.session_state["nonce"] = st.session_state.get("nonce", 0) + 1
    st.session_state.pop("source_status", None)
    st.rerun()


def sidebar_status(source: Source) -> None:
    data = source.data
    with st.sidebar:
        separator()
        if source.kind == "hive":
            st.markdown(
                '<div class="rp-status"><span class="rp-dot"></span>Live Hive connected</div>'
                f'<div class="rp-meta">Last refresh (UTC)<br>{esc(data.hive["queried_at_utc"])}'
                "</div>",
                unsafe_allow_html=True,
            )
            separator()
            if st.button("Refresh from Hive", help="Run the Hive queries again."):
                refresh_hive()
            return
        if source.kind == "fallback":
            st.markdown('<div class="rp-status"><span class="rp-dot warn"></span>'
                        "Hive unavailable</div>", unsafe_allow_html=True)
            if st.button("Retry Hive connection", help="Try HiveServer2 again."):
                refresh_hive()
        st.markdown(
            '<div class="rp-status"><span class="rp-dot"></span>Reference exports verified</div>'
            f'<div class="rp-meta">Generated (UTC)<br>{esc(data.manifest["generated_at_utc"])}'
            "</div>",
            unsafe_allow_html=True,
        )
        separator()
        if st.button("Reload data", help="Clear the cache and re-verify the exports."):
            st.cache_data.clear()
            st.session_state.pop("source_status", None)
            st.rerun()


# --------------------------------------------------------------------------- app


def render_header(source: Source) -> None:
    st.title("RetailPulse")
    st.caption("Retail analytics on the UCI Online Retail dataset")
    if source.kind == "hive":
        info = source.data.hive or {}
        with st.container(key="baseline"):
            st.info(
                f"**Data source: Live Hive.** Query results from HiveServer2, database "
                f"`{info.get('database')}`, last refreshed {info.get('queried_at_utc')} UTC."
            )
    elif source.kind == "fallback":
        with st.container(key="source_fallback"):
            st.warning(
                "**Data source: Python reference baseline (fallback).** Live Hive is "
                f"unavailable: {source.problem} Start the existing containers with "
                f"`{START_COMMAND}`, then use Retry Hive connection. These figures are not Hive "
                "query results."
            )
    else:
        with st.container(key="baseline"):
            st.info(NOTICE)


def main() -> None:
    st.set_page_config(page_title="RetailPulse", layout="wide")
    inject_style()
    choice = sidebar_head()
    source = resolve_source(choice)
    render_header(source)
    sidebar_status(source)
    tabs = st.tabs(SECTIONS)
    for tab, render in zip(
        tabs,
        (render_overview, render_monthly, render_countries, render_products, render_customers,
         render_provenance),
        strict=True,
    ):
        with tab:
            render(source.data)


main()
