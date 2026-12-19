#!/usr/bin/env python3
"""Measure a live Multi-Proxy run or evaluate saved trajectories and ASCII maps."""
import argparse
import os
import select
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
S3E_DIR = Path(os.environ.get('S3E_DIR') or PROJECT.parents[1] / 'datasets/S3E')
COLLEGE_GT = S3E_DIR / 'ground_truth_campus_road_1'
NAMES = ('alpha', 'bob', 'carol')
MAX_DT = 0.55


# Keep one lightweight reader per worker. Starting three docker exec processes
# for each sample can take as long as the one-second sampling interval.
READER = r"""
import re
import subprocess
import sys
for _ in sys.stdin:
    with open('/proc/net/dev') as net:
        data = next(line for line in net if line.strip().startswith('eth1:'))
    fields = data.split(':')[1].split()
    qdisc = subprocess.run(['tc', '-s', 'qdisc', 'show', 'dev', 'eth1'],
                           check=True, capture_output=True, text=True).stdout
    blocks = re.split(r'(?=^qdisc )', qdisc, flags=re.MULTILINE)
    root = next((block for block in blocks if re.search(r'^qdisc .* root(?: |$)', block, re.MULTILINE)), '')
    sent = re.search(r'\(dropped (\d+),', root)
    backlog = re.search(r'^ backlog .* (\d+)p(?: |$)', root, re.MULTILINE)
    drops = int(sent.group(1)) if sent else 0
    queued = int(backlog.group(1)) if backlog else 0
    print(fields[8], fields[9], fields[0], fields[1], queued, drops, flush=True)
"""


def counters(readers):
    for proc in readers:
        proc.stdin.write('sample\n')
        proc.stdin.flush()
    readings = []
    for proc in readers:
        if not select.select([proc.stdout], [], [], 5)[0]:
            raise TimeoutError('No response from eth1 sampler')
        row = tuple(map(int, proc.stdout.readline().split()))
        if len(row) != 6:
            raise RuntimeError('Missing eth1 counters')
        readings.append(row)
    return time.monotonic(), readings


def traffic(samples, phase='playback start through observed stability'):
    if len(samples) < 2:
        raise RuntimeError(f'Insufficient network samples for {phase}')
    times, snapshots = zip(*samples)
    dt = np.diff(times)
    raw = np.asarray(snapshots, dtype=np.int64)
    changes = np.diff(raw[:, :, :4], axis=0)
    if np.any(changes < 0) or np.any(dt <= 0):
        raise RuntimeError('Invalid sample interval or network counters reset')
    # Combine the same interval across robots before taking the maximum.
    changes = np.concatenate((changes, changes.sum(axis=1, keepdims=True)), axis=1)
    rates = changes[:, :, 0] / dt[:, None]
    lines = [f'Network: eth1, {phase}',
             f'network_duration_s: {dt.sum():.3f}', f'sample_count: {len(dt)}',
             f'sample_interval_range_s: {dt.min():.3f} .. {dt.max():.3f}',
             'scope     TX_bytes TX_packets RX_bytes RX_packets TX_mean_B/s TX_peak_B/s']
    for i, label in enumerate(('robot_0', 'robot_1', 'robot_2', 'total')):
        tx, sent, rx, received = changes[:, i].sum(axis=0)
        lines.append(f'{label:<9} {tx} {sent} {rx} {received} {tx/dt.sum():.2f} {rates[:, i].max():.2f}')
    queue = raw[:, :, 4:6]
    lines += ['', 'Queue: root qdisc on eth1, sampled once per playback status interval',
              f'queue_sample_count: {len(queue)}',
              f'queue_sample_interval_mean_s: {dt.mean():.3f}']
    drops = queue[-1, :, 1] - queue[0, :, 1]
    for i, label in enumerate(('robot_0', 'robot_1', 'robot_2')):
        lines.append(f'{label}_queue_packets_max: {queue[:, i, 0].max()}')
        lines.append(f'{label}_queue_packets_mean: {queue[:, i, 0].mean():.3f}')
        lines.append(f'{label}_queue_drops: {drops[i]}')
    lines.append(f'total_queue_drops: {drops.sum()}')
    return lines


