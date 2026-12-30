# VM Management Platform

A small web platform to create, list, modify, start, stop and delete Ubuntu 22.04
virtual machines in VMware Workstation. Mini-project for the course
*Virtualization and Cloud*.

![List of virtual machines](docs/screenshot.jpg)

*Screenshot taken in simulation mode.*

## How it works

```
Browser ──> frontend (nginx) ──> backend (FastAPI) ──> agent (Python) ──> vmrun.exe
            └────── Docker Compose ──────┘            └──────── Windows host ───────┘
```

Docker does not create or manage the VMs. The web application runs in two containers,
and a small **agent** runs directly on Windows, because a Linux container cannot use
the VMware Workstation tools. The agent calls the official VMware commands `vmrun`
and `vmware-vdiskmanager`. More details: [docs/architecture.md](docs/architecture.md).

| Folder | Content |
| --- | --- |
| `frontend/` | Web page (HTML, CSS, JavaScript) and nginx configuration |
| `backend/` | REST API (Python, FastAPI) |
| `agent/` | VMware management layer, no extra Python packages |
| `tests/` | Unit tests and a test of the complete platform |
| `docs/` | Architecture, interface mock-up and demonstration script |

## Prerequisites

- Windows 10 or 11 with virtualization enabled in the BIOS
- VMware Workstation Pro 16 or newer
- Docker Desktop
- Python 3.10 or newer
- An Ubuntu 22.04 ISO from <https://releases.ubuntu.com/22.04/>

## Configuration

```powershell
copy .env.example .env
python -c "import secrets; print(secrets.token_hex(24))"
```

Paste the generated value into `.env` as `AGENT_TOKEN`, then check these settings:

| Variable | Meaning |
| --- | --- |
| `AGENT_TOKEN` | Secret shared by the backend and the agent |
| `VM_DIR` | Folder for the managed VMs. VMs outside it are never touched |
| `ISO_PATH` | Ubuntu 22.04 ISO |
| `TEMPLATE_VMX` | Optional Ubuntu template, see below |
| `VMWARE_DIR` | Only when VMware is not in its default folder |
| `START_MODE` | `gui` shows the VM window, `nogui` hides it |
| `AGENT_PORT`, `WEB_PORT` | Ports of the agent and the web page |

`.env` is ignored by Git, so the token is never published.

## Build and run

1. Start the agent and keep its window open:

   ```powershell
   python agent/agent.py
   ```

2. In a second terminal, build the images and start the containers:

   ```powershell
   docker compose up --build -d
   ```

3. Open <http://localhost:8090>. The API documentation is at <http://localhost:8090/api/docs>.

Stop the containers with `docker compose down` and the agent with `Ctrl+C`.

### Without VMware

`python agent/agent.py --simulate` imitates VMware with small placeholder files. The
page shows a notice, and no real VM is created. It is meant for testing the interface.

## Prepare the Ubuntu template

A template makes a new VM ready to use without installing Ubuntu again.

1. In the platform, create a VM from the **ISO** and power it on.
2. Finish the Ubuntu installer in the VMware window.
3. In Ubuntu, install VMware Tools, which *Shut down* and *Reboot* need:

   ```bash
   sudo apt update && sudo apt install -y open-vm-tools open-vm-tools-desktop
   ```

4. Shut the VM down, close its tab in VMware, and move its folder out of `VM_DIR`.
5. Set `TEMPLATE_VMX` in `.env` to its `.vmx` file and restart the agent.

Clones keep the user account and the computer name of the template.

## What can be changed

| Setting | VM powered off | VM running or suspended |
| --- | --- | --- |
| CPU, RAM | Yes | No, VMware fixes them when the VM starts |
| Disk | Can grow, not shrink, and not with snapshots | No, the disk file is in use |
| Name | No, it identifies the VM folder | No |

After growing a disk, also extend the partition inside Ubuntu.
*Shut down* and *Reboot* ask Ubuntu through VMware Tools. *Power off* cuts the power.

## Test

Unit tests, which need neither VMware nor Docker:

```powershell
python -m unittest discover tests
```

Complete platform, with the containers running and the agent started with `--simulate`:

```powershell
python tests/smoke_test.py
```

To test with real VMs, follow [docs/demo.md](docs/demo.md).

## Security

- The web page and the agent only accept connections from the same PC, because the
  platform has no login. Do not expose the ports to a network.
- The agent refuses requests without the secret token.
- VM names are validated, and only VMs inside `VM_DIR` can be changed or deleted.

## Problems

| Message | Solution |
| --- | --- |
| The VMware agent is not reachable | Start `python agent/agent.py` |
| The agent token is wrong | Run `docker compose up -d` and restart the agent after editing `.env` |
| VMware Tools is not running | Wait until Ubuntu has started, or install `open-vm-tools` |
| A change or deletion fails | Close the tab of that VM in VMware Workstation |
| Port already in use | Change `WEB_PORT` or `AGENT_PORT` in `.env` |
