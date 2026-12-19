#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf 'Usage: %s <dataset-name-or-bag-filename> [rate] [--hidden] [--pause] [--offline] [--loss | --delay | --reset | --limitcap BYTES_PER_SECOND]\n' "${0##*/}"
    printf 'Rate is a positive playback multiplier (default 1 = real time).\n'
    printf 'Use --hidden to run without RViz, Xvfb or noVNC.\n'
    printf 'Playback starts automatically. Use --pause to wait for Space.\n'
    printf 'Use --offline to collect loops during playback, then optimize for 60 s, save and exit.\n'
    printf 'For offline metrics start experiments/part2/metrics.py --live during the initial pause.\n'
    printf 'Use --loss for 1%% packet loss or --delay for 100 ms delay on each robot eth1.\n'
    printf 'Use --reset to remove the experiment network settings from each robot eth1.\n'
    printf 'Use --limitcap BYTES_PER_SECOND to cap each robot eth1 transmit rate.\n'
    printf 'Example: %s College 1\n' "${0##*/}"
    printf 'Set S3E_DIR to the directory containing the bags.\n'
}

hidden=false
offline_run=''
play_args=()
network_mode=
limitcap=
args=()
while (($#)); do
    arg=$1
    shift
    case "$arg" in
        --hidden) hidden=true ;;
        --pause) play_args=(--pause) ;;
        --offline) offline_run="/multi_proxy/offline_$(tr -d '-' </proc/sys/kernel/random/uuid)" ;;
        --loss|--delay|--reset)
            if [[ -n $network_mode && $network_mode != "${arg#--}" ]]; then
                printf 'Choose only one of --loss, --delay or --reset.\n' >&2
                exit 2
            fi
            network_mode=${arg#--}
            ;;
        --limitcap)
            if [[ -n $network_mode || $# -lt 1 ]]; then
                printf 'Use --limitcap once with a positive byte-per-second value.\n' >&2
                exit 2
            fi
            network_mode=limitcap
            limitcap=$1
            shift
            if [[ ! $limitcap =~ ^[0-9]+$ || $limitcap == 0 ]]; then
                printf 'Invalid --limitcap value. Use a positive number of bytes per second.\n' >&2
                exit 2
            fi
            ;;
        --help|-h) usage; exit 0 ;;
        *) args+=("$arg") ;;
    esac
done
set -- "${args[@]}"
if [[ $# -lt 1 || $# -gt 2 || ! $1 =~ ^[[:alnum:]_-]+(\.bag)?$ ]]; then
    usage >&2
    exit 2
fi

rate=${2-1}
if [[ ! $rate =~ ^[0-9]+([.][0-9]+)?$ || $rate != *[1-9]* ]]; then
    printf 'Invalid playback rate. Use a positive number such as 0.5, 1 or 3.\n' >&2
    exit 2
fi

case "$1" in
    *.bag) bag=$1 ;;
    S3E_*_robot_odom) bag=$1.bag ;;
    *) bag=S3E_${1^}_robot_odom.bag ;;
esac

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if ! S3E_DIR=$(cd -- "${S3E_DIR:-../../../datasets/S3E}" 2>/dev/null && pwd -P); then
    printf 'Set S3E_DIR to the directory containing %s.\n' "$bag" >&2
    exit 1
fi
export S3E_DIR
if [[ ! -f $S3E_DIR/$bag || ! -r $S3E_DIR/$bag ]]; then
    printf 'Cannot read %s/%s\n' "$S3E_DIR" "$bag" >&2
    exit 1
fi
if ! "$hidden" && ! command -v curl >/dev/null; then
    printf 'Install curl on the Docker host to check the noVNC URL.\n' >&2
    exit 1
fi

master=multi-proxy-master
robots=(multi-proxy0 multi-proxy1 multi-proxy2)
browser_url='http://127.0.0.1:6080/vnc.html?autoconnect=true'

wait_for() {
    local description=$1 attempt
    shift
    for ((attempt = 0; attempt < 30; attempt++)); do
        if "$@" >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    printf 'Timed out waiting for %s.\n' "$description" >&2
    return 1
}

ros_master_reachable() {
    docker compose exec -T "$1" bash -lc \
        'source /opt/ros/noetic/setup.bash && timeout 2 rosnode list'
}

node_reachable() {
    docker compose exec -T "$master" bash -lc '
        source /opt/ros/noetic/setup.bash &&
        timeout 4 python3 -c "import sys, rosnode; sys.exit(not rosnode.rosnode_ping(sys.argv[1], max_count=1))" "$1"
    ' bash "$1"
}

running_master=$(docker compose ps --status running --quiet "$master")
if [[ -z $running_master ]]; then
    docker compose up -d --no-recreate --no-deps "$master"
fi
wait_for 'ROS Master' ros_master_reachable "$master"

if docker compose exec -T "$master" pgrep -f '^/opt/ros/noetic/lib/rosbag/play( |$)' >/dev/null 2>&1; then
    printf 'A bag is already playing in %s. Stop it before starting another run.\n' "$master" >&2
    exit 1
fi

docker compose exec -T "$master" test -r "/datasets/$bag"