def capture():
    script = str(HERE / 'measure.sh')
    samples = []
    start = end = bag = None
    offline = False
    split = optimization = finished = saved = None
    counts = {}
    with ExitStack() as stack:
        readers = [stack.enter_context(subprocess.Popen(
            ['docker', 'exec', '-i', f'multi-proxy{i}', 'python3', '-u', '-c', READER],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)) for i in range(3)]
        counters(readers)  # Check all connections before the user presses Space.
        watcher = stack.enter_context(subprocess.Popen(
            ['bash', script, '--watch'], stdout=subprocess.PIPE, text=True))
        try:
            for line in watcher.stdout:
                event, _, value = line.strip().partition(' ')
                if event == 'BAG':
                    bag = value
                elif event == 'OFFLINE':
                    offline = True
                elif event == 'START':
                    watch_start = time.monotonic()
                    start, offset = map(float, value.split())
                elif event == 'END':
                    end = float(value)
                    print('Playback ended. Waiting for queues...' if offline else
                          'Playback ended. Saving final trajectories and maps...', flush=True)
                elif event in ('OPTIMIZE', 'FINISHED'):
                    # Do not let a short last fraction of a sample inflate peak rates.
                    boundary = counters(readers)
                    if len(samples) > (split or 0) + 1 and boundary[0] - samples[-1][0] < 0.5:
                        samples.pop()
                    samples.append(boundary)
                    if event == 'OPTIMIZE':
                        split = len(samples) - 1
                        optimization = float(value)
                        print('Distributed optimization started.', flush=True)
                    else:
                        finished = float(value)
                        print('Optimization finished. Waiting for export...', flush=True)
                elif event == 'ROBOT':
                    robot, candidates, cycles = map(int, value.split())
                    counts[robot] = candidates, cycles
                elif event == 'SAVED':
                    saved = float(value)
                if event in ('START', 'SAMPLE') and start is not None:
                    samples.append(counters(readers))
        except BaseException:
            watcher.terminate()
            raise
        if watcher.wait() or not bag or end is None:
            raise SystemExit('Could not confirm a complete measurement.')

    if offline:
        if (not split or start is None or finished is None or saved is None
                or set(counts) != {0, 1, 2} or not optimization < finished <= saved):
            raise SystemExit('Incomplete offline run. No metrics written.')
        # A shared boundary counts each transmitted byte exactly once in the total.
        export_elapsed = saved - finished
        lines = ['Mode: offline', f'playback_wall_s: {end-start:.3f}',
                 f'collection_wall_s: {samples[split][0]-samples[0][0]:.3f}',
                 f'optimization_wall_s: {finished-optimization:.3f}',
                 f'export_wall_s: {export_elapsed:.3f}',
                 'Candidates: ICP-verified entries in the loop queues before PCM']
        for i, (candidates, cycles) in sorted(counts.items()):
            lines.extend([f'robot_{i}_loop_candidates: {candidates}',
                          f'robot_{i}_optimization_cycles: {cycles}'])
        lines.append(f'total_loop_candidates: {sum(c for c, _ in counts.values())}')
        if offset > 1.0:
            lines.append(f'PARTIAL run: first observed bag offset {offset:.3f} s')
        for label, section in [('collection including queue drain', samples[:split+1]),
                               ('distributed optimization', samples[split:]),
                               ('total before export', samples)]:
            lines.extend(['', *traffic(section, label)])
        return bag, lines, (watch_start if offset <= 1.0 else None), export_elapsed

    lines = ['Saved results: final bag snapshot requested through save_traj']
    full = start is not None and offset <= 1.0
    if start is None:
        lines.append('Timing and network: N/A (started after playback)')
    else:
        if not full:
            lines.append(f'PARTIAL run: first observed bag offset {offset:.3f} s')
        lines.extend([f'playback_wall_s: {end-start:.3f}', *traffic(samples)])
    save_start = time.monotonic()
    subprocess.run(['bash', script, '--save'], check=True)
    export_elapsed = time.monotonic()-save_start
    lines.append(f'export_wall_s: {export_elapsed:.3f}')
    return bag, lines, (watch_start if full else None), export_elapsed


