"""Offline checks on the Hive SQL files.

These are PREPARATION checks: they read the .hql text and compare it with the Python reference
definitions. They do not run Hive, do not need Docker and prove nothing about Hive behaviour.
"""

import re
from pathlib import Path

import pytest

from retailpulse import hive_contract as hc
from retailpulse.analytics.reference import (
    COUNTRY_COLUMNS,
    MONTHLY_COLUMNS,
    PRODUCT_COLUMNS,
    RFM_COLUMNS,
)
from retailpulse.preprocessing.clean import OUTPUT_COLUMNS as CSV_COLUMNS
from retailpulse.preprocessing.clean import CleaningConfig, clean_dataframe
from retailpulse.preprocessing.outputs import write_outputs
from tests.unit.helpers import make_raw, skip_unless_real_reference

HQL = hc.HQL_DIR
DOCS = HQL.parent / "docs" / "hive.md"
FILES = {
    "database": HQL / "01_database.hql",
    "raw": HQL / "02_raw_clean_csv.hql",
    "transactions": HQL / "03_transactions.hql",
    "monthly": HQL / "analytics" / "monthly_revenue.hql",
    "country": HQL / "analytics" / "country_sales.hql",
    "products": HQL / "analytics" / "top_products.hql",
    "rfm": HQL / "analytics" / "customer_rfm.hql",
    "x_monthly": HQL / "export" / "monthly_revenue.hql",
    "x_country": HQL / "export" / "country_sales.hql",
    "x_products": HQL / "export" / "top_products.hql",
    "x_rfm": HQL / "export" / "customer_rfm.hql",
    "checks": HQL / "checks" / "reconciliation.hql",  # single-query form, superseded
}
# The 27 reconciliation checks as 8 small queries, in execution order: file stem -> check names.
CHECK_BATCHES = {
    "reconciliation_01_totals": [
        "raw_rows", "transaction_rows", "valid_sale_rows", "valid_sale_revenue", "valid_units"],
    "reconciliation_02_flag_counts": [
        "cancellation_rows", "adjustment_rows", "negative_quantity_rows",
        "nonpositive_price_rows", "missing_description_rows"],
    "reconciliation_03_text_and_parse": [
        "missing_customer_rows", "description_rows_with_comma", "description_rows_with_quote",
        "unparsed_numeric_or_date_rows", "unparsed_boolean_rows"],
    "reconciliation_04_stock_snapshot_unattributed": [
        "valid_sale_rows_without_stock_code", "rfm_snapshot", "unattributed_revenue"],
    "reconciliation_05_monthly_view": ["monthly_rows", "monthly_gross_total"],
    "reconciliation_06_country_view": ["country_rows", "country_gross_total"],
    "reconciliation_07_products_view": [
        "product_rows", "product_gross_total", "product_units_total"],
    "reconciliation_08_rfm_view": ["rfm_customers", "rfm_monetary_total"],
}
FILES.update({f"checks_{stem[15:17]}": HQL / "checks" / f"{stem}.hql" for stem in CHECK_BATCHES})
VIEWS = {"monthly": "v_monthly_revenue", "country": "v_country_sales",
         "products": "v_top_products", "rfm": "v_customer_rfm"}
EXPORT_COLUMNS = {"x_monthly": MONTHLY_COLUMNS, "x_country": COUNTRY_COLUMNS,
                  "x_products": PRODUCT_COLUMNS, "x_rfm": RFM_COLUMNS}
VIEW_COLUMNS = {"monthly": MONTHLY_COLUMNS, "country": COUNTRY_COLUMNS,
                "products": PRODUCT_COLUMNS, "rfm": RFM_COLUMNS}
ALLOWED_BIG_INTEGERS = {"1000000", "10000"}  # percent scaling: units of 0.0001 percent


def raw(key) -> str:
    return FILES[key].read_text(encoding="utf-8")


def code(key) -> str:
    """The SQL with `--` comments removed."""
    return re.sub(r"--[^\n]*", "", raw(key))


def header(key) -> str:
    """Comment text, joined and whitespace-normalised, lower-cased (phrases may wrap lines)."""
    comments = re.findall(r"--\s?([^\n]*)", raw(key))
    return re.sub(r"\s+", " ", " ".join(comments)).lower()


def all_code() -> str:
    return "\n".join(code(k) for k in FILES)


