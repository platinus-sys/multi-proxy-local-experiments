# multi-proxy

This repository will host the official implementation of the RA-L 2026 paper:

**Communication-Robust Asynchronous Distributed LiDAR Collaborative Smoothing and Mapping，[Paper](https://doi.org/10.1109/LRA.2026.3655282)**

## Overview
`multi-proxy` focuses on communication-robust, asynchronous distributed and decentralized LiDAR collaborative smoothing and mapping.  
The project targets multi-robot scenarios where communication is constrained, and aims to maintain consistent and accurate mapping performance.

Note that the algorithm itself does not provide odometry; you must supply your own front-end LiDAR odometry. Alternatively, you may pre-record odometry and point-cloud data from an LIO (LiDAR–Inertial Odometry) or LO (LiDAR Odometry) system.

multi-proxy subscribes to point clouds of type sensor_msgs::PointCloud2 and odometry of type nav_msgs::Odometry, and associates them into keyframes by nearest timestamps, thereby achieving complete decoupling from the front-end LiDAR odometry.

## Demo Video
[![Demo Video](doc/output.gif)](https://www.bilibili.com/video/BV1Lk6mBhErU)

## Docker

Install Docker Engine and the Docker Compose plugin on the host. The Compose stack runs four containers: one server for the ROS master, RViz, and bag playback, plus one container for each of the three robots.

For the automated workflow, install `curl` on the host and run `bash docker/run_s3e.sh College` from the repository root. You can also pass a full bag filename such as `S3E_Dormitory_robot_odom.bag`. Set `S3E_DIR` to the absolute path of the directory containing the bags. By default, the script looks in `datasets/S3E` at the catkin workspace root. It builds the shared catkin workspace, starts the three robots and the browser viewer, and plays the selected bag. Save any PCD files you need from earlier runs before starting it. The robot launch files clear previous PCD outputs.

### Manual setup

The robot containers use the published `sylaranh/multi-proxy:latest` image. If you want to build that image locally, run the following command from the `docker` directory:

```bash
  docker build -t sylaranh/multi-proxy:latest .
```
List the local images to confirm the build:
```bash
  docker images
```
From the `docker` directory, set `S3E_DIR` to the directory containing the preprocessed bag, check that the bag exists, and start the stack. Compose builds the server image from `Dockerfile.gtsam` when the image is missing. To simulate network delay, packet loss, or bandwidth limits, enable the relevant rules in `docker/net_work_loss_robot_*.sh`. The rules are commented out by default.
```bash
  cd <your_workspace>/src/multi_proxy/docker/
  export S3E_DIR=/абсолютный/путь/к/папке/с/bag
```

For example, if the dataset is under `~/laboratory/multi_proxy`:

```bash
  export S3E_DIR="$HOME/laboratory/multi_proxy/datasets/S3E"
```

```bash
  ls "$S3E_DIR/S3E_College_robot_odom.bag"
  docker compose up -d
```

### Connect to the ROS master

Compose starts `roscore` in `multi-proxy-master`. Open a shell in that container and load the ROS Noetic environment:
```bash
  docker exec -it multi-proxy-master bash
  source /opt/ros/noetic/setup.bash
```

### Launch the robots

The three robot containers share the build and devel directories. Run `catkin_make` once in any robot container and wait for it to finish before launching the other robots. The repeated build commands below can be skipped once the shared workspace has been built. Save any existing PCD outputs you want to keep before launching the robots.

Open a new terminal and enter `multi-proxy0`:
```bash
  docker exec -it multi-proxy0 bash
  cd ws_code
  catkin_make
  source devel/setup.bash
  roslaunch multi_proxy multi_s3e0.launch
```
Open another terminal and enter `multi-proxy1`:
```bash
  docker exec -it multi-proxy1 bash
  cd ws_code
  catkin_make
  source devel/setup.bash
  roslaunch multi_proxy multi_s3e1.launch
```
Open another terminal and enter `multi-proxy2`:
```bash
  docker exec -it multi-proxy2 bash
  cd ws_code
  catkin_make
  source devel/setup.bash
  roslaunch multi_proxy multi_s3e2.launch
```

In the `multi-proxy-master` shell, check that all three `multi_proxy_subMapFusion_robot_*` nodes are registered:

```bash
rosnode list
```

### Open RViz in your browser

In the `multi-proxy-master` shell, start RViz on a virtual display and serve it through noVNC. Leave this command running and open [RViz in your browser](http://127.0.0.1:6080/vnc.html?autoconnect=true) on the Docker host.

```bash
xvfb-run -a bash -c "
  x11vnc -display \"\$DISPLAY\" -localhost -rfbport 5900 -forever -shared -nopw &
  vnc_pid=\$!
  websockify --web /usr/share/novnc 6080 127.0.0.1:5900 &
  web_pid=\$!
  trap \"kill \$vnc_pid \$web_pid 2>/dev/null || true\" EXIT
  LIBGL_ALWAYS_SOFTWARE=1 roslaunch /ws_code/src/multi_proxy/launch/multi_s3e_master.launch
"
```

### Play the bag

Open a second shell in `multi-proxy-master`, switch to `/datasets`, and play the preprocessed bag:

```bash
source /opt/ros/noetic/setup.bash
rosbag play S3E_College_robot_odom.bag
```

To prepare your own input bag, run a LiDAR odometry frontend such as FastLIO for each robot, prefix the odometry and point cloud topics with the robot name, and merge the recordings into one bag. The default S3E configuration expects topics such as `/robot_0/mapping/odometry` and `/robot_0/deskew/cloud_deskewed`.

The [Multi-Robot Cloud Odometry Dataset](https://www.modelscope.cn/datasets/OpenMushroom/Multi_robot_cloud-odometry.git) provides preprocessed recordings derived from the [S3E Dataset](https://github.com/DapengFeng/S3E.git), with LiDAR point clouds and odometry produced using [Co-LRIO](https://github.com/zhongshp/Co-LRIO.git). If you use these recordings in research or a publication, acknowledge the original dataset and the projects used to prepare them.

## Watch the demo

To see how Multi-Proxy works with three robots in real time, run the following commands from the `docker` directory.

**Terminal 1:**
```bash
bash run_s3e.sh Dormitory
```

**Terminal 2:**
```bash
docker exec -d multi-proxy-master /ws_code/src/multi_proxy/visualization/dormitory_screen.py
```

Open [the visualization in your browser](http://127.0.0.1:6080/vnc.html?autoconnect=true) and press **Space** in the first terminal to start playback.

## Second Part
Add second local network between robots for their interaction and experiments with connection.
First network must be with out some problems, because it use only to show maps from robots' servers.
To check how this method work with some problems with network's connection we use these commands:
1. Add delay for robot-0:
'''bash
docker exec multi-proxy0 tc qdisc add dev eth0 root netem delay 100ms
'''
2. Add loss of 10% of packages.
'''bash
docker exec multi-proxy0 tc qdisc change dev eth0 root netem loss 10%
'''
3. Limit throughput capacity.
'''bash
docker exec multi-proxy0 tc qdisc change dev eth0 root netem rate 500kbit
4. Block all outbound communication.
'''bash
docker exec multi-proxy0 tc qdisc change dev eth0 root netem loss 100%
'''
5. Check config and statistic.
'''bash
docker exec multi-proxy0 tc -s qdisc show dev eth0
'''
6. Delete all limits.
'''bash
docker exec multi-proxy0 tc qdisc del dev eth0 root
'''
Every Docker-containers have virtual interface eth0. Before sending packages to network Linux allows manage queue of these packages.

7. Block connection only between robots
'''bash
sudo iptables -I FORWARD 1 -i "$BR" -o "$BR" \
  -m iprange --src-range 172.0.0.2-172.0.0.4 \
  --dst-range 172.0.0.2-172.0.0.4 -j DROP
'''