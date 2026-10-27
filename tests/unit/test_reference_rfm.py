from decimal import Decimal

import pandas as pd
import pytest

from retailpulse.analytics.reference import (
    RFM_COLUMNS,
    country_sales,
    customer_rfm,
    monthly_revenue,
    rank_score,
    rfm_reconciliation,
    rfm_snapshot_date,
)
from retailpulse.preprocessing.clean import clean_dataframe
from tests.unit.helpers import make_raw

D = Decimal


def cleaned(rows):
    return clean_dataframe(make_raw(rows)).clean


def by_id(df):
    return customer_rfm(df).set_index("customer_id")


@pytest.fixture
def rows():
    return [
        # c1: invoice 1 has two lines, invoice 2 later; last valid sale 2011-03-10 15:00
        ["1", "A", "X", 2, "2011-03-01 09:00:00", 5.00, "c1", "UK"],  # 10.00
        ["1", "B", "X", 1, "2011-03-01 09:00:00", 2.50, "c1", "UK"],  # 2.50
        ["2", "A", "X", 1, "2011-03-10 15:00:00", 7.50, "c1", "UK"],  # 7.50 -> 20.00, 2 invoices
        # c2: one invoice
        ["3", "A", "X", 3, "2011-02-01 10:00:00", 1.00, "c2", "UK"],  # 3.00
        # c3: one big invoice, oldest
        ["4", "A", "X", 1, "2011-01-15 11:00:00", 100.00, "c3", "UK"],  # 100.00
        # valid sales with missing / blank customer ids (earlier than the snapshot-setting sale)
        ["5", "A", "X", 5, "2011-03-05 12:00:00", 2.00, None, "UK"],  # 10.00
        ["6", "A", "X", 1, "2011-03-06 12:00:00", 1.00, "  ", "UK"],  # 1.00
        # rows that must not count anywhere, all later than the last valid sale
        ["C7", "A", "X", -1, "2011-04-01 10:00:00", 1.00, "c2", "UK"],  # cancellation
        ["8", "A", "X", 9, "2011-05-01 10:00:00", 0.00, "c3", "UK"],  # zero price
        ["9", "A", "X", -4, "2011-05-02 10:00:00", 3.00, "c3", "UK"],  # negative quantity
        ["C10", "A", "X", -2, "2011-05-03 10:00:00", 4.00, "c9", "UK"],  # cancel-only customer
    ]


def test_columns_order_and_population(rows):
    out = customer_rfm(cleaned(rows))
    assert list(out.columns) == RFM_COLUMNS
    assert out["customer_id"].tolist() == ["c1", "c2", "c3"]  # c9 has no valid sale


def test_snapshot_is_latest_valid_sale_plus_one_calendar_day(rows):
    assert rfm_snapshot_date(cleaned(rows)) == pd.Timestamp("2011-03-11")
    # latest valid sale is 2011-03-10 15:00; later cancellation/invalid rows are ignored


def test_snapshot_ignores_machine_date_and_includes_sales_without_customer(rows):
    later = rows + [["11", "A", "X", 1, "2011-03-20 23:59:00", 1.00, None, "UK"]]
    assert rfm_snapshot_date(cleaned(later)) == pd.Timestamp("2011-03-21")
    assert rfm_snapshot_date(cleaned(later).iloc[0:0]) is None


def test_recency_counts_calendar_days_not_24h_periods():
    df = cleaned([["1", "A", "X", 1, "2011-03-10 00:01:00", 1.0, "late", "UK"],
                  ["2", "A", "X", 1, "2011-03-09 23:59:00", 1.0, "early", "UK"]])
    t = by_id(df)
    assert t.loc["late", "recency_days"] == 1 and t.loc["early", "recency_days"] == 2


def test_raw_metrics_multiple_lines_and_invoices(rows):
    t = by_id(cleaned(rows))
    assert t.loc["c1", ["recency_days", "frequency", "monetary"]].tolist() == [1, 2, D("20.00")]
    assert t.loc["c2", ["recency_days", "frequency", "monetary"]].tolist() == [38, 1, D("3.00")]
    assert t.loc["c3", ["recency_days", "frequency", "monetary"]].tolist() == [55, 1, D("100.00")]


def test_cancellations_and_invalid_rows_change_nothing(rows):
    only_valid = [r for r in rows if not r[0].startswith("C") and r[0] not in {"8", "9"}]
    pd.testing.assert_frame_equal(customer_rfm(cleaned(rows)), customer_rfm(cleaned(only_valid)))


