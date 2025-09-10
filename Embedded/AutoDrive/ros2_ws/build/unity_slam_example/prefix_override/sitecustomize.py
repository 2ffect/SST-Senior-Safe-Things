import sys
if sys.prefix == '/usr':
    sys.real_prefix = sys.prefix
    sys.prefix = sys.exec_prefix = '/home/bmj426/S13P21A503/Embedded/AutoDrive/ros2_ws/install/unity_slam_example'
