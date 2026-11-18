# Hive warehouse (executed and verified on a local single-node setup)

**Status.** The SQL in `hql/` was executed on **Hive 4.1.0** (`apache/hive` image, HiveServer2 with
an embedded Derby metastore) reading **HDFS 3.4.3**, in a local Docker setup with **one NameNode
and one DataNode** on a laptop. The Hive results were compared with the Python reference baseline
(`data/reference/`) and agree: all four exports and all 27 reconciliation checks passed
`retailpulse hive compare`.

What that does and does not show:

- Expected values come from the project's own reference contract (`retailpulse.hive_contract`:
  the reference manifest, the quality report and an independent CSV pass). PASS means Hive
  reproduces **that contract**. It is not independent external validation.
- One machine, one DataNode, one run of each query. No multi-node cluster, no performance
  measurement, no production-security claim (HDFS uses simple authentication; ports are bound to
  localhost).

## Results of the verified run

| Item | Observed |
|---|---|
| Raw external table `retail_raw_csv` | 536,641 data rows; header skipped (first record at byte offset 239 = header length) |
| Typed ORC table `retail_transactions` | 536,641 rows; no NULLs in typed numeric, timestamp or boolean columns |
| Valid sales (`is_valid_sale`) | 524,877 rows; revenue 10,631,048.74; units 5,572,419; 19,959 invoices; 3,921 stock codes |
| Exports vs reference | monthly 13 rows, country 38, products 3,921, RFM customers 4,338: all PASS |
| Reconciliation checks | 27 of 27 pass (`data/hive/4w_comparison_report.json`) |
| RFM split | customer-attributed 8,887,208.89 + unattributed (unknown customer) 1,743,839.85 = 10,631,048.74 |

Checks are exact (decimals compared as `Decimal`, no tolerance).

## Latest live verification (2026-11-16)

A second, live Hive run on 2026-11-16 reproduced the exports and all 27 checks and matched the
files below byte for byte; it is separate from this 2026-10-27 evidence. The dashboard now queries
live Hive (its own five read-only queries, same views and export files) and falls back to the
Python reference, labelled, when Hive is down. Details, the archive location, the dashboard's
Hive source and how to start and stop the stack safely are in [operations.md](operations.md) and
[dashboard.md](dashboard.md).

## What was executed, and where the evidence is

`data/hive/` matches a `.gitignore` pattern, but 65 of its files were force-tracked in the 2026-10-27 commit (4884c5f) and are
historical evidence of the run: stage logs, the `4s_*` exports, `customer_rfm.tsv`, `checks_run/` and the comparison
reports. New files written there stay untracked unless force-added; the tests do not read them.

| Step | Script | Evidence (under `data/hive/`) |
|---|---|---|
| Upload the cleaned CSV to HDFS (size and SHA-256 read back and equal) | `hdfs dfs -put` (below) | n/a (terminal) |
| Database | `hql/01_database.hql` | `4o_01.out`, `4o_01.err` (earlier attempts `4j_01.*`, `4l_01.*` failed, see below) |
| Raw external CSV table | `hql/02_raw_clean_csv.hql` | `4p_02.*`, `4p_count.out`, `4p_rows.out`, `4p_agg.out` |
| Typed ORC table | `hql/03_transactions.hql` | `4q_03.*`, `4q_nulls.out`, `4q_recon.out` |
| Four views | `hql/analytics/*.hql` | `4r_view_*.out`, `4r_view_*.err` |
| Four exports | `hql/export/*.hql` | `4s_monthly_revenue.tsv`, `4s_country_sales.tsv`, `4s_top_products.tsv`, `customer_rfm.tsv` |
| Eight reconciliation batches | `hql/checks/reconciliation_0N_*.hql` | `checks_run/reconciliation_0N_*.tsv` and `.err`, combined `checks_run/checks.tsv` |
| Comparison | `retailpulse hive compare` | `4w_comparison_report.json` (PASS, all four exports and the checks) |

History kept as evidence, not deleted: `4r_comparison_report.json` (first comparison: FAIL, see
"Defects found by the comparison"), `4s_comparison_report.json` (four exports PASS, no checks
file), and the failed single-query reconciliation (`4r_export_checks.err`, `4u_checks.err` and
`4u_checks.tsv`).

