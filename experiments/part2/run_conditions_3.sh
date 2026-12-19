#!/usr/bin/env bash
set -euo pipefail

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
PROJECT_ROOT=$(cd -- "$HERE/../.." && pwd -P)
METRICS="$HERE/metrics"

if [[ ! -r /dev/tty ]]; then
    echo 'Run this script from an interactive terminal so rosbag can be started with Space.' >&2
    exit 1
fi

cd -- "$PROJECT_ROOT/docker"
# Both the launcher and the Compose polling loop need the same dataset mount.
S3E_DIR=$(cd -- "${S3E_DIR:-../../../datasets/S3E}" && pwd -P)
export S3E_DIR
for robot in alpha bob carol; do
    ref="$S3E_DIR/ground_truth_campus_road_1/${robot}_gt.txt"
    if [[ ! -f $ref || ! -r $ref || ! -s $ref ]]; then
        printf 'Missing, empty or unreadable College reference: %s\n' "$ref" >&2
        exit 1
    fi
done

run_pid=''
result=''
cleanup() {
    if [[ -n $run_pid ]] && kill -0 "$run_pid" 2>/dev/null; then
        kill -TERM "$run_pid" 2>/dev/null || true
        wait "$run_pid" 2>/dev/null || true
    fi
    if [[ -n $result ]]; then
        rm -f -- "$result"
    fi
}
trap cleanup EXIT INT TERM

run_condition() {
    local label=$1
    shift
    printf '\n=== %s ===\n' "$label"
    result=$(mktemp)

    bash ./run_s3e.sh College 1 --hidden "$@" < /dev/tty &
    run_pid=$!

    local wait_deadline=$((SECONDS + 180)) compose_status
    while ((SECONDS < wait_deadline)); do
        if ! kill -0 "$run_pid" 2>/dev/null; then
            wait "$run_pid"
        fi
        if docker compose exec -T multi-proxy-master \
            pgrep -f '^/opt/ros/noetic/lib/rosbag/play( |$)' >/dev/null 2>&1; then
            break
        else
            compose_status=$?
            if ((compose_status != 1)); then
                echo 'docker compose exec failed while waiting for rosbag play.' >&2
                docker compose ps >&2 || true
                return "$compose_status"
            fi
        fi
        sleep 1
    done
    if ((SECONDS >= wait_deadline)); then
        echo 'Timed out waiting for rosbag play after 180 seconds.' >&2
        docker compose ps >&2 || true
        return 1
    fi

    if ! python3 "$HERE/metrics.py" --live --require-ate --output "$result"; then
        echo "Live metrics collection failed for $label." >&2
        return 1
    fi
    wait "$run_pid"
    run_pid=''

    {
        printf '=== %s ===\n' "$label"
        cat -- "$result"
        printf '\n'
    } >> "$METRICS"
    rm -f -- "$result"
    result=''
}

for run in 1 2 3; do
    run_condition "Offline run $run/3" --offline
done
# for run in 1 2 3; do
#     run_condition "Unrestricted run $run/3"
# done
# for run in 1 2 3; do
#     run_condition "40,000 B/s limit run $run/3" --limitcap 40000
# done
# for run in 1 2 3; do
#     run_condition "Loss run $run/3" --loss
# done

trap - EXIT INT TERM
printf 'All twelve runs completed. Metrics appended to %s\n' "$METRICS"
