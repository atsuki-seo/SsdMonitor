"""Disk discovery and measurement.

Everything reads from a configurable filesystem root so that tests can point
it at a fake /proc and /sys tree under tests/fixtures.
"""

import logging
import os
import re
from dataclasses import dataclass, field

from .model import DiskStatus

log = logging.getLogger(__name__)

ALLOWED_FSTYPES = frozenset(
    ("ext4", "btrfs", "xfs", "f2fs", "vfat", "exfat", "ntfs3", "ntfs", "zfs"))
# Block devices whose "rotational" flag says nothing about the backing storage.
_VIRTUAL_DISK_PREFIXES = ("loop", "ram", "zram", "nbd")
_OCTAL_ESCAPE = re.compile(r"\\([0-7]{3})")


@dataclass
class MountEntry:
    mount_id: int
    major: int
    minor: int
    root: str
    mount_point: str
    fstype: str
    source: str


@dataclass
class Volume:
    mount_point: str
    source: str
    fstype: str
    device: str | None
    disks: list = field(default_factory=list)
    is_ssd: bool | None = None
    model: str = ""
    dev_id: tuple = (0, 0)


def _unescape(text):
    return _OCTAL_ESCAPE.sub(lambda m: chr(int(m.group(1), 8)), text)


def parse_mountinfo(text):
    """Parse /proc/<pid>/mountinfo. Later entries win for the same mount point."""
    entries = []
    for line in text.splitlines():
        fields = line.split()
        try:
            sep = fields.index("-")
            major, minor = (int(x) for x in fields[2].split(":"))
            entries.append(MountEntry(
                mount_id=int(fields[0]), major=major, minor=minor,
                root=_unescape(fields[3]), mount_point=_unescape(fields[4]),
                fstype=fields[sep + 1], source=_unescape(fields[sep + 2])))
        except (ValueError, IndexError):
            log.debug("skipping malformed mountinfo line: %r", line)
    return entries


def read_mountinfo(root="/"):
    path = os.path.join(root, "proc/self/mountinfo")
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        return parse_mountinfo(f.read())


def mounted_points(entries):
    """Map mount point -> the topmost MountEntry mounted there."""
    result = {}
    for entry in entries:
        result[entry.mount_point] = entry
    return result


def _sys_block(root, name):
    return os.path.join(root, "sys/class/block", name)


def block_device_name(entry, root="/"):
    """Kernel block device name (e.g. nvme0n1p2, dm-0) behind a mount."""
    if entry.major != 0:
        path = os.path.join(root, "sys/dev/block", f"{entry.major}:{entry.minor}")
        if os.path.exists(path):
            return os.path.basename(os.path.realpath(path))
    if entry.source.startswith("/dev/"):
        real = os.path.realpath(os.path.join(root, entry.source.lstrip("/")))
        name = os.path.basename(real)
        if os.path.exists(_sys_block(root, name)):
            return name
    return None


def physical_disks(name, root="/", _depth=0):
    """Resolve partitions and device-mapper stacks down to whole disks."""
    if _depth > 16:
        return []
    base = _sys_block(root, name)
    slaves_dir = os.path.join(base, "slaves")
    try:
        slaves = sorted(os.listdir(slaves_dir))
    except OSError:
        slaves = []
    if slaves:
        disks = []
        for slave in slaves:
            for disk in physical_disks(slave, root, _depth + 1):
                if disk not in disks:
                    disks.append(disk)
        return disks
    if os.path.exists(os.path.join(base, "partition")):
        parent = os.path.basename(os.path.dirname(os.path.realpath(base)))
        return physical_disks(parent, root, _depth + 1)
    return [name]


def _read_sys(root, disk, *parts):
    try:
        with open(os.path.join(_sys_block(root, disk), *parts), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def is_solid_state(disks, root="/"):
    """True if every disk is non-rotational, False if any rotates, None if unknown."""
    if not disks:
        return None
    for disk in disks:
        if disk.startswith(_VIRTUAL_DISK_PREFIXES):
            return False
        value = _read_sys(root, disk, "queue", "rotational")
        if value is None:
            return None
        if value != "0":
            return False
    return True


def disk_model(disks, root="/"):
    models = []
    for disk in disks:
        model = _read_sys(root, disk, "device", "model")
        if model and model not in models:
            models.append(model)
    return ", ".join(models)


def describe(entry, root="/"):
    device = block_device_name(entry, root)
    disks = physical_disks(device, root) if device else []
    return Volume(
        mount_point=entry.mount_point, source=entry.source, fstype=entry.fstype,
        device=device, disks=disks, is_ssd=is_solid_state(disks, root),
        model=disk_model(disks, root), dev_id=(entry.major, entry.minor))


def discover(root="/", entries=None):
    """SSD-backed local volumes, one per filesystem (shortest mount point wins)."""
    if entries is None:
        entries = read_mountinfo(root)
    best = {}
    for entry in mounted_points(entries).values():
        if entry.fstype not in ALLOWED_FSTYPES:
            continue
        volume = describe(entry, root)
        if not volume.is_ssd:
            continue
        # btrfs subvolumes and bind mounts share the superblock device number.
        key = volume.dev_id if volume.dev_id != (0, 0) else (volume.source,)
        current = best.get(key)
        if current is None or (len(volume.mount_point), volume.mount_point) < (
                len(current.mount_point), current.mount_point):
            best[key] = volume
    return sorted(best.values(), key=lambda v: (len(v.mount_point), v.mount_point))


def measure(targets, root="/", entries=None, statvfs=os.statvfs):
    """Measure each target mount point. Never raises for a single bad target."""
    if entries is None:
        try:
            entries = read_mountinfo(root)
        except OSError as exc:
            log.warning("cannot read mountinfo: %s", exc)
            entries = []
    mounts = mounted_points(entries)
    results = []
    for target in targets:
        entry = mounts.get(target)
        if entry is None or entry.fstype not in ALLOWED_FSTYPES:
            # Not mounted (an unmounted directory would report its parent fs)
            # or a filesystem type that could block, such as NFS or FUSE.
            results.append(DiskStatus(mount=target, available=False))
            continue
        volume = describe(entry, root)
        status = DiskStatus(
            mount=target, device=volume.device or entry.source, fstype=entry.fstype,
            model=volume.model, is_ssd=volume.is_ssd, disks=volume.disks)
        try:
            st = statvfs(target)
        except OSError as exc:
            log.debug("statvfs(%s) failed: %s", target, exc)
            results.append(status)
            continue
        status.available = True
        status.free_bytes = st.f_bavail * st.f_frsize
        status.used_bytes = (st.f_blocks - st.f_bfree) * st.f_frsize
        status.total_bytes = st.f_blocks * st.f_frsize
        results.append(status)
    return results