**Canonical files (promoted 2026-11-16).** The unprefixed `monthly_revenue.tsv`,
`country_sales.tsv`, `top_products.tsv` and `checks.tsv` used to be the failed first-run exports
(uppercase `TRUE`/`FALSE`, text sort order) and an empty checks file. They were replaced by
byte-identical copies of `4s_monthly_revenue.tsv`, `4s_country_sales.tsv`, `4s_top_products.tsv`
and `checks_run/checks.tsv`, whose SHA-256 values equal those recorded in
`4w_comparison_report.json` (one passing run). `customer_rfm.tsv` was already the passing file.
This is a copy of the 2026-10-27 Hive output, not a new Hive run. The replaced files are kept,
with their hashes, in `data/hive_backups/<timestamp>/` (outside `data/hive/`).

**Content identity versus generation time.** The Python reference was regenerated on 2026-11-16
(`generated_at_utc` in `data/reference/manifest.json`). The four reference CSVs and the cleaned
source are byte-identical to the ones of 2026-10-27 (same SHA-256), so only the timestamp
differs. The older Hive reports (`4s_*`, `4w_*`) record the earlier timestamp; they match the
current reference by content and hash, not by generation time.

## Environment

`docker/docker-compose.yml` defines three services on one Docker network:

| Service | Image | Notes |
|---|---|---|
| `namenode`, `datanode` | `retailpulse/hadoop:3.4.3-arm64`, built from the official Apache aarch64 tarball (SHA-512 checked) | replication 1; Java 11 |
| `hive` | `apache/hive:4.1.0` pinned by digest | Java 17; Hadoop 3.4.1 client; HiveServer2 + embedded Derby; Tez local mode; 2 GiB limit; ports 10000 and 10002 on 127.0.0.1 only |

Things the run needed, each found by a real failure:

- **HDFS as the default filesystem.** The image's entrypoint is meant to link a mounted config
  directory but its `find` call fails (`find: command not found`), so `docker/conf/hive/core-site.xml`
  (`fs.defaultFS=hdfs://namenode:8020`) is mounted directly at `/opt/hive/conf/core-site.xml`.
  Without it Hive silently used the local filesystem.
- **HDFS proxy-user rules.** The embedded metastore reaches HDFS as `hadoop (auth:PROXY) via hadoop`.
  The NameNode rejected that (`unauthorized for user hadoop (auth:PROXY)`) until
  `hadoop.proxyuser.hadoop.hosts` and `.groups` were set in `docker/conf/hadoop/core-site.xml`
  (mounted read-only into the NameNode). `hosts` is the project's Docker subnet (`172.18.0.0/16`);
  if Docker recreates the network with another subnet it must be updated.
- `HADOOP_USER_NAME=hadoop` on the Hive container (simple authentication, local development only).
- `./hql` is mounted read-only at `/opt/retailpulse/hql`, and the client logging file at
  `/opt/beeline-client/` (next sections).
- The Derby metastore lives inside the Hive container (no volume): recreating it empties the
  metastore, so rerun the scripts. The table data stays in HDFS.

## Design

One canonical transaction table; every result is a view on it. No aggregate tables are filled by
hand, so a rerun cannot leave stale numbers.

```
data/processed/online_retail_clean.csv      (written by `retailpulse data clean`)
        |  upload to HDFS: <clean_dir>/online_retail_clean.csv
        v
retail_raw_csv        EXTERNAL, OpenCSVSerde, 17 STRING columns       hql/02_raw_clean_csv.hql
        |  INSERT OVERWRITE (typing, NULL handling; no row is filtered)
        v
retail_transactions   ORC, 17 typed columns                           hql/03_transactions.hql
        |
        +--> v_monthly_revenue   hql/analytics/monthly_revenue.hql
        +--> v_country_sales     hql/analytics/country_sales.hql
        +--> v_top_products      hql/analytics/top_products.hql
        +--> v_customer_rfm      hql/analytics/customer_rfm.hql
        |
        +--> exports, ordered like the Python files:
        |      hql/export/monthly_revenue.hql   hql/export/country_sales.hql
        |      hql/export/top_products.hql      hql/export/customer_rfm.hql
        +--> reconciliation checks, 8 batches            hql/checks/reconciliation_0N_*.hql
             (single-query form, superseded: hql/checks/reconciliation.hql)
```

