from decimal import Decimal

import pandas as pd
import pytest

from retailpulse.analytics.reference import (
    MONTHLY_COLUMNS,
    line_revenue_to_cents,
    monthly_revenue,
)
from retailpulse.preprocessing.clean import clean_dataframe
from tests.unit.helpers import make_raw

D = Decimal


def cleaned(rows):
    return clean_dataframe(make_raw(rows)).clean


def by_month(df):
    return monthly_revenue(df).set_index("month")


@pytest.fixture
def rows():
    return [
        # 2010-12: two valid invoices, two known customers
        ["536365", "A1", "HEART", 6, "2010-12-01 08:26:00", 2.55, "17850", "UK"],
        ["536365", "A2", "LANTERN", 6, "2010-12-01 08:26:00", 3.39, "17850", "UK"],
        ["536366", "A3", "BOXES", 2, "2010-12-02 09:00:00", 7.65, "13047", "France"],
        # 2011-01: valid sale w/o customer, cancellation, invalid rows
        ["536400", "B1", "MUG", 4, "2011-01-05 10:00:00", 1.25, None, "UK"],
        ["C536401", "B1", "MUG", -1, "2011-01-06 11:00:00", 1.25, "17850", "UK"],
        ["536402", "B2", "BROKEN", -5, "2011-01-07 12:00:00", 1.00, "13047", "UK"],
        ["536403", "B3", "FREE", 3, "2011-01-08 12:00:00", 0.00, "13047", "UK"],
        # 2011-02: final month, data ends on the 10th
        ["536500", "C1", "BAG", 10, "2011-02-10 13:00:00", 2.00, "17850", "UK"],
    ]


def test_columns_and_month_order(rows):
    out = monthly_revenue(cleaned(rows))
    assert list(out.columns) == MONTHLY_COLUMNS
    assert out["month"].tolist() == ["2010-12", "2011-01", "2011-02"]


def test_multiple_invoices_in_one_month(rows):
    m = by_month(cleaned(rows)).loc["2010-12"]
    assert m["gross_revenue"] == D("50.94")  # 15.30 + 20.34 + 15.30
    assert m["valid_invoices"] == 2
    assert m["valid_units"] == 14
    assert m["known_customers"] == 2
    assert m["avg_order_value"] == D("25.47")  # 50.94 / 2 distinct valid invoices


def test_cancellation_reported_separately_not_in_gross(rows):
    m = by_month(cleaned(rows)).loc["2011-01"]
    assert m["gross_revenue"] == D("5.00")  # only the 4 x 1.25 sale
    assert m["cancellation_revenue"] == D("-1.25")
    assert m["cancellation_invoices"] == 1
    assert m["gross_plus_cancellations"] == D("3.75")
    assert m["valid_invoices"] == 1  # the cancellation is not in the AOV denominator
    assert m["avg_order_value"] == D("5.00")


def test_invalid_sales_excluded_from_gross_but_counted(rows):
    m = by_month(cleaned(rows)).loc["2011-01"]
    assert m["gross_revenue"] == D("5.00")  # -5 x 1.00 and 3 x 0.00 add nothing
    assert m["negative_quantity_noncancel_rows"] == 1  # the cancellation is not counted here
    assert m["nonpositive_price_rows"] == 1  # the 0.00 price line


def test_missing_customer_kept_in_sales_but_not_known_customers(rows):
    m = by_month(cleaned(rows)).loc["2011-01"]
    assert m["gross_revenue"] == D("5.00")  # the only valid sale has no customer id
    assert m["valid_units"] == 4
    assert m["known_customers"] == 0


def test_partial_final_month(rows):
    flags = by_month(cleaned(rows))["is_partial_month"].to_dict()
    assert flags == {"2010-12": False, "2011-01": False, "2011-02": True}


def test_first_month_partial_when_data_starts_mid_month():
    df = cleaned([["1", "A", "X", 1, "2011-03-15 08:00:00", 1.0, "1", "UK"],
                  ["2", "A", "X", 1, "2011-04-30 08:00:00", 1.0, "1", "UK"]])
    assert by_month(df)["is_partial_month"].to_dict() == {"2011-03": True, "2011-04": False}