# An earlier demo can still be consuming robot maps. Stop its launcher too:
# killing RViz alone would trigger respawn. Leave roscore and other jobs running.
if "$hidden"; then
    docker compose exec -T "$master" bash -e -c '
        viewer=/ws_code/src/multi_proxy/visualization
        if pgrep -f "^(/usr/bin/)?python3 $viewer/dormitory_screen[.]py( |$)" >/dev/null; then
            "$viewer/dormitory_screen.py" --close
            flock -w 15 /tmp/dormitory_screen.lock true
        fi
        follow="^(/usr/bin/)?python3 $viewer/dormitory_follow[.]py( |$)"
        launch="^(/usr/bin/)?python3 /opt/ros/noetic/bin/roslaunch /ws_code/src/multi_proxy/launch/multi_s3e_master[.]launch( |$)"
        pkill -TERM -f "$follow" || [[ $? == 1 ]]
        pkill -INT -f "$launch" || [[ $? == 1 ]]
        for attempt in {1..60}; do
            if ! pgrep -f "$follow|$launch" >/dev/null; then exit 0; fi
            sleep 0.25
        done
        echo "Timed out stopping the previous viewer" >&2
        exit 1
    '
fi

# Start missing or stopped robot containers, then reset only the workers.
docker compose up -d --no-recreate --no-deps "${robots[@]}"
docker compose restart --no-deps "${robots[@]}"
printf 'Waiting 5 seconds after restarting the robot containers.\n'
sleep 5

for robot in "${robots[@]}"; do
    if ! wait_for "ROS Master from $robot" ros_master_reachable "$robot"; then
        ros_master_reachable "$robot" >&2 || true
        printf 'Check the Docker network between %s and %s.\n' "$robot" "$master" >&2
        exit 1
    fi
done

printf 'Building the shared catkin workspace.\n'
docker compose exec -T "${robots[0]}" bash -lc \
    'source /opt/ros/noetic/setup.bash && catkin_make -C /ws_code -j2 -l2'

# Clear the selector on normal launches, even when reusing the same roscore.
docker compose exec -T "$master" bash -lc '
    source /opt/ros/noetic/setup.bash &&
    rosparam set /multi_proxy/offline_run "\"$1\""
' bash "$offline_run"
if [[ -n $offline_run ]]; then
    printf 'Offline mode: graph optimization starts after playback and queue processing.\n'
fi

for i in "${!robots[@]}"; do
    docker compose exec -d -T "${robots[i]}" bash -c '
        exec >"/tmp/robot$1.log" 2>&1
        source /ws_code/devel/setup.bash &&
        exec roslaunch multi_proxy "multi_s3e$1.launch"
    ' bash "$i"
done

for i in "${!robots[@]}"; do
    if ! wait_for "robot $i" node_reachable "/multi_proxy_subMapFusion_robot_$i"; then
        docker compose exec -T "${robots[i]}" tail -30 "/tmp/robot$i.log" >&2 || true
        exit 1
    fi
done

if [[ -n $network_mode ]]; then
    if [[ $network_mode == limitcap ]]; then
        bash ../experiments/part2/bandwidth.sh "$limitcap"
    else
        bash "../experiments/part2/$network_mode.sh"
    fi
fi

if "$hidden"; then
    printf 'Hidden mode: RViz and noVNC are disabled.\n'
else
    if ! docker compose exec -T "$master" curl -fsS --max-time 2 http://127.0.0.1:6080/vnc.html >/dev/null; then
        docker compose exec -d -T "$master" bash -lc '
            exec >/tmp/multi-proxy-rviz.log 2>&1
            source /opt/ros/noetic/setup.bash || exit 1
            exec xvfb-run -a bash -c "$1"
        ' bash '
            x11vnc -display "$DISPLAY" -localhost -rfbport 5900 -forever -shared -nopw &
            vnc_pid=$!
            websockify --web /usr/share/novnc 6080 127.0.0.1:5900 &
            web_pid=$!
            trap "kill $vnc_pid $web_pid 2>/dev/null || true" EXIT
            LIBGL_ALWAYS_SOFTWARE=1 roslaunch /ws_code/src/multi_proxy/launch/multi_s3e_master.launch
        '
    fi
    if ! wait_for 'noVNC on the host' curl --noproxy '*' -fsS --max-time 2 "$browser_url"; then
        docker compose exec -T "$master" tail -30 /tmp/multi-proxy-rviz.log >&2 || true
        exit 1
    fi
    wait_for 'RViz' node_reachable /multi_proxy_rviz

    printf 'RViz in the browser: %s\n' "$browser_url"
fi
printf 'Playing %s at %sx\n' "$bag" "$rate"
# rosbag pads each status to 80+ columns and repeats it while paused.
# shellcheck disable=SC2016 # Perl variables must reach the container literally.
status_filter='
BEGIN { $/ = "\r"; $| = 1; $SIG{INT} = "IGNORE" }
if (/^ \[(PAUSED |RUNNING|DELAYED)\]  Bag Time:/) {
    my $paused = $1 eq "PAUSED ";
    next if $paused && $was_paused;
    $was_paused = $paused;
    s/ +\r$/\r/;
}
print;
'
playback=(docker compose exec "$master" bash -lc '
    set -o pipefail
    source /opt/ros/noetic/setup.bash &&
    rosparam set /multi_proxy/playback_bag "$1" &&
    stdbuf -o0 rosbag play "${@:4}" --clock --hz 30 -r "$2" "$1" /clock:=/multi_proxy/playback_clock |
        perl -ne "$3"
' bash "/datasets/$bag" "$rate" "$status_filter" "${play_args[@]}")
if [[ -z $offline_run ]]; then
    exec "${playback[@]}"
fi
"${playback[@]}"
exec bash ../experiments/part2/measure.sh --finish-offline "$offline_run"
