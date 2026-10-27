"""Expected values for the Hive reconciliation checks.

Nothing here talks to Hive: this module states what each of the 27 checks must return, and where
that expected value comes from. The checks themselves are SQL in ``hql/checks/``:

* ``reconciliation.hql`` (``CHECKS_FILE``): the ORIGINAL combined query, kept as the canonical
  definition of the 27 checks. On Hive 4.1.0 it exceeded Tez's 120-counter limit and never ran to
  completion; offline tests parse it to prove the batch files copy its expressions unchanged.
* ``reconciliation_01_*.hql`` ... ``reconciliation_08_*.hql``: the same 27 checks as eight small
  queries. These are what was executed. Their joined output passed this contract 27 of 27 in one
  local single-node run (evidence, Git-ignored: ``data/hive/checks_run/checks.tsv`` and
  ``data/hive/4w_comparison_report.json``; see docs/hive.md).

The expected values come from:

* the verified reference manifest (``data/reference/manifest.json``, loaded and checked by
  ``retailpulse.dashboard_data.load_reference``),
* the cleaning step's ``quality_report.json`` next to the cleaned CSV,
* an independent pass over the cleaned CSV (csv module, no pandas), and
* structural checks whose expected value is always zero.

No expected number is hard-coded: they are all read from those files at call time. They are the
project's own reference results, so agreement shows that Hive reproduces this contract; it is not
an independent external oracle.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

import retailpulse.dashboard_data as dd

HQL_DIR = dd.project_root() / "hql"
# The original single-query definition of the 27 checks. It is not what runs: execution uses the
# eight reconciliation_0N_*.hql batches. No command reads this path; it names the canonical
# definition for tests and documentation.
CHECKS_FILE = HQL_DIR / "checks" / "reconciliation.hql"
REPORT_NAME = "quality_report.json"


class ContractError(RuntimeError):
    """Expected values cannot be built (a source file is missing or unusable)."""


@dataclass(frozen=True)
class CheckSpec:
    name: str  # the check_name in reconciliation.hql and in exactly one reconciliation_0N batch
    kind: str  # "int", "decimal" or "text"
    source: str  # where the expected value comes from


CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec("raw_rows", "int", "quality report: output_rows"),
    CheckSpec("transaction_rows", "int", "quality report: output_rows"),
    CheckSpec("valid_sale_rows", "int", "quality report: valid_sale_rows"),
    CheckSpec("valid_sale_revenue", "decimal", "manifest summary: valid_sale_revenue"),
    CheckSpec("valid_units", "int", "manifest summary: valid_units"),
    CheckSpec("cancellation_rows", "int", "quality report: cancellation_rows"),
    CheckSpec("adjustment_rows", "int", "quality report: adjustment_rows"),
    CheckSpec("negative_quantity_rows", "int", "quality report: negative_quantity_rows"),
    CheckSpec("nonpositive_price_rows", "int", "quality report: nonpositive_price_rows"),
    CheckSpec("missing_description_rows", "int", "quality report: missing_description_rows"),
    CheckSpec("missing_customer_rows", "int", "quality report: missing_customer_rows"),
    CheckSpec("description_rows_with_comma", "int", "independent CSV pass"),
    CheckSpec("description_rows_with_quote", "int", "independent CSV pass"),
    CheckSpec("unparsed_numeric_or_date_rows", "int", "structural: must be 0"),
    CheckSpec("unparsed_boolean_rows", "int", "structural: must be 0"),
    CheckSpec("valid_sale_rows_without_stock_code", "int", "structural: must be 0"),
    CheckSpec("monthly_rows", "int", "manifest exports: monthly_revenue.csv rows"),
    CheckSpec("country_rows", "int", "manifest exports: country_sales.csv rows"),
    CheckSpec("product_rows", "int", "manifest exports: top_products.csv rows"),
    CheckSpec("rfm_customers", "int", "manifest exports: customer_rfm.csv rows"),
    CheckSpec("monthly_gross_total", "decimal", "manifest summary: valid_sale_revenue"),
    CheckSpec("country_gross_total", "decimal", "manifest summary: valid_sale_revenue"),
    CheckSpec("product_gross_total", "decimal", "manifest summary: valid_sale_revenue"),
    CheckSpec("product_units_total", "int", "manifest summary: valid_units"),
    CheckSpec("rfm_snapshot", "text", "manifest summary: rfm_snapshot_date"),
    CheckSpec("rfm_monetary_total", "decimal", "derived: sum of customer monetary"),
    CheckSpec("unattributed_revenue", "decimal", "derived: valid revenue - customer monetary"),
)


def csv_text_facts(path: Path) -> dict[str, int]:
    """Counts that exist only in the CSV text, from an independent csv-module pass."""
    comma = quote = 0
    with path.open(newline="", encoding="utf-8") as fh:
        for rec in csv.DictReader(fh):
            desc = rec["description"]
            comma += "," in desc
            quote += '"' in desc
    return {"description_rows_with_comma": comma, "description_rows_with_quote": quote}


def _quality_report(manifest: dict) -> tuple[dict, Path]:
    source = Path(manifest["source"]["path"])
    if not source.is_absolute():
        source = dd.project_root() / source
    report_path = source.parent / REPORT_NAME
    if not source.is_file() or not report_path.is_file():
        raise ContractError(
            f"need the cleaned CSV and {REPORT_NAME} next to it (looked for {source} and "
            f"{report_path}). Run `retailpulse data clean`."
        )
    return json.loads(report_path.read_text(encoding="utf-8")), source


def expected_values(reference_dir: Path | str | None = None) -> dict[str, str]:
    """Expected result of every check in ``CHECKS`` as text, built from verified project files."""
    try:
        data = dd.load_reference(reference_dir)
    except dd.ReferenceDataError as exc:
        raise ContractError(str(exc)) from exc
    manifest, summary = data.manifest, data.manifest["summary"]
    report, source = _quality_report(manifest)
    facts = csv_text_facts(source)
    rows = {name: info["rows"] for name, info in manifest["exports"].items()}
    revenue = format(Decimal(str(summary["valid_sale_revenue"])), "f")
    units = str(summary["valid_units"])
    values = {
        "raw_rows": report["output_rows"],
        "transaction_rows": report["output_rows"],
        "valid_sale_rows": report["valid_sale_rows"],
        "valid_sale_revenue": revenue,
        "valid_units": units,
        **{k: report[k] for k in ("cancellation_rows", "adjustment_rows", "negative_quantity_rows",
                                  "nonpositive_price_rows", "missing_description_rows",
                                  "missing_customer_rows")},
        **facts,
        "unparsed_numeric_or_date_rows": 0,
        "unparsed_boolean_rows": 0,
        "valid_sale_rows_without_stock_code": 0,
        "monthly_rows": rows["monthly_revenue.csv"],
        "country_rows": rows["country_sales.csv"],
        "product_rows": rows["top_products.csv"],
        "rfm_customers": rows["customer_rfm.csv"],
        "monthly_gross_total": revenue,
        "country_gross_total": revenue,
        "product_gross_total": revenue,
        "product_units_total": units,
        "rfm_snapshot": summary["rfm_snapshot_date"],
        "rfm_monetary_total": format(data.derived.known_customer_revenue, "f"),
        "unattributed_revenue": format(data.derived.unattributed_revenue, "f"),
    }
    return {name: str(value) for name, value in values.items()}


def compare(
    actual: Mapping[str, str], expected: Mapping[str, str], specs: tuple[CheckSpec, ...] = CHECKS
) -> list[str]:
    """Differences between Hive's check results and the expectations (empty list = all match).

    Integers and decimals are compared numerically (so '12.5' equals '12.50'); text exactly.
    Missing, unknown and unparsable results are reported, never ignored.
    """
    problems = []
    known = {spec.name for spec in specs}
    problems += [f"unexpected check in Hive output: {name}" for name in sorted(set(actual) - known)]
    for spec in specs:
        if spec.name not in actual:
            problems.append(f"{spec.name}: missing from Hive output")
            continue
        got, want = actual[spec.name].strip(), expected[spec.name]
        try:
            if spec.kind == "int":
                same = int(got) == int(want)
            elif spec.kind == "decimal":
                same = Decimal(got) == Decimal(want)
            else:
                same = got == want
        except (ValueError, InvalidOperation):
            problems.append(f"{spec.name}: unparsable result {got!r} (expected {want})")
            continue
        if not same:
            problems.append(f"{spec.name}: Hive returned {got}, expected {want} ({spec.source})")
    return problems
