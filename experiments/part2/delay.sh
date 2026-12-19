#!/usr/bin/env bash
set -euo pipefail

# Run after the workers restart, while rosbag is paused.
for i in 0 1 2; do
    echo "Robot $i: delay 100 ms"
    docker exec "multi-proxy$i" \
        tc qdisc replace dev eth1 root handle 30: netem limit 10000 delay 500ms
done