def test_final_month_complete_when_data_reaches_last_day():
    df = cleaned([["1", "A", "X", 1, "2011-02-01 08:00:00", 1.0, "1", "UK"],
                  ["2", "A", "X", 1, "2011-02-28 08:00:00", 1.0, "1", "UK"]])
    assert by_month(df)["is_partial_month"].to_dict() == {"2011-02": False}


def test_empty_input_returns_empty_frame_with_columns(rows):
    out = monthly_revenue(cleaned(rows).iloc[0:0])
    assert out.empty and list(out.columns) == MONTHLY_COLUMNS


def test_cancellation_only_month_has_no_average(rows):
    df = cleaned([["1", "A", "X", 1, "2011-01-01 08:00:00", 1.0, "1", "UK"],
                  ["C2", "A", "X", -2, "2011-02-28 08:00:00", 1.5, "1", "UK"]])
    m = by_month(df).loc["2011-02"]
    assert m["avg_order_value"] is None and m["valid_invoices"] == 0
    assert m["gross_revenue"] == D("0.00") and m["cancellation_revenue"] == D("-3.00")


def test_money_is_exact_decimal_from_cents():
    df = cleaned([["1", "A", "X", 1, "2011-01-01 08:00:00", 0.1, "1", "UK"],
                  ["2", "A", "X", 1, "2011-01-02 08:00:00", 0.2, "1", "UK"]])
    gross = by_month(df).loc["2011-01", "gross_revenue"]
    assert gross == D("0.30") and isinstance(gross, Decimal) and str(gross) == "0.30"


def test_average_rounds_half_up_once_at_output():
    df = cleaned([["1", "A", "X", 1, "2011-01-01 08:00:00", 0.02, "1", "UK"],
                  ["2", "A", "X", 1, "2011-01-02 08:00:00", 0.03, "1", "UK"]])
    assert by_month(df).loc["2011-01", "avg_order_value"] == D("0.03")  # 0.025 -> 0.03


def test_invoice_with_valid_and_invalid_lines_counts_once(rows):
    df = cleaned([["1", "A", "X", 1, "2011-01-01 08:00:00", 4.0, "1", "UK"],
                  ["1", "B", "Y", 5, "2011-01-01 08:00:00", 0.0, "1", "UK"]])
    m = by_month(df).loc["2011-01"]
    assert m["valid_invoices"] == 1 and m["gross_revenue"] == D("4.00")


def test_accepts_csv_style_string_dates_and_text_money(rows):
    df = cleaned(rows).copy()
    df["invoice_date"] = df["invoice_date"].dt.strftime("%Y-%m-%d %H:%M:%S")
    df["line_revenue"] = df["line_revenue"].map(lambda v: f"{v:.2f}")
    pd.testing.assert_frame_equal(monthly_revenue(df), monthly_revenue(cleaned(rows)))


def test_not_whole_cents_is_reported_not_corrected(rows):
    df = cleaned(rows).copy()
    df.loc[0, "line_revenue"] = 15.304
    with pytest.raises(ValueError, match="not whole cents"):
        monthly_revenue(df)


def test_null_line_revenue_is_reported(rows):
    df = cleaned(rows).copy()
    df.loc[1, "line_revenue"] = float("nan")
    with pytest.raises(ValueError, match="null or not whole cents"):
        monthly_revenue(df)


def test_missing_required_column_is_reported(rows):
    with pytest.raises(ValueError, match="is_valid_sale"):
        monthly_revenue(cleaned(rows).drop(columns=["is_valid_sale"]))


def test_line_revenue_to_cents_values():
    s = pd.Series([15.3, 20.34, -1.25, 0.0])
    assert line_revenue_to_cents(s).tolist() == [1530, 2034, -125, 0]


def test_input_frame_not_modified(rows):
    df = cleaned(rows)
    before = df.copy()
    monthly_revenue(df)
    pd.testing.assert_frame_equal(df, before)
