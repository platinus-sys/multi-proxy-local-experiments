#!/usr/bin/env bash
# Start on the initial rosbag pause. Keep all three workers running through export.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

case ${1:-} in
    '') exec python3 -B metrics.py --live ;;
    --saved) shift; exec python3 -B metrics.py "$@" ;;
    --watch|--save|--finish-offline) ;; # internal steps run by metrics.py and run_s3e.sh
    *) echo 'Usage: bash measure.sh | bash measure.sh --saved DATASET [--log DIR] [--gt DIR] [--output FILE]'
       [[ $1 == --help || $1 == -h ]] && exit 0
       exit 2 ;;
esac

if [[ $1 == --finish-offline ]]; then
    # The launcher owns the transition and export, even without a metrics observer.
    exec docker exec -i multi-proxy0 bash -c 'source /ws_code/devel/setup.bash && exec python3 -Bu - "$1"' bash "${2:?missing run id}" <<'PY'
import sys
import time
import rospy
from multi_proxy.srv import save_traj

rospy.init_node('finish_offline', anonymous=True)
run = sys.argv[1]
workers = ['robot_%d' % i for i in range(3)]
duration = 60.0

def wait_for(key, timeout, quiet=0):
    deadline = time.monotonic() + timeout
    previous = None
    while time.monotonic() < deadline:
        if rospy.get_param('/multi_proxy/offline_run') != run:
            raise RuntimeError('Another launch has replaced this run')
        state = rospy.get_param(run)
        robots = [state.get(name, {}) for name in workers]
        for name, robot in zip(workers, robots):
            if 'error' in robot or robot.get('saved') is False:
                raise RuntimeError('%s: %s' % (name, robot.get('error', 'export failed')))
        values = [robot.get(key) for robot in robots]
        if None in values or -1 in values:
            previous = None
        else:
            if values != previous:
                previous = values
                since = time.monotonic()
            if time.monotonic() - since >= quiet:
                return values
        time.sleep(0.2)
    raise TimeoutError('Timed out waiting for %s: %s' % (key, values))

try:
    if not run or rospy.get_param('/multi_proxy/offline_run') != run:
        raise RuntimeError('Offline run id mismatch')
    print('Playback ended. Draining descriptor, candidate and ICP queues...')
    rospy.set_param(run + '/drain', True)
    # Allow packets already in flight (including delayed verified loops) to arrive.
    wait_for('ready', 180, quiet=3)
    start = time.time() + 1.0
    rospy.set_param(run + '/window', [start, start + duration])
    print('Starting distributed optimization for %.0f s on all robots.' % duration)
    done = wait_for('done', duration + 120)
    if any(iterations <= 0 for candidates, iterations in done):
        raise RuntimeError('A robot did not complete any optimization cycles')
    rospy.set_param(run + '/finished_at', time.time())
    print('Candidates and optimization cycles by robot:', done)
    services = ['/%s/multi_proxy/save_traj' % name for name in workers]
    for service in services:
        rospy.wait_for_service(service, timeout=15)
    for service in services:
        if not rospy.ServiceProxy(service, save_traj)('').success:
            raise RuntimeError('Save failed: ' + service)
    wait_for('saved', 900)
    rospy.set_param(run + '/saved_at', time.time())
    print('All trajectories and maps saved. Offline workers shutting down.')
except Exception as exc:
    rospy.set_param(run + '/error', str(exc))
    raise
PY
fi

if [[ $1 == --watch ]]; then
    exec docker exec -i multi-proxy-master bash -c 'source /opt/ros/noetic/setup.bash && exec python3 -Bu -' <<'PY'
import subprocess
import sys
import time
import rosbag
from rosgraph_msgs.msg import Clock
import rospy

rospy.init_node('measure_stability', anonymous=True)
if rospy.get_param('/use_sim_time', False):
    sys.exit('Expected /use_sim_time=false for this launcher.')
bag = rospy.get_param('/multi_proxy/playback_bag')
run = rospy.get_param('/multi_proxy/offline_run', '')
def playing():
    result = subprocess.run(['pgrep', '-f', '^/opt/ros/noetic/lib/rosbag/play( |$)'],
                            stdout=subprocess.DEVNULL)
    if result.returncode not in (0, 1):
        result.check_returncode()
    return result.returncode == 0

