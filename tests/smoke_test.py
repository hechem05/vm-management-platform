"""Checks the whole running platform: nginx -> backend -> agent.

Start the agent with --simulate and the containers first, then:

    python tests/smoke_test.py [http://localhost:8090]
"""

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
VM = "smoke-test"


def call(method, path, body=None, header=True):
    headers = {"Content-Type": "application/json"}
    if header:
        headers["X-Requested-With"] = "smoke-test"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data, headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def check(title, expected, result):
    status, data = result
    if status != expected:
        sys.exit(f"FAIL {title}: expected {expected}, got {status} {data}")
    print(f"ok   {title}" + (f": {data['detail']}" if status >= 400 else ""))
    return data


def main():
    info = check("agent information", 200, call("GET", "/api/info"))
    if info["mode"] != "simulation":
        sys.exit("The agent uses real VMware. Start it with --simulate for this test.")
    if VM in [vm["name"] for vm in check("list", 200, call("GET", "/api/vms"))]:
        sys.exit(f"Delete the VM '{VM}' left by an earlier run first.")

    new = {"name": VM, "cpu": 2, "ram_mb": 2048, "disk_gb": 20, "source": "iso"}
    vm = f"/api/vms/{VM}"
    check("bad name", 422, call("POST", "/api/vms", {**new, "name": "bad name!"}))
    check("text instead of number", 422, call("POST", "/api/vms", {**new, "cpu": "two"}))
    check("too much CPU", 400, call("POST", "/api/vms", {**new, "cpu": 999}))
    check("request from another site", 403, call("POST", "/api/vms", new, header=False))
    check("create", 201, call("POST", "/api/vms", new))
    check("duplicate name", 409, call("POST", "/api/vms", new))
    assert check("modify", 200, call("PATCH", vm, {"cpu": 1, "ram_mb": 4096, "disk_gb": 25})) == {
        "name": VM, "os": "Ubuntu 22.04 LTS", "cpu": 1, "ram_mb": 4096, "disk_gb": 25,
        "status": "stopped"}
    for action, status in (("start", "running"), ("reboot", "running"),
                           ("suspend", "suspended"), ("start", "running")):
        assert check(action, 200, call("POST", f"{vm}/power/{action}"))["status"] == status
    check("modify while running", 409, call("PATCH", vm, {"cpu": 2, "ram_mb": 2048, "disk_gb": 25}))
    check("delete while running", 409, call("DELETE", vm, {"confirm": VM}))
    assert check("shutdown", 200, call("POST", f"{vm}/power/shutdown"))["status"] == "stopped"
    check("delete without confirmation", 400, call("DELETE", vm, {"confirm": ""}))
    check("delete", 200, call("DELETE", vm, {"confirm": VM}))
    assert VM not in [item["name"] for item in check("list again", 200, call("GET", "/api/vms"))]
    print("All checks passed.")


if __name__ == "__main__":
    main()
