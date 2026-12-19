#!/usr/bin/env python3
"""Four live RViz views on the existing noVNC display. Esc closes, H toggles headings, R resets RViz."""
import os, sys, tempfile, signal, time, fcntl
from pathlib import Path
import subprocess as sp
if '/opt/ros/noetic/lib/python3/dist-packages' not in sys.path and not os.getenv('DORMITORY_ROS_READY'):
    os.environ['DORMITORY_ROS_READY']='1'
    os.execvp('bash',['bash','-c','source /opt/ros/noetic/setup.bash && exec python3 "$@"','bash',*sys.argv])
import numpy as np
import yaml
import rospy
import rosbag
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import PointCloud2, PointField
from math import cos, sin, sqrt, tau
from geometry_msgs.msg import Point, PointStamped
from std_msgs.msg import ColorRGBA
from visualization_msgs.msg import Marker, MarkerArray
from PyQt5 import QtCore as C, QtWidgets as W, QtGui as G
from rviz import bindings as rviz

# Keep a 3:2 canvas in the 1280x1024 Xvfb desktop. The VNC crop and the
# window bounds must agree so no panel extends past the transmitted image.
WIDTH, HEIGHT = 1200, 800
VIEW_DIR = Path(__file__).resolve().parent


def vnc_clip(value=None):
    cmd = ['-Q','clip'] if value is None else ['-sync','-R','clip:'+value]
    result = sp.run(['x11vnc',*cmd],capture_output=True,text=True,timeout=4)
    if value is None:
        if 'ans=clip:' not in result.stdout: raise RuntimeError(result.stderr)
        return result.stdout.split('ans=clip:',1)[1].strip()
    if result.returncode: raise RuntimeError(result.stderr)


def request_reset():
    # Qt owns the RViz displays. Each view consumes this event on its GUI thread.
    (folder/'reset').touch()


class PlaybackProgress:
    """Pass bag time to the map process, independent of the ROS simulation clock."""
    def __init__(self, directory):
        self.path = directory / 'playback'
        self.player = None
        self.last = None
        self.sub = rospy.Subscriber('/multi_proxy/playback_clock', Clock, self.update, queue_size=1)

    def update(self, msg):
        player = msg._connection_header['callerid']
        if player != self.player:
            name = rospy.get_param('/multi_proxy/playback_bag')
            with rosbag.Bag(name, 'r') as bag:
                self.start = bag.get_start_time()
                self.duration = bag.get_end_time() - self.start
            self.player = player
        elapsed = min(self.duration, max(0., msg.clock.to_sec() - self.start))
        text = f'{round(elapsed)} / {round(self.duration)} s'
        if text != self.last:
            pending = self.path.with_suffix('.tmp')
            pending.write_text(text)
            pending.replace(self.path)
            self.last = text


def robot_rings(number):
    """Draw a transparent wire grid and range rings in the moving robot frame."""
    markers = MarkerArray()
    rgb = ((0., 0.42, 0.16), (0., 0., 1.), (1., 0., 0.))[number]

    def layer(kind, width, opacity):
        marker = Marker()
        marker.header.frame_id = f'robot_{number}/rviz_follow'
        marker.frame_locked = True
        marker.ns = 'position'
        marker.id = len(markers.markers)
        marker.type = kind
        marker.pose.orientation.w = 1.0
        marker.scale.x = width
        marker.color = ColorRGBA(*rgb, opacity)
        marker.lifetime = rospy.Duration(2.0)
        markers.markers.append(marker)
        return marker

    # Keep the original marker radius. Clip both sets of grid lines to the rim.
    radius = 0.85
    grid = layer(Marker.LINE_LIST, 0.027, 0.54)
    for k in range(-4, 5):
        x = k * radius / 5
        y = sqrt(radius ** 2 - x ** 2)
        grid.points.extend([Point(x, -y, 0), Point(x, y, 0),
                            Point(-y, x, 0), Point(y, x, 0)])

    for r, width, alpha in [(radius, 0.055, 0.95), (1.12, 0.04, 0.72),
                            (1.53, 0.036, 0.54), (2.12, 0.034, 0.40),
                            (2.95, 0.032, 0.28)]:
        ring = layer(Marker.LINE_STRIP, width, alpha)
        ring.points = [Point(r * cos(tau * i / 96), r * sin(tau * i / 96), 0)
                       for i in range(97)]
    return markers


