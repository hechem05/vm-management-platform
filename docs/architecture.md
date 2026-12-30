# Architecture

**User:** one administrator, working on the PC where VMware Workstation is installed.

```mermaid
flowchart LR
  Browser -->|HTTP 8090| Frontend
  subgraph Docker Compose
    Frontend[frontend: nginx] -->|/api| Backend[backend: FastAPI]
  end
  subgraph Windows host
    Agent[agent: Python] --> Tools[vmrun and vmware-vdiskmanager]
    Tools --> VMs[(Ubuntu 22.04 VMs)]
  end
  Backend -->|HTTP 8765 + token| Agent
```

| Part | Responsibility |
| --- | --- |
| Frontend | Shows the page, checks the forms, forwards `/api` to the backend |
| Backend | Public REST API, validates requests, keeps the agent token away from the browser |
| Agent | Checks host limits and VM states, runs the VMware commands |

## Why an agent and not only containers?

The VMware Workstation tools are Windows programs that control the hypervisor on the
host. A Linux container cannot run them. VMware also has a REST service (`vmrest`), but
it cannot create a VM from an ISO, resize a disk or reboot. `vmrun` and
`vmware-vdiskmanager` cover these operations.

## Operations

| Request | VMware operation |
| --- | --- |
| `GET /api/info` | None: host limits and available installation sources |
| `GET /api/vms` | `vmrun list` and the `.vmx` files |
| `POST /api/vms` from ISO | `vmware-vdiskmanager -c`, then a new `.vmx` file |
| `POST /api/vms` from template | `vmrun clone … full`, then CPU and RAM in the `.vmx` file |
| `PATCH /api/vms/{name}` | `.vmx` file, `vmware-vdiskmanager -x` to grow the disk |
| `DELETE /api/vms/{name}` | `vmrun deleteVM` |
| `POST /api/vms/{name}/power/start` | `vmrun start` |
| `POST /api/vms/{name}/power/shutdown` | `vmrun stop … soft` |
| `POST /api/vms/{name}/power/reboot` | `vmrun reset … soft` |
| `POST /api/vms/{name}/power/suspend` | `vmrun suspend` |
| `POST /api/vms/{name}/power/poweroff` | `vmrun stop … hard` |

Ubuntu 22.04 is enforced by reading the volume label inside the ISO. For a template, the
agent checks that VMware registers it as Ubuntu; the administrator must make sure that
the installed version is 22.04.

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