def test_score_directions(rows):
    t = by_id(cleaned(rows))
    # n = 3: score = 1 + floor(5 * strictly_worse / 3) -> 1, 2, 4 for 0, 1, 2 worse
    assert t["r_score"].to_dict() == {"c1": 4, "c2": 2, "c3": 1}  # recent = high
    assert t["f_score"].to_dict() == {"c1": 4, "c2": 1, "c3": 1}  # c2 and c3 tie on 1 invoice
    assert t["m_score"].to_dict() == {"c1": 2, "c2": 1, "c3": 4}  # high spend = high


def test_all_five_levels_without_ties_pair_up():
    rows = [[str(i), "A", "X", 1, f"2011-03-{i:02d} 10:00:00", float(i), f"c{i:02d}", "UK"]
            for i in range(1, 11)]
    t = by_id(cleaned(rows))
    assert t["m_score"].tolist() == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5]  # c01..c10, rising spend
    assert t["r_score"].tolist() == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5]  # later date = more recent


def test_rank_score_direction_and_bounds():
    s = pd.Series([10, 20, 30, 40, 50])
    assert rank_score(s, higher_is_better=True).tolist() == [1, 2, 3, 4, 5]
    assert rank_score(s, higher_is_better=False).tolist() == [5, 4, 3, 2, 1]
    for n in range(1, 40):
        sc = rank_score(pd.Series(range(n)), higher_is_better=True)
        assert sc.min() == 1 and sc.max() <= 5 and sc.is_monotonic_increasing
    assert rank_score(pd.Series([], dtype="int64"), higher_is_better=True).empty


def test_ties_share_a_score_regardless_of_customer_id():
    # 8 customers: 6 tied at one invoice (the worst), two with more. ntile would split the six.
    rows = [[f"i{i}", "A", "X", 1, "2011-03-01 10:00:00", 1.0, f"c{i}", "UK"] for i in range(6)]
    rows += [["j1", "A", "X", 1, "2011-03-01 10:00:00", 2.0, "c6", "UK"],
             ["j2", "A", "X", 1, "2011-03-02 10:00:00", 2.0, "c6", "UK"],
             ["k1", "A", "X", 1, "2011-03-01 10:00:00", 3.0, "c7", "UK"],
             ["k2", "A", "X", 1, "2011-03-02 10:00:00", 3.0, "c7", "UK"],
             ["k3", "A", "X", 1, "2011-03-03 10:00:00", 3.0, "c7", "UK"]]
    t = by_id(cleaned(rows))
    assert set(t.loc[[f"c{i}" for i in range(6)], "f_score"]) == {1}
    assert set(t.loc[[f"c{i}" for i in range(6)], "r_score"]) <= {1, 2, 3, 4, 5}
    assert t.loc["c6", "f_score"] == 1 + (5 * 6) // 8  # 6 customers strictly worse -> 4
    assert t.loc["c7", "f_score"] == 1 + (5 * 7) // 8  # 7 strictly worse -> 5


def test_identical_customers_get_identical_scores():
    rows = [[str(i), "A", "X", 1, "2011-03-01 10:00:00", 5.0, f"c{i}", "UK"] for i in range(7)]
    t = customer_rfm(cleaned(rows))
    assert t[["recency_days", "frequency", "monetary", "r_score", "f_score", "m_score"]] \
        .drop_duplicates().shape[0] == 1
    assert t["m_score"].tolist() == [1] * 7


def test_output_independent_of_input_row_order(rows):
    df = cleaned(rows)
    for seed in (1, 2, 3):
        shuffled = df.sample(frac=1, random_state=seed).reset_index(drop=True)
        pd.testing.assert_frame_equal(customer_rfm(df), customer_rfm(shuffled))


def test_tied_output_independent_of_row_order():
    rows = [[str(i), "A", "X", 1, "2011-03-01 10:00:00", 5.0 + (i % 2), f"c{i:02d}", "UK"]
            for i in range(12)]
    df = cleaned(rows)
    shuffled = df.sample(frac=1, random_state=11).reset_index(drop=True)
    pd.testing.assert_frame_equal(customer_rfm(df), customer_rfm(shuffled))


