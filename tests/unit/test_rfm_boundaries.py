"""Boundary and edge-case tests for the RFM scoring rule.

Documented rule (reference.rank_score, docs/hive.md, docs/dashboard.md):
    score = 1 + floor(5 * strictly_worse / n)     (integer arithmetic, 1 = worst, 5 = best)
where ``strictly_worse`` = number of customers with a strictly worse value, n = customers.

Expected values below are derived BY HAND from that formula. These tests check implementation
correctness against the documented formula. They are not validation against an independent
external reference (none exists), and they do not define a business meaning for "segments".

Tests named ``characterization_*`` pin current behaviour where the documentation is silent or
ambiguous; they are not validated rules.
"""

from decimal import Decimal

import pandas as pd

from retailpulse.analytics.reference import customer_rfm, rank_score
from retailpulse.preprocessing.clean import clean_dataframe
from tests.unit.helpers import make_raw


def cleaned(rows):
    return clean_dataframe(make_raw(rows)).clean


def by_id(df):
    return customer_rfm(df).set_index("customer_id")


def hi(values):
    return rank_score(pd.Series(values), higher_is_better=True).tolist()


def sale(inv, cust, day=1, qty=1, price=1.0):
    return [inv, "A", "X", qty, f"2011-03-{day:02d} 10:00:00", price, cust, "UK"]


# ---------------------------------------------------------------- exact share boundaries


def test_exact_boundary_shares_round_up_to_next_score():
    # n = 5, distinct values: strictly_worse = 0..4 -> shares 0%, 20%, 40%, 60%, 80%.
    # floor(5*w/5) = w, so scores 1+0..1+4 = 1..5. A customer with EXACTLY 20% strictly worse
    # (w=1, 5*1//5 = 1) gets score 2, i.e. the lower edge of each band is inclusive.
    assert hi([1, 2, 3, 4, 5]) == [1, 2, 3, 4, 5]


def test_n10_boundaries_each_band_holds_two_customers():
    # n = 10: w = 0..9; floor(5*w/10) = 0,0,1,1,2,2,3,3,4,4 -> scores 1,1,2,2,3,3,4,4,5,5.
    # Exact 20% (w=2) -> 2; exact 40% (w=4) -> 3; exact 60% (w=6) -> 4; exact 80% (w=8) -> 5.
    assert hi(range(10)) == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5]


def test_n20_exact_cutoffs_at_20_40_60_80_percent():
    # n = 20: w = 0..19; band = floor(w/4): w=3 -> 1, w=4 (exactly 20%) -> 2,
    # w=7 -> 2, w=8 (40%) -> 3, w=11 -> 3, w=12 (60%) -> 4, w=15 -> 4, w=16 (80%) -> 5.
    s = hi(range(20))
    assert (s[3], s[4]) == (1, 2)
    assert (s[7], s[8]) == (2, 3)
    assert (s[11], s[12]) == (3, 4)
    assert (s[15], s[16]) == (4, 5)
    assert s == [1] * 4 + [2] * 4 + [3] * 4 + [4] * 4 + [5] * 4


def test_just_below_boundary_stays_in_lower_score():
    # n = 100, w = 19 -> 19% -> 5*19//100 = 0 -> 1; w = 20 -> 20% -> 5*20//100 = 1 -> 2.
    s = hi(range(100))
    assert (s[19], s[20]) == (1, 2)
    assert (s[39], s[40]) == (2, 3)
    assert (s[59], s[60]) == (3, 4)
    assert (s[79], s[80]) == (4, 5)
    assert s[99] == 5


def test_integer_arithmetic_no_float_rounding_at_large_n():
    # n = 1_000_003 (not divisible by 5). 20% boundary: w*5 >= n -> w >= 200000.6 -> w = 200001.
    # w = 200000 -> 5*200000 // 1000003 = 0 -> score 1; w = 200001 -> 1000005 // 1000003 = 1 -> 2.
    n = 1_000_003
    s = rank_score(pd.Series(range(n)), higher_is_better=True)
    assert (int(s[200000]), int(s[200001])) == (1, 2)
    assert int(s[n - 1]) == 5 and int(s[0]) == 1


# ---------------------------------------------------------------- populations not divisible by 5


def test_n7_scores_by_hand():
    # n = 7, w = 0..6: 5*w//7 = 0,0,1,2,2,3,4 -> scores 1,1,2,3,3,4,5.
    assert hi(range(7)) == [1, 1, 2, 3, 3, 4, 5]


def test_n3_never_reaches_score_3():
    # n = 3, w = 0,1,2: 5*w//3 = 0,1,3 -> scores 1,2,4. Level 3 unused; documented as possible.
    assert hi([10, 20, 30]) == [1, 2, 4]


# ---------------------------------------------------------------- tiny populations, ties


def test_single_customer_scores_all_one():
    # n = 1, w = 0 -> score 1 on every axis, even though the lone customer is also the "best".
    t = by_id(cleaned([sale("1", "c1", price=9.0)]))
    assert t.loc["c1", ["r_score", "f_score", "m_score"]].tolist() == [1, 1, 1]


def test_two_customers():
    # n = 2: w = 0,1 -> 5*1//2 = 2 -> scores 1 and 3.
    assert hi([1, 2]) == [1, 3]


