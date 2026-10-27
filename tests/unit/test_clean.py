import json

import pandas as pd
import pytest

from retailpulse.preprocessing.clean import (
    CleaningConfig,
    SchemaError,
    clean_dataframe,
    read_workbook,
)
from retailpulse.preprocessing.outputs import validate_processed, write_outputs
from tests.unit.helpers import make_raw


def test_valid_input_keeps_all_rows_and_computes_revenue(raw_df):
    res = clean_dataframe(raw_df)
    assert res.report["input_rows"] == 3 and res.report["output_rows"] == 3
    assert res.report["rejected_rows"] == 0
    assert res.clean["line_revenue"].tolist() == [15.30, 20.34, 15.30]
    assert res.clean["is_valid_sale"].all()
    assert res.report["valid_sale_revenue"] == 50.94


def test_leading_zero_invoice_preserved_as_string(raw_df):
    res = clean_dataframe(raw_df)
    assert "000123" in res.clean["invoice_no"].tolist()


def test_missing_required_column_message(raw_df):
    with pytest.raises(SchemaError, match="Missing required column.*Country"):
        clean_dataframe(raw_df.drop(columns=["Country"]))


def test_missing_customer_preserved_not_imputed(good_rows):
    good_rows[0][6] = None
    res = clean_dataframe(make_raw(good_rows))
    assert res.clean["customer_id"].isna().sum() == 1
    assert res.clean["is_missing_customer"].sum() == 1
    assert res.report["missing_customer_rows"] == 1
    assert res.report["output_rows"] == 3


def test_customer_id_float_text_normalised(good_rows):
    good_rows[0][6] = "17850.0"
    assert clean_dataframe(make_raw(good_rows)).clean["customer_id"].iloc[0] == "17850"


def test_cancellation_flagged_and_not_valid_sale(good_rows):
    good_rows.append(["C536379", "D", "Discount", -1, "2010-12-01 09:41:00", 27.5, "14527", "UK"])
    res = clean_dataframe(make_raw(good_rows))
    row = res.clean[res.clean["invoice_no"] == "C536379"].iloc[0]
    assert row["is_cancellation"] and row["invoice_type"] == "cancellation"
    assert not row["is_valid_sale"] and row["line_revenue"] == -27.5
    assert res.report["cancellation_rows"] == 1


def test_negative_quantity_and_nonpositive_price_flagged_not_dropped(good_rows):
    good_rows.append(["536400", "X1", "damaged", -5, "2010-12-02 10:00:00", 1.0, "1", "UK"])
    good_rows.append(["536401", "X2", "free", 3, "2010-12-02 10:01:00", 0.0, "1", "UK"])
    good_rows.append(["536402", "X3", "neg price", 3, "2010-12-02 10:02:00", -2.0, "1", "UK"])
    res = clean_dataframe(make_raw(good_rows))
    assert res.report["output_rows"] == 6
    assert res.report["negative_quantity_rows"] == 1
    assert res.report["nonpositive_price_rows"] == 2
    assert res.report["valid_sale_rows"] == 3


def test_missing_description_flagged(good_rows):
    good_rows[1][2] = "   "
    res = clean_dataframe(make_raw(good_rows))
    assert res.report["missing_description_rows"] == 1
    assert res.report["missing_values_input"]["Description"] == 1


def test_invalid_date_rejected_with_reason(good_rows):
    good_rows[1][4] = "not a date"
    res = clean_dataframe(make_raw(good_rows))
    assert res.report["rejected_by_reason"] == {"invalid_date": 1}
    assert len(res.clean) == 2 and len(res.rejected) == 1
    assert res.rejected["source_row"].tolist() == [3]


def test_alternate_explicit_date_format_and_native_datetime(good_rows):
    good_rows[0][4] = "12/01/2010 08:26"
    good_rows[1][4] = pd.Timestamp("2010-12-01 08:26:00").to_pydatetime()
    res = clean_dataframe(make_raw(good_rows))
    assert res.report["rejected_rows"] == 0
    assert res.clean["invoice_date"].iloc[0] == pd.Timestamp("2010-12-01 08:26:00")


def test_non_numeric_quantity_rejected(good_rows):
    good_rows[0][3] = "six"
    res = clean_dataframe(make_raw(good_rows))
    assert res.report["rejected_by_reason"] == {"invalid_quantity": 1}


def test_exact_duplicates_rejected_first_kept(good_rows):
    good_rows.append(list(good_rows[0]))
    res = clean_dataframe(make_raw(good_rows))
    assert res.report["exact_duplicate_rows"] == 1
    assert res.rejected["reject_reason"].tolist() == ["exact_duplicate"]
    assert res.rejected["source_row"].tolist() == [5]
    assert 2 in res.clean["source_row"].tolist()


def test_keep_duplicates_option(good_rows):
    good_rows.append(list(good_rows[0]))
    res = clean_dataframe(make_raw(good_rows), CleaningConfig(drop_exact_duplicates=False))
    assert res.report["output_rows"] == 4 and res.report["exact_duplicate_rows"] == 0


def test_report_reconciles_and_counts_missing(good_rows):
    good_rows[0][6] = None
    good_rows[1][4] = "bad"
    res = clean_dataframe(make_raw(good_rows))
    r = res.report
    assert r["input_rows"] == r["output_rows"] + r["rejected_rows"]
    assert r["missing_values_input"]["CustomerID"] == 1
    assert r["validation_failures"] == []


def _run(raw, tmp_path):
    cfg = CleaningConfig()
    res = clean_dataframe(raw, cfg)
    paths = write_outputs(res, tmp_path / "processed", tmp_path / "interim", config=cfg,
                          source_file="x.xlsx", source_sha256="abc")
    return res, paths


def test_outputs_deterministic_across_runs(raw_df, tmp_path):
    _, p1 = _run(raw_df, tmp_path / "a")
    _, p2 = _run(raw_df, tmp_path / "b")
    for key in ("standardized", "clean", "rejected", "report", "schema"):
        assert p1[key].read_bytes() == p2[key].read_bytes(), key
    _, p3 = _run(raw_df, tmp_path / "a")  # rerun in place: same bytes, no duplicated rows
    assert p3["clean"].read_bytes() == p1["clean"].read_bytes()
    assert len(pd.read_csv(p3["clean"])) == 3


def test_validate_processed_ok_and_detects_tampering(raw_df, tmp_path):
    _, paths = _run(raw_df, tmp_path)
    assert validate_processed(tmp_path / "processed") == []
    report = json.loads(paths["report"].read_text())
    report["output_rows"] = 99
    paths["report"].write_text(json.dumps(report))
    assert any("output_rows" in f for f in validate_processed(tmp_path / "processed"))


def test_validate_processed_missing_files(tmp_path):
    assert "missing output" in validate_processed(tmp_path)[0]


def test_read_workbook_preserves_ids(tmp_path, good_rows):
    path = tmp_path / "Online Retail.xlsx"
    df = make_raw(good_rows)
    df["CustomerID"] = [17850.0, None, 13047.0]
    df["InvoiceDate"] = pd.to_datetime(df["InvoiceDate"])
    df.to_excel(path, index=False)
    back = read_workbook(path)
    res = clean_dataframe(back)
    assert "000123" in res.clean["invoice_no"].tolist()
    assert res.clean["customer_id"].tolist()[0] == "17850"
    assert res.report["missing_customer_rows"] == 1


def test_read_workbook_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError, match="data download"):
        read_workbook(tmp_path / "nope.xlsx")
