#!/usr/bin/env python3
"""RViz-only follow frames. No changes to the mapping pipeline or its data."""
import math
from pathlib import Path
import re
from threading import Lock

import rospy
import tf2_ros
from geometry_msgs.msg import PointStamped, TransformStamped
from nav_msgs.msg import Odometry
from visualization_msgs.msg import MarkerArray

LOG = Path('/ws_code/src/multi_proxy/log')
ZERO = (0., 0., 0.)


def xyz(p):
    return p.x, p.y, p.z


def original_position(path, frame_id):
    # The mapper records the original pose and ID for every matched scan.
    # The last keyframe may precede the latest odometry by several scans.
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return None
    for i in range(len(lines) - 3, -1, -1):
        if lines[i] == 'frame_id: ' + str(frame_id):
            pose = lines[i + 2]
            if re.match(r'^(decentralized_)?pose_in_cur_map: ', pose):
                try:
                    values = tuple(map(float, pose.split(': ')[1].split(',')[:3]))
                    if len(values) == 3 and all(map(math.isfinite, values)):
                        return values
                except ValueError:
                    pass
            break
    return None


class Follow:
    def __init__(self, number):
        self.name = 'robot_' + str(number)
        self.lock = Lock()
        self.raw = self.key = self.last_stamp = None
        self.offset = ZERO
        base = '/' + self.name
        self.dot = rospy.Publisher(base + '/rviz_position', PointStamped, queue_size=1)
        self.odom_sub = rospy.Subscriber(base + '/mapping/odometry', Odometry, self.odometry, queue_size=5)
        self.key_sub = rospy.Subscriber(base + '/key_frame', MarkerArray, self.keys, queue_size=1, buff_size=1048576)

    def odometry(self, msg):
        position = xyz(msg.pose.pose.position)
        if not all(map(math.isfinite, position)):
            return
        with self.lock:
            if self.last_stamp is not None and msg.header.stamp < self.last_stamp:
                self.key, self.offset = None, ZERO
            self.raw = position
            self.last_stamp = msg.header.stamp

    def keys(self, msg):
        nodes = next((m for m in msg.markers if m.ns == self.name + '_Key_frames'), None)
        if nodes is None:
            return
        if not nodes.points:
            with self.lock:
                if self.key is not None:
                    self.raw = self.key = self.last_stamp = None
                    self.offset = ZERO
            return
        key = xyz(nodes.points[-1])
        label = next((m for m in reversed(msg.markers) if m.ns == self.name + '_Key_frame_ids'), None)
        raw_key = original_position(LOG / (self.name + '_init_descriptor.txt'), label.id) if label else None
        with self.lock:
            self.key = key
            if raw_key is not None:
                # Apply the local translation correction of the last optimized
                # keyframe to subsequent odometry, without smoothing the map.
                self.offset = tuple(a-b for a, b in zip(key, raw_key))

    def publish(self, stamp):
        with self.lock:
            pos = self.key if self.raw is None else tuple(a+b for a,b in zip(self.raw, self.offset))
        frame = TransformStamped()
        frame.header.frame_id = self.name + '/map'
        frame.header.stamp = stamp
        frame.child_frame_id = self.name + '/rviz_follow'
        frame.transform.rotation.w = 1.
        t = frame.transform.translation
        t.x, t.y, t.z = pos or ZERO
        if pos is not None and self.dot.get_num_connections():
            dot = PointStamped()
            dot.header = frame.header
            dot.point.x, dot.point.y, dot.point.z = pos
            self.dot.publish(dot)
        return frame


if __name__ == '__main__':
    rospy.init_node('dormitory_follow')
    broadcaster = tf2_ros.TransformBroadcaster()
    followers = [Follow(i) for i in range(3)]
    rate = rospy.Rate(30)
    while not rospy.is_shutdown():
        now = rospy.Time.now()
        broadcaster.sendTransform([f.publish(now) for f in followers])
        rate.sleep()
