# Operations: running, verifying and protecting the Hadoop/Hive stack

Companion to [hive.md](hive.md). Everything here describes the **existing** single-node Docker stack
(`retailpulse-namenode-1`, `retailpulse-datanode-1`, `retailpulse-hive-1`). The Streamlit dashboard
queries its HiveServer2 (see "Running the dashboard against live Hive" below); everything else here
is about starting, verifying and protecting the stack.

## Latest live verification (2026-11-16)

The existing stopped containers were restarted (see "Operating the existing stack") and the export
and reconciliation queries were **run again against live Hive**. This is separate from the
2026-10-27 evidence above. The dashboard has used live Hive since 2026-11-17 (below); before
that it read only the Python reference files.

| Item | Observed on 2026-11-16 |
|---|---|
| HDFS | NameNode and DataNode healthy, safe mode off; `fsck` HEALTHY, 0 missing and 0 corrupt blocks; `/retailpulse/clean/online_retail_clean.csv` has the same SHA-256 as the local cleaned CSV (`f4b9874f...1a`) |
| Metastore | database `retailpulse` with 2 tables and 4 views survived the restart (the old Derby database was started, not recreated) |
| Row count | `SELECT COUNT(*) FROM retailpulse.retail_transactions` = 536,641 |
| Fresh exports vs Python reference | monthly 13, country 38, products 3,921, RFM 4,338 rows: all PASS |
| Reconciliation checks | 27 of 27 PASS |
| Compared with the 2026-10-27 files | the five fresh files are byte-identical to the stored `4s_*`, `customer_rfm.tsv` and `checks_run/checks.tsv` |

The fresh output is archived outside `data/hive/` in `data/hive_backups/20261116_live_hive_run/`
(local only, Git-ignored) with SHA-256 values for the five top-level files. Per-file Beeline `.err`
logs contain only client warnings. Timings were not recorded as a benchmark. The live tests in
`tests/integration/test_live_hive.py` (`RETAILPULSE_LIVE_HIVE=1`) re-run `SHOW DATABASES` and the row
count; the full 2026-11-16 export run was executed by hand with the commands in "Commands".

**Canonical files.** The canonical `data/hive/*.tsv` files hold the **2026-10-27** output (promoted
copies, see above). The 2026-11-16 run reproduces it byte for byte but is stored separately.

## Running the dashboard against live Hive

```bash
docker/stack.sh status          # the three containers up? (read-only)
docker/stack.sh start           # if not: existing containers only, in order
make dashboard                  # Streamlit at http://localhost:8501; the first load takes ~20-30 s
```

The dashboard queries HiveServer2 at `localhost:10000` (the published port) with five read-only
`SELECT` queries in one Beeline session and shows "Data source: Live Hive" with the time of the
last refresh ([dashboard.md](dashboard.md) lists the queries per section). It needs the existing
containers running and either `beeline` on the PATH or the Docker CLI; it adds nothing to Hive,
HDFS or Docker.

- **Refresh:** the sidebar button **Refresh from Hive** queries again. Results are otherwise
  cached, so interacting with the page does not reconnect.
- **Hive stopped or unreachable:** the dashboard says so and shows the Python reference baseline
  under a "(fallback)" banner ("not Hive query results"). Start the stack, then press **Retry Hive
  connection**. Choosing "Python reference baseline" in the sidebar, or setting
  `RETAILPULSE_DASHBOARD_SOURCE=python`, uses the exports on purpose without querying Hive.
- **Python fallback versus live Hive:** fallback figures are pandas results from the cleaned CSV
  (`data/reference/`); live figures are Hive's. They agreed exactly on 2026-11-17 (see below); the
  banner, sidebar and Data provenance tab always say which one is shown.
- **Do not leave several dashboards refreshing at once** against the 2 GB Hive container: each load
  is one Tez session. A stale `streamlit` process keeps old code loaded; stop and restart it after
  updating the project (`pkill -f "streamlit run"` is deliberately not in `stack.sh`).

