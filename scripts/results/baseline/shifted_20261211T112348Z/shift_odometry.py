"""Express each robot's odometry in a distinct fixed coordinate frame."""
from collections import Counter
import math
import sys

import numpy as np
import rosbag
from tf.transformations import quaternion_about_axis, quaternion_multiply

FRAMES = {
    "/robot_0/mapping/odometry": (0.0, 0.0, 0.0),
    "/robot_1/mapping/odometry": (95.0, 20.0, 35.0),
    "/robot_2/mapping/odometry": (-80.0, -45.0, -35.0),
}

counts = Counter()
with rosbag.Bag(sys.argv[1]) as source, rosbag.Bag(sys.argv[2], "w") as target:
    for topic, message, stamp, connection in source.read_messages(return_connection_header=True):
        if topic in FRAMES:
            dx, dy, yaw_degrees = FRAMES[topic]
            yaw = math.radians(yaw_degrees)
            cos_yaw, sin_yaw = math.cos(yaw), math.sin(yaw)
            pose = message.pose.pose
            position = pose.position
            x, y = position.x, position.y
            position.x = cos_yaw * x - sin_yaw * y + dx
            position.y = sin_yaw * x + cos_yaw * y + dy
            orientation = pose.orientation
            orientation.x, orientation.y, orientation.z, orientation.w = quaternion_multiply(
                quaternion_about_axis(yaw, (0, 0, 1)),
                (orientation.x, orientation.y, orientation.z, orientation.w),
            )
            if yaw:
                axes = np.array([[cos_yaw, -sin_yaw, 0], [sin_yaw, cos_yaw, 0], [0, 0, 1]])
                change = np.kron(np.eye(2), axes)
                covariance = np.asarray(message.pose.covariance).reshape((6, 6))
                message.pose.covariance = (change @ covariance @ change.T).reshape(-1).tolist()
        target.write(topic, message, stamp, connection_header=connection)
        counts[topic] += 1
with rosbag.Bag(sys.argv[2]) as result:
    observed = {topic: info.message_count for topic, info in result.get_type_and_topic_info().topics.items()}
    if observed != counts or not all(counts[topic] for topic in FRAMES):
        raise RuntimeError(f"Unexpected output topic counts: {observed}")
for topic, count in sorted(counts.items()):
    print(topic, count)
