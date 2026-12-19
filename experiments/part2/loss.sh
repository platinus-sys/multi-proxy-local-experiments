#!/usr/bin/env bash
set -euo pipefail

# Run after the workers restart, while rosbag is paused.
for i in 0 1 2; do
    echo "Robot $i: packet loss 1%"
    docker exec "multi-proxy$i" \
        tc qdisc replace dev eth1 root handle 30: netem limit 10000 loss 1%
done
