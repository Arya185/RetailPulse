from decimal import Decimal

import pandas as pd
import pytest

from retailpulse.analytics.reference import (
    COUNTRY_COLUMNS,
    MISSING_COUNTRY,
    country_sales,
)
from retailpulse.preprocessing.clean import clean_dataframe
from tests.unit.helpers import make_raw

D = Decimal


def cleaned(rows):
    return clean_dataframe(make_raw(rows)).clean


def by_country(df):
    return country_sales(df).set_index("country")


@pytest.fixture
def rows():
    return [
        # UK: two invoices, two known customers + one sale with no customer id
        ["1001", "A", "X", 2, "2011-01-03 08:00:00", 5.00, "c1", "United Kingdom"],  # 10.00
        ["1001", "B", "Y", 1, "2011-01-03 08:00:00", 2.50, "c1", "United Kingdom"],  # 2.50
        ["1002", "A", "X", 4, "2011-01-04 09:00:00", 1.25, "c2", "United Kingdom"],  # 5.00
        ["1003", "A", "X", 3, "2011-01-05 09:00:00", 1.00, None, "United Kingdom"],  # 3.00
        # France
        ["2001", "A", "X", 10, "2011-01-06 10:00:00", 3.00, "c3", "France"],  # 30.00
        # Unspecified / European Community are kept as ordinary values
        ["3001", "A", "X", 1, "2011-01-07 10:00:00", 8.00, "c4", "Unspecified"],  # 8.00
        ["4001", "A", "X", 1, "2011-01-08 10:00:00", 4.50, "c5", "European Community"],  # 4.50
        # Invalid rows and a cancellation: no effect on gross
        ["1004", "Z", "BAD", -2, "2011-01-09 10:00:00", 9.00, "c1", "United Kingdom"],
        ["1005", "Z", "FREE", 5, "2011-01-09 10:00:00", 0.00, "c1", "United Kingdom"],
        ["C1006", "A", "X", -1, "2011-01-10 10:00:00", 5.00, "c1", "United Kingdom"],
    ]


def test_columns_and_sort_order(rows):
    out = country_sales(cleaned(rows))
    assert list(out.columns) == COUNTRY_COLUMNS
    # revenue: France 30.00, UK 20.50, Unspecified 8.00, EC 4.50
    expected = ["France", "United Kingdom", "Unspecified", "European Community"]
    assert out["country"].tolist() == expected


def test_multiple_countries_aggregate_exactly(rows):
    t = by_country(cleaned(rows))
    uk = t.loc["United Kingdom"]
    assert uk["gross_revenue"] == D("20.50")  # 10.00 + 2.50 + 5.00 + 3.00
    assert uk["valid_invoices"] == 3 and uk["valid_units"] == 10
    fr = t.loc["France"]
    assert (fr["gross_revenue"], fr["valid_invoices"], fr["valid_units"]) == (D("30.00"), 1, 10)


def test_missing_customer_ids_kept_in_totals_not_in_known_customers(rows):
    uk = by_country(cleaned(rows)).loc["United Kingdom"]
    assert uk["known_customers"] == 2  # c1, c2; the sale with no id is not counted
    assert uk["valid_invoices"] == 3  # but its invoice 1003 is


def test_invalid_rows_and_cancellations_do_not_affect_gross(rows):
    uk = by_country(cleaned(rows)).loc["United Kingdom"]
    assert uk["gross_revenue"] == D("20.50")  # unchanged by -18.00, 0.00 and -5.00 rows
    assert uk["valid_units"] == 10


def test_duplicate_invoice_lines_count_one_invoice(rows):
    t = by_country(cleaned(rows))
    assert t.loc["United Kingdom", "valid_invoices"] == 3  # 1001 has two lines


def test_unspecified_and_european_community_preserved(rows):
    t = by_country(cleaned(rows))
    assert t.loc["Unspecified", "gross_revenue"] == D("8.00")
    assert t.loc["European Community", "gross_revenue"] == D("4.50")