def test_customer_ids_are_kept_as_text():
    df = cleaned([["1", "A", "X", 1, "2011-03-01 10:00:00", 1.0, "00123", "UK"],
                  ["2", "A", "X", 1, "2011-03-01 10:00:00", 1.0, "17850", "UK"]])
    assert customer_rfm(df)["customer_id"].tolist() == ["00123", "17850"]


def test_money_is_exact_decimal():
    df = cleaned([["1", "A", "X", 1, "2011-03-01 10:00:00", 0.10, "c", "UK"],
                  ["2", "A", "X", 1, "2011-03-02 10:00:00", 0.20, "c", "UK"]])
    m = by_id(df).loc["c", "monetary"]
    assert m == D("0.30") and isinstance(m, Decimal) and str(m) == "0.30"


def test_reconciliation_reports_unattributed_separately(rows):
    df = cleaned(rows)
    rfm = customer_rfm(df)
    r = rfm_reconciliation(df, rfm)
    assert r["valid_sale_revenue"] == D("134.00")  # 20 + 3 + 100 + 10 + 1
    assert r["known_customer_revenue"] == D("123.00")
    assert r["unattributed_revenue"] == D("11.00")  # missing id (10.00) + blank id (1.00)
    assert r["unattributed_rows"] == 2 and r["unattributed_invoices"] == 2
    assert r["customers"] == 3 and r["snapshot_date"] == pd.Timestamp("2011-03-11")
    assert r["reconciles"] is True
    assert rfm["monetary"].sum() == D("123.00")  # never added to any customer


def test_reconciliation_detects_a_mismatch(rows):
    df = cleaned(rows)
    rfm = customer_rfm(df)
    rfm.loc[0, "monetary"] += D("0.01")
    assert rfm_reconciliation(df, rfm)["reconciles"] is False


def test_reconciles_with_other_reference_totals(rows):
    df = cleaned(rows)
    total = rfm_reconciliation(df, customer_rfm(df))["valid_sale_revenue"]
    assert total == monthly_revenue(df)["gross_revenue"].sum()
    assert total == country_sales(df)["gross_revenue"].sum()


def test_empty_and_degenerate_inputs(rows):
    df = cleaned(rows)
    for empty in (df.iloc[0:0], df[~df["is_valid_sale"]], df[df["customer_id"].isna()]):
        out = customer_rfm(empty)
        assert out.empty and list(out.columns) == RFM_COLUMNS
    r = rfm_reconciliation(df.iloc[0:0], customer_rfm(df.iloc[0:0]))
    assert r["reconciles"] is True and r["valid_sale_revenue"] == D("0.00")
    assert r["snapshot_date"] is None


def test_only_unattributed_sales_reconcile_with_no_customers():
    df = cleaned([["1", "A", "X", 2, "2011-03-01 10:00:00", 1.5, None, "UK"]])
    rfm = customer_rfm(df)
    r = rfm_reconciliation(df, rfm)
    assert rfm.empty and r["unattributed_revenue"] == D("3.00") and r["reconciles"] is True


def test_accepts_csv_style_text_dates_and_money(rows):
    df = cleaned(rows).copy()
    df["invoice_date"] = df["invoice_date"].dt.strftime("%Y-%m-%d %H:%M:%S")
    df["line_revenue"] = df["line_revenue"].map(lambda v: f"{v:.2f}")
    pd.testing.assert_frame_equal(customer_rfm(df), customer_rfm(cleaned(rows)))


def test_not_whole_cents_reported_not_corrected(rows):
    df = cleaned(rows).copy()
    df.loc[0, "line_revenue"] = 10.004
    with pytest.raises(ValueError, match="not whole cents"):
        customer_rfm(df)
    with pytest.raises(ValueError, match="not whole cents"):
        rfm_reconciliation(df, pd.DataFrame(columns=RFM_COLUMNS))


def test_null_revenue_reported(rows):
    df = cleaned(rows).copy()
    df.loc[1, "line_revenue"] = float("nan")
    with pytest.raises(ValueError, match="null or not whole cents"):
        customer_rfm(df)


@pytest.mark.parametrize("col", ["customer_id", "invoice_date", "is_valid_sale"])
def test_missing_required_column_reported(rows, col):
    df = cleaned(rows).drop(columns=[col])
    with pytest.raises(ValueError, match=col):
        customer_rfm(df)


def test_input_not_modified(rows):
    df = cleaned(rows)
    before = df.copy()
    customer_rfm(df)
    rfm_reconciliation(df, customer_rfm(df))
    pd.testing.assert_frame_equal(df, before)
