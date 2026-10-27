from decimal import Decimal

import pandas as pd
import pytest

from retailpulse.analytics.reference import (
    PRODUCT_COLUMNS,
    alpha_only_summary,
    country_sales,
    monthly_revenue,
    representative_descriptions,
    top_products,
)
from retailpulse.preprocessing.clean import clean_dataframe
from tests.unit.helpers import make_raw

D = Decimal
T = "2011-01-03 08:00:00"


def cleaned(rows):
    return clean_dataframe(make_raw(rows)).clean


def by_code(df):
    return top_products(df).set_index("stock_code")


@pytest.fixture
def rows():
    return [
        # A1: several lines in one invoice (1), more invoices (2, 3); 3 x WIDGET, 1 x Widget
        ["1", "A1", "WIDGET", 2, T, 5.00, "c1", "UK"],  # 10.00
        ["1", "A1", "WIDGET", 1, T, 2.50, "c1", "UK"],  # 2.50
        ["2", "A1", "WIDGET", 4, T, 1.25, "c2", "UK"],  # 5.00
        ["3", "A1", "Widget", 1, T, 1.00, None, "UK"],  # 1.00   -> A1 = 18.50, 8 units, 3 inv
        ["4", "B2", "BOX", 1, T, 18.50, "c1", "UK"],  # ties A1 on revenue
        ["5", "C3", "CUP", 8, T, 0.50, "c1", "UK"],  # 4.00, ties A1 on units (8)
        ["6", "D4", "DESK", 1, T, 40.00, "c3", "UK"],  # top revenue
        ["7", "E5", "ZEBRA MUG", 1, T, 1.00, "c1", "UK"],  # description tie: 1 vs 1
        ["8", "E5", "APPLE MUG", 1, T, 1.00, "c1", "UK"],
        ["9", "F6", None, 1, T, 0.75, "c1", "UK"],  # no description at all
        ["10", "G7", None, 1, T, 0.50, "c1", "UK"],  # missing description ignored
        ["11", "G7", "REAL", 1, T, 0.25, "c1", "UK"],
        ["12", "POST", "POSTAGE", 1, T, 15.00, "c1", "UK"],  # alphabetic-only, kept
        ["13", "BANK CHARGES", "Bank Charges", 1, T, 15.00, "c1", "UK"],  # tie, not alpha-only
        ["14", "m", "Manual", 1, T, 0.10, "c1", "UK"],  # lowercase alphabetic-only
        # Rows that must not count: cancellation, adjustment, negative qty, zero price
        ["C900", "A1", "WIDGET", -2, T, 5.00, "c1", "UK"],
        ["A902", "A1", "WIDGET", 5, T, 5.00, "c1", "UK"],
        ["901", "D4", "DESK", -3, T, 40.00, "c1", "UK"],
        ["902", "C3", "CUP", 100, T, 0.00, "c1", "UK"],
        ["903", "Z9", "ONLY INVALID", 5, T, 0.00, "c1", "UK"],
    ]


def test_columns_and_inclusive_row_set(rows):
    out = top_products(cleaned(rows))
    assert list(out.columns) == PRODUCT_COLUMNS
    assert len(out) == 10  # Z9 has no valid sale; alphabetic-only codes are NOT excluded
    assert "Z9" not in out["stock_code"].tolist()
    assert {"POST", "m"} <= set(out["stock_code"])


def test_multiple_lines_and_invoices_for_one_code(rows):
    a1 = by_code(cleaned(rows)).loc["A1"]
    assert a1["gross_revenue"] == D("18.50")  # 10.00 + 2.50 + 5.00 + 1.00
    assert a1["valid_units"] == 8
    assert a1["valid_invoices"] == 3  # invoice 1 has two lines but counts once


