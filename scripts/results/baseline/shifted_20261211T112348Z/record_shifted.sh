#!/usr/bin/env bash
set -Eeuo pipefail
out="$1"
runner="$2"
ros_in() {
  docker exec multi-proxy0 bash -c 'source /ws_code/devel/setup.bash; export ROS_MASTER_URI=http://172.0.0.2:11311; exec "$@"' _ "$@"
}
mapfile -t current < <(ros_in rosnode list | awk '/^\/(part1_robot_[012]|play_[0-9]+|multi_proxy_rviz)$/')
if (( ${#current[@]} )); then ros_in rosnode kill "${current[@]}"; fi
sleep 2
docker exec -d -e DISPLAY=:0 -e XAUTHORITY=/tmp/multiproxy-part1.xauth multi-proxy0 bash -c 'source /ws_code/devel/setup.bash; export ROS_MASTER_URI=http://172.0.0.2:11311 QT_X11_NO_MITSHM=1 LIBGL_ALWAYS_SOFTWARE=1; exec rviz -d /tmp/multiproxy-part1-fixed.rviz __name:=multi_proxy_rviz >/tmp/multiproxy-part1-rviz.log 2>&1'
xid=''
for (( attempt=0; attempt<30; attempt++ )); do
  xid=$(xwininfo -root -tree | awk '/"multiproxy-part1-fixed.rviz.* - RViz"/ && /\("rviz" "rviz"\)/ { print $1; exit }')
  if [[ $xid =~ ^0x[0-9a-f]+$ ]]; then break; fi
  sleep 1
done
[[ $xid =~ ^0x[0-9a-f]+$ ]]
printf 'capture_start=%s\ncapture_start_epoch=%s\nwindow=%s\n' "$(date -Is)" "$(date +%s.%N)" "$xid" > "$out/recording.txt"
gst-launch-1.0 -e ximagesrc xid="$((xid))" use-damage=false show-pointer=false '!' video/x-raw,framerate=15/1 '!' queue leaky=downstream max-size-buffers=3 '!' videoscale add-borders=true '!' videoconvert '!' video/x-raw,format=I420,width=1280,height=720 '!' openh264enc bitrate=3500000 gop-size=30 '!' h264parse '!' mp4mux fragment-duration=2000 '!' filesink location="$out/S3E_College_Multi-Proxy_shifted_0.5x.mp4" > "$out/capture.log" 2>&1 &
recorder=$!
observer=''
finish() {
  code=$?
  trap - EXIT
  if [[ -n $observer ]]; then
    ros_in rosnode kill /part1_tf_video_observer >/dev/null 2>&1 || true
    wait "$observer" || true
  fi
  kill -INT "$recorder" 2>/dev/null || true
  wait "$recorder" || true
  printf 'capture_end=%s\nexit=%s\n' "$(date -Is)" "$code" >> "$out/recording.txt"
  exit "$code"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
ready=0
for (( attempt=0; attempt<12; attempt++ )); do
  kill -0 "$recorder"
  if [[ -s $out/S3E_College_Multi-Proxy_shifted_0.5x.mp4 ]]; then ready=1; break; fi
  sleep 1
done
(( ready )) || { cat "$out/capture.log"; exit 1; }
code=$(cat <<'PY'
import time
import rospy
from tf2_msgs.msg import TFMessage

def on_tf(message):
    for transform in message.transforms:
        if transform.child_frame_id not in ('robot_0/map', 'robot_1/map', 'robot_2/map'):
            continue
        position = transform.transform.translation
        rotation = transform.transform.rotation
        print(time.time(), transform.header.stamp.to_sec(), transform.child_frame_id,
              transform.header.frame_id, position.x, position.y, position.z,
              rotation.x, rotation.y, rotation.z, rotation.w, sep=',', flush=True)

rospy.init_node('part1_tf_video_observer')
subscriber = rospy.Subscriber('/tf', TFMessage, on_tf, queue_size=100)
rospy.spin()
PY
)
printf 'wall_epoch,bag_stamp,child,parent,x,y,z,qx,qy,qz,qw\n' > "$out/map_tf.csv"
ros_in python3 -c "$code" >> "$out/map_tf.csv" 2> "$out/tf_observer.log" &
observer=$!
echo 'Video recording confirmed. Starting clean replay at 0.5x.'
bash "$runner" | tee "$out/experiment.log"
