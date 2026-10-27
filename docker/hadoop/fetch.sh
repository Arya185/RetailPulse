#!/usr/bin/env bash
# Resumable download of the official Apache Hadoop aarch64 tarball, verified with sha512.
set -euo pipefail
VERSION="${HADOOP_VERSION:-3.4.3}"
SHA512="${HADOOP_SHA512:-2f5c1719b801eedecc5bbed0d4c6d61d7c4850dbb5944fb79da24474f694cb5d0f00b07d1b54cade83f6ca492e1697225f47737cc1a4478ca04102062cf314d5}"
DEST="$(cd "$(dirname "$0")" && pwd)/dist"
FILE="hadoop-${VERSION}-aarch64.tar.gz"
URL="https://downloads.apache.org/hadoop/common/hadoop-${VERSION}/${FILE}"
mkdir -p "$DEST"
until curl -fL -C - --retry 5 --retry-delay 5 --connect-timeout 20 -o "$DEST/$FILE" "$URL"; do
  echo "curl interrupted; resuming..."; sleep 5
done
echo "${SHA512}  ${DEST}/${FILE}" | shasum -a 512 -c -