def select_aliases(sql: str) -> list[str]:
    """Aliases of the final SELECT list: lines that end in `AS name` (optionally `,`)."""
    final = sql[sql.rindex("\nSELECT") :]
    final = final[: final.index("\nFROM")]
    return re.findall(r"\bAS\s+(\w+)\s*,?\s*$", final, flags=re.MULTILINE)


# ----------------------------------------------------------------------- files & hygiene


def test_expected_files_exist_and_nothing_else():
    for key, path in FILES.items():
        assert path.is_file() and path.stat().st_size > 0, key
    found = {p for p in HQL.rglob("*.hql")}
    assert found == set(FILES.values())


# Status comments. Every file was executed on Hive 4.1.0 (local Docker, one node, one DataNode) and
# the results were compared with the Python reference; the headers must say exactly that, and the
# one file that FAILED when run as a single query must not claim otherwise.

@pytest.mark.parametrize("key", [k for k in FILES if k != "checks"])
def test_every_runnable_file_states_that_it_was_executed_on_hive(key):
    text = header(key)
    assert "executed on hive 4.1.0" in text, key
    assert "not yet executed" not in text and "unverified on a running hive" not in text, key


@pytest.mark.parametrize("key", ["database", "raw", "transactions"])
def test_setup_scripts_state_the_observed_outcome(key):
    text = header(key)
    assert "local docker, one node, one datanode" in text, key
    if key == "database":
        assert "retailpulse" in text and "/retailpulse/warehouse" in text
    if key == "raw":
        assert "536,641 data rows" in text and "header line was skipped" in text
    if key == "transactions":
        assert "536,641 rows" in text and "1,454" in text and "135,037" in text


@pytest.mark.parametrize("key", ["monthly", "country", "products", "rfm"])
def test_views_state_what_was_verified_on_hive(key):
    text = header(key)
    assert "verified on hive 4.1.0" in text and "retailpulse hive compare" in text, key


@pytest.mark.parametrize("key", [f"checks_0{i}" for i in range(1, 9)])
def test_reconciliation_batches_state_that_they_passed(key):
    text = header(key)
    assert "executed on hive 4.1.0" in text and "all its checks passed" in text, key


def test_the_single_query_reconciliation_script_says_it_failed_and_is_superseded():
    text = header("checks")  # comment text, whitespace-joined, lower case
    assert "not yet executed" not in text
    for phrase in ("superseded", "failed", "counters limit exceeded", "121 max=120",
                   "reconciliation_01_", "all 27 checks passed", "never passed"):
        assert phrase in text, phrase


@pytest.mark.parametrize("key", sorted(EXPORT_COLUMNS))
def test_verified_exports_state_what_was_actually_checked(key):
    """The four export queries ran on Hive and their output passed the comparator; say so, and
    keep that claim separate from the reconciliation checks (which have their own files)."""
    head = raw(key).split("CREATE")[0].split("SELECT")[0]
    assert "NOT YET EXECUTED" not in head
    assert "EXECUTED on Hive 4.1.0" in head
    assert "passed" in head and "retailpulse hive compare" in head
    assert "reconciliation" not in head.lower()


@pytest.mark.parametrize("key", FILES)
def test_statements_are_terminated_and_balanced(key):
    sql = code(key).strip()
    assert sql.endswith(";")
    stripped = re.sub(r"'(?:[^']|'')*'", "''", sql)  # drop string literals
    assert stripped.count("(") == stripped.count(")")
    assert sql.count("'") % 2 == 0
    assert "\t" not in raw(key)


def test_only_declared_variables_are_used_and_no_environment_is_hard_coded():
    used = {k: set(re.findall(r"\$\{hivevar:(\w+)\}", code(k))) for k in FILES}
    assert used["raw"] == {"db", "clean_dir"}
    assert all(v == {"db"} for k, v in used.items() if k != "raw")
    text = all_code().lower()
    for forbidden in ("localhost", "hdfs://", "jdbc:", "retailpulse.", "/retailpulse"):
        assert forbidden not in text, forbidden


def test_no_nondeterministic_or_clock_dependent_functions():
    text = all_code().upper()
    for forbidden in ("NTILE", "CURRENT_DATE", "CURRENT_TIMESTAMP", "UNIX_TIMESTAMP", "RAND(",
                      "SYSDATE", "LIMIT", "TABLESAMPLE"):
        assert forbidden not in text, forbidden


