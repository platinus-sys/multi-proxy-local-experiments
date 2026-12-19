#!/usr/bin/env python3
"""Measure aggregate eth1 TX and paired LiDAR frames in the running demo."""
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Event

MEASURE = Path(__file__).with_name("measure")
LOG = Path(__file__).resolve().parents[2] / "log"


def counters(i):
    data = subprocess.check_output(
        ["docker", "exec", f"multi-proxy{i}", "cat", "/proc/net/dev"], text=True,
        start_new_session=True, timeout=10,
    )
    fields = next(line for line in data.splitlines() if line.strip().startswith("eth1:")).split()
    return int(fields[9]), int(fields[10])


def main(stop):
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=3) as pool:
        logs = [stack.enter_context((LOG / f"robot_{i}_init_descriptor.txt").open("rb"))
                for i in range(3)]
        initial = list(pool.map(counters, range(3)))
        for log in logs:
            log.seek(0, 2)
        with MEASURE.open("w", encoding="utf-8", buffering=1) as output:
            output.write("Time(s)\tSpeed(B/s)\tPackets/s\tFPS\n")
            started = previous = time.monotonic()
            deadline = started + 1
            total_bytes = 0
            peak = 0.0
            while not stop.wait(max(0, deadline - time.monotonic())):
                current = list(pool.map(counters, range(3)))

                now = time.monotonic()
                elapsed = now - previous
                if any(a < b or p < q for (a, p), (b, q) in zip(current, initial)):
                    raise SystemExit("Счётчики сети сброшены. Запусти замер заново.")
                sent = sum(a[0] - b[0] for a, b in zip(current, initial))
                packets = sum(a[1] - b[1] for a, b in zip(current, initial))
                frames = sum(log.read().count(b"frame_id: ") for log in logs)
                speed = sent / elapsed
                output.write(f"{now - started:.3f}\t{speed:.2f}\t"
                             f"{packets / elapsed:.2f}\t{frames / elapsed:.2f}\n")
                total_bytes += sent
                peak = max(peak, speed)
                initial = current
                previous = now
                deadline += 1
                if deadline <= now:
                    deadline = now + 1

            duration = previous - started
            if duration > 0:
                output.write(f"\nAverage speed: {total_bytes / duration:.2f} B/s\n")
                output.write(f"Maximum speed: {peak:.2f} B/s\n")
            else:
                output.write("\nNo complete measurements.\n")


if __name__ == "__main__":
    stopped = Event()
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    main(stopped)