Hive 4 reports `retail_transactions` as an EXTERNAL table (translated from managed, with purge
enabled); its files sit under the warehouse directory, `/retailpulse/warehouse` in HDFS.

### Execution order

1. `hql/01_database.hql` (creates the database)
2. `hql/02_raw_clean_csv.hql` (needs the CSV already in HDFS)
3. `hql/03_transactions.hql`
4. `hql/analytics/monthly_revenue.hql`, `hql/analytics/country_sales.hql`,
   `hql/analytics/top_products.hql`, `hql/analytics/customer_rfm.hql`
5. `hql/export/monthly_revenue.hql`, `hql/export/country_sales.hql`, `hql/export/top_products.hql`,
   `hql/export/customer_rfm.hql`, and the 8 reconciliation batches in numeric order (below)
6. `retailpulse hive compare`

Variables: `db` (all files) and `clean_dir` (only `02_raw_clean_csv.hql`), passed with
`--hivevar`. Defaults come from `RETAILPULSE_HIVE_DATABASE` and `RETAILPULSE_HDFS_BASE_PATH`.

### Typing and CSV parsing

| Topic | Rule |
|---|---|
| Quoted commas and quotes | `OpenCSVSerde` (quote `"`, separator `,`). The file doubles embedded quotes (`7"" SINGLE SIZE`). The data has no backslash, tab or carriage return. Verified on rows 111, 255 (commas), 873, 1408 (quotes) |
| Header | `skip.header.line.count = 1`; the external table points at a directory holding only the one CSV |
| Empty fields | `description`, `customer_id` and `country` become NULL; customers are never imputed |
| Dates | `invoice_date` text `yyyy-MM-dd HH:mm:ss` cast to `TIMESTAMP` (column `invoice_ts`) |
| Booleans | the exact words `True` / `False`, with `CASE`. `CAST(... AS BOOLEAN)` is not used |
| Money | `line_revenue DECIMAL(14,2)` is authoritative and summed as is; `unit_price DECIMAL(12,3)` is kept but never used for revenue |
| Quantity | `INT` (range seen: -80,995 to 80,995) |

### Business rules (same as the Python reference)

- **Valid sale:** the `is_valid_sale` column from the cleaning step, read and never redefined.
- **Cancellations, adjustments, negative quantities, non-positive prices:** kept as rows with
  flags. They are outside gross revenue. Cancellations are reported separately by month;
  `gross_plus_cancellations` is plain addition, not net revenue.
- **Unknown customers:** stay in revenue, invoices and units; excluded only from distinct-customer
  counts and from RFM. Their revenue is the `unattributed_revenue` check.
- **Partial month:** derived from the earliest and latest invoice dates over all rows (first month
  partial if data starts after its first day; last month partial if data ends before its last
  day). No month is written into the SQL.
- **Product ranks:** `ROW_NUMBER()` ordered by revenue (or units) descending, then `stock_code`
  ascending. All stock codes are kept; alphabetic-only codes are only flagged. Codes are
  case-sensitive.
- **Representative description:** most frequent non-missing description among valid sales, ties to
  the alphabetically smallest.
- **RFM:** snapshot = latest valid-sale date + 1 day over all valid sales. Score = `1 + floor(5 *
  strictly_worse / n)` using `RANK()` (ties share a score); `NTILE` is not used. No segments.
- **Average order value and revenue share:** computed in integer cents with `DIV`, rounded half up
  once, so no decimal-division rule can change them.

## Validating against the Python baseline

Expected values are not stored in the SQL or the tests. `retailpulse.hive_contract` builds them
from the verified reference manifest, the quality report and an independent pass over the cleaned
CSV:

```python
from retailpulse import hive_contract as hc
expected = hc.expected_values()          # reads and verifies data/reference/
problems = hc.compare(actual, expected)  # actual = {check_name: text} from the 8 check batches
```

As stated above, a match shows consistency with this contract. Table exports are compared
numerically (`12.5` equals `12.50`) and `customer_id` / `stock_code` as text, by the utility
described next.