def test_no_expected_results_are_hard_coded_in_sql():
    text = all_code()
    assert not re.findall(r"(?<![\w.])\d+\.\d{2,}(?![\w])", text), "decimal literal"
    big = {n for n in re.findall(r"(?<![\w.'-])\d{5,}(?![\w.'-])", text)}
    assert big <= ALLOWED_BIG_INTEGERS, big - ALLOWED_BIG_INTEGERS
    assert not re.findall(r"'\d{4}-\d{2}(-\d{2})?'", text), "date or month literal"


# ----------------------------------------------------------------------- raw + canonical table


def test_raw_table_matches_the_cleaned_csv_header(tmp_path):
    ddl = code("raw")
    body = ddl[ddl.index("(") : ddl.index("ROW FORMAT")]
    columns = re.findall(r"^\s*(\w+)\s+STRING,?\s*$", body, flags=re.MULTILINE)
    assert columns == CSV_COLUMNS and len(columns) == 17
    cfg = CleaningConfig()  # the writer's real header must equal the column list
    raw_rows = [["1", "A", "X", 1, "2011-01-01 10:00:00", 1.0, "c", "UK"]]
    paths = write_outputs(clean_dataframe(make_raw(raw_rows), cfg), tmp_path / "p", tmp_path / "i",
                          config=cfg)
    assert paths["clean"].read_text().splitlines()[0].split(",") == columns


def test_real_csv_header_equals_raw_table_columns_when_present():
    real = HQL.parent / "data" / "processed" / "online_retail_clean.csv"
    if not real.exists():
        pytest.skip("cleaned CSV not generated")
    with real.open(encoding="utf-8") as fh:
        assert fh.readline().rstrip("\n").split(",") == CSV_COLUMNS


def test_raw_table_is_external_opencsv_with_header_skip():
    ddl = code("raw")
    assert "CREATE EXTERNAL TABLE" in ddl
    assert "org.apache.hadoop.hive.serde2.OpenCSVSerde" in ddl
    assert "'quoteChar'     = '\"'" in ddl and "'separatorChar' = ','" in ddl
    assert "'skip.header.line.count' = '1'" in ddl
    assert "LOCATION '${hivevar:clean_dir}'" in ddl


def test_raw_file_documents_quote_handling_and_what_was_verified():
    text = header("raw")
    for phrase in ("doubled", "quoted", "empty field", "verified on hive 4.1.0",
                   "skip.header.line.count", "byte offset 239"):
        assert phrase in text, phrase


def test_transactions_table_types_and_load():
    sql = code("transactions")
    types = dict(re.findall(r"^\s*(\w+)\s+((?:DECIMAL\(\d+,\d+\))|\w+),?\s*$",
                            sql[: sql.index("STORED AS ORC")], flags=re.MULTILINE))
    expected_names = ["invoice_ts" if c == "invoice_date" else c for c in CSV_COLUMNS]
    assert list(types) == expected_names
    assert types["line_revenue"] == "DECIMAL(14,2)" and types["unit_price"] == "DECIMAL(12,3)"
    assert types["invoice_ts"] == "TIMESTAMP" and types["quantity"] == "INT"
    assert types["source_row"] == "INT" and types["customer_id"] == "STRING"
    flags = [c for c in CSV_COLUMNS if c.startswith("is_")]
    assert len(flags) == 6 and all(types[f] == "BOOLEAN" for f in flags)
    assert "STORED AS ORC" in sql and "INSERT OVERWRITE TABLE" in sql
    for f in flags:  # exact-word parsing, never CAST(... AS BOOLEAN)
        assert f"WHEN {f} = 'True' THEN true WHEN {f} = 'False' THEN false" in sql
    assert "AS BOOLEAN" not in sql.upper()
    assert "CAST(invoice_date AS TIMESTAMP)" in sql
    for column in CSV_COLUMNS:  # every CSV column is read by the load
        assert re.search(rf"\b{column}\b", sql[sql.index("INSERT OVERWRITE") :]), column
    assert "WHERE" not in sql.upper().split("INSERT OVERWRITE")[1]  # nothing is filtered out


def test_transactions_null_handling_is_documented_and_applied():
    sql = code("transactions")
    for column in ("description", "customer_id", "country"):
        assert f"WHEN {column} IS NULL OR {column} = '' THEN NULL" in sql, column
    text = header("transactions")
    for phrase in ("never imputed", "nothing is filtered", "is_valid_sale", "line_revenue",
                   "decimal(14,2)", "idempotent", "unparsed"):
        assert phrase in text, phrase


# ----------------------------------------------------------------------- views & exports


