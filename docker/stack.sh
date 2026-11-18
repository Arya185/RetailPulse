#!/usr/bin/env bash
# Start, stop or inspect the EXISTING RetailPulse containers without ever recreating them.
#
#   docker/stack.sh status    read-only: container state, NameNode/DataNode view, HiveServer2 port
#   docker/stack.sh start     docker start, in order: namenode -> datanode -> hive
#   docker/stack.sh stop      docker stop, in reverse order, Hive first with a 60 s grace period
#
# WHY NOT `docker compose up`: the Hive metastore is an embedded Derby database that lives in the
# writable layer of the retailpulse-hive-1 container (there is no volume). Recreating that
# container (compose up after a config change, down, rm, --force-recreate) permanently deletes the
# metastore. The HDFS data would survive, but every table and view would have to be created again.
# This script therefore only uses `docker start` and `docker stop`, which keep the container.
#
# It never removes containers, volumes or images, never formats HDFS and never touches any other
# container on the machine. If a container does not exist it stops and says so; creating the stack
# the first time is a separate, documented step (docs/hive.md, "Fresh clone").
set -euo pipefail

NAMENODE=retailpulse-namenode-1
DATANODE=retailpulse-datanode-1
HIVE=retailpulse-hive-1
NN_JMX="http://127.0.0.1:9870/jmx?qry=Hadoop:service=NameNode,name=FSNamesystemState"

need_containers() {
  for c in "$NAMENODE" "$DATANODE" "$HIVE"; do
    docker inspect "$c" >/dev/null 2>&1 || {
      echo "ERROR: container $c does not exist. This script never creates containers;" >&2
      echo "       see docs/hive.md (Fresh clone) for the one-time creation steps." >&2
      exit 1
    }
  done
}

wait_healthy() {  # container, seconds
  local c=$1 tries=$(( $2 / 3 )) s=""
  for _ in $(seq 1 "$tries"); do
    s=$(docker inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null || true)
    [ "$s" = healthy ] && return 0
    sleep 3
  done
  echo "ERROR: $c is not healthy after $2 s (last status: ${s:-unknown}). See: docker logs $c" >&2
  return 1
}

namenode_state() {
  curl -s -m 5 "$NN_JMX" | python3 -c \
    "import sys,json;b=json.load(sys.stdin)['beans'][0];print('FSState=%s NumLiveDataNodes=%s' % (b['FSState'],b['NumLiveDataNodes']))" \
    2>/dev/null || echo "NameNode not answering on :9870"
}

cmd_status() {
  need_containers
  docker ps -a --filter name=retailpulse --format 'table {{.Names}}\t{{.Status}}'
  echo "NameNode: $(namenode_state)"
  if nc -z -w2 127.0.0.1 10000 2>/dev/null; then
    echo "HiveServer2: port 10000 open (a port check, not a query; verify with Beeline)"
  else
    echo "HiveServer2: port 10000 closed"
  fi
}

cmd_start() {
  need_containers
  docker start "$NAMENODE" >/dev/null && wait_healthy "$NAMENODE" 90
  docker start "$DATANODE" >/dev/null && wait_healthy "$DATANODE" 90
  # HDFS stays in safe mode until the DataNode has reported its blocks.
  for _ in $(seq 1 24); do
    namenode_state | grep -q 'FSState=Operational' && break
    sleep 5
  done
  echo "NameNode: $(namenode_state)"
  docker start "$HIVE" >/dev/null
  for _ in $(seq 1 24); do
    nc -z -w2 127.0.0.1 10000 2>/dev/null && break
    sleep 5
  done
  cmd_status
  echo "Verify HiveServer2 with a query (docs/hive.md): the open port alone is not proof."
}

cmd_stop() {
  need_containers
  docker stop -t 60 "$HIVE" >/dev/null   # long grace period: avoids exit 137 / an unclean Derby
  docker stop "$DATANODE" >/dev/null
  docker stop "$NAMENODE" >/dev/null
  docker ps -a --filter name=retailpulse --format 'table {{.Names}}\t{{.Status}}'
}

case "${1:-}" in
  status) cmd_status ;;
  start)  cmd_start ;;
  stop)   cmd_stop ;;
  *) echo "usage: $0 {status|start|stop}" >&2; exit 2 ;;
esac
