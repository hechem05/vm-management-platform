"""VMware Workstation driver, based on the official vmrun and vmware-vdiskmanager.

`SimulatedVMware` imitates these commands with small placeholder files, so the
platform can be tested without a hypervisor. It never runs a VM.
"""

import os
import re
import shutil
from pathlib import Path

from common import GUEST_OS, VMError, run_tool

SECTORS_PER_GB = 2 * 1024 * 1024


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


# --------------------------------------------------------------------------
# Drivers
# --------------------------------------------------------------------------

def find_vmware_dir(folder=""):
    candidates = [folder] if folder else [
        r"C:\Program Files (x86)\VMware\VMware Workstation",
        r"C:\Program Files\VMware\VMware Workstation",
    ]
    for candidate in candidates:
        if (Path(candidate) / "vmrun.exe").is_file():
            return Path(candidate)
    return None


def same_path(path):
    return os.path.normcase(os.path.realpath(path))


class VMware:
    name = "VMware Workstation"
    simulated = False
    extension = ".vmx"
    automatic_install = False

    def __init__(self, folder, start_mode="gui"):
        self.vmrun_exe = str(Path(folder) / "vmrun.exe")
        self.diskmanager_exe = str(Path(folder) / "vmware-vdiskmanager.exe")
        self.start_mode = start_mode

    # ---- commands ----

    def _run(self, command, timeout):
        code, output = run_tool(command, timeout)
        if code == 0:
            return output
        if "tools are not running" in output.lower():
            raise VMError(
                "VMware Tools is not running in this VM, so Ubuntu cannot be asked to "
                "shut down or reboot. Wait until Ubuntu has started, install "
                "open-vm-tools, or use Power off.", 409)
        raise VMError(f"VMware error: {output or code}", 502)

    def vmrun(self, *args, timeout=120):
        return self._run([self.vmrun_exe, "-T", "ws", *map(str, args)], timeout)

    def create_disk(self, disk, size_gb):
        self._run([self.diskmanager_exe, "-c", "-s", f"{size_gb}GB",
                   "-a", "lsilogic", "-t", "0", str(disk)], 300)

    def expand_disk(self, disk, size_gb):
        self._run([self.diskmanager_exe, "-x", f"{size_gb}GB", str(disk)], 1800)

    def running(self):
        lines = self.vmrun("list", timeout=30).splitlines()
        return [line.strip() for line in lines if line.strip().lower().endswith(".vmx")]

    # ---- information ----

    @staticmethod
    def _disk_gb(vmx, config):
        disk = main_disk(vmx, config)
        size = disk_size_gb(disk) if disk else None
        return int(size) if size is not None and size == int(size) else size

    def describe(self, paths):
        running = {same_path(path) for path in self.running()}
        vms = []
        for path in paths:
            try:
                config = read_vmx(path)
            except OSError:
                continue  # removed while the list was being read
            if same_path(path) in running:
                status = "running"
            elif config.get("checkpoint.vmstate") or any(path.parent.glob("*.vmss")):
                status = "suspended"
            else:
                status = "stopped"
            vms.append({
                "name": path.stem,
                "os": config.get("guestinfo.vmplatform.os") or config.get("guestos", "Unknown"),
                "cpu": int(config.get("numvcpus", 1)),
                "ram_mb": int(config.get("memsize", 0)),
                "disk_gb": self._disk_gb(path, config),
                "status": status,
            })
        return vms

    def template_disk_gb(self, template):
        try:
            config = read_vmx(template)
        except OSError:
            raise VMError(f"The template was not found: {template}", 409) from None
        if not config.get("guestos", "").lower().startswith("ubuntu"):
            raise VMError("The template is not an Ubuntu VM.", 409)
        if same_path(template) in {same_path(path) for path in self.running()}:
            raise VMError("Shut down the template VM before cloning it.", 409)
        return self._disk_gb(template, config)

    def has_snapshots(self, path):
        return any(path.parent.glob("*.vmsn"))

    # ---- changes ----

    def create(self, path, name, cpu, ram_mb, disk_gb, iso):
        path.parent.mkdir()
        self.create_disk(path.with_suffix(".vmdk"), disk_gb)
        path.write_text(new_vmx(name, cpu, ram_mb, iso), encoding="utf-8")

    def clone(self, template, path, name, cpu, ram_mb):
        self.vmrun("clone", template, path, "full", f"-cloneName={name}", timeout=1800)
        update_vmx(path, {"displayName": name, "guestinfo.vmplatform.os": GUEST_OS})
        self.set_resources(path, cpu, ram_mb)

    def set_resources(self, path, cpu, ram_mb):
        update_vmx(path, {"numvcpus": cpu, "cpuid.coresPerSocket": cpu, "memsize": ram_mb})

    def grow_disk(self, path, disk_gb):
        self.expand_disk(main_disk(path, read_vmx(path)), disk_gb)

    def start(self, path):
        self.vmrun("start", path, self.start_mode)

    def shutdown(self, path):
        self.vmrun("stop", path, "soft")

    def poweroff(self, path):
        self.vmrun("stop", path, "hard")

    def reboot(self, path):
        self.vmrun("reset", path, "soft")

    def suspend(self, path):
        self.vmrun("suspend", path, "hard")

    def delete(self, path):
        self.vmrun("deleteVM", path)

    def discard(self, path):
        """Nothing to unregister; the caller removes the folder."""


class SimulatedVMware(VMware):
    name = "Simulation"
    simulated = True

    def __init__(self):
        super().__init__("")
        self._running = set()

    def running(self):
        return list(self._running)

    def create_disk(self, disk, size_gb):
        Path(disk).write_text("# Disk DescriptorFile (simulated)\n"
                              f'RW {int(size_gb * SECTORS_PER_GB)} SPARSE "simulated"\n')

    expand_disk = create_disk

    def vmrun(self, command, path, *args, timeout=0):
        path = Path(path)
        state = path.with_suffix(".vmss")
        if command == "start":
            self._running.add(str(path))
            state.unlink(missing_ok=True)
        elif command in ("stop", "suspend"):
            self._running.discard(str(path))
            if command == "suspend":
                state.write_text("simulated")
        elif command == "clone":
            template, path = path, Path(args[0])
            path.parent.mkdir()
            path.write_text(new_vmx(path.stem, 1, 1024, ""), encoding="utf-8")
            self.create_disk(path.with_suffix(".vmdk"),
                             self._disk_gb(template, read_vmx(template)))
        elif command == "deleteVM":
            shutil.rmtree(path.parent)