def test_all_equal_values_all_score_one():
    # Nobody is strictly worse than anybody (w = 0 for all) -> everyone scores 1.
    assert hi([7] * 9) == [1] * 9
    t = by_id(cleaned([sale(str(i), f"c{i}", price=3.0) for i in range(6)]))
    assert t[["r_score", "f_score", "m_score"]].to_numpy().tolist() == [[1, 1, 1]] * 6


def test_tie_at_exact_boundary_shares_score():
    # n = 5, values [1, 2, 2, 3, 4]. w: 1->0, 2->1 (both), 3->3, 4->4.
    # scores: 1+0=1, 1+1=2 (both 2s), 1+3=4, 1+4=5. Score 3 unused.
    assert hi([1, 2, 2, 3, 4]) == [1, 2, 2, 4, 5]


def test_tie_group_straddling_a_boundary_takes_lower_edge_score():
    # n = 10, values: 0,1,2,3,4 then five tied at 9. w for the tied group = 5 -> 5*5//10 = 2 ->
    # score 3 for ALL five, including customers who by rank position would sit at 60-100%.
    assert hi([0, 1, 2, 3, 4, 9, 9, 9, 9, 9]) == [1, 1, 2, 2, 3, 3, 3, 3, 3, 3]


def test_lower_is_better_direction_with_ties():
    # recency-style: n = 5, days [1, 1, 5, 9, 9]; lower is better.
    # strictly worse (larger days): 1 -> 3 worse, 5 -> 2 worse, 9 -> 0 worse.
    # scores 1+5*3//5=4, 1+5*2//5=3, 1+0=1.
    s = rank_score(pd.Series([1, 1, 5, 9, 9]), higher_is_better=False).tolist()
    assert s == [4, 4, 3, 1, 1]


# ---------------------------------------------------------------- customer_rfm edge cases


def test_missing_and_blank_ids_are_not_customers_and_do_not_shift_n():
    # Only 2 known customers (n = 2 -> scores 1 and 3). The three id-less valid rows are not
    # counted in n, so they cannot change anyone's share.
    rows = [sale("1", "c1", price=1.0), sale("2", "c2", price=5.0),
            sale("3", None, price=50.0), sale("4", "  ", price=60.0), sale("5", "", price=70.0)]
    t = by_id(cleaned(rows))
    assert t.index.tolist() == ["c1", "c2"]
    assert t["m_score"].tolist() == [1, 3]


def test_non_sale_rows_do_not_count_toward_n_or_values():
    # c2 has only a cancellation and c3 only a zero-price row: neither is a customer.
    rows = [sale("1", "c1", price=2.0), sale("2", "c4", price=3.0),
            ["C3", "A", "X", -1, "2011-03-09 10:00:00", 1.0, "c2", "UK"],
            sale("4", "c3", day=9, qty=1, price=0.0)]
    t = by_id(cleaned(rows))
    assert t.index.tolist() == ["c1", "c4"]
    assert t["m_score"].tolist() == [1, 3]


def test_cancellations_not_netted_from_monetary_or_frequency():
    rows = [sale("1", "c1", price=10.0),
            ["C2", "A", "X", -1, "2011-03-02 10:00:00", 4.0, "c1", "UK"]]
    t = by_id(cleaned(rows))
    assert t.loc["c1", "monetary"] == Decimal("10.00")
    assert t.loc["c1", "frequency"] == 1


def test_frequency_counts_distinct_invoices_not_lines():
    rows = [["1", "A", "X", 1, "2011-03-01 10:00:00", 1.0, "c1", "UK"],
            ["1", "B", "X", 1, "2011-03-01 10:00:00", 1.0, "c1", "UK"],
            ["2", "A", "X", 1, "2011-03-02 10:00:00", 1.0, "c1", "UK"]]
    assert by_id(cleaned(rows)).loc["c1", "frequency"] == 2


def test_recency_snapshot_is_day_after_latest_valid_sale():
    # Latest valid sale 2011-03-05 -> snapshot 2011-03-06. c1 bought 03-05 -> 1 day; c2 03-01 -> 5.
    # A later cancellation on 03-20 must not move the snapshot.
    rows = [sale("1", "c1", day=5), sale("2", "c2", day=1),
            ["C3", "A", "X", -1, "2011-03-20 10:00:00", 1.0, "c1", "UK"]]
    t = by_id(cleaned(rows))
    assert t["recency_days"].to_dict() == {"c1": 1, "c2": 5}
    assert t["r_score"].to_dict() == {"c1": 3, "c2": 1}  # n=2: lower days is better


def test_leading_zero_ids_kept_distinct_as_text():
    rows = [sale("1", "00123", price=1.0), sale("2", "123", price=2.0)]
    t = by_id(cleaned(rows))
    assert t.index.tolist() == ["00123", "123"]
    assert t["m_score"].to_dict() == {"00123": 1, "123": 3}


def test_characterization_trailing_dot_zero_id_is_merged_with_integer_id():
    # Characterization of current behaviour, not a validated rule: the cleaner strips ".0"
    # (Excel float artefact), so "123.0" and "123" are one customer.
    rows = [sale("1", "123.0", price=1.0), sale("2", "123", price=2.0)]
    t = by_id(cleaned(rows))
    assert t.index.tolist() == ["123"]
    assert t.loc["123", "frequency"] == 2


def test_characterization_all_customers_only_unattributed_gives_empty_frame():
    # Characterization of current behaviour: no known customer -> empty frame with RFM columns.
    out = customer_rfm(cleaned([sale("1", None), sale("2", "")]))
    assert out.empty
    assert list(out.columns)[0] == "customer_id"
