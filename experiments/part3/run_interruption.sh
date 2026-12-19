#!/usr/bin/env bash
sleep 400
ros rosparam set /part3/block_interrobot_data true
sleep 120
ros rosparam set /part3/block_interrobot_data false
