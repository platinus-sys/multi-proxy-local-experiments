#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 || ! $1 =~ ^[0-9]+$ || $1 == 0 ]]; then
    echo 'Usage: bandwidth.sh BYTES_PER_SECOND' >&2
    exit 2
fi

bytes_per_second=$1
bits_per_second=$((bytes_per_second * 8))
burst=$((bytes_per_second / 10))
((burst >= 1600)) || burst=1600

for i in 0 1 2; do
    echo "Robot $i: transmit limit ${bytes_per_second} B/s"
    docker exec "multi-proxy$i" \
        tc qdisc replace dev eth1 root handle 30: tbf \
        rate "${bits_per_second}bit" burst "${burst}b" latency 100ms
done
