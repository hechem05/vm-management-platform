# VM Management Platform

A small web platform to create, list, modify, start, stop and delete Ubuntu 22.04
virtual machines. Mini-project for the course *Virtualization and Cloud*.

![List of virtual machines](docs/screenshot.png)

The project runs on **Oracle VirtualBox**, accepted by the instructor in place of VMware.
A driver for VMware Workstation is included, but it has only been tested in simulation.

## How it works

```
Browser ──> frontend (nginx) ──> backend (FastAPI) ──> agent (Python) ──> VBoxManage
            └────── Docker Compose ──────┘            └──────── Windows host ───────┘
```

Docker does not create or manage the VMs. The web application runs in two containers,
and a small **agent** runs directly on Windows, because a Linux container cannot use the
hypervisor tools of the host. The agent calls `VBoxManage`, the official VirtualBox
command. More details: [docs/architecture.md](docs/architecture.md).

| Folder | Content |
| --- | --- |
| `frontend/` | Web page (HTML, CSS, JavaScript) and nginx configuration |
| `backend/` | REST API (Python, FastAPI) |
| `agent/` | VM management layer, no extra Python packages |
| `tests/` | Unit tests and a test of the complete platform |
| `docs/` | Architecture, interface mock-up and demonstration script |

## Prerequisites

- Windows 10 or 11 with virtualization enabled in the BIOS
- Oracle VirtualBox 7.1
- Docker Desktop
- Python 3.10 or newer
- The Ubuntu 22.04 desktop ISO from <https://releases.ubuntu.com/22.04/>
- 16 GB of RAM is recommended, because Docker and the VMs run at the same time

## Configuration

```powershell
copy .env.example .env
python -c "import secrets; print(secrets.token_hex(24))"
```

Paste the generated value into `.env` as `AGENT_TOKEN`, then check these settings:

| Variable | Meaning |
| --- | --- |
| `AGENT_TOKEN` | Secret shared by the backend and the agent |
| `HYPERVISOR` | `virtualbox` or `vmware` |
| `HYPERVISOR_DIR` | Only when the hypervisor is not in its default folder |
| `VM_DIR` | Folder for the managed VMs. VMs outside it are never touched |
| `ISO_PATH` | Ubuntu 22.04 ISO |
| `GUEST_USER`, `GUEST_PASSWORD` | Ubuntu account made by the automatic installation |
| `TEMPLATE_VM` | Optional Ubuntu template, see below |
| `START_MODE` | `gui` shows the VM window, `nogui` hides it |
| `AGENT_PORT`, `WEB_PORT` | Ports of the agent and the web page |

`.env` is ignored by Git, so the token and the password are never published.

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

### Without a hypervisor

`python agent/agent.py --simulate` imitates a hypervisor with small placeholder files.
The page shows a notice, and no real VM is created. It is meant for testing.

## Prepare the Ubuntu template

A template makes a new VM ready to use without installing Ubuntu again.

1. Set `GUEST_PASSWORD` in `.env` and restart the agent.
2. In the platform, create a VM named `ubuntu-base` from the **ISO** and power it on.
   Ubuntu installs itself, including the Guest Additions that *Shut down* and *Reboot*
   need. This takes about 20 to 30 minutes.
3. When the login screen of the installed system appears, shut the VM down.
4. Move the VM out of `VM_DIR`, so that it cannot be deleted from the platform:

   ```powershell
   & "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe" movevm ubuntu-base --folder D:\vm-templates
   ```

   Then delete the folder `ubuntu-base` left in `VM_DIR`. It only holds installer files.

5. Set `TEMPLATE_VM=ubuntu-base` in `.env` and restart the agent.

Clones keep the user account, password and computer name of the template.

## What can be changed

| Setting | VM powered off | VM running or suspended |
| --- | --- | --- |
| CPU, RAM | Yes | No, they are fixed when the VM starts |
| Disk | Can grow, not shrink, and not with snapshots | No, the disk file is in use |
| Name | No, it identifies the VM folder | No |

After growing a disk, also extend the partition inside Ubuntu.
*Shut down* and *Reboot* ask Ubuntu to do it properly. *Power off* cuts the power.

## Test

Unit tests, which need neither a hypervisor nor Docker:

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
- VirtualBox stores the Ubuntu password in the `Unattended-*` files of the VM folder
  during the automatic installation. Use a password made only for these VMs.

## Problems

| Message | Solution |
| --- | --- |
| The host agent is not reachable | Start `python agent/agent.py` |
| The agent token is wrong | Run `docker compose up -d` and restart the agent after editing `.env` |
| Ubuntu could not be asked to reboot | Wait until Ubuntu has started completely |
| A VM does not start | Close other programs, such as the web browser tabs you do not need: there may not be enough free memory |
| Port already in use | Change `WEB_PORT` or `AGENT_PORT` in `.env` |

## Using VMware Workstation instead

Set `HYPERVISOR=vmware`. Ubuntu must then be installed by hand, with
`sudo apt install open-vm-tools`, and `TEMPLATE_VM` is the path of the template's `.vmx`
file. The driver uses `vmrun` and `vmware-vdiskmanager`.