@pytest.mark.parametrize("key", VIEWS)
def test_view_defined_on_the_canonical_table_with_python_columns(key):
    sql = code(key)
    assert f"CREATE OR REPLACE VIEW ${{hivevar:db}}.{VIEWS[key]} AS" in sql
    assert "retail_transactions" in sql and "retail_raw_csv" not in sql
    assert select_aliases(sql) == VIEW_COLUMNS[key]


@pytest.mark.parametrize("key", EXPORT_COLUMNS)
def test_export_columns_equal_the_reference_export_headers(key):
    sql = code(key)
    assert select_aliases(sql) == EXPORT_COLUMNS[key]
    view = VIEWS[key.removeprefix("x_")]
    assert f"FROM ${{hivevar:db}}.{view}" in sql


def test_export_row_order_matches_the_python_reference():
    assert "ORDER BY month ASC;" in code("x_monthly")
    # Numeric columns of the view (alias v), not the STRING select aliases of the same name: a bare
    # "ORDER BY gross_revenue" / "ORDER BY revenue_rank" sorted as text on Hive (verified).
    assert "FROM ${hivevar:db}.v_country_sales v\n" in code("x_country")
    assert "ORDER BY v.gross_revenue DESC, v.country ASC;" in code("x_country")
    assert "FROM ${hivevar:db}.v_top_products v\n" in code("x_products")
    assert "ORDER BY v.revenue_rank ASC;" in code("x_products")
    assert "ORDER BY customer_id ASC;" in code("x_rfm")


def test_exports_blank_out_nulls_and_document_numeric_comparison():
    assert "COALESCE(CAST(avg_order_value AS STRING), '')" in code("x_monthly")
    assert "COALESCE(CAST(revenue_share_pct AS STRING), '')" in code("x_country")
    assert "COALESCE(description, '')" in code("x_products")
    for key in ("x_monthly", "x_country", "x_rfm"):
        assert "numeric" in header(key)
    assert "tsv2" in raw("x_products")  # descriptions contain commas


def test_all_views_use_the_valid_sale_flag_not_a_redefinition():
    for key in ("monthly", "country", "products", "rfm"):
        sql = code(key)
        assert "is_valid_sale" in sql
        assert not re.search(r"quantity\s*>\s*0|unit_price\s*>\s*0", sql), key
        assert "unit_price" not in sql, f"{key}: revenue must come from line_revenue"
    assert "line_revenue" in code("monthly")


# ----------------------------------------------------------------------- policies


def test_products_ranking_is_deterministic_and_inclusive():
    sql = code("products")
    by_revenue = "ROW_NUMBER() OVER (ORDER BY a.gross_revenue DESC, a.stock_code ASC)"
    by_units = "ROW_NUMBER() OVER (ORDER BY a.valid_units DESC, a.stock_code ASC)"
    assert f"{by_revenue} AS revenue_rank" in sql
    assert f"{by_units} AS unit_rank" in sql
    assert "PARTITION BY stock_code ORDER BY n DESC, description ASC" in sql
    assert "RLIKE '^[A-Za-z]+$'" in sql
    assert "WHERE is_valid_sale" in sql
    assert "RLIKE" not in sql.split("FROM agg a")[0].replace("RLIKE '^[A-Za-z]+$'", "")  # flag only
    text = header("products")
    for phrase in ("case-sensitive", "included", "bank charges", "alphabetically smallest",
                   "row order never breaks a tie", "verified on hive 4.1.0"):
        assert phrase in text, phrase


def test_rfm_scoring_uses_min_rank_not_ntile():
    sql = code("rfm")
    assert sql.count("RANK() OVER") == 3 and "ROW_NUMBER" not in sql
    assert "RANK() OVER (ORDER BY recency_days DESC) AS r_rank" in sql  # most days = worst
    assert "RANK() OVER (ORDER BY frequency ASC) AS f_rank" in sql
    assert "RANK() OVER (ORDER BY monetary ASC) AS m_rank" in sql
    for letter in "rfm":
        assert f"1 + ((({letter}_rank - 1) * 5) DIV n) AS {letter}_score" in sql
    assert "COUNT(*) OVER () AS n" in sql
    assert "WHERE is_valid_sale AND customer_id IS NOT NULL" in sql
    text = header("rfm")
    for phrase in ("never assigned", "ntile", "snapshot", "strictly_worse", "no customer segments"):
        assert phrase in text, phrase