## Comparing Hive exports

`retailpulse hive compare` compares four Hive query exports (and an optional checks file) with the
verified `data/reference/*.csv`. The reference is read, never written, and is first verified by
`dashboard_data` (manifest, SHA-256, headers, row counts).

### Expected files

A directory (default `data/hive/`, matched by `.gitignore`; see the evidence note above) containing, for the default `tsv` layout:

| File | Produced by | Compared with |
|---|---|---|
| `monthly_revenue.tsv` | `hql/export/monthly_revenue.hql` | `data/reference/monthly_revenue.csv` |
| `country_sales.tsv` | `hql/export/country_sales.hql` | `data/reference/country_sales.csv` |
| `top_products.tsv` | `hql/export/top_products.hql` | `data/reference/top_products.csv` |
| `customer_rfm.tsv` | `hql/export/customer_rfm.hql` | `data/reference/customer_rfm.csv` |
| `checks.tsv` (optional) | the 8 `hql/checks/reconciliation_0N_*.hql` batches, joined | `retailpulse.hive_contract` expectations |

The verified comparison used a temporary directory holding byte-identical copies of the passing
files under these names, because the directory also held earlier failed files of the same names.

### Input format

`--format tsv` (default): UTF-8, one header row, fields separated by one tab, **no quoting or
escaping**, one record per line. `--format csv` is RFC 4180. The `tsv` layout matched Beeline's
`--outputformat=tsv2` output for all five files in the verified run. The format is **declared**
with `--format`, never detected: the report and summary say "declared, not detected", and
declaring a layout neither recognises a file's structure nor shows where the file came from. A
tsv file read with `--format csv` fails. Observed
Beeline behaviour that shaped the SQL: `SELECT *` returns table-qualified headers
(`retail_raw_csv.source_row`), so the exports name every column with an alias; booleans print as
`TRUE` / `FALSE`, so exports lower-case them.

### Running it

```bash
retailpulse hive compare                              # uses data/hive and data/reference
retailpulse hive compare --hive-dir DIR --format tsv  # explicit directory and layout
retailpulse hive compare --report out/report.json --max-details 100
```

The command prints a short summary, writes a JSON report (default
`<hive dir>/comparison_report.json`; it refuses to write inside the reference directory) and exits
**0 only if every file matched, 1 otherwise** (a mismatch, a missing file, an unusable input or an
unverifiable reference). It does not read `data/hive/checks.tsv` unless that file exists: an empty
file left by a failed run is reported as a failure.

### What it checks

| Check | Rule |
|---|---|
| Files | all four exist; a missing file is a failure |
| Header | same column names in the same order as the reference |
| Records | exact field count; no blank lines; valid UTF-8 |
| Values | money and decimals: exact `Decimal` equality, **no tolerance** (`12.5` equals `12.50`); integers, ranks, booleans (`true` / `false`) and strings: exact, case-sensitive, never trimmed |
| Missing values | an empty field means missing, as in the reference; the text `NULL` or `0.00` where the reference is empty is a mismatch |
| Rows | rows are matched by key (month, country, stock_code, customer_id): missing rows, extra rows, duplicate keys and the row count are each reported |
| Order | the sequence of keys must equal the reference; neither side is sorted, and an order defect is its own failure |
| Checks file | each result is compared with `hive_contract.expected_values()`; missing, unknown, duplicate and unparsable results fail |

### Reading a failure

| Category in the report | Likely meaning |
|---|---|
| `header` | wrong, renamed, prefixed, reordered or missing columns, or an empty file; the found header is quoted |
| `field_count`, `malformed_row`, `malformed_value`, `encoding` | the file layout is not the declared one (quoting, trailer lines, `NULL` text, number format, boolean case) |
| `missing_file`, `missing_row`, `extra_row`, `row_count`, `duplicate_key` | the Hive result has different content or grouping from the reference |
| `row_order` | the data may be right but the export query's ORDER BY or tie-break differs |
| `value_mismatch` | a real difference; the entry gives file, row, line, key, column, expected and actual |
| `check_mismatch` | a reconciliation total, count or structural check disagrees |

### Defects found by the comparison (and fixed)

The first comparison of real Hive output (`4r_comparison_report.json`) failed. Only
`customer_rfm` passed; keys, row counts and numeric values already agreed. The causes:

