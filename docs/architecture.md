# Architecture

**User:** one administrator, working on the PC where VirtualBox is installed.

```mermaid
flowchart LR
  Browser -->|HTTP 8090| Frontend
  subgraph Docker Compose
    Frontend[frontend: nginx] -->|/api| Backend[backend: FastAPI]
  end
  subgraph Windows host
    Agent[agent: Python] --> Tool[VBoxManage]
    Tool --> VMs[(Ubuntu 22.04 VMs)]
  end
  Backend -->|HTTP 8765 + token| Agent
```

| Part | Responsibility |
| --- | --- |
| Frontend | Shows the page, checks the forms, forwards `/api` to the backend |
| Backend | Public REST API, validates requests, keeps the agent token away from the browser |
| Agent | Checks host limits and VM states, runs the VirtualBox commands |

## Why an agent and not only containers?

`VBoxManage` is a Windows program that controls the hypervisor on the host. A Linux
container cannot run it, and Docker itself does not manage virtual machines.

## Files of the agent

| File | Role |
| --- | --- |
| `agent.py` | HTTP service, reads `.env` |
| `manager.py` | Rules: validation, allowed states, managed folder |
| `virtualbox.py` | VirtualBox driver |
| `vmware.py` | VMware Workstation driver, and the simulation used by the tests |
| `common.py` | Error type and the function that runs a command |

## Operations

| Request | `VBoxManage` commands |
| --- | --- |
| `GET /api/info` | Host limits and available installation sources |
| `GET /api/vms` | `showvminfo`, `showmediuminfo` |
| `POST /api/vms` from ISO | `createvm`, `modifyvm`, `createmedium`, `storageattach`, `unattended install` |
| `POST /api/vms` from template | `clonevm`, `modifyvm`, `modifymedium --resize` when the disk is larger |
| `PATCH /api/vms/{name}` | `modifyvm --cpus --memory`, `modifymedium --resize` |
| `DELETE /api/vms/{name}` | `unregistervm --delete` |
| `POST /api/vms/{name}/power/start` | `startvm` |
| `POST /api/vms/{name}/power/shutdown` | `controlvm shutdown`, or `acpipowerbutton` without Guest Additions |
| `POST /api/vms/{name}/power/reboot` | `controlvm reboot` |
| `POST /api/vms/{name}/power/suspend` | `controlvm savestate` |
| `POST /api/vms/{name}/power/poweroff` | `controlvm poweroff` |

Ubuntu 22.04 is enforced by reading the volume label inside the ISO, and by the
guest system type of the template.

## Interface mock-up

```
+--------------------------------------------------------------------------+
| Virtual machines                                              [ New VM ] |
| 2 managed, 1 powered on                                                  |
+--------------------------------------------------------------------------+
| Name     Status        Operating system   CPU  RAM   Disk   Actions      |
| web-01   o Powered on  Ubuntu 22.04 LTS   2    4 GB  25 GB  [Shut down].. |
| db-01    o Powered off Ubuntu 22.04 LTS   4    8 GB  60 GB  [Power on] .. |
+--------------------------------------------------------------------------+

New VM:  name, source (template or ISO), CPU, RAM, disk   [Cancel] [Create]
Delete:  type the VM name to confirm                      [Cancel] [Delete]
```
