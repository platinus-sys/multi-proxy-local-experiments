#!/usr/bin/env bash
set -euo pipefail

for i in 0 1 2; do
    robot="multi-proxy$i"
    current=$(docker exec "$robot" tc qdisc show dev eth1)
    if [[ $current == "qdisc netem 30: root"* ]]; then
        echo "Robot $i: reset network"
        docker exec "$robot" tc qdisc del dev eth1 root
    fi
done