1. **Boolean text:** Hive 4.1.0 prints `CAST(boolean AS STRING)` as `TRUE` / `FALSE`; the contract
   wants `true` / `false`. The exports now wrap it in `LOWER(...)`.
2. **Row order:** `ORDER BY gross_revenue` and `ORDER BY revenue_rank` resolved to the select-list
   aliases, which are STRING casts, so rows sorted as text (`8990682.03`, `826.74`, ...; ranks
   `1, 10, 100, ...`). The exports now order by the view's numeric columns (`v.gross_revenue`,
   `v.revenue_rank`).

After the fixes the three affected exports passed (`4s_comparison_report.json`).

## Clean Beeline output (verified)

By default Beeline prints Log4j2 status lines (`2026-... main WARN/INFO ...`) on **stdout**, ahead
of the result, which would corrupt an export. Cause (inspected): the Beeline launcher sets
`-Dlog4j.configurationFile=beeline-log4j2.properties`, which resolves to the copy inside
`hive-beeline-4.1.0.jar` with `status = INFO` and a deprecated `packages` attribute; Log4j2 writes
its own status messages to stdout unless `dest = err`. The appender itself already targets stderr.

Fix: `docker/conf/hive/beeline-log4j2.properties` is that file with `status = warn`, `dest = err`
and no `packages` line. It is client-side only and is **not** the server's configuration. It is
mounted read-only at `/opt/beeline-client/`, and Beeline reads it because the launcher puts a
caller-supplied `HADOOP_CLASSPATH` first.

Observed: stdout of every query in the verified run held only the result; stderr held the SLF4J
"multiple bindings" notice, a `log4j.properties is not found` warning (from setting
`HADOOP_CONF_DIR=/opt/hive/conf` for the Beeline process) and the native-library warning. An
unreachable server gave exit 1, empty stdout and the error on stderr. Keep stdout and stderr in
separate files and do not filter stdout.

## Reconciliation checks in 8 batches (verified)

**Why batches:** the original single query (`hql/checks/reconciliation.hql`, 27 checks joined by
`UNION ALL`) failed on Hive 4.1.0 twice, including once with `--hiveconf tez.counters.max=200`, with
`Counters limit exceeded: Too many counters: 121 max=120`. From the log: the whole query ran as one
Tez DAG of 47 vertices, and Hive's per-operator counters have names unique to each operator and
vertex, so the total grows with the size of the DAG, not with the number of checks. The session
value did not apply (the log says `tez.counters.max` is an application-master property, skipped
for the DAG). That is a reading of the log; no server-side setting was tried. The original file is
kept as the reference definition of the checks; it has never passed.

**The split:** 8 read-only files, 27 checks, each check's expression copied unchanged (only the
first branch of each batch gains the `AS check_name` / `AS actual` aliases a `UNION` needs). The
heavy views get a batch each. In the verified run every batch exited 0 and none hit the counter
limit.

| Batch | File | Checks |
|---|---|---|
| 1 | `hql/checks/reconciliation_01_totals.hql` | raw_rows, transaction_rows, valid_sale_rows, valid_sale_revenue, valid_units |
| 2 | `hql/checks/reconciliation_02_flag_counts.hql` | cancellation_rows, adjustment_rows, negative_quantity_rows, nonpositive_price_rows, missing_description_rows |
| 3 | `hql/checks/reconciliation_03_text_and_parse.hql` | missing_customer_rows, description_rows_with_comma, description_rows_with_quote, unparsed_numeric_or_date_rows, unparsed_boolean_rows |
| 4 | `hql/checks/reconciliation_04_stock_snapshot_unattributed.hql` | valid_sale_rows_without_stock_code, rfm_snapshot, unattributed_revenue |
| 5 | `hql/checks/reconciliation_05_monthly_view.hql` | monthly_rows, monthly_gross_total |
| 6 | `hql/checks/reconciliation_06_country_view.hql` | country_rows, country_gross_total |
| 7 | `hql/checks/reconciliation_07_products_view.hql` | product_rows, product_gross_total, product_units_total |
| 8 | `hql/checks/reconciliation_08_rfm_view.hql` | rfm_customers, rfm_monetary_total |

