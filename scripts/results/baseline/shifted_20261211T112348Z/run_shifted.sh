#!/usr/bin/env bash
set -Eeuo pipefail
session="$(date -u +%Y%m%dT%H%M%SZ)_$$"
out="$PWD/results/baseline/$session"
stage="$PWD/src/multi_proxy/part1_work/$session"
mounted="/ws_code/src/multi_proxy/part1_work/$session"
bag=/ws_code/src/multi_proxy/part1_work/shifted_20261211T112348Z/S3E_College_shifted.bag
ros_in() {
  local robot=$1
  shift
  docker exec "multi-proxy$robot" bash -c 'source /ws_code/devel/setup.bash; export ROS_MASTER_URI=http://172.0.0.2:11311; exec "$@"' _ "$@"
}
launch_jobs=()
finish() {
  code=$?
  trap - EXIT
  for i in "${!launch_jobs[@]}"; do
    timeout 10 docker exec "multi-proxy$i" bash -c 'source /ws_code/devel/setup.bash; export ROS_MASTER_URI=http://172.0.0.2:11311; rosnode kill "/part1_robot_$1"' _ "$i" >/dev/null 2>&1 || true
    kill "${launch_jobs[i]}" 2>/dev/null || true
    wait "${launch_jobs[i]}" 2>/dev/null || true
  done
  if (( code != 0 )); then printf 'exit=%s\nstaging=%s\n' "$code" "$stage" > "$out/FAILED.txt"; fi
  exit "$code"
}
mkdir -p "$out" "$stage/log/bw_compare" "$stage/log/pcm_matrix" "$stage/pcd"
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
echo "Results: $out"
echo "Staging: $stage"
for i in 0 1 2; do
  mkdir -p "$stage/pcd/robot_$i"
  qdisc=$(docker exec "multi-proxy$i" tc qdisc show dev eth0)
  printf 'robot_%s %s\n' "$i" "$qdisc" >> "$out/network.txt"
  [[ $qdisc == 'qdisc noqueue 0: root'* ]]
done
ros_in 0 rosparam set /use_sim_time false
ros_in 0 rosbag info "$bag" > "$out/bag_info.txt"
cp src/multi_proxy/config/submapfusion_s3e.yaml "$out/config.yaml"
sed -e 's/part2_robot_/part1_robot_/' -e '/MULTIPROXY_RECORD_OPT_TIMING/d' src/multi_proxy/launch/part2_experiment.launch > "$stage/part1.launch"
cp "$stage/part1.launch" "$out/launch.xml"
for i in 0 1 2; do
  ros_in "$i" roslaunch "$mounted/part1.launch" id:="$i" output:="$mounted" > "$out/robot_$i.console.log" 2>&1 &
  launch_jobs+=("$!")
done
check_robots() {
  for pid in "${launch_jobs[@]}"; do kill -0 "$pid"; done
  local services
  services=$(ros_in 0 rosservice list)
  for i in 0 1 2; do
    [[ $services == *"/robot_$i/multi_proxy/save_traj"* ]] || return 1
  done
}
ready=0
for (( attempt=0; attempt<60; attempt++ )); do
  if check_robots; then ready=1; break; fi
  sleep 1
done
(( ready ))
printf 'play_start=%s\nbag_rate=0.5\n' "$(date -Is)" > "$out/run.txt"
echo 'Three robots ready. Playing the full S3E College bag at 0.5x.'
ros_in 0 rosbag play --rate 0.5 "$bag" > "$out/rosbag_play.log" 2>&1
printf 'play_end=%s\n' "$(date -Is)" >> "$out/run.txt"
echo 'Playback finished. Allowing 120 seconds for processing.'
sleep 120
check_robots
for i in 0 1 2; do
  response=$(ros_in 0 rosservice call "/robot_$i/multi_proxy/save_traj" 'file_path: ""')
  printf 'robot_%s %s\n' "$i" "$response" >> "$out/save_service.log"
  [[ $response == *'success: True'* ]]
done
echo 'Export requested for all three robots.'
stable=0
previous=''
for (( attempt=0; attempt<180; attempt++ )); do
  current=''
  for i in 0 1 2; do
    map="$stage/log/robot_${i}_pcd_wrt_global.pcd"
    if [[ ! -s $map || ! -s $stage/log/robot_$i.tum ]]; then current=''; break; fi
    current+="$(stat -c %s "$map") "
  done
  if [[ -n $current && $current == "$previous" ]]; then (( stable+=5 )); else stable=0; fi
  if (( stable >= 30 )); then break; fi
  previous=$current
  sleep 5
done
(( stable >= 30 ))
check_robots
python3 - "$stage/log" > "$out/validation.tsv" <<'PY'
from pathlib import Path
import math
import sys

log = Path(sys.argv[1])
print("robot\tpoints\tposes")
for robot in range(3):
    with (log / f"robot_{robot}_pcd_wrt_global.pcd").open("rb") as cloud:
        for header in cloud:
            if header.startswith(b"POINTS "):
                expected = int(header.split()[1])
            if header.strip() == b"DATA ascii":
                break
        else:
            raise ValueError(f"No ASCII PCD header for robot {robot}")
        rows = sum(bool(line.strip()) for line in cloud)
        if rows != expected or rows <= 0:
            raise ValueError(f"Incorrect point count for robot {robot}: {rows}/{expected}")
    poses = 0
    with (log / f"robot_{robot}.tum").open() as trajectory:
        for line in trajectory:
            fields = line.split()
            if len(fields) != 8 or not all(math.isfinite(float(field)) for field in fields):
                raise ValueError(f"Invalid trajectory row for robot {robot}")
            poses += 1
    if poses == 0:
        raise ValueError(f"Empty trajectory for robot {robot}")
    print(f"{robot}\t{rows}\t{poses}")
PY
for i in 0 1 2; do
  mv "$stage/log/robot_${i}_pcd_wrt_global.pcd" "$stage/log/robot_$i.tum" "$out/"
done
printf 'completed=%s\n' "$(date -Is)" >> "$out/run.txt"
cat "$out/validation.tsv"
echo 'Experiment complete.'