def test_rfm_snapshot_comes_from_the_data_over_all_valid_sales():
    sql = code("rfm")
    snapshot = sql[sql.index("WITH snapshot AS") : sql.index("customers AS")]
    assert "MAX(invoice_ts)" in snapshot and "date_add(" in snapshot
    assert "is_valid_sale" in snapshot and "customer_id" not in snapshot  # includes unknown ids
    assert "datediff(s.snapshot_day, c.last_sale_day)" in sql


def test_partial_month_is_derived_from_data_coverage():
    sql = code("monthly")
    assert "MIN(invoice_ts)" in sql and "MAX(invoice_ts)" in sql
    assert "last_day(c.last_day_seen)" in sql
    assert "c.first_day_seen > concat(date_format(c.first_day_seen, 'yyyy-MM'), '-01')" in sql
    assert "AS is_partial_month" in sql
    text = header("monthly")
    for phrase in ("partial", "no month is hard-coded", "all rows", "not exact net revenue",
                   "half up", "div", "known_customers", "adjustments"):
        assert phrase in text, phrase


def test_monthly_cancellations_and_exclusions_follow_the_flags():
    sql = code("monthly")
    assert "CASE WHEN is_cancellation THEN line_revenue END" in sql
    assert "is_negative_quantity AND NOT is_cancellation" in sql
    assert "SUM(CASE WHEN is_nonpositive_price THEN 1 ELSE 0 END)" in sql
    assert "COUNT(DISTINCT CASE WHEN is_valid_sale THEN customer_id END)" in sql  # NULL ids ignored
    assert "m.gross_revenue + m.cancellation_revenue" in sql


def test_country_policy_keeps_special_and_missing_values():
    sql = code("country")
    assert "WHEN country IS NULL OR trim(country) = '' THEN '(missing)' ELSE country END" in sql
    assert "Unspecified" not in sql and "European Community" not in sql  # never special-cased
    assert "lower(" not in sql.lower() and "upper(" not in sql.lower()  # no case-folding
    assert "CASE WHEN t.total_cents = 0 THEN NULL" in sql
    text = header("country")
    for phrase in ("unspecified", "european community", "(missing)", "zero revenue",
                   "half up", "never renamed"):
        assert phrase in text, phrase


# ----------------------------------------------------------------------- reconciliation


def test_reconciliation_check_names_equal_the_python_contract():
    names = re.findall(r"SELECT\s+'(\w+)'", code("checks"))
    assert len(names) == len(set(names))
    assert set(names) == {spec.name for spec in hc.CHECKS}
    assert len(hc.CHECKS) == len({spec.name for spec in hc.CHECKS})
    assert "ORDER BY check_name" in code("checks")


def test_reconciliation_sql_contains_no_expected_values():
    for key in ["checks", *BATCH_KEYS]:
        text = code(key)
        assert not re.search(r"=\s*\d{3,}", text) and not re.search(r"\b\d{4,}\b", text), key
        assert "expected" not in text.lower(), key


# The 27 checks were split into 8 queries because the single query hit Tez's 120-counter limit.
# These tests cover the SPLIT on paper only; they say nothing about whether a batch fits the limit.

BATCH_KEYS = [f"checks_{stem[15:17]}" for stem in CHECK_BATCHES]


def _branches(sql: str) -> dict[str, str]:
    """check name -> its SELECT branch, with the column aliases (the only allowed addition) and
    whitespace normalised away."""
    inner = sql[sql.index("FROM (\n") + len("FROM (\n") : sql.index("\n) checks")]
    out = {}
    for branch in re.split(r"\n\s*UNION ALL\n", inner):
        name = re.match(r"\s*SELECT\s+'(\w+)'", branch).group(1)
        plain = branch.replace(" AS check_name", "").replace(" AS actual", "")
        out[name] = re.sub(r"\s+", " ", plain).strip()
    return out


def test_batches_contain_every_contract_check_exactly_once():
    names = [n for batch in CHECK_BATCHES.values() for n in batch]
    assert len(names) == len(set(names)) == len(hc.CHECKS) == 27
    assert set(names) == {spec.name for spec in hc.CHECKS}
    for key, (stem, planned) in zip(BATCH_KEYS, CHECK_BATCHES.items(), strict=True):
        found = re.findall(r"SELECT\s+'(\w+)'", code(key))
        assert found == planned, stem  # same checks, same order, none extra
        assert 2 <= len(found) <= 5  # small on purpose


def test_batch_checks_are_the_original_expressions():
    original = _branches(code("checks"))
    assert len(original) == 27
    for key in BATCH_KEYS:
        for name, branch in _branches(code(key)).items():
            assert branch == original[name], name  # same expression, filter and CAST to STRING