class ViewCloud:
    def __init__(self, number):
        self.center = None
        self.last_stamp = None
        self.populated = False
        self.base = '/robot_%d' % number
        self.full = rospy.Publisher('~overview_%d'%number,PointCloud2,queue_size=1,latch=True)
        self.near = rospy.Publisher('~near_%d'%number,PointCloud2,queue_size=1,latch=True)
        self.rings = robot_rings(number)
        self.ring_pub = rospy.Publisher(f'~rings_{number}', MarkerArray, queue_size=1)
        self.next_ring_update = 0.0
        self.pts = rospy.Subscriber(self.base+'/rviz_position',PointStamped,self.position,queue_size=1)
        self.cloud = rospy.Subscriber(self.base+'/subFusion/map_registered',PointCloud2,self.project,
                                      queue_size=1,buff_size=32*1024*1024)

    def position(self,msg):
        self.center = (msg.point.x, msg.point.y)
        # TF moves the rings every frame. Refresh only while positions arrive.
        now = time.monotonic()
        if now >= self.next_ring_update and self.ring_pub.get_num_connections():
            self.ring_pub.publish(self.rings)
            self.next_ring_update = now + 0.5

    def project(self,msg):
        if rospy.is_shutdown(): return
        try:
            self.process_cloud(msg)
        except rospy.ROSException:
            if not rospy.is_shutdown(): raise

    def process_cloud(self,msg):
        # Keep original XYZ and timestamps. Only send visible
        # detail to each RViz panel. No temporal averaging or trail.
        stamp = msg.header.stamp.to_sec()
        empty = msg.width * msg.height == 0
        # run_s3e can restart just the workers, leaving the VNC and TF buffers alive.
        if (self.last_stamp is not None and stamp < self.last_stamp - 0.5) or (self.populated and empty):
            request_reset()
            if empty: self.center = None
        self.last_stamp, self.populated = stamp, not empty
        if empty:
            self.full.publish(msg)
            self.near.publish(msg)
            return
        fields={f.name:f.offset for f in msg.fields}
        xyz = np.stack([np.ndarray((msg.height,msg.width),'<f4',buffer=msg.data,
                        offset=fields[k],strides=(msg.row_step,msg.point_step))
                        for k in ('x','y','z')],axis=-1).reshape(-1,3)
        pts=xyz[np.isfinite(xyz).all(axis=1)]
        x,y=pts[:,0],pts[:,1]
        center=self.center
        if center is not None:
            local=pts[(abs(x-center[0])<32)&(abs(y-center[1])<32)]
            self.send(self.near,msg,local)
        # One real sample per subpixel map cell for the overview.
        codes=np.floor(x/0.75).astype(np.int64)*100000+np.floor(y/0.75).astype(np.int64)
        ids=np.unique(codes,return_index=True)[1]
        self.send(self.full,msg,pts[ids])

    @staticmethod
    def send(pub,source,pts):
        out=PointCloud2(header=source.header,height=1,width=len(pts),fields=[
            PointField(k,j*4,PointField.FLOAT32,1) for j,k in enumerate('xyz')],
            is_bigendian=False,point_step=12,row_step=len(pts)*12,
            data=pts.tobytes(),is_dense=source.is_dense)
        pub.publish(out)