def test_invalid_rows_and_cancellations_do_not_count(rows):
    t = by_code(cleaned(rows))
    assert t.loc["A1", "gross_revenue"] == D("18.50")  # cancel and adjustment ignored
    assert t.loc["D4", ["gross_revenue", "valid_units"]].tolist() == [D("40.00"), 1]
    assert t.loc["C3", "gross_revenue"] == D("4.00")  # zero-price 100 units ignored
    assert t.loc["C3", "valid_units"] == 8


def test_revenue_rank_ties_broken_by_stock_code_not_row_order(rows):
    out = top_products(cleaned(rows))
    assert out["stock_code"].tolist() == [
        "D4",  # 40.00
        "A1",  # 18.50 tie with B2 -> 'A1' < 'B2'
        "B2",
        "BANK CHARGES",  # 15.00 tie with POST -> 'B' < 'P'
        "POST",
        "C3",  # 4.00
        "E5",  # 2.00
        "F6",  # 0.75 tie with G7 -> 'F6' < 'G7'
        "G7",
        "m",  # 0.10
    ]
    assert out["revenue_rank"].tolist() == list(range(1, 11))


def test_unit_rank_ties_broken_by_stock_code(rows):
    t = by_code(cleaned(rows))
    ranks = t["unit_rank"].to_dict()
    assert ranks == {
        "A1": 1, "C3": 2,  # 8 units each
        "E5": 3, "G7": 4,  # 2 units each
        "B2": 5, "BANK CHARGES": 6, "D4": 7, "F6": 8, "POST": 9, "m": 10,  # 1 unit each
    }
    assert sorted(ranks.values()) == list(range(1, 11))


def test_output_independent_of_input_row_order(rows):
    df = cleaned(rows)
    shuffled = df.sample(frac=1, random_state=7).reset_index(drop=True)
    pd.testing.assert_frame_equal(top_products(df), top_products(shuffled))


def test_description_is_most_frequent_non_missing(rows):
    t = by_code(cleaned(rows))
    assert t.loc["A1", "description"] == "WIDGET"  # 3 x WIDGET beats 1 x Widget
    assert t.loc["G7", "description"] == "REAL"  # missing values are not a candidate


def test_description_tie_goes_to_alphabetically_first(rows):
    assert by_code(cleaned(rows)).loc["E5", "description"] == "APPLE MUG"


def test_code_without_any_description_gets_none(rows):
    assert by_code(cleaned(rows)).loc["F6", "description"] is None


def test_description_is_case_sensitive_and_uppercase_sorts_first():
    df = cleaned([["1", "A", "Mug", 1, T, 1.0, "c", "UK"], ["2", "A", "MUG", 1, T, 1.0, "c", "UK"]])
    assert by_code(df).loc["A", "description"] == "MUG"  # 1 vs 1: 'MUG' < 'Mug'


def test_description_taken_from_valid_rows_only():
    df = cleaned([["1", "A", "REAL", 1, T, 1.0, "c", "UK"],
                  ["2", "A", "BROKEN", 1, T, 0.0, "c", "UK"],
                  ["3", "A", "BROKEN", 1, T, 0.0, "d", "UK"]])
    assert by_code(df).loc["A", "description"] == "REAL"  # invalid rows are 2 vs 1 but ignored


def test_blank_description_counts_as_missing():
    valid = pd.DataFrame({"stock_code": ["A", "A"], "description": ["   ", "OK"]})
    assert representative_descriptions(valid).to_dict() == {"A": "OK"}


def test_alpha_only_indicator(rows):
    t = by_code(cleaned(rows))
    assert t.loc["POST", "is_alpha_only_code"] and t.loc["m", "is_alpha_only_code"]
    assert not t.loc["BANK CHARGES", "is_alpha_only_code"]  # contains a space
    assert not t.loc["A1", "is_alpha_only_code"]


def test_alpha_only_summary_is_separate_and_informational(rows):
    s = alpha_only_summary(top_products(cleaned(rows)))
    assert s["codes"] == ["POST", "m"]  # in revenue-rank order
    assert s["count"] == 2 and s["valid_units"] == 2
    assert s["gross_revenue"] == D("15.10")
    assert s["revenue_share_pct"] == D("13.1763")  # 15.10 / 114.60
    assert len(top_products(cleaned(rows))) == 10  # main ranking unchanged by the summary