@pytest.mark.parametrize("key", BATCH_KEYS)
def test_each_batch_is_read_only_and_returns_check_name_and_actual(key):
    sql = code(key)
    assert not re.search(
        r"\b(INSERT|CREATE|DROP|ALTER|TRUNCATE|LOAD|DELETE|UPDATE|MERGE|SET|EXPORT|IMPORT)\b",
        sql, flags=re.IGNORECASE)
    assert re.match(r"\s*SELECT check_name, actual\nFROM \(\n", sql)
    assert sql.rstrip().endswith(") checks\nORDER BY check_name;")
    first = sql.split("UNION ALL")[0]
    assert first.count(" AS check_name") == 1 and first.count(" AS actual") == 1
    assert sql.count(" AS check_name") == 1 and sql.count(" AS actual") == 1
    assert set(re.findall(r"\$\{hivevar:(\w+)\}", sql)) == {"db"}


def test_batch_sequence_is_numbered_complete_and_documented():
    on_disk = sorted(p.stem for p in (HQL / "checks").glob("reconciliation_0*.hql"))
    assert on_disk == list(CHECK_BATCHES)  # deterministic: glob order == execution order
    assert [int(s.split("_")[1]) for s in on_disk] == list(range(1, len(on_disk) + 1))
    text = DOCS.read_text(encoding="utf-8")
    positions = [text.index(f"hql/checks/{stem}.hql") for stem in CHECK_BATCHES]
    assert positions == sorted(positions)  # documented in the same order
    for phrase in ("121 max=120", "one header", "superseded", "27 of 27"):
        assert phrase in text.lower(), phrase


def test_every_contract_check_has_a_documented_source():
    for spec in hc.CHECKS:
        assert spec.kind in {"int", "decimal", "text"}
        assert spec.source.split(":")[0] in {
            "quality report", "manifest summary", "manifest exports", "independent CSV pass",
            "structural", "derived"}, spec


# ----------------------------------------------------------------------- documentation


def test_hive_doc_lists_every_sql_file_and_the_verified_status():
    text = DOCS.read_text(encoding="utf-8")
    for path in FILES.values():
        assert path.relative_to(HQL.parent).as_posix() in text, path.name
    lowered = text.lower()
    for phrase in ("hive 4.1.0", "python reference", "execution order", "hive_contract",
                   "one namenode", "one datanode", "single-node"):
        assert phrase in lowered, phrase
    for stale in ("has not been executed", "never run on hive output", "not yet executed",
                  "no hive output has been compared"):
        assert stale not in lowered, stale
    assert Path(DOCS).stat().st_size < 30_000  # concise


def test_hive_doc_reports_the_evidence_results_and_limits():
    text = DOCS.read_text(encoding="utf-8")
    lowered = re.sub(r"\s+", " ", text.lower())  # phrases may wrap lines
    for evidence in ("data/hive/checks_run/checks.tsv", "data/hive/4w_comparison_report.json",
                     "4s_monthly_revenue.tsv", "4s_country_sales.tsv", "4s_top_products.tsv"):
        assert evidence in text, evidence
    for result in ("536,641", "524,877", "10,631,048.74", "5,572,419", "27 of 27",
                   "8,887,208.89", "1,743,839.85"):
        assert result in text, result
    # what the result does NOT show
    for limit in ("not independent external validation", "no performance measurement",
                  "simple authentication", "under-replicated", "counters limit exceeded",
                  "reproducible from this document", "not re-run"):
        assert limit in lowered, limit
    assert "0 missing and 0 corrupt" in lowered