def test_revenue_share_is_percent_of_total_valid_revenue(rows):
    t = by_country(cleaned(rows))
    # total = 30.00 + 20.50 + 8.00 + 4.50 = 63.00
    assert t.loc["France", "revenue_share_pct"] == D("47.6190")  # 30 / 63
    assert t.loc["United Kingdom", "revenue_share_pct"] == D("32.5397")  # 20.5 / 63
    assert t.loc["Unspecified", "revenue_share_pct"] == D("12.6984")  # 8 / 63
    assert t.loc["European Community", "revenue_share_pct"] == D("7.1429")  # 4.5 / 63
    assert t["revenue_share_pct"].sum() == D("100.0000")


def test_share_rounds_half_up_to_four_decimals_at_output():
    df = cleaned([["1", "A", "X", 1, "2011-01-01 08:00:00", 1.00, "1", "A-land"],
                  ["2", "A", "X", 1, "2011-01-01 08:00:00", 2.00, "1", "B-land"]])
    t = by_country(df)
    assert t.loc["A-land", "revenue_share_pct"] == D("33.3333")
    assert t.loc["B-land", "revenue_share_pct"] == D("66.6667")


@pytest.mark.parametrize("bad_country", [None, "", "   "])
def test_null_or_blank_country_reported_as_missing_not_dropped(bad_country):
    df = cleaned([["1", "A", "X", 1, "2011-01-01 08:00:00", 4.00, "1", "UK"],
                  ["2", "A", "X", 1, "2011-01-01 08:00:00", 1.00, "2", bad_country]])
    t = by_country(df)
    assert t.loc[MISSING_COUNTRY, "gross_revenue"] == D("1.00")
    assert t["gross_revenue"].sum() == D("5.00")


def test_country_without_valid_sales_still_listed_with_zero():
    df = cleaned([["1", "A", "X", 1, "2011-01-01 08:00:00", 4.00, "1", "UK"],
                  ["C2", "A", "X", -1, "2011-01-02 08:00:00", 4.00, "1", "Norway"]])
    t = by_country(df)
    assert t.loc["Norway", "gross_revenue"] == D("0.00")
    counts = t.loc["Norway", ["valid_invoices", "valid_units", "known_customers"]]
    assert counts.tolist() == [0, 0, 0]
    assert t.loc["Norway", "revenue_share_pct"] == D("0.0000")


def test_zero_total_valid_revenue_gives_no_share():
    df = cleaned([["C1", "A", "X", -1, "2011-01-01 08:00:00", 4.00, "1", "UK"],
                  ["2", "A", "X", 1, "2011-01-01 08:00:00", 0.00, "1", "France"]])
    out = country_sales(df)
    assert len(out) == 2
    assert out["gross_revenue"].tolist() == [D("0.00"), D("0.00")]
    assert out["revenue_share_pct"].tolist() == [None, None]


def test_exact_money_aggregation_no_float_drift():
    df = cleaned([["1", "A", "X", 1, "2011-01-01 08:00:00", 0.10, "1", "UK"],
                  ["2", "A", "X", 1, "2011-01-01 08:00:00", 0.20, "2", "UK"],
                  ["3", "A", "X", 3, "2011-01-01 08:00:00", 0.10, "3", "UK"]])
    gross = by_country(df).loc["UK", "gross_revenue"]
    assert gross == D("0.60") and isinstance(gross, Decimal) and str(gross) == "0.60"


def test_totals_reconcile_with_monthly_reference(rows):
    from retailpulse.analytics.reference import monthly_revenue

    df = cleaned(rows)
    assert country_sales(df)["gross_revenue"].sum() == monthly_revenue(df)["gross_revenue"].sum()


def test_empty_input(rows):
    out = country_sales(cleaned(rows).iloc[0:0])
    assert out.empty and list(out.columns) == COUNTRY_COLUMNS


def test_not_whole_cents_reported_not_corrected(rows):
    df = cleaned(rows).copy()
    df.loc[0, "line_revenue"] = 10.004
    with pytest.raises(ValueError, match="not whole cents"):
        country_sales(df)


def test_missing_required_column_reported(rows):
    with pytest.raises(ValueError, match="country"):
        country_sales(cleaned(rows).drop(columns=["country"]))


def test_input_not_modified(rows):
    df = cleaned(rows)
    before = df.copy()
    country_sales(df)
    pd.testing.assert_frame_equal(df, before)
