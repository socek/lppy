"""System readings from /proc, /sys and nvidia-smi, without extra dependencies."""

from asyncio import create_subprocess_exec
from asyncio import subprocess
from asyncio import wait_for
from collections import deque
from glob import glob
from os.path import basename
from os.path import exists
from shutil import which
from time import monotonic

HISTORY = 40
SAMPLE_TTL = 0.9  # keys of one metric share a sample taken at most this often


def read(path: str) -> str:
    with open(path) as file:
        return file.read().strip()


class Metric:
    """One reading; `sample` returns the value and `history` keeps the last ones for a chart."""

    unit = "%"
    maximum = 100.0
    label: str

    def __init__(self):
        self.history: deque[float] = deque(maxlen=HISTORY)
        self.value: float | None = None
        self._valid_until = 0.0

    async def read_value(self) -> float | None:
        raise NotImplementedError

    async def sample(self) -> float | None:
        if monotonic() < self._valid_until:
            return self.value
        self._valid_until = monotonic() + SAMPLE_TTL
        try:
            self.value = await self.read_value()
        except (OSError, ValueError) as error:
            print(f"[sysmon {self.label}: {error}]")
            self.value = None
        if self.value is not None:
            self.history.append(self.value)
        return self.value

    def format(self, value: float) -> str:
        return f"{value:.0f}{self.unit}"


class Cpu(Metric):
    label = "CPU"

    def __init__(self):
        super().__init__()
        self._last: tuple[int, int] | None = None

    async def read_value(self):
        fields = [int(part) for part in read("/proc/stat").splitlines()[0].split()[1:]]
        idle = fields[3] + fields[4]
        total = sum(fields[:8])
        last, self._last = self._last, (idle, total)
        if last is None or total == last[1]:
            return None
        return 100.0 * (1 - (idle - last[0]) / (total - last[1]))


class Memory(Metric):
    label = "RAM"

    async def read_value(self):
        info = {}
        for line in read("/proc/meminfo").splitlines():
            key, _, value = line.partition(":")
            info[key] = int(value.split()[0])
        return 100.0 * (1 - info["MemAvailable"] / info["MemTotal"])


class Load(Metric):
    label = "Load"
    unit = ""
    maximum = 8.0

    async def read_value(self):
        return float(read("/proc/loadavg").split()[0])

    def format(self, value: float) -> str:
        return f"{value:.2f}"


def temperature_sensors() -> dict[str, str]:
    """"chip/label" -> path of its temp*_input file."""
    sensors = {}
    for chip in sorted(glob("/sys/class/hwmon/hwmon*")):
        try:
            chip_name = read(f"{chip}/name")
        except OSError:
            continue
        for path in sorted(glob(f"{chip}/temp*_input")):
            label_path = path.replace("_input", "_label")
            label = read(label_path) if exists(label_path) else basename(path).replace("_input", "")
            name = f"{chip_name}/{label}"
            number = 2
            while name in sensors:  # several chips of one kind, such as two NVMe drives
                name = f"{chip_name}{number}/{label}"
                number += 1
            sensors[name] = path
    return sensors


class Temperature(Metric):
    label = "Temp"
    unit = "°"

    def __init__(self, sensor: str | None = None):
        super().__init__()
        self.sensor = sensor

    def path(self) -> str | None:
        sensors = temperature_sensors()
        if self.sensor:
            return sensors.get(self.sensor)
        preferred = [name for name in sensors if name.startswith(("coretemp/Package", "k10temp/Tctl", "zenpower/Tdie"))]
        return sensors[preferred[0]] if preferred else next(iter(sensors.values()), None)

    async def read_value(self):
        path = self.path()
        return int(read(path)) / 1000 if path else None


class Gpu(Metric):
    """GPU load: amdgpu's gpu_busy_percent, or nvidia-smi."""

    label = "GPU"

    async def read_value(self):
        for path in glob("/sys/class/drm/card*/device/gpu_busy_percent"):
            return float(read(path))
        if which("nvidia-smi") is None:
            return None
        proc = await create_subprocess_exec(
            "nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits",
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        try:
            output, _ = await wait_for(proc.communicate(), timeout=2)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return None
        return float(output.decode().splitlines()[0]) if proc.returncode == 0 else None


METRICS = {"cpu": Cpu, "memory": Memory, "temperature": Temperature, "gpu": Gpu, "load": Load}
_metrics: dict[tuple[str, str | None], Metric] = {}


def get_metric(name: str, sensor: str | None = None) -> Metric:
    """The shared metric object, so keys showing the same reading share samples and history."""
    key = (name, sensor if name == "temperature" else None)
    if key not in _metrics:
        cls = METRICS.get(name, Cpu)
        _metrics[key] = cls(sensor) if cls is Temperature else cls()
    return _metrics[key]