Run them one at a time and stop at the first failure. Every batch prints its own header, so join
them under **one header** (the comparator reads a `name -> value` map; order does not matter, a
repeated check is a failure). Write to a NEW directory; never reuse an old `checks.tsv`:

```bash
mkdir -p data/hive/checks_run          # -p: also creates data/hive/ (matched by .gitignore; evidence files are allow-listed)
for f in hql/checks/reconciliation_0*.hql; do       # numeric order
  n=$(basename "$f" .hql)
  $B -f "$f" > data/hive/checks_run/$n.tsv 2> data/hive/checks_run/$n.err || { echo "$n failed"; break; }
done
awk 'FNR==1 && NR!=1 {next} {print}' data/hive/checks_run/reconciliation_0*.tsv \
  > data/hive/checks_run/checks.tsv                  # one header + 27 rows
```

(`$B` is the Beeline invocation below, with the container path of each file.) Result of the
verified run: 27 unique rows, 27 of 27 equal to the expected values.

## Operating the existing stack

Start and stop the existing containers with `docker/stack.sh` and **never recreate the Hive
container**: its embedded Derby metastore is inside it, with no volume. See
[operations.md](operations.md) for the order, the warnings and the (not applied) hardening proposals.

## Fresh clone: prepare Hadoop before starting Compose

**`docker compose up` alone does not work on a fresh clone.** The Hadoop distribution archive is
not in Git (`docker/hadoop/dist/` is ignored), and the NameNode image is built from it: the
Dockerfile does `COPY hadoop/dist/hadoop-3.4.3-aarch64.tar.gz` (build context `docker/`). Without
that file the build, and therefore the first start of `namenode`, cannot succeed. Do the first-time
setup once; later starts need neither the fetch nor the build.

These steps were read from `docker/hadoop/fetch.sh`, the Dockerfile and `docker/docker-compose.yml`.
The fetch and build were run when this stack was first set up; the sequence below was **not
re-run from a clean clone** when it was written.

**Prerequisites.** Everything is configured for **linux/arm64** (the archive is the Apache
`aarch64` release, and every service sets `platform: linux/arm64`). It was run on an Apple-silicon
Mac with Docker Desktop (about 4 GB for its VM; the three memory limits add up to 3.3 GiB). No
other architecture is configured or tested. You also need `bash`, `curl`, `shasum`, network
access and several GB of free disk (observed: archive 517 MB, Hadoop image 1.1 GB, Hive image
2.4 GB, plus build cache). For the Python side run `make setup`, then `retailpulse data download`,
`retailpulse data clean` and `retailpulse data validate` (see the README) to produce
`data/processed/online_retail_clean.csv`.

**First-time setup** (run from the project root):

```bash
# 1. Fetch the Hadoop archive (517 MB) into docker/hadoop/dist/. The script resumes a partial
#    download (curl -C -) and ends by checking the SHA-512 pinned in the script ("... OK").
bash docker/hadoop/fetch.sh

# 2. Build the NameNode image, retailpulse/hadoop:3.4.3-arm64. The DataNode reuses this image
#    (only `namenode` has a build section). The build pulls the Java base image and re-checks the
#    same SHA-512, so a damaged archive fails here.
docker compose -f docker/docker-compose.yml build namenode

# 3. Start the services one at a time, in this order, and wait for (healthy) in `ps` before the
#    next one: `--no-deps` makes Compose skip its own depends_on wait. The first NameNode start
#    formats HDFS (empty volume); the first `hive` start pulls the pinned apache/hive image.
docker compose -f docker/docker-compose.yml up -d --no-deps namenode
docker compose -f docker/docker-compose.yml ps
docker compose -f docker/docker-compose.yml up -d --no-deps datanode
docker compose -f docker/docker-compose.yml ps
docker compose -f docker/docker-compose.yml up -d --no-deps hive
```

**Verify before running any Hive SQL:**

```bash
docker compose -f docker/docker-compose.yml ps         # namenode and datanode should show (healthy)
retailpulse health --hdfs                              # "hdfs: OK NameNode up, 1 live DataNode(s)"
docker compose -f docker/docker-compose.yml exec -T namenode hdfs dfsadmin -safemode get   # OFF
```