def _compose_service_blocks() -> dict[str, str]:
    text = (HQL.parent / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    services = text.split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    parts = re.split(r"^  (\w+):\n", services, flags=re.MULTILINE)
    return {name: body for name, body in zip(parts[1::2], parts[2::2], strict=True)}


def test_fresh_clone_setup_is_documented_in_order_and_matches_the_repository():
    root = HQL.parent
    doc = DOCS.read_text(encoding="utf-8")
    start = doc.index("## Fresh clone: prepare Hadoop before starting Compose")
    section = doc[start : doc.index("\n## Commands", start)]
    prose = re.sub(r"\s+", " ", section)  # phrases may wrap lines
    assert "does not work on a fresh clone" in prose
    assert "not re-run from a clean clone" in prose
    # the three documented commands, in the order that has to be followed
    fetch = "bash docker/hadoop/fetch.sh"
    build = "docker compose -f docker/docker-compose.yml build namenode"
    up = "docker compose -f docker/docker-compose.yml up -d --no-deps namenode"
    assert 0 < section.index(fetch) < section.index(build) < section.index(up)
    assert section.index("up -d --no-deps datanode") < section.index("up -d --no-deps hive")
    assert "retailpulse health --hdfs" in section and "SELECT 1" in section
    # ... and the repository really is what those commands assume
    fetch_script = (root / "docker" / "hadoop" / "fetch.sh").read_text(encoding="utf-8")
    assert (root / "docker" / "hadoop" / "fetch.sh").is_file()
    assert 'DEST="$(cd "$(dirname "$0")" && pwd)/dist"' in fetch_script  # works from any cwd
    assert "shasum -a 512 -c" in fetch_script and "curl -fL -C -" in fetch_script
    archive = "hadoop-3.4.3-aarch64.tar.gz"
    assert f"COPY hadoop/dist/{archive.replace('3.4.3', '${HADOOP_VERSION}')}" in (
        root / "docker" / "hadoop" / "Dockerfile").read_text(encoding="utf-8")
    assert archive in section and "docker/hadoop/dist/" in section
    ignored = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "docker/hadoop/dist/" in ignored  # why the fetch step exists
    services = _compose_service_blocks()
    assert set(services) == {"namenode", "datanode", "hive"}
    assert "build:" in services["namenode"]
    assert "build:" not in services["datanode"] and "build:" not in services["hive"]
    tag = "retailpulse/hadoop:3.4.3-arm64"
    assert tag in services["namenode"] and tag in services["datanode"] and tag in section
    assert all("platform: linux/arm64" in body for body in services.values())
    assert "linux/arm64" in section and "No other architecture is configured or tested" in prose


def test_review_fixes_stay_fixed():
    """data/hive is Git-ignored and created by no command, so the documented redirects into it
    must create it first; the Compose header and the analytics wording must not look unfinished."""
    root = HQL.parent
    doc = DOCS.read_text(encoding="utf-8")
    assert "mkdir -p data/hive/checks_run" in doc
    # a bare `mkdir data/hive/...` fails when the parent does not exist
    assert not re.search(r"^mkdir data/hive", doc, flags=re.MULTILINE)
    assert "`mkdir -p data/hive` first" in re.sub(r"\s+", " ", doc)
    compose = (root / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "not-yet-started" not in compose.splitlines()[0]
    reference = (root / "src" / "retailpulse" / "analytics" / "reference.py").read_text(
        encoding="utf-8")
    assert "step 1" not in reference.split('"""')[1]
    for name in ("analytics_cli.py", "analytics/export.py"):
        text = (root / "src" / "retailpulse" / name).read_text(encoding="utf-8")
        assert "for later" not in text, name


def test_readme_points_at_the_fresh_clone_setup():
    readme = (HQL.parent / "README.md").read_text(encoding="utf-8")
    assert "bash docker/hadoop/fetch.sh" in readme
    assert "docker compose -f docker/docker-compose.yml build namenode" in readme
    assert "does not work on a fresh clone" in re.sub(r"\s+", " ", readme)
    anchor = "docs/hive.md#fresh-clone-prepare-hadoop-before-starting-compose"
    assert anchor in readme
    heading = "## Fresh clone: prepare Hadoop before starting Compose"
    slug = re.sub(r"[^a-z0-9 -]", "", heading[3:].lower()).replace(" ", "-")
    assert anchor.endswith("#" + slug) and heading in DOCS.read_text(encoding="utf-8")


def test_readme_status_matches_the_verified_hive_execution():
    text = (HQL.parent / "README.md").read_text(encoding="utf-8")
    lowered = re.sub(r"\s+", " ", text.lower())  # phrases may wrap lines
    for phrase in ("hive 4.1.0", "27 of 27", "docs/hive.md", "single node", "not independent",
                   "scalability or performance"):
        assert phrase in lowered, phrase
    for stale in ("never executed", "not built or run yet", "later milestones", "offline only"):
        assert stale not in lowered, stale


def test_dashboard_and_data_quality_docs_agree_with_the_verified_hive_status():
    docs = HQL.parent / "docs"
    dashboard = re.sub(r"\s+", " ", (docs / "dashboard.md").read_text(encoding="utf-8").lower())
    quality = re.sub(r"\s+", " ", (docs / "data-quality.md").read_text(encoding="utf-8").lower())
    assert "no hive or hdfs comparison yet" not in dashboard
    assert "later milestones" not in quality
    # the dashboard queries live Hive, labels the Python baseline as not Hive output, and says
    # where the Hive-versus-Python comparison lives
    assert "not hive output" in dashboard and "hive.md" in dashboard
    assert "live hive" in dashboard and "(fallback)" in dashboard
    assert "does not run the 27 reconciliation checks" in dashboard
    assert "not an independent oracle" in dashboard
    assert "single-node" in quality and "hive.md" in quality


# ----------------------------------------------------------------------- formula mirror
# The SQL computes three results with integer arithmetic. These tests re-state those exact
# formulas in Python and compare them with the Python reference. They check the MATHEMATICS the
# SQL encodes; they do not run the SQL and say nothing about Hive syntax or behaviour.


def sql_avg_cents(cents: int, n: int) -> int:  # (2*cents + n) DIV (2*n)
    return (2 * cents + n) // (2 * n)


def sql_share_units(part: int, total: int) -> int:  # (2*1000000*part + total) DIV (2*total)
    return (2 * 1_000_000 * part + total) // (2 * total)


def sql_score(rank: int, n: int) -> int:  # 1 + (((rank - 1) * 5) DIV n)
    return 1 + (((rank - 1) * 5) // n)


def test_formulas_in_the_sql_are_the_ones_mirrored_here():
    assert "(2 * CAST(m.gross_revenue * 100 AS BIGINT)) + m.valid_invoices" in code("monthly")
    assert "DIV (2 * m.valid_invoices)" in code("monthly")
    share = "(2 * 1000000 * CAST(b.gross_revenue * 100 AS BIGINT)) + t.total_cents"
    assert share in code("country")
    assert "DIV (2 * t.total_cents)" in code("country")


def test_average_and_share_formulas_equal_the_python_reference_on_random_values():
    import random
    from decimal import Decimal

    from retailpulse.analytics.reference import _average, _share_pct

    rng = random.Random(7)
    for _ in range(3000):
        cents, n = rng.randint(0, 10**9), rng.randint(1, 5000)
        assert Decimal(sql_avg_cents(cents, n)) / 100 == _average(cents, n)
        total = cents + rng.randint(1, 10**9)
        assert Decimal(sql_share_units(cents, total)) / 10000 == _share_pct(cents, total)
    assert Decimal(sql_avg_cents(5, 2)) / 100 == Decimal("0.03")  # 0.025 rounds half UP


def test_rank_score_formula_equals_the_python_reference_including_ties():
    import random

    import pandas as pd

    from retailpulse.analytics.reference import rank_score

    rng = random.Random(11)
    for n in (1, 2, 3, 5, 7, 40, 301):
        values = pd.Series([rng.randint(0, max(2, n // 3)) for _ in range(n)])  # many ties
        for higher_is_better in (True, False):
            worse = [(values < v).sum() if higher_is_better else (values > v).sum() for v in values]
            sql = [sql_score(int(w) + 1, n) for w in worse]  # RANK() = strictly worse + 1
            assert sql == rank_score(values, higher_is_better=higher_is_better).tolist()


def test_formulas_reproduce_the_real_reference_exports_when_present():
    from bisect import bisect_left, bisect_right
    from decimal import Decimal

    import retailpulse.dashboard_data as dd

    real = dd.default_reference_dir()
    skip_unless_real_reference(real)
    data = dd.load_reference(real)
    for row in data.monthly.itertuples():
        if row.valid_invoices:
            cents = int(row.gross_revenue * 100)
            assert Decimal(sql_avg_cents(cents, row.valid_invoices)) / 100 == row.avg_order_value
    total = int(data.derived.valid_sale_revenue * 100)
    for row in data.countries.itertuples():
        units = sql_share_units(int(row.gross_revenue * 100), total)
        assert Decimal(units) / 10000 == row.revenue_share_pct
    c = data.customers
    n = len(c)
    recency = sorted(c["recency_days"])
    frequency = sorted(c["frequency"])
    monetary = sorted(c["monetary"])
    for row in c.itertuples():
        r_worse = n - bisect_right(recency, row.recency_days)  # strictly larger recency
        f_worse = bisect_left(frequency, row.frequency)  # strictly smaller frequency
        m_worse = bisect_left(monetary, row.monetary)
        assert (sql_score(r_worse + 1, n), sql_score(f_worse + 1, n), sql_score(m_worse + 1, n)) \
            == (row.r_score, row.f_score, row.m_score)