**Live checks of the dashboard path (2026-11-17).** With `RETAILPULSE_LIVE_HIVE=1`, the tests in
`tests/integration/test_live_hive.py` ran the dashboard's real queries: the loader's four result
sets and summary equal the Python reference exactly (13, 38, 3,921 and 4,338 rows); the four export
queries and the eight reconciliation batches (27 checks) written in the comparator's layout pass
`hive compare`; and the unmocked Streamlit app renders "Data source: Live Hive" with the reference
revenue. This is a cross-check of two implementations of the same rules, not an independent
validation.

## Operating the existing stack (start, stop, warnings)

> **Never recreate the Hive container.** The Hive metastore is an embedded **Derby** database inside
> the `retailpulse-hive-1` container (`/opt/hive/metastore_db`); there is no volume for it.
> `docker compose up` after a configuration change, `docker compose down`, `docker rm`,
> `--force-recreate` or `--renew-anon-volumes` delete it. The HDFS data would survive, but the
> database, tables and views would have to be created again (`01` to `03` and the views). Also
> never run `docker compose down -v`, `docker volume rm` or `hdfs namenode -format`: the volumes
> `hdfs-name` and `hdfs-data` hold the HDFS data.

Start and stop the **existing** containers with `docker/stack.sh`, which uses only `docker start`
and `docker stop`:

```bash
docker/stack.sh status    # read-only
docker/stack.sh start     # namenode -> datanode -> hive; waits for healthy and HDFS safe mode off
docker/stack.sh stop      # hive first (60 s grace, avoids exit 137), then datanode, then namenode
```

Order matters: the DataNode needs the NameNode, and Hive needs both. HDFS stays in safe mode until
the DataNode has reported, and HiveServer2 needs about a minute after `start` before it answers
queries, so check with a query, not only the port:

```bash
docker exec -e HADOOP_CLASSPATH=/opt/beeline-client -e HADOOP_CONF_DIR=/opt/hive/conf \
  -e HADOOP_USER_NAME=hadoop retailpulse-hive-1 beeline -u jdbc:hive2://127.0.0.1:10000/default \
  --silent=true --outputformat=tsv2 -e "SHOW TABLES IN retailpulse"
```

`stack.sh start` and `stop` were written from the commands used on 2026-11-16 but were **not run as
a stop/start cycle** after being written; `status` was run. The Docker stack has not been
stopped and restarted a second time to check recovery behaviour.

**Table lifecycle.** `retail_transactions` was created as a managed ORC table; Hive 4 reports it as
`EXTERNAL_TABLE` with `TRANSLATED_TO_EXTERNAL=TRUE` and `external.table.purge=TRUE`. This matches
`hql/03_transactions.hql` and the Design section: it behaves like a managed table, so `DROP TABLE`
would also delete its ORC files in `/retailpulse/warehouse`. `retail_raw_csv` is a true external
table over `/retailpulse/clean`; dropping it leaves the CSV.

### Proposed hardening (not applied)

None of these has been applied: each needs the Hive container or the Docker network to be recreated,
which would delete the Derby metastore, so each needs a separate approval and a metastore backup
first (`docker cp retailpulse-hive-1:/opt/hive/metastore_db <dir>` works on a stopped container).

| Topic | Observation | Proposal |
|---|---|---|
| Derby durability | Metastore lives in the container's writable layer. | Mount a named volume at `/opt/hive/metastore_db`, after copying the existing database into it; or move the metastore to an external database. |
| Hive health check | None; port 10000 opens before HiveServer2 answers queries. | Add a healthcheck that runs a Beeline `SELECT 1`; a TCP check alone is not readiness. |
| Restart policy | `no` on all three containers. | `unless-stopped` for namenode and datanode; for Hive only once the metastore has a volume. `docker update --restart` does not recreate a container but changes its configuration. |
| Subnet | `hadoop.proxyuser.hadoop.hosts` is `172.18.0.0/16`, Docker's current choice. | Pin the subnet in the Compose `networks:` section, or widen the rule to the private range `172.16.0.0/12`. Changing the network needs the containers to be recreated. |
| HDFS replication | Hive writes with 3 replicas; the ORC file is under-replicated (1 of 2 blocks). | Set `dfs.replication=1` in a client-side `hdfs-site.xml` for the Hive container, or run `hdfs dfs -setrep 1` on the file (a metadata change to existing HDFS data, so needs approval). |
| Backups | Local copies under `data/hive_backups/`. | See the backup policy in the README. |

