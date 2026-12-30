"""Rules of the platform: validation, allowed states and the managed folder.

They are the same for every hypervisor. A driver (virtualbox.py or vmware.py)
runs the actual commands.
"""

import os
import re
import shutil
import threading
from pathlib import Path

from common import GUEST_OS, VMError

NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,38}[A-Za-z0-9]")
RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {
    f"{device}{n}" for device in ("com", "lpt") for n in range(1, 10)
}
MIN_CPU, MIN_RAM_MB, MIN_DISK_GB = 1, 1024, 10


def check_ubuntu_iso(path):
    """Return a problem description, or None when it is an Ubuntu 22.04 image."""
    if not path:
        return "ISO_PATH is not set in the .env file."
    try:
        with open(path, "rb") as handle:
            handle.seek(16 * 2048 + 40)  # ISO 9660 volume label
            label = handle.read(32).decode("ascii", "ignore").strip()
    except OSError:
        return f"The Ubuntu ISO was not found: {path}"
    if not label.startswith("Ubuntu") or "22.04" not in label:
        return f"The ISO is not Ubuntu 22.04 (its label is '{label}')."
    return None


class VMManager:
    def __init__(self, driver, vm_dir, iso="", template="", host_ram_mb=8192):
        self.driver = driver
        self.root = Path(vm_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.iso = iso
        self.template = template
        self.host_ram_mb = host_ram_mb
        self._lock = threading.Lock()   # one change at a time
        self._creating = {}

    # ---- information ----

    def info(self):
        free_gb = shutil.disk_usage(self.root).free // 1024 ** 3
        template_gb, template_problem = self._template()
        return {
            "hypervisor": self.driver.name,
            "simulation": self.driver.simulated,
            "guest_os": GUEST_OS,
            "limits": {
                "cpu": {"min": MIN_CPU, "max": min(os.cpu_count() or 1, 32)},
                "ram_mb": {"min": MIN_RAM_MB,
                           "max": max(MIN_RAM_MB, int(self.host_ram_mb * .75) // 4 * 4)},
                "disk_gb": {"min": MIN_DISK_GB, "max": max(MIN_DISK_GB, min(free_gb, 500))},
            },
            "sources": {
                "iso": {"problem": check_ubuntu_iso(self.iso),
                        "automatic": self.driver.automatic_install},
                "template": {"problem": template_problem, "disk_gb": template_gb},
            },
        }

    def list(self):
        creating = dict(self._creating)
        paths = [path for path in self._paths() if path.stem.lower() not in creating]
        vms = list(creating.values()) + self.driver.describe(paths)
        return sorted(vms, key=lambda vm: vm["name"].lower())

    def get(self, name):
        path = self._find(name)
        vms = self.driver.describe([path])
        if not vms:
            raise VMError(f"'{name}' is not registered in {self.driver.name}.", 404)
        return vms[0]

    # ---- changes ----

    def create(self, name, cpu, ram_mb, disk_gb, source):
        self._check_name(name)
        self._check_resources(cpu, ram_mb, disk_gb)
        if source not in ("iso", "template"):
            raise VMError("Choose 'iso' or 'template' as the installation source.")
        template_gb = 0
        if source == "iso":
            problem = check_ubuntu_iso(self.iso)
        else:
            template_gb, problem = self._template()
        if problem:
            raise VMError(problem, 409)
        if disk_gb < (template_gb or 0):
            raise VMError(f"The disk must be at least {template_gb:g} GB, "
                          "the size of the template disk.")
        with self._lock:
            folder = self.root / name
            if folder.exists():
                raise VMError(f"A VM named '{name}' already exists.", 409)
            path = folder / (name + self.driver.extension)
            self._creating[name.lower()] = {
                "name": name, "os": GUEST_OS, "cpu": cpu, "ram_mb": ram_mb,
                "disk_gb": disk_gb, "status": "creating"}
            try:
                if source == "iso":
                    self.driver.create(path, name, cpu, ram_mb, disk_gb, self.iso)
                else:
                    self.driver.clone(self.template, path, name, cpu, ram_mb)
                    if disk_gb > (template_gb or 0):
                        self.driver.grow_disk(path, disk_gb)
            except BaseException:
                # The folder did not exist before, so everything in it is ours.
                self.driver.discard(path)
                shutil.rmtree(folder, ignore_errors=True)
                raise
            finally:
                del self._creating[name.lower()]
            return self.get(name)

    def update(self, name, cpu, ram_mb, disk_gb):
        with self._lock:
            vm = self.get(name)
            if vm["status"] != "stopped":
                raise VMError("CPU, memory and disk can only be changed while the VM is "
                              f"powered off. '{name}' is {vm['status']}.", 409)
            # An unchanged disk stays valid even when the host is low on space.
            growing = disk_gb != vm["disk_gb"]
            self._check_resources(cpu, ram_mb, disk_gb if growing else None)
            path = self._find(name)
            if growing:
                if vm["disk_gb"] is None:
                    raise VMError("The size of this disk could not be read.", 409)
                if disk_gb < vm["disk_gb"]:
                    raise VMError("A virtual disk can grow but not shrink. "
                                  f"The current size is {vm['disk_gb']:g} GB.")
                if self.driver.has_snapshots(path):
                    raise VMError("Delete the snapshots of this VM before growing "
                                  "its disk.", 409)
                self.driver.grow_disk(path, disk_gb)
            self.driver.set_resources(path, cpu, ram_mb)
            return self.get(name)

    def power(self, name, action):
        allowed = {
            "start": ("stopped", "suspended"),
            "shutdown": ("running",),
            "reboot": ("running",),
            "poweroff": ("running",),
            "suspend": ("running",),
        }
        if action not in allowed:
            raise VMError(f"Unknown power action '{action}'.", 404)
        with self._lock:
            status = self.get(name)["status"]
            if status not in allowed[action]:
                raise VMError(f"Cannot {action} '{name}' because it is {status}.", 409)
            getattr(self.driver, action)(self._find(name))
            return self.get(name)

    def delete(self, name, confirm):
        with self._lock:
            vm = self.get(name)
            if confirm != vm["name"]:
                raise VMError("Type the exact VM name to confirm the deletion.")
            if vm["status"] == "running":
                raise VMError(f"Shut down '{name}' before deleting it.", 409)
            path = self._find(name)
            self.driver.delete(path)
            # The hypervisor can leave log files behind.
            shutil.rmtree(path.parent, ignore_errors=True)

    # ---- helpers ----

    def _paths(self):
        """Every VM is stored as <VM_DIR>/<name>/<name>.vbox (or .vmx)."""
        for folder in self.root.iterdir():
            path = folder / (folder.name + self.driver.extension)
            if path.is_file():
                yield path

    def _find(self, name):
        """Only VMs directly inside the managed folder can be reached."""
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise VMError("Invalid VM name.")
        if name.lower() in self._creating and not self._lock.locked():
            raise VMError(f"'{name}' is still being created.", 409)
        for path in self._paths():
            if path.stem.lower() == name.lower():
                return path
        raise VMError(f"There is no VM named '{name}'.", 404)

    def _check_name(self, name):
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise VMError("The name must have 3 to 40 characters: letters, digits and "
                          "hyphens, starting with a letter and not ending with a hyphen.")
        if name.lower() in RESERVED_NAMES:
            raise VMError(f"'{name}' is a reserved name in Windows.")

    def _check_resources(self, cpu, ram_mb, disk_gb):
        limits = self.info()["limits"]
        for label, value, limit, unit in (
            ("CPU", cpu, limits["cpu"], "cores"),
            ("Memory", ram_mb, limits["ram_mb"], "MB"),
            ("Disk", disk_gb, limits["disk_gb"], "GB"),
        ):
            if label == "Disk" and value is None:
                continue
            if type(value) is not int:
                raise VMError(f"{label} must be a whole number.")
            if not limit["min"] <= value <= limit["max"]:
                raise VMError(f"{label} must be between {limit['min']} and "
                              f"{limit['max']} {unit}.")
        if ram_mb % 4:
            raise VMError("Memory must be a multiple of 4 MB.")

    def _template(self):
        """Return the disk size of the template and what is wrong with it, if anything."""
        if not self.template:
            return None, "TEMPLATE_VM is not set in the .env file."
        try:
            return self.driver.template_disk_gb(self.template), None
        except VMError as error:
            return None, str(error)