def settings(i):
    path = VIEW_DIR / ('dormitory.rviz' if i == 0 else f'dormitory_robot_{i-1}.rviz')
    conf = yaml.safe_load(path.read_text())
    vm=conf['Visualization Manager']
    vm['Global Options']['Frame Rate']=12
    view=vm['Views']['Current']
    # Load the four-camera framing without modifying standalone RViz configs.
    profile = VIEW_DIR / 'dormitory_screen_views.yaml'
    if profile.is_file():
        saved = yaml.safe_load(profile.read_text())
        view.update(saved[path.name])
    if i == 0:
        # Keep the main map framing independent of the three follow cameras.
        view.update({
            'Class': 'rviz/Orbit',
            'Target Frame': 'world',
            'Focal Point': {'X': 278.3556, 'Y': -30.2358, 'Z': -247.12828},
            'Distance': 1043.47,
            'Pitch': 1.5697963237762451,
            'Yaw': 5.07360363,
            'Field of View': 0.7853981852531433,
        })
    for g in vm['Displays']:
        for d in g.get('Displays',[g]):
            if i == 0:
                d['Enabled'] = d['Value'] = d.get('Name') in ('cloud', 'dual')
            if d['Class']=='rviz/PointCloud2':
                n=int(d['Topic'].split('/')[1][-1])
                d.update({'Selectable':False,'Queue Size':1})
                if i:
                    d.update({'Style':'Points','Size (Pixels)':4,'Topic':clouds[n].near.resolved_name})
                else:
                    d['Topic'] = clouds[n].full.resolved_name
            if d['Class']=='rviz/MarkerArray':
                d['Queue Size']=1
                if d.get('Name')=='key_frame':
                    d['Namespaces']['robot_'+g['Name'][-1]+'_Key_frame_ids']=False
    dest = Path(tmp.name) / path.name
    dest.write_text(yaml.safe_dump(conf))
    return str(dest)


def tile(i):
    f=rviz.VisualizationFrame()
    f.setSplashPath('')
    f.initialize(sys.argv[3])
    f.getManager().stopUpdate()
    f.setMenuBar(None)
    f.statusBar().setFixedHeight(0)
    f.setHideButtonVisibility(False)
    for dock in f.findChildren((W.QToolBar,W.QDockWidget,W.QStatusBar)):
        dock.hide()
    f.setMinimumSize(0,0)
    f.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Ignored)
    frames.append(f)
    box=W.QWidget()
    box.setAutoFillBackground(True)
    palette=box.palette()
    palette.setColor(G.QPalette.Window,G.QColor('#ffffff'))
    box.setPalette(palette)
    v=W.QVBoxLayout(box)
    v.setContentsMargins(0,0,0,0)
    v.setSpacing(0)
    title = W.QLabel('Map' if i == 0 else f'Robot {i-1}')
    color=['#26384d','#005830','#182a8b','#9a1918'][i]
    title.setStyleSheet('background:white;color:'+color+';padding-left:12px;border-left:5px solid '+color+';font:bold '+('21' if not i else '16')+'px "DejaVu Sans";')
    title.setFixedHeight(38 if not i else 30)
    labels.append(title)
    v.addWidget(title)
    v.addWidget(f,1)
    return box