def matches(path, reference):
    estimate = np.loadtxt(path, usecols=(0, 1, 2, 3), ndmin=2)
    truth = np.loadtxt(reference, usecols=(0, 1, 2, 3), ndmin=2)
    if not len(truth) or not np.all(np.diff(truth[:, 0]) > 0):
        raise ValueError(f'Invalid reference timestamps: {reference}')
    if not np.isfinite(estimate).all() or not np.isfinite(truth).all():
        raise ValueError(f'Invalid positions: {path} or {reference}')
    t = estimate[:, 0]
    j = np.searchsorted(truth[:, 0], t)
    left, right = np.maximum(0, j-1), np.minimum(len(truth)-1, j)
    idx = np.where(abs(t-truth[left, 0]) <= abs(t-truth[right, 0]), left, right)
    keep = abs(t-truth[idx, 0]) <= MAX_DT
    return estimate[keep, 1:], truth[idx[keep], 1:], len(t)


def ate(folder, gt, *, required=False):
    def unavailable(reason, counts=()):
        lines = [f'ATE_RMSE_m: N/A ({reason})', *counts]
        if required:
            raise SystemExit('\n'.join(lines))
        return lines

    if gt is None:
        return unavailable('no reference trajectories for this dataset')
    refs = [gt / f'{name}_gt.txt' for name in NAMES]
    if not all(p.is_file() for p in refs):
        return unavailable(f'missing reference files in {gt}')
    pairs = [matches(folder / f'robot_{i}.tum', ref) for i, ref in enumerate(refs)]
    counts = [f'robot_{i}_matches: {len(a)}/{n}' for i, (a, _, n) in enumerate(pairs)]
    if any(len(a) < 3 for a, _, _ in pairs):
        return unavailable('insufficient time matches', counts)
    # Fit one rigid transform across all robots, weighting each matched pose equally.
    x = np.concatenate([a for a, _, _ in pairs])
    y = np.concatenate([b for _, b, _ in pairs])
    cross = (x-x.mean(0)).T @ (y-y.mean(0))
    if np.linalg.matrix_rank(cross) < 2:
        return unavailable('degenerate joint alignment', counts)
    u, _, vt = np.linalg.svd(cross)
    rotation = u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt
    offset = y.mean(0) - x.mean(0) @ rotation
    errors = [np.sum((a @ rotation + offset - b)**2, axis=1) for a, b, _ in pairs]
    combined = np.sqrt(np.concatenate(errors).mean())
    individual = [np.sqrt(e.mean()) for e in errors]
    if not np.isfinite([combined, *individual]).all():
        return unavailable('non-finite RMSE', counts)
    return [f'ATE_RMSE_m: {combined:.6f}',
            *(f'robot_{i}_ATE_RMSE_m: {value:.6f}' for i, value in enumerate(individual)),
            *counts, f'GT: {gt} (robot 0/1/2 = alpha/bob/carol)',
            f'Alignment: shared SE(3) from all robots, nearest timestamp within {MAX_DT} s']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--live', action='store_true', help='Watch the current rosbag and request fresh maps')
    mode.add_argument('dataset', nargs='?', help='College, Dormitory, Library or S3E bag path')
    parser.add_argument('--log', type=Path, default=PROJECT / 'log')
    parser.add_argument('--gt', type=Path, help='Directory with alpha_gt.txt, bob_gt.txt, carol_gt.txt')
    parser.add_argument('--require-ate', action='store_true',
                        help='Fail without writing results if ATE cannot be computed for all robots')
    parser.add_argument('--output', type=Path, default=HERE / 'metrics')
    args = parser.parse_args()
    timing, watch_start, export_elapsed = [], None, 0.0
    if args.live:
        if args.log != PROJECT / 'log':
            parser.error('--log is only available for saved data')
        args.dataset, timing, watch_start, export_elapsed = capture()
    analysis_start = time.monotonic()
    dataset = Path(args.dataset).stem.removeprefix('S3E_').removesuffix('_robot_odom')
    gt = args.gt
    if gt is None and dataset.lower() == 'college':
        gt = COLLEGE_GT
    lines = [f'Dataset: {dataset}', *ate(args.log, gt, required=args.require_ate)]
    if args.gt is None and gt is not None:
        lines.append('GT association: College / Campus Road 1 (provisional)')
    lines.extend(timing)
    lines.append(f'metric_computation_wall_s: {time.monotonic()-analysis_start:.3f}')
    if watch_start is not None:
        lines.append(f'wall_to_saved_results_s: {time.monotonic()-watch_start:.3f}')
    args.output.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'Saved {args.output}')


if __name__ == '__main__':
    main()
