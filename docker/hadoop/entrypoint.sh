#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  namenode)
    if [ ! -f /hadoop/dfs/name/current/VERSION ]; then
      echo "Formatting NameNode (first start, empty metadata volume)"
      hdfs namenode -format -nonInteractive -force
    fi
    exec hdfs namenode
    ;;
  datanode)
    exec hdfs datanode
    ;;
  *)
    exec "$@"
    ;;
esac
