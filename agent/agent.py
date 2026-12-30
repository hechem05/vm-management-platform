"""Host agent: a small HTTP service that runs on Windows next to VMware.

A Linux container cannot run VMware's Windows tools, so the containerized backend
sends its requests here. Uses only the Python standard library.

    python agent/agent.py              real VMware Workstation
    python agent/agent.py --simulate   no VMware needed, for tests
"""

import argparse
import ctypes
import hmac
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from vmware import SimulatedTools, VMError, VMManager, VMwareTools, find_vmware_dir

PROJECT = Path(__file__).resolve().parent.parent


def load_env(path):
    values = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
    return {**values, **os.environ}


def host_ram_mb():
    if os.name != "nt":
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 1024 ** 2

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong) for name in
            ("total", "free", "page_total", "page_free", "virt_total", "virt_free", "ext")]

    status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return status.total // 1024 ** 2


def make_handler(manager, token):
    class Handler(BaseHTTPRequestHandler):
        def _route(self):
            method, path = self.command, unquote(self.path.split("?", 1)[0])
            if (method, path) == ("GET", "/info"):
                return 200, manager.info()
            if (method, path) == ("GET", "/vms"):
                return 200, manager.list()
            if (method, path) == ("POST", "/vms"):
                body = self._body()
                return 201, manager.create(*self._fields(
                    body, "name", "cpu", "ram_mb", "disk_gb", "source"))
            match = re.fullmatch(r"/vms/([^/]+)(?:/power/([a-z]+))?", path)
            if match:
                name, action = match.groups()
                if method == "POST" and action:
                    return 200, manager.power(name, action)
                if method == "PATCH" and not action:
                    return 200, manager.update(name, *self._fields(
                        self._body(), "cpu", "ram_mb", "disk_gb"))
                if method == "DELETE" and not action:
                    manager.delete(name, *self._fields(self._body(), "confirm"))
                    return 200, {"deleted": name}
            raise VMError("Not found.", 404)

        def _body(self):
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 10_000:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError
                return body
            except ValueError:
                raise VMError("The request body must be a JSON object.") from None

        @staticmethod
        def _fields(body, *names):
            missing = [name for name in names if name not in body]
            if missing:
                raise VMError(f"Missing value: {', '.join(missing)}.")
            return [body[name] for name in names]

        def _handle(self):
            try:
                sent = self.headers.get("X-Agent-Token", "").encode()
                if not hmac.compare_digest(sent, token.encode()):
                    raise VMError("The agent token is wrong.", 401)
                status, data = self._route()
            except VMError as error:
                status, data = error.status, {"detail": str(error)}
            except Exception as error:  # keep the agent alive, log the cause
                self.log_error("Unexpected error: %r", error)
                status, data = 500, {"detail": f"Unexpected agent error: {error}"}
            payload = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PATCH = do_DELETE = _handle

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--simulate", action="store_true",
                        help="imitate VMware; no real VM is created")
    args = parser.parse_args()
    env = load_env(PROJECT / ".env")

    token = env.get("AGENT_TOKEN", "")
    if len(token) < 16 or token.startswith("change-me"):
        sys.exit("Set AGENT_TOKEN in .env to a random value of 16+ characters "
                 "(see README.md).")

    vm_dir = env.get("VM_DIR") or str(Path.home() / "vm-platform")
    if args.simulate:
        # Kept apart so placeholder files never mix with real VMs.
        tools, vm_dir = SimulatedTools(), vm_dir + "-simulation"
    else:
        folder = find_vmware_dir(env.get("VMWARE_DIR", ""))
        if not folder:
            sys.exit("VMware Workstation was not found. Install it, set VMWARE_DIR in "
                     ".env, or use --simulate to try the platform without it.")
        tools = VMwareTools(folder, env.get("START_MODE") or "gui")

    manager = VMManager(tools, vm_dir, env.get("ISO_PATH", ""),
                        env.get("TEMPLATE_VMX", ""), host_ram_mb())
    port = int(env.get("AGENT_PORT") or 8765)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(manager, token))
    print(f"Agent ready on http://127.0.0.1:{port}  mode={tools.mode}  VMs={vm_dir}",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Agent stopped.")


if __name__ == "__main__":
    main()