`hive` has no healthcheck and takes about half a minute to open port 10000, so check it with the
Beeline invocation under "Commands" (`-e 'SELECT 1;'` should print `_c0` and `1`). Then upload the
CSV and run the scripts as described below.

**Subsequent starts.** The image, HDFS volumes and downloaded archive persist: repeat only step 3.
Removing the Hive container empties its embedded metastore (rerun `01` to `03` and the views);
removing the volumes erases HDFS.

This is a local development setup: one NameNode and one DataNode, simple HDFS authentication,
ports bound to 127.0.0.1, and the replication caveat below.

## Commands

**Executed in the verified run** (one time each; the terminal output is not stored, the evidence
files above are):

```bash
docker compose -f docker/docker-compose.yml up -d --no-deps namenode   # then datanode, then hive
#   (first-time fetch and build: see "Fresh clone" above)
docker compose -f docker/docker-compose.yml exec -T namenode hdfs dfs -mkdir -p /retailpulse/clean
docker compose -f docker/docker-compose.yml exec -T namenode \
  hdfs dfs -put - /retailpulse/clean/online_retail_clean.csv < data/processed/online_retail_clean.csv
docker compose -f docker/docker-compose.yml exec -T namenode \
  hdfs dfs -cat /retailpulse/clean/online_retail_clean.csv | shasum -a 256   # equals the local file
```

**Beeline invocation used for every script** (`B` below; stdout and stderr to separate files):

```bash
B="docker exec -e HADOOP_CLASSPATH=/opt/beeline-client -e HADOOP_CONF_DIR=/opt/hive/conf \
  -e HADOOP_USER_NAME=hadoop retailpulse-hive-1 beeline -u jdbc:hive2://127.0.0.1:10000/default \
  --silent=true --outputformat=tsv2 --hivevar db=retailpulse"
$B -f /opt/retailpulse/hql/01_database.hql
$B --hivevar clean_dir=/retailpulse/clean -f /opt/retailpulse/hql/02_raw_clean_csv.hql
$B -f /opt/retailpulse/hql/03_transactions.hql
```

then each `hql/analytics/*.hql`, each `hql/export/*.hql` (stdout to `data/hive/<name>.tsv`; run
`mkdir -p data/hive` first), the 8 batches, and `retailpulse hive compare`. These commands are
reproducible from this document; they were **not re-run** when the documentation was updated.

## HDFS replication caveat

Hive writes with Hadoop's default of 3 replicas, but the cluster has one DataNode. In the verified
run `hdfs fsck /retailpulse` reported HEALTHY with 0 missing and 0 corrupt blocks, and 1 of 2
blocks under-replicated (the ORC file, 3 wanted, 1 present); `dfsadmin -report` showed 2
under-replicated blocks. The CSV was uploaded with `hdfs dfs -put` inside the NameNode container
(replication 1). These counts are observations from that run, not a guarantee, and the warning
returns for every new Hive file. A likely fix (`dfs.replication=1` in Hive's client config) was
not applied or tested.

## Remaining risks and open choices

- The metastore is embedded Derby inside the container; it is lost when the container is
  recreated (rerun `01` to `03` and the views). The proxy-user `hosts` value depends on Docker's
  subnet.
- Queries ran once each; repeat-run determinism, other data sizes and failure recovery are not
  tested. No timing or throughput claim is made. `docker stats` samples of the Hive container
  ranged from about 0.55 to 1.54 GiB of its 2 GiB limit; that is not a benchmark.
- Beeline output was only verified for the files above, with `tsv2`. The saved report of that run,
  `4w_comparison_report.json`, was written before the wording was corrected and still says
  "unverified: the real Beeline output has not been inspected" (its `format.assumption` field);
  it is kept unchanged as evidence. New reports say "declared with --format, not detected from
  the file".
- `hive_contract.CHECKS_FILE` names the original combined `reconciliation.hql`, the canonical
  definition of the 27 checks. No command reads it; execution uses the eight batch files.
- Open design choices: partitioning `retail_transactions` by month (left out: 13 months, about
  75 MB); materializing views; whether to set replication 1 for Hive; whether to raise the Tez
  counter limit server-side instead of splitting the checks.