def view(i):
    folder=Path(sys.argv[3]).parent
    app=W.QApplication(['dormitory_view_'+str(i)])
    win=W.QWidget(None,C.Qt.FramelessWindowHint|C.Qt.WindowStaysOnTopHint)
    win.setWindowTitle('Map' if i == 0 else f'Robot {i-1}')
    palette=win.palette()
    palette.setColor(G.QPalette.Window,G.QColor('#a9b5c1'))
    win.setPalette(palette)
    layout=W.QVBoxLayout(win)
    layout.setContentsMargins(0,0,2 if not i else 0,2 if i in (1,2) else 0)
    layout.addWidget(tile(i))
    rect=app.primaryScreen().geometry()
    w,h=min(WIDTH,rect.width()),min(HEIGHT,rect.height())
    left=round(w*.7)
    if i:
        top=h*(i-1)//3
        win.setGeometry(left,top,w-left,h*i//3-top)
    else:
        win.setGeometry(0,0,left,h)
    if i == 0:
        # Overlay the render window without changing the map viewport.
        counter = W.QLabel('— / — s', win)
        counter.setAttribute(C.Qt.WA_TransparentForMouseEvents)
        counter.setAttribute(C.Qt.WA_NativeWindow)
        counter.setStyleSheet('background: white; color: #26384d; padding: 4px 10px;'
                              'border-left: 4px solid #26384d; font: bold 17px "DejaVu Sans Mono";')
        counter.adjustSize()
        counter.move(12, h - counter.height() - 12)
        counter.raise_()
        progress_path = folder / 'playback'
    win.show()
    win.raise_()
    win.activateWindow()
    frame=frames[0]
    frame.getManager().startUpdate()
    frame.statusBar().setFixedHeight(0)
    def toggle():
        flag=folder/'hide'
        if flag.exists(): flag.unlink(missing_ok=True)
        else: flag.touch()
    reset_path=folder/'reset'
    seen=0
    def check():
        nonlocal seen
        if not folder.exists() or (folder/'close').exists() or os.getppid()==1:
            win.hide()
            os._exit(0)
        if reset_path.exists():
            requested=reset_path.stat().st_mtime_ns
            if requested != seen:
                seen=requested
                frame.getManager().resetTime()
                print('Cleared RViz view',i,flush=True)
        hidden = (folder/'hide').exists()
        labels[0].setHidden(hidden)
        if i == 0:
            counter.setHidden(hidden)
            if progress_path.exists():
                text = progress_path.read_text()
                if text != counter.text():
                    counter.setText(text)
                    counter.adjustSize()
                    counter.raise_()
    W.QShortcut(G.QKeySequence('Esc'),win,activated=lambda:(folder/'close').touch())
    W.QShortcut(G.QKeySequence('R'),win,activated=lambda:reset_path.touch())
    W.QShortcut(G.QKeySequence('H'),win,activated=toggle)
    timer=C.QTimer()
    timer.timeout.connect(check)
    timer.start(80)
    app.exec_()


def display():
    if os.environ.get('DISPLAY'): return
    for p in Path('/proc').glob('[0-9]*/comm'):
        try:
            if p.read_text().strip()!='rviz': continue
            env=dict(x.split(b'=',1) for x in (p.parent/'environ').read_bytes().split(b'\0') if b'=' in x)
            if b'DISPLAY' in env and b'XAUTHORITY' in env:
                for key in ('DISPLAY','XAUTHORITY'): os.environ[key]=env[key.encode()].decode()
                return
        except (OSError,ValueError): continue
    sys.exit('Start the noVNC RViz session first.')


if __name__ == '__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--view':
        frames,labels=[],[]
        view(int(sys.argv[2]))
        sys.exit()
    lock=Path('/tmp/dormitory_screen.lock').open('a+')
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        lock.seek(0)
        folder=Path(lock.read().strip())
        if '--close' in sys.argv and folder.is_absolute() and folder.exists():
            (folder/'close').touch()
            sys.exit()
        if folder.is_absolute() and folder.exists():
            request_reset()
            print('Reset requested for all four cameras.')
        sys.exit()
    if '--close' in sys.argv: sys.exit()
    display()
    tmp=tempfile.TemporaryDirectory()
    lock.seek(0)
    lock.truncate()
    lock.write(tmp.name)
    lock.flush()
    folder=Path(tmp.name)
    rospy.init_node('dormitory_screen',disable_signals=True)
    import rosnode
    if not rosnode.rosnode_ping('/dormitory_follow',max_count=1,verbose=False):
        sp.Popen([sys.executable, VIEW_DIR / 'dormitory_follow.py'], start_new_session=True,
                 stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
    progress = PlaybackProgress(folder)
    clouds=[ViewCloud(i) for i in range(3)]
    def stop(*args):
        (folder/'close').touch()
    signal.signal(signal.SIGTERM,stop)
    signal.signal(signal.SIGINT,stop)
    children=[]
    previous_clip=vnc_clip()
    try:
        vnc_clip('%dx%d+0+0'%(WIDTH,HEIGHT))
        for i in range(4):
            home=folder/str(i)
            home.mkdir()
            env=dict(os.environ,HOME=str(home),LIBGL_ALWAYS_SOFTWARE='1',LP_NUM_THREADS='3',OPENBLAS_NUM_THREADS='1')
            children.append(sp.Popen([sys.executable,__file__,'--view',str(i),settings(i)],env=env))
        while not rospy.is_shutdown() and not (folder/'close').exists():
            if any(p.poll() is not None for p in children): break
            time.sleep(.2)
    finally:
        stop()
        progress.sub.unregister()
        for cloud in clouds:
            cloud.cloud.unregister()
            cloud.pts.unregister()
        rospy.signal_shutdown("Closing Dormitory views")
        for p in children:
            try: p.wait(timeout=2)
            except sp.TimeoutExpired:
                p.terminate()
                try: p.wait(timeout=2)
                except sp.TimeoutExpired: p.kill()
        try:
            vnc_clip(previous_clip)
        finally:
            tmp.cleanup()