print('BAG', bag)
if run:
    print('OFFLINE')
if playing():
    with rosbag.Bag(bag, 'r') as recording:
        begin = recording.get_start_time()
        duration = recording.get_end_time() - begin
    progress = 0.0
    def clock(msg):
        global progress
        progress = msg.clock.to_sec() - begin

    sub = rospy.Subscriber('/multi_proxy/playback_clock', Clock, clock, queue_size=1)
    print('Waiting for bag time to advance. Press Space in the playback terminal.', file=sys.stderr)
    check_at = time.monotonic() + 1
    while progress <= 0.001:
        if time.monotonic() >= check_at:
            if not playing():
                sys.exit('Playback ended without advancing /multi_proxy/playback_clock.')
            check_at += 1
        time.sleep(0.01)
    start = time.monotonic()
    print('START', start, progress)
    tick = start + 1
    while playing():
        time.sleep(0.1)
        if time.monotonic() >= tick:
            print('SAMPLE')
            tick += 1
    end = time.monotonic()
    sub.unregister()
    if progress < duration - 2:
        sys.exit('Incomplete playback; no final metrics written.')
    print('END', end)
elif run:
    sys.exit('Start offline measurements while the bag is paused.')
else:
    print('No active player. Full-run timing and traffic are unavailable.', file=sys.stderr)
    end = time.monotonic()

if run:
    # Observe the launcher's barriers. Do not send a second save request.
    optimizing = finished = False
    deadline = end + 420
    while time.monotonic() < deadline:
        if rospy.get_param('/multi_proxy/offline_run') != run:
            sys.exit('Offline run changed during measurement.')
        state = rospy.get_param(run, {})
        if 'error' in state:
            sys.exit(state['error'])
        now = time.time()
        if not optimizing and 'window' in state and now >= state['window'][0]:
            print('OPTIMIZE', state['window'][0])
            optimizing = True
            tick = time.monotonic() + 1
        if not finished and 'finished_at' in state:
            print('FINISHED', state['finished_at'])
            finished = True
            deadline = time.monotonic() + 960
        if 'saved_at' in state:
            for i in range(3):
                print('ROBOT', i, *state['robot_%d' % i]['done'])
            print('SAVED', state['saved_at'])
            break
        if not finished and time.monotonic() >= tick:
            print('SAMPLE')
            tick += 1
        time.sleep(0.05 if not finished else 0.5)
    else:
        sys.exit('Offline run did not finish in time.')

PY
fi

# save_traj acknowledges the request before the TUM and PCD files are written.
outputs=()
for i in 0 1 2; do
    outputs+=("../../log/robot_$i.tum" "../../log/robot_${i}_pcd_wrt_global.pcd")
done
snapshot() {
    stat --format='%i %y %s' -- "$1" 2>/dev/null || echo missing
}
before=()
for path in "${outputs[@]}"; do before+=("$(snapshot "$path")"); done

echo 'Saving trajectories and maps...'
docker exec -i multi-proxy0 bash -c 'source /ws_code/devel/setup.bash && python3 -' <<'PY'
import rospy
from multi_proxy.srv import save_traj

rospy.init_node('measure_save', anonymous=True)
services = ['/robot_%d/multi_proxy/save_traj' % i for i in range(3)]
for name in services:
    rospy.wait_for_service(name, timeout=15)
for name in services:
    if not rospy.ServiceProxy(name, save_traj)('').success:
        raise RuntimeError('Save failed: ' + name)
PY

deadline=$((SECONDS + 900))
previous=''
while ((SECONDS < deadline)); do
    sleep 3
    current=''
    for i in "${!outputs[@]}"; do
        path=${outputs[i]}
        state=$(snapshot "$path")
        if [[ ! -s $path || $state == "${before[i]}" ]]; then
            current=''
            break
        fi
        current+="$state"
    done
    if [[ -n $current && $current == "$previous" ]]; then
        exit 0
    fi
    previous=$current
done
echo 'Timed out waiting for six newly written files in log/.' >&2
exit 1
