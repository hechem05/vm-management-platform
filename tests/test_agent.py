"""Tests for the VMware layer. They do not need VMware:

    python -m unittest discover tests
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))
import vmware  # noqa: E402
from vmware import SimulatedTools, VMError, VMManager, VMwareTools  # noqa: E402


def write_iso(path, label):
    path.write_bytes(b"\0" * (16 * 2048 + 40) + label.encode().ljust(32))


class ManagerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.iso = self.base / "ubuntu.iso"
        write_iso(self.iso, "Ubuntu 22.04.5 LTS amd64")
        # Fixed host values, so the results do not depend on the PC.
        usage = mock.patch("vmware.shutil.disk_usage",
                           return_value=mock.Mock(free=200 * 1024 ** 3))
        cpus = mock.patch("vmware.os.cpu_count", return_value=8)
        for patch in (usage, cpus):
            patch.start()
            self.addCleanup(patch.stop)
        self.manager = VMManager(SimulatedTools(), self.base / "vms", str(self.iso),
                                 host_ram_mb=16384)

    def create(self, name="web-01", cpu=2, ram_mb=2048, disk_gb=20, source="iso"):
        return self.manager.create(name, cpu, ram_mb, disk_gb, source)

    def assertFails(self, status, text, call, *args):
        with self.assertRaises(VMError) as caught:
            call(*args)
        self.assertIn(text, str(caught.exception))
        self.assertEqual(caught.exception.status, status)

    def test_create_and_list(self):
        self.create()
        self.assertEqual(self.manager.list(), [{
            "name": "web-01", "os": "Ubuntu 22.04 LTS", "cpu": 2, "ram_mb": 2048,
            "disk_gb": 20, "status": "stopped"}])

    def test_name_must_be_unique_ignoring_case(self):
        self.create()
        self.assertFails(409, "already exists", self.create, "WEB-01")

    def test_invalid_names(self):
        for name in ("", "ab", "1web", "web-", "a b c", "../evil", "web.01", "x" * 41,
                     "web\n", None):
            with self.subTest(name=name):
                self.assertFails(400, "name", self.create, name)
        self.assertFails(400, "reserved", self.create, "com1")

    def test_invalid_resources(self):
        for values, text in (((0, 2048, 20), "CPU"), ((9, 2048, 20), "CPU"),
                             ((True, 2048, 20), "CPU"), ((2, 512, 20), "Memory"),
                             ((2, 12292, 20), "Memory"), ((2, 2049, 20), "multiple of 4"),
                             ((2, 2048, 5), "Disk"), ((2, 2048, 201), "Disk"),
                             ((2, 2048, "20"), "Disk")):
            with self.subTest(values=values):
                self.assertFails(400, text, self.create, "web-01", *values)
        self.assertEqual(self.manager.list(), [])

    def test_only_ubuntu_2204_iso(self):
        write_iso(self.iso, "Ubuntu 24.04 LTS amd64")
        self.assertFails(409, "not Ubuntu 22.04", self.create)
        self.iso.unlink()
        self.assertFails(409, "not found", self.create)

    def test_failed_creation_leaves_nothing(self):
        with mock.patch.object(self.manager.tools, "create_disk",
                               side_effect=VMError("disk full")):
            self.assertFails(400, "disk full", self.create)
        self.assertFalse((self.base / "vms" / "web-01").exists())
        self.assertEqual(self.manager.list(), [])

    def test_clone_from_template(self):
        folder = self.base / "template"
        folder.mkdir()
        template = folder / "ubuntu.vmx"
        template.write_text(vmware.new_vmx("ubuntu", 1, 1024, ""), encoding="utf-8")
        self.manager.tools.create_disk(folder / "ubuntu.vmdk", 25)
        self.manager.template = str(template)
        self.assertFails(400, "at least 25 GB", self.create, "small", 2, 2048, 20, "template")
        vm = self.create("clone-01", 4, 4096, 40, "template")
        self.assertEqual((vm["cpu"], vm["ram_mb"], vm["disk_gb"]), (4, 4096, 40))
        self.assertEqual(vmware.read_vmx(template)["memsize"], "1024")

    def test_power_cycle(self):
        self.create()
        power = self.manager.power
        self.assertFails(409, "it is stopped", power, "web-01", "shutdown")
        self.assertEqual(power("web-01", "start")["status"], "running")
        self.assertFails(409, "it is running", power, "web-01", "start")
        self.assertEqual(power("web-01", "reboot")["status"], "running")
        self.assertEqual(power("web-01", "suspend")["status"], "suspended")
        self.assertEqual(power("web-01", "start")["status"], "running")
        self.assertEqual(power("web-01", "shutdown")["status"], "stopped")
        power("web-01", "start")
        self.assertEqual(power("web-01", "poweroff")["status"], "stopped")
        self.assertFails(404, "Unknown", power, "web-01", "explode")

    def test_update(self):
        self.create()
        vm = self.manager.update("web-01", 4, 4096, 30)
        self.assertEqual((vm["cpu"], vm["ram_mb"], vm["disk_gb"]), (4, 4096, 30))
        self.assertFails(400, "not shrink", self.manager.update, "web-01", 4, 4096, 20)
        for action in ("start", "suspend"):
            self.manager.power("web-01", action)
            self.assertFails(409, "powered off", self.manager.update, "web-01", 1, 1024, 30)

    def test_delete_needs_confirmation_and_stopped_vm(self):
        self.create()
        self.assertFails(400, "confirm", self.manager.delete, "web-01", "yes")
        self.manager.power("web-01", "start")
        self.assertFails(409, "Shut down", self.manager.delete, "web-01", "web-01")
        self.manager.power("web-01", "poweroff")
        self.manager.delete("web-01", "web-01")
        self.assertEqual(self.manager.list(), [])
        self.assertFails(404, "no VM", self.manager.delete, "web-01", "web-01")

    def test_cannot_leave_the_managed_folder(self):
        for name in ("..", "../template", r"..\template", "C:"):
            self.assertFails(400, "Invalid", self.manager.delete, name, name)


class VMwareCommandTests(unittest.TestCase):
    """Check the exact commands that are sent to the VMware tools."""

    def setUp(self):
        self.tools = VMwareTools("C:/VMware", "nogui")

    def call(self, method, *args, code=0, output="", **kwargs):
        result = subprocess.CompletedProcess([], code, output, "")
        with mock.patch("vmware.subprocess.run", return_value=result) as run:
            value = getattr(self.tools, method)(*args, **kwargs)
        return value, run.call_args.args[0]

    def test_vmrun_commands(self):
        for method, args, expected in (
            ("start", ("a.vmx",), ["start", "a.vmx", "nogui"]),
            ("reboot", ("a.vmx",), ["reset", "a.vmx", "soft"]),
            ("suspend", ("a.vmx",), ["suspend", "a.vmx", "hard"]),
            ("delete", ("a.vmx",), ["deleteVM", "a.vmx"]),
            ("clone", ("t.vmx", "a.vmx", "web"),
             ["clone", "t.vmx", "a.vmx", "full", "-cloneName=web"]),
        ):
            with self.subTest(method=method):
                _, command = self.call(method, *args)
                self.assertEqual(command[1:], ["-T", "ws", *expected])
        self.assertEqual(self.call("stop", "a.vmx", soft=True)[1][-1], "soft")
        self.assertEqual(self.call("stop", "a.vmx", soft=False)[1][-1], "hard")

    def test_disk_commands(self):
        self.assertEqual(self.call("create_disk", "a.vmdk", 20)[1][1:],
                         ["-c", "-s", "20GB", "-a", "lsilogic", "-t", "0", "a.vmdk"])
        self.assertEqual(self.call("grow_disk", "a.vmdk", 30)[1][1:],
                         ["-x", "30GB", "a.vmdk"])

    def test_running_list(self):
        output = "Total running VMs: 1\nD:\\vms\\web\\web.vmx\n"
        self.assertEqual(self.call("running", output=output)[0], ["D:\\vms\\web\\web.vmx"])

    def test_errors_are_explained(self):
        with self.assertRaisesRegex(VMError, "open-vm-tools"):
            self.call("reboot", "a.vmx", code=255,
                      output="Error: The VMware Tools are not running in the virtual machine")
        with self.assertRaisesRegex(VMError, "file is locked"):
            self.call("start", "a.vmx", code=255, output="Error: file is locked")


class FileTests(unittest.TestCase):
    def test_update_vmx_keeps_other_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.vmx"
            path.write_bytes('.encoding = "windows-1252"\nmemsize = "1024"\n'
                             'annotation = "caf\u00e9"\n'.encode("cp1252"))
            vmware.update_vmx(path, {"memsize": 2048, "numvcpus": 2})
            self.assertEqual(path.read_bytes().decode("cp1252"),
                             '.encoding = "windows-1252"\nmemsize = "2048"\n'
                             'annotation = "caf\u00e9"\nnumvcpus = "2"\n')

    def test_size_of_split_and_embedded_disks(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.vmdk"
            path.write_text('RW 8323072 SPARSE "a-s001.vmdk"\nRW 33619968 SPARSE "a-s002.vmdk"\n')
            self.assertEqual(vmware.disk_size_gb(path), 20)
            path.write_bytes(b"KDMV" + b"\0" * 508 + b'# Extent\nRW 41943040 SPARSE "a.vmdk"\n\0\0')
            self.assertEqual(vmware.disk_size_gb(path), 20)


if __name__ == "__main__":
    unittest.main()