def test_alpha_only_summary_with_no_alpha_codes_or_no_data():
    df = cleaned([["1", "A1", "X", 1, T, 1.0, "c", "UK"]])
    s = alpha_only_summary(top_products(df))
    assert s == {"codes": [], "count": 0, "gross_revenue": D("0.00"), "valid_units": 0,
                 "revenue_share_pct": D("0.0000")}
    empty = alpha_only_summary(top_products(df.iloc[0:0]))
    assert empty["count"] == 0 and empty["revenue_share_pct"] is None


def test_stock_codes_are_case_sensitive_and_not_merged():
    df = cleaned([["1", "85123a", "X", 1, T, 1.0, "c", "UK"],
                  ["2", "85123A", "X", 1, T, 2.0, "c", "UK"]])
    assert top_products(df)["stock_code"].tolist() == ["85123A", "85123a"]


def test_exact_cent_aggregation_no_float_drift():
    df = cleaned([["1", "A", "X", 1, T, 0.10, "c", "UK"],
                  ["2", "A", "X", 1, T, 0.20, "c", "UK"],
                  ["3", "A", "X", 3, T, 0.10, "c", "UK"]])
    gross = by_code(df).loc["A", "gross_revenue"]
    assert gross == D("0.60") and isinstance(gross, Decimal) and str(gross) == "0.60"


def test_totals_reconcile_with_monthly_and_country(rows):
    df = cleaned(rows)
    total = top_products(df)["gross_revenue"].sum()
    assert total == D("114.60")
    assert total == monthly_revenue(df)["gross_revenue"].sum()
    assert total == country_sales(df)["gross_revenue"].sum()


def test_limit_keeps_global_ranks(rows):
    out = top_products(cleaned(rows), limit=3)
    assert out["stock_code"].tolist() == ["D4", "A1", "B2"]
    assert out["unit_rank"].tolist() == [7, 1, 5]  # ranks computed over all codes
    assert top_products(cleaned(rows), limit=0).empty


def test_negative_limit_rejected(rows):
    with pytest.raises(ValueError, match="limit"):
        top_products(cleaned(rows), limit=-1)


def test_empty_input_and_no_valid_sales(rows):
    df = cleaned(rows)
    assert top_products(df.iloc[0:0]).empty
    assert list(top_products(df.iloc[0:0]).columns) == PRODUCT_COLUMNS
    only_invalid = df[~df["is_valid_sale"]]
    out = top_products(only_invalid)
    assert out.empty and list(out.columns) == PRODUCT_COLUMNS


def test_not_whole_cents_reported_not_corrected(rows):
    df = cleaned(rows).copy()
    df.loc[0, "line_revenue"] = 10.004
    with pytest.raises(ValueError, match="not whole cents"):
        top_products(df)


def test_missing_required_column_reported(rows):
    with pytest.raises(ValueError, match="stock_code"):
        top_products(cleaned(rows).drop(columns=["stock_code"]))


def test_blank_stock_code_on_valid_sale_is_reported_not_dropped(rows):
    df = cleaned(rows).copy()
    df["stock_code"] = df["stock_code"].astype("object")
    df.loc[0, "stock_code"] = "  "
    with pytest.raises(ValueError, match="blank stock_code"):
        top_products(df)


def test_blank_stock_code_on_invalid_row_is_ignored(rows):
    df = cleaned(rows).copy()
    df["stock_code"] = df["stock_code"].astype("object")
    invalid = df.index[~df["is_valid_sale"]][0]
    df.loc[invalid, "stock_code"] = None
    assert len(top_products(df)) == 10


def test_input_not_modified(rows):
    df = cleaned(rows)
    before = df.copy()
    top_products(df)
    pd.testing.assert_frame_equal(df, before)
