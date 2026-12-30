"""VMware management layer.

`VMwareTools`     runs the official VMware Workstation command line tools.
`SimulatedTools`  imitates the same commands with small placeholder files, so the
                  platform can be tested on a PC without VMware. It never runs a VM.
`VMManager`       holds the rules (validation, allowed states, folders) and is
                  identical for both.
"""

import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

GUEST_OS = "Ubuntu 22.04 LTS"
SECTORS_PER_GB = 2 * 1024 * 1024
NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,38}[A-Za-z0-9]")
RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {
    f"{device}{n}" for device in ("com", "lpt") for n in range(1, 10)
}
MIN_CPU, MIN_RAM_MB, MIN_DISK_GB = 1, 1024, 10


class VMError(Exception):
    """An error with a message that can be shown to the user."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------
# .vmx and .vmdk files
# --------------------------------------------------------------------------

def _vmx_encoding(raw):
    match = re.search(rb'^\s*\.encoding\s*=\s*"([^"]+)"', raw, re.M | re.I)
    name = match.group(1).decode("ascii", "ignore") if match else "utf-8"
    try:
        "".encode(name)
        return name
    except LookupError:
        return "utf-8"


def read_vmx(path):
    raw = Path(path).read_bytes()
    text = raw.decode(_vmx_encoding(raw), errors="replace")
    return {
        key.lower(): value
        for key, value in re.findall(r'^\s*([^#\s=]+)\s*=\s*"(.*)"\s*$', text, re.M)
    }


def update_vmx(path, changes):
    """Change some keys and leave every other line as VMware wrote it."""
    path = Path(path)
    raw = path.read_bytes()
    encoding = _vmx_encoding(raw)
    pending = {key.lower(): (key, value) for key, value in changes.items()}
    lines = []
    for line in raw.decode(encoding, errors="surrogateescape").splitlines():
        key = line.split("=", 1)[0].strip().lower()
        if key in pending:
            original, value = pending.pop(key)
            line = f'{original} = "{value}"'
        lines.append(line)
    lines += [f'{key} = "{value}"' for key, value in pending.values()]
    temporary = path.with_suffix(".vmx.tmp")
    temporary.write_bytes(
        ("\n".join(lines) + "\n").encode(encoding, errors="surrogateescape")
    )
    os.replace(temporary, path)


def disk_size_gb(vmdk):
    """Read the virtual size from the VMDK descriptor (text or embedded)."""
    try:
        with open(vmdk, "rb") as handle:
            head = handle.read(128 * 1024)
    except OSError:
        return None
    sectors = sum(int(n) for n in re.findall(rb"^RW (\d+) [A-Z]", head, re.M))
    return round(sectors / SECTORS_PER_GB, 1) if sectors else None


def main_disk(vmx_path, config):
    for key in sorted(config):
        if re.fullmatch(r"(scsi|sata|nvme|ide)\d+:\d+\.filename", key):
            if config[key].lower().endswith(".vmdk"):
                return Path(vmx_path).parent / config[key]
    return None


def new_vmx(name, cpu, ram_mb, iso):
    settings = {
        ".encoding": "UTF-8",
        "config.version": "8",
        "virtualHW.version": "19",
        "displayName": name,
        "guestOS": "ubuntu-64",
        "firmware": "bios",
        "numvcpus": cpu,
        "cpuid.coresPerSocket": cpu,
        "memsize": ram_mb,
        "pciBridge0.present": "TRUE",
        "pciBridge4.present": "TRUE",
        "pciBridge4.virtualDev": "pcieRootPort",
        "pciBridge4.functions": "8",
        "vmci0.present": "TRUE",
        "scsi0.present": "TRUE",
        "scsi0.virtualDev": "lsilogic",
        "scsi0:0.present": "TRUE",
        "scsi0:0.fileName": f"{name}.vmdk",
        "sata0.present": "TRUE",
        "sata0:1.present": "TRUE",
        "sata0:1.deviceType": "cdrom-image",
        "sata0:1.fileName": iso,
        "sata0:1.startConnected": "TRUE",
        "ethernet0.present": "TRUE",
        "ethernet0.connectionType": "nat",
        "ethernet0.virtualDev": "e1000",
        "ethernet0.addressType": "generated",
        "usb.present": "TRUE",
        "ehci.present": "TRUE",
        "floppy0.present": "FALSE",
        "guestinfo.vmplatform.os": GUEST_OS,
    }
    return "".join(f'{key} = "{value}"\n' for key, value in settings.items())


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


# --------------------------------------------------------------------------
# Command layers
# --------------------------------------------------------------------------

def find_vmware_dir(configured=""):
    candidates = [configured] if configured else [
        r"C:\Program Files (x86)\VMware\VMware Workstation",
        r"C:\Program Files\VMware\VMware Workstation",
    ]
    for folder in candidates:
        if (Path(folder) / "vmrun.exe").is_file():
            return Path(folder)
    return None


class VMwareTools:
    mode = "vmware"

    def __init__(self, folder, start_mode="gui"):
        self.vmrun = str(Path(folder) / "vmrun.exe")
        self.diskmanager = str(Path(folder) / "vmware-vdiskmanager.exe")
        self.start_mode = start_mode

    def _run(self, command, timeout):
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, errors="replace",
                stdin=subprocess.DEVNULL, timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise VMError("VMware did not answer in time. Check the VM in "
                          "VMware Workstation.", 504) from None
        except OSError as error:
            raise VMError(f"Could not run the VMware tool: {error}", 500) from None
        output = (result.stdout + result.stderr).strip()
        if result.returncode != 0:
            if "tools are not running" in output.lower():
                raise VMError(
                    "VMware Tools is not running in this VM, so Ubuntu cannot be "
                    "asked to shut down or reboot. Wait until Ubuntu has started, "
                    "install open-vm-tools, or use Power off.", 409)
            raise VMError(f"VMware error: {output or result.returncode}", 502)
        return output

    def _vmrun(self, *args, timeout=120):
        return self._run([self.vmrun, "-T", "ws", *map(str, args)], timeout)

    def running(self):
        lines = self._vmrun("list", timeout=30).splitlines()
        return [line.strip() for line in lines if line.strip().lower().endswith(".vmx")]

    def start(self, vmx):
        self._vmrun("start", vmx, self.start_mode)

    def stop(self, vmx, soft):
        self._vmrun("stop", vmx, "soft" if soft else "hard")

    def reboot(self, vmx):
        self._vmrun("reset", vmx, "soft")

    def suspend(self, vmx):
        self._vmrun("suspend", vmx, "hard")

    def delete(self, vmx):
        self._vmrun("deleteVM", vmx)

    def clone(self, template, vmx, name):
        self._vmrun("clone", template, vmx, "full", f"-cloneName={name}", timeout=1800)

    def create_disk(self, vmdk, size_gb):
        self._run([self.diskmanager, "-c", "-s", f"{size_gb}GB",
                   "-a", "lsilogic", "-t", "0", str(vmdk)], 300)

    def grow_disk(self, vmdk, size_gb):
        self._run([self.diskmanager, "-x", f"{size_gb}GB", str(vmdk)], 1800)


class SimulatedTools:
    mode = "simulation"

    def __init__(self):
        self._running = set()

    def running(self):
        return list(self._running)

    def start(self, vmx):
        self._running.add(str(vmx))
        self._state_file(vmx).unlink(missing_ok=True)

    def stop(self, vmx, soft):
        self._running.discard(str(vmx))

    def reboot(self, vmx):
        pass

    def suspend(self, vmx):
        self._running.discard(str(vmx))
        self._state_file(vmx).write_text("simulated")

    def delete(self, vmx):
        shutil.rmtree(Path(vmx).parent)

    def clone(self, template, vmx, name):
        source = main_disk(template, read_vmx(template))
        Path(vmx).parent.mkdir(parents=True)
        Path(vmx).write_text(new_vmx(name, 1, 1024, ""), encoding="utf-8")
        self.create_disk(Path(vmx).with_suffix(".vmdk"), disk_size_gb(source))

    def create_disk(self, vmdk, size_gb):
        sectors = int(size_gb * SECTORS_PER_GB)
        Path(vmdk).write_text(
            f'# Disk DescriptorFile (simulated)\nRW {sectors} SPARSE "simulated"\n')

    grow_disk = create_disk

    @staticmethod
    def _state_file(vmx):
        return Path(vmx).with_suffix(".vmss")


# --------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------

class VMManager:
    def __init__(self, tools, vm_dir, iso="", template="", host_ram_mb=8192):
        self.tools = tools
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
        template_gb = None
        template_problem = self._template_problem()
        if not template_problem:
            template_gb = self._disk_gb(self.template)
        return {
            "mode": self.tools.mode,
            "guest_os": GUEST_OS,
            "limits": {
                "cpu": {"min": MIN_CPU, "max": min(os.cpu_count() or 1, 32)},
                "ram_mb": {"min": MIN_RAM_MB,
                           "max": max(MIN_RAM_MB, int(self.host_ram_mb * .75) // 4 * 4)},
                "disk_gb": {"min": MIN_DISK_GB, "max": max(MIN_DISK_GB, min(free_gb, 500))},
            },
            "sources": {
                "iso": {"problem": self._iso_problem()},
                "template": {"problem": template_problem, "disk_gb": template_gb},
            },
        }

    def list(self):
        running = {self._key(path) for path in self.tools.running()}
        creating = dict(self._creating)
        vms = [vm for name, vm in creating.items()]
        for folder in sorted(self.root.iterdir(), key=lambda p: p.name.lower()):
            vmx = folder / f"{folder.name}.vmx"
            if folder.name.lower() in creating or not vmx.is_file():
                continue
            try:
                vms.append(self._describe(vmx, running))
            except OSError:
                continue  # removed while the list was being read
        return sorted(vms, key=lambda vm: vm["name"].lower())

    def get(self, name):
        vmx = self._find(name)
        return self._describe(vmx, {self._key(p) for p in self.tools.running()})

    def _describe(self, vmx, running):
        config = read_vmx(vmx)
        if self._key(vmx) in running:
            status = "running"
        elif config.get("checkpoint.vmstate") or any(vmx.parent.glob("*.vmss")):
            status = "suspended"
        else:
            status = "stopped"
        return {
            "name": vmx.stem,
            "os": config.get("guestinfo.vmplatform.os") or config.get("guestos", "Unknown"),
            "cpu": int(config.get("numvcpus", 1)),
            "ram_mb": int(config.get("memsize", 0)),
            "disk_gb": self._disk_gb(vmx, config),
            "status": status,
        }

    # ---- changes ----

    def create(self, name, cpu, ram_mb, disk_gb, source):
        self._check_name(name)
        self._check_resources(cpu, ram_mb, disk_gb)
        if source not in ("iso", "template"):
            raise VMError("Choose 'iso' or 'template' as the installation source.")
        problem = self._iso_problem() if source == "iso" else self._template_problem()
        if problem:
            raise VMError(problem, 409)
        with self._lock:
            folder = self.root / name
            if folder.exists():
                raise VMError(f"A VM named '{name}' already exists.", 409)
            vmx = folder / f"{name}.vmx"
            self._creating[name.lower()] = {
                "name": name, "os": GUEST_OS, "cpu": cpu, "ram_mb": ram_mb,
                "disk_gb": disk_gb, "status": "creating"}
            try:
                if source == "iso":
                    folder.mkdir()
                    self.tools.create_disk(folder / f"{name}.vmdk", disk_gb)
                    vmx.write_text(new_vmx(name, cpu, ram_mb, self.iso), encoding="utf-8")
                else:
                    self._clone(vmx, name, cpu, ram_mb, disk_gb)
            except BaseException:
                # The folder did not exist before, so everything in it is ours.
                shutil.rmtree(folder, ignore_errors=True)
                raise
            finally:
                del self._creating[name.lower()]
            return self.get(name)

    def _clone(self, vmx, name, cpu, ram_mb, disk_gb):
        template_gb = self._disk_gb(self.template) or 0
        if disk_gb < template_gb:
            raise VMError(f"The disk must be at least {template_gb:g} GB, "
                          "the size of the template disk.")
        if self._key(self.template) in {self._key(p) for p in self.tools.running()}:
            raise VMError("Shut down the template VM before cloning it.", 409)
        self.tools.clone(self.template, vmx, name)
        if disk_gb > template_gb:
            self.tools.grow_disk(main_disk(vmx, read_vmx(vmx)), disk_gb)
        update_vmx(vmx, {
            "displayName": name, "numvcpus": cpu, "cpuid.coresPerSocket": cpu,
            "memsize": ram_mb, "guestinfo.vmplatform.os": GUEST_OS})

    def update(self, name, cpu, ram_mb, disk_gb):
        with self._lock:
            vm = self.get(name)
            if vm["status"] != "stopped":
                raise VMError("CPU, memory and disk can only be changed while the VM is "
                              f"powered off. '{name}' is {vm['status']}.", 409)
            # An unchanged disk stays valid even when the host is low on space.
            growing = disk_gb != vm["disk_gb"]
            self._check_resources(cpu, ram_mb, disk_gb if growing else None)
            vmx = self._find(name)
            if growing:
                if vm["disk_gb"] is None:
                    raise VMError("The size of this disk could not be read.", 409)
                if disk_gb < vm["disk_gb"]:
                    raise VMError("A virtual disk can grow but not shrink. "
                                  f"The current size is {vm['disk_gb']:g} GB.")
                if any(vmx.parent.glob("*.vmsn")):
                    raise VMError("Delete the snapshots of this VM before growing "
                                  "its disk.", 409)
                self.tools.grow_disk(main_disk(vmx, read_vmx(vmx)), disk_gb)
            update_vmx(vmx, {"numvcpus": cpu, "cpuid.coresPerSocket": cpu,
                             "memsize": ram_mb})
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
            vmx = self._find(name)
            if action == "start":
                self.tools.start(vmx)
            elif action == "reboot":
                self.tools.reboot(vmx)
            elif action == "suspend":
                self.tools.suspend(vmx)
            else:
                self.tools.stop(vmx, soft=action == "shutdown")
            return self.get(name)

    def delete(self, name, confirm):
        with self._lock:
            vm = self.get(name)
            if confirm != vm["name"]:
                raise VMError("Type the exact VM name to confirm the deletion.")
            if vm["status"] == "running":
                raise VMError(f"Shut down '{name}' before deleting it.", 409)
            vmx = self._find(name)
            self.tools.delete(vmx)
            # VMware can leave log files behind.
            shutil.rmtree(vmx.parent, ignore_errors=True)

    # ---- helpers ----

    @staticmethod
    def _key(path):
        return os.path.normcase(os.path.realpath(path))

    def _find(self, name):
        """Only VMs directly inside the managed folder can be reached."""
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise VMError("Invalid VM name.")
        if name.lower() in self._creating and not self._lock.locked():
            raise VMError(f"'{name}' is still being created.", 409)
        for folder in self.root.iterdir():
            vmx = folder / f"{folder.name}.vmx"
            if folder.name.lower() == name.lower() and vmx.is_file():
                return vmx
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

    def _iso_problem(self):
        return check_ubuntu_iso(self.iso)

    def _template_problem(self):
        if not self.template:
            return "TEMPLATE_VMX is not set in the .env file."
        try:
            config = read_vmx(self.template)
        except OSError:
            return f"The template was not found: {self.template}"
        if not config.get("guestos", "").lower().startswith("ubuntu"):
            return "The template is not an Ubuntu VM."
        return None

    @staticmethod
    def _disk_gb(vmx, config=None):
        disk = main_disk(vmx, config or read_vmx(vmx))
        size = disk_size_gb(disk) if disk else None
        return int(size) if size is not None and size == int(size) else size
