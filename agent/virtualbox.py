"""Oracle VirtualBox driver, based on the official VBoxManage command."""

import os
import re
import tempfile
import time
from pathlib import Path

from common import GUEST_OS, VMError, run_tool

OS_TYPE = "Ubuntu22_LTS_64"
DEFAULT_DIR = r"C:\Program Files\Oracle\VirtualBox"
STATUS = {"poweroff": "stopped", "aborted": "stopped",
          "saved": "suspended", "aborted-saved": "suspended"}


def find_vboxmanage(folder=""):
    path = Path(folder or DEFAULT_DIR) / "VBoxManage.exe"
    return path if path.is_file() else None


def parse_info(text):
    """Read `showvminfo --machinereadable`, which prints key="value" lines."""
    info = {}
    for key, value in re.findall(r'^"?([^"=\n]+)"?=(.*)$', text, re.M):
        info[key] = value.strip().strip('"').replace("\\\\", "\\")
    return info


class VirtualBox:
    name = "VirtualBox"
    simulated = False
    extension = ".vbox"

    def __init__(self, vboxmanage, start_mode="gui", user="", password="",
                 shutdown_timeout=90):
        self.vboxmanage = str(vboxmanage)
        self.start_type = "headless" if start_mode == "nogui" else "gui"
        self.user = user
        self.password = password
        self.shutdown_timeout = shutdown_timeout
        self._capacity = {}

    @property
    def automatic_install(self):
        return bool(self.user and self.password)

    def _run(self, *args, timeout=120):
        command = [self.vboxmanage, *map(str, args)]
        for attempt in range(6):
            code, output = run_tool(command, timeout)
            if code == 0:
                return output
            # VirtualBox keeps a VM locked for a moment after it stops.
            if "locked" not in output.lower() or attempt == 5:
                break
            time.sleep(1)
        errors = re.findall(r"error: (?!Details:|Context:)(.+)", output)
        raise VMError(f"VirtualBox error: {errors[0] if errors else output or code}", 502)

    # ---- information ----

    def _info(self, path):
        return parse_info(self._run("showvminfo", path, "--machinereadable", timeout=30))

    @staticmethod
    def _disk(info):
        for key in sorted(info):
            if re.fullmatch(r".+-\d+-\d+", key) and "UUID" not in key:
                if info[key].lower().endswith((".vdi", ".vmdk", ".vhd")):
                    return info[key]
        return None

    def _disk_gb(self, info):
        disk = self._disk(info)
        if disk and disk not in self._capacity:
            output = self._run("showmediuminfo", "disk", disk, timeout=30)
            match = re.search(r"^Capacity:\s+(\d+) MBytes", output, re.M)
            if match:
                size = int(match.group(1)) / 1024
                self._capacity[disk] = int(size) if size.is_integer() else round(size, 1)
        return self._capacity.get(disk)

    def describe(self, paths):
        vms = []
        for path in paths:
            try:
                info = self._info(path)
                disk_gb = self._disk_gb(info)
            except VMError:
                continue  # not registered in VirtualBox, or just removed
            system = info.get("ostype", "Unknown")
            vms.append({
                "name": path.stem,
                "os": GUEST_OS if "22.04" in system else system,
                "cpu": int(info["cpus"]),
                "ram_mb": int(info["memory"]),
                "disk_gb": disk_gb,
                "status": STATUS.get(info["VMState"], "running"),
            })
        return vms

    def template_disk_gb(self, template):
        try:
            info = self._info(template)
        except VMError:
            raise VMError(f"The template is not registered in VirtualBox: {template}", 409) from None
        if "22.04" not in info.get("ostype", ""):
            raise VMError("The type of the template is not Ubuntu 22.04.", 409)
        if info["VMState"] != "poweroff":
            raise VMError("Shut down the template VM before cloning it.", 409)
        return self._disk_gb(info)

    def has_snapshots(self, path):
        return "SnapshotName" in self._info(path)

    # ---- changes ----

    def create(self, path, name, cpu, ram_mb, disk_gb, iso):
        disk = path.with_suffix(".vdi")
        self._run("createvm", "--name", name, "--basefolder", path.parent.parent,
                  "--ostype", OS_TYPE, "--register")
        self._run("modifyvm", path, "--cpus", cpu, "--memory", ram_mb, "--vram", 32,
                  "--graphicscontroller", "vmsvga", "--ioapic", "on", "--rtcuseutc", "on",
                  "--nic1", "nat", "--mouse", "usbtablet", "--boot1", "disk",
                  "--boot2", "dvd", "--boot3", "none", "--boot4", "none")
        self._run("storagectl", path, "--name", "SATA", "--add", "sata", "--portcount", 2)
        self._run("createmedium", "disk", "--filename", disk, "--size", disk_gb * 1024)
        self._run("storageattach", path, "--storagectl", "SATA", "--port", 0,
                  "--device", 0, "--type", "hdd", "--medium", disk)
        self._run("storageattach", path, "--storagectl", "SATA", "--port", 1,
                  "--device", 0, "--type", "dvddrive", "--medium", iso)
        if self.automatic_install:
            self._prepare_install(path, name, iso)

    def _prepare_install(self, path, name, iso):
        """Answer the questions of the Ubuntu installer in advance."""
        # A file keeps the password out of the Windows process list.
        handle, password_file = tempfile.mkstemp()
        try:
            with os.fdopen(handle, "w") as file:
                file.write(self.password)
            self._run("unattended", "install", path, f"--iso={iso}", f"--user={self.user}",
                      f"--password-file={password_file}", f"--full-user-name={self.user}",
                      f"--hostname={name}.local", "--install-additions",
                      # The new system is mounted at /target while it is being installed.
                      f"--post-install-command=chroot /target usermod -aG sudo {self.user}")
        finally:
            os.unlink(password_file)

    def clone(self, template, path, name, cpu, ram_mb):
        self._run("clonevm", template, "--name", name, "--basefolder", path.parent.parent,
                  "--register", timeout=1800)
        self.set_resources(path, cpu, ram_mb)

    def set_resources(self, path, cpu, ram_mb):
        self._run("modifyvm", path, "--cpus", cpu, "--memory", ram_mb)

    def grow_disk(self, path, disk_gb):
        disk = self._disk(self._info(path))
        self._run("modifymedium", "disk", disk, "--resize", disk_gb * 1024, timeout=600)
        self._capacity.pop(disk, None)

    def start(self, path):
        self._run("startvm", path, "--type", self.start_type)

    def shutdown(self, path):
        deadline = time.monotonic() + self.shutdown_timeout
        next_request = 0
        while True:
            # Ubuntu ignores a request that arrives while it is still starting,
            # so it is repeated from time to time.
            if time.monotonic() >= next_request:
                self._request_shutdown(path)
                next_request = time.monotonic() + 15
            time.sleep(1)
            if self._info(path)["VMState"] in STATUS:
                return
            if time.monotonic() >= deadline:
                break
        raise VMError("Ubuntu was asked to shut down but is still running. It may be "
                      "installing, still starting, or waiting for an answer in its window.", 504)

    def _request_shutdown(self, path):
        try:
            self._run("controlvm", path, "shutdown")             # through Guest Additions
        except VMError:
            try:
                self._run("controlvm", path, "acpipowerbutton")  # like pressing the button
            except VMError:
                pass  # it may have stopped in the meantime; the caller checks

    def poweroff(self, path):
        self._run("controlvm", path, "poweroff")

    def reboot(self, path):
        try:
            self._run("controlvm", path, "reboot")
        except VMError as error:
            raise VMError("Ubuntu could not be asked to reboot. Wait until it has started "
                          f"completely with Guest Additions installed. {error}", 409) from None

    def suspend(self, path):
        self._run("controlvm", path, "savestate", timeout=300)

    def delete(self, path):
        disk = self._disk(self._info(path))
        self._run("unregistervm", path, "--delete")  # keeps the shared Ubuntu ISO
        self._capacity.pop(disk, None)

    def discard(self, path):
        """Clean up after a creation that failed half-way."""
        try:
            self.delete(path)
        except VMError:
            pass  # it was not registered yet
