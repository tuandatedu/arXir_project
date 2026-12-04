
"""
Benchmark chung cho M1: wall time, process-tree RSS,
disk usage và runtime theo từng phase.

Hỗ trợ:
- Notebook Colab và CLI.
- RAM và Disk time series.
- Peak và Average RAM.
- Peak Disk, Final Disk.
- Phase markers.
- Atomic JSON/CSV export.

Resume qua nhiều phiên Colab được quản lý
bởi notebook benchmark bên ngoài.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import subprocess
import sys
import threading
import time

from datetime import datetime, timezone
from pathlib import Path

import psutil


def normalize_dirs(dirs) -> list[str]:
    """
    Chuẩn hóa đường dẫn và loại bỏ thư mục
    con đã được bao phủ bởi thư mục cha.
    """

    paths = {
        Path(d).expanduser().resolve()
        for d in (dirs or [])
    }

    ordered = sorted(
        paths,
        key=lambda p: (len(p.parts), str(p))
    )

    selected = []

    for path in ordered:
        if any(
            parent == path or parent in path.parents
            for parent in selected
        ):
            continue

        selected.append(path)

    return [str(p) for p in selected]


def dir_bytes(path: str) -> int:
    """Tính tổng kích thước file trong thư mục."""

    total = 0

    for root, _dirs, files in os.walk(
        path,
        followlinks=False
    ):
        for filename in files:

            file_path = os.path.join(root, filename)

            try:
                if not os.path.islink(file_path):
                    total += os.path.getsize(file_path)
            except OSError:
                pass

    return total


def atomic_write_json(path, payload):
    """Ghi JSON qua file tạm."""

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    tmp = out.with_name(out.name + ".tmp")

    tmp.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    os.replace(tmp, out)


def atomic_write_csv(path, fieldnames, rows):
    """Ghi CSV qua file tạm."""

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    tmp = out.with_name(out.name + ".tmp")

    with tmp.open(
        "w",
        newline="",
        encoding="utf-8"
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=fieldnames
        )

        writer.writeheader()
        writer.writerows(rows)

    os.replace(tmp, out)


class Benchmark:

    def __init__(
        self,
        dirs=None,
        interval: float = 0.5,
        disk_interval: float = 5.0,
        root_pid: int | None = None,
        meta: dict | None = None
    ):

        if interval <= 0 or disk_interval <= 0:
            raise ValueError(
                "Sampling intervals must be positive"
            )

        self.dirs = normalize_dirs(dirs)

        self.interval = interval
        self.disk_interval = disk_interval

        self.root = psutil.Process(
            root_pid or os.getpid()
        )

        self.meta = dict(meta or {})

        self.marks: list[tuple[str, float]] = []
        self.series: list[dict] = []
        self.disk_series: list[dict] = []

        self._stop = threading.Event()
        self._threads = []

        self._running = False
        self.result: dict | None = None

    # ---------------- SAMPLING ----------------

    def _tree_rss(self) -> int:

        total = 0

        try:
            processes = [
                self.root,
                *self.root.children(recursive=True)
            ]

        except psutil.Error:
            return 0

        for process in processes:
            try:
                total += process.memory_info().rss

            except psutil.Error:
                pass

        return total

    def _sample_ram(self):

        self.series.append({
            "t": time.perf_counter() - self._t0,
            "tree_rss_bytes": self._tree_rss(),
            "system_used_bytes":
                psutil.virtual_memory().used,
        })

    def _sample_disk(self):

        per_dir = {
            directory: dir_bytes(directory)
            for directory in self.dirs
        }

        sample = {
            "t": time.perf_counter() - self._t0,
            "total_bytes": sum(per_dir.values()),
            "per_dir": per_dir,
        }

        self.disk_series.append(sample)

        return sample

    def _sampling_loop(self, callback, interval):

        next_sample = time.perf_counter()

        while not self._stop.is_set():

            callback()

            next_sample += interval

            now = time.perf_counter()

            if next_sample < now:
                next_sample = now + interval

            self._stop.wait(
                max(0.0, next_sample - now)
            )

    def _ram_loop(self):

        self._sampling_loop(
            self._sample_ram,
            self.interval
        )

    def _disk_loop(self):

        self._sampling_loop(
            self._sample_disk,
            self.disk_interval
        )

    # ---------------- CONTROL ----------------

    def mark(self, name: str):

        if not self._running:
            raise RuntimeError(
                "Benchmark has not started"
            )

        self.marks.append((
            name,
            time.perf_counter() - self._t0
        ))

    def start(self):

        if self._running:
            raise RuntimeError(
                "Benchmark is already running"
            )

        self._stop.clear()

        self.series.clear()
        self.disk_series.clear()
        self.marks.clear()

        self.result = None

        self._disk_start = {
            directory: dir_bytes(directory)
            for directory in self.dirs
        }

        self._start_utc = datetime.now(
            timezone.utc
        ).isoformat()

        self._t0 = time.perf_counter()
        self._running = True

        self._threads = [
            threading.Thread(
                target=self._ram_loop,
                daemon=True
            )
        ]

        if self.dirs:

            self._threads.append(
                threading.Thread(
                    target=self._disk_loop,
                    daemon=True
                )
            )

        for thread in self._threads:
            thread.start()

        return self

    def stop(self) -> dict:

        if not self._running:

            if self.result is not None:
                return self.result

            raise RuntimeError(
                "Benchmark has not started"
            )

        wall = time.perf_counter() - self._t0

        self._stop.set()

        for thread in self._threads:
            thread.join()

        self._running = False

        end_per = {
            directory: dir_bytes(directory)
            for directory in self.dirs
        }

        if self.dirs:

            self.disk_series.insert(0, {
                "t": 0.0,
                "total_bytes":
                    sum(self._disk_start.values()),
                "per_dir": self._disk_start,
            })

            self.disk_series.append({
                "t": wall,
                "total_bytes": sum(end_per.values()),
                "per_dir": end_per,
            })

            self.disk_series.sort(
                key=lambda sample: sample["t"]
            )

        rss = [
            sample["tree_rss_bytes"]
            for sample in self.series
        ]

        system_used = [
            sample["system_used_bytes"]
            for sample in self.series
        ]

        disk_totals = [
            sample["total_bytes"]
            for sample in self.disk_series
        ]

        phases = {}
        previous = 0.0

        for name, timestamp in self.marks:

            phases[name] = {
                "at_seconds": round(timestamp, 3),
                "since_previous_seconds": round(
                    timestamp - previous,
                    3
                ),
            }

            previous = timestamp

        self.result = {

            "started_utc": self._start_utc,

            "finished_utc": datetime.now(
                timezone.utc
            ).isoformat(),

            "wall_seconds": round(wall, 3),

            "phases": phases,

            "ram": {

                "scope": (
                    "Sum of RSS of the root process "
                    "and its descendants"
                ),

                "root_pid": self.root.pid,

                "interval_seconds": self.interval,

                "samples": len(rss),

                "peak_tree_rss_bytes": (
                    max(rss) if rss else None
                ),

                "average_tree_rss_bytes": (
                    round(sum(rss) / len(rss))
                    if rss else None
                ),

                "peak_system_used_bytes": (
                    max(system_used)
                    if system_used else None
                ),

                "average_system_used_bytes": (
                    round(
                        sum(system_used)
                        / len(system_used)
                    )
                    if system_used else None
                ),

                "note": (
                    "RSS may count shared memory "
                    "more than once. Average is "
                    "the arithmetic mean of samples."
                ),
            },

            "disk": {

                "dirs": self.dirs,

                "interval_seconds":
                    self.disk_interval,

                "samples": len(self.disk_series),

                "start_bytes":
                    sum(self._disk_start.values()),

                "final_bytes":
                    sum(end_per.values()),

                "peak_total_bytes_sampled": (
                    max(disk_totals)
                    if disk_totals else 0
                ),

                "final_per_dir_bytes": end_per,

                "note": (
                    "Peak is the maximum sampled "
                    "directory size, not whole-disk "
                    "usage. Short peaks may be missed."
                ),
            },

            "environment": {

                "python": sys.version.split()[0],

                "platform": platform.platform(),

                "cpu_count": psutil.cpu_count(),

                "total_ram_bytes":
                    psutil.virtual_memory().total,
            },

            "meta": self.meta,
        }

        return self.result

    # ---------------- EXPORT ----------------

    def save(
        self,
        json_path: str,
        series_csv: str | None = None,
        disk_csv: str | None = None
    ):

        if self.result is None:
            raise RuntimeError(
                "Call stop() before save()"
            )

        atomic_write_json(
            json_path,
            self.result
        )

        if series_csv:

            atomic_write_csv(
                series_csv,
                [
                    "t",
                    "tree_rss_bytes",
                    "system_used_bytes"
                ],
                self.series
            )

            # Giữ tương thích với notebook cũ:
            # tự tạo đường dẫn Disk CSV.
            if disk_csv is None:

                path = Path(series_csv)

                disk_csv = str(
                    path.with_name(
                        path.stem + "_disk.csv"
                    )
                )

        if disk_csv:

            rows = []

            for sample in self.disk_series:

                rows.append({
                    "t": sample["t"],
                    "total_bytes":
                        sample["total_bytes"],
                    **sample["per_dir"],
                })

            atomic_write_csv(
                disk_csv,
                [
                    "t",
                    "total_bytes",
                    *self.dirs
                ],
                rows
            )

    # ---------------- CONTEXT MANAGER ----------------

    def __enter__(self):

        return self.start()

    def __exit__(self, exc_type, exc_value, traceback):

        self.stop()

        if exc_type is not None:

            self.result["exception"] = {
                "type": exc_type.__name__,
                "message": str(exc_value),
            }

        return False


def main() -> int:

    parser = argparse.ArgumentParser(
        description=(
            "Benchmark wall time, RAM and disk "
            "usage for a command"
        )
    )

    parser.add_argument(
        "--dirs",
        nargs="*",
        default=[]
    )

    parser.add_argument(
        "--interval",
        type=float,
        default=0.5
    )

    parser.add_argument(
        "--disk-interval",
        type=float,
        default=5.0
    )

    parser.add_argument(
        "--out",
        default="bench.json"
    )

    parser.add_argument(
        "--series",
        default=None
    )

    parser.add_argument(
        "--disk-series",
        default=None
    )

    parser.add_argument(
        "--meta",
        nargs="*",
        default=[],
        help="key=value"
    )

    parser.add_argument(
        "cmd",
        nargs=argparse.REMAINDER
    )

    args = parser.parse_args()

    cmd = (
        args.cmd[1:]
        if args.cmd and args.cmd[0] == "--"
        else args.cmd
    )

    if not cmd:
        parser.error(
            "Missing command after --"
        )

    try:
        meta = dict(
            item.split("=", 1)
            for item in args.meta
        )

    except ValueError:
        parser.error(
            "--meta requires key=value"
        )

    meta["measurement_mode"] = "cli_wrapper"

    # Khởi động bộ đo trước subprocess để
    # ghi nhận cả thời gian khởi tạo command.
    bm = Benchmark(
        dirs=args.dirs,
        interval=args.interval,
        disk_interval=args.disk_interval,
        root_pid=os.getpid(),
        meta=meta
    )

    code = 1

    with bm:

        bm.mark("command_start")

        try:

            process = subprocess.Popen(cmd)
            code = process.wait()

        except KeyboardInterrupt:

            code = 130

            if "process" in locals():

                if process.poll() is None:
                    process.terminate()

                    try:
                        process.wait(timeout=10)

                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()

        except OSError as exc:

            bm.meta["command_error"] = str(exc)
            code = 127

        finally:

            bm.mark("command_done")

    result = bm.result

    result["exit_code"] = code
    result["command"] = cmd

    bm.save(
        args.out,
        args.series,
        args.disk_series
    )

    print(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2
        )
    )

    return code


if __name__ == "__main__":
    sys.exit(main())
