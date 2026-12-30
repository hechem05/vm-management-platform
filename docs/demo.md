# Demonstration script

**Before:** prepare the template (see the README), close other programs to free memory,
start the agent without `--simulate`, run `docker compose up -d` and open
<http://localhost:8090>.

| Step | Do | Expected result |
| --- | --- | --- |
| 1. Architecture | Run `docker compose ps` and show the agent window | Two containers, and the agent on Windows |
| 2. Validation | New VM with the name `my vm!`, then with 999 CPU cores | Two clear error messages |
| 3. Creation | New VM `demo-01`, template, 2 cores, 2048 MB, 25 GB | `demo-01` is listed as powered off |
| 4. Start | Power on | The VM window opens and Ubuntu starts |
| 5. Locked settings | Edit while it runs | The fields are locked, with the reason |
| 6. Reboot | Wait for the Ubuntu login screen, then Reboot | Ubuntu restarts |
| 7. Shut down | Wait for the login screen again, then Shut down | Powered off |
| 8. Modification | Edit: 4 cores and 3072 MB, then Power on | `nproc` and `free -h` in Ubuntu show the new values |
| 9. Deletion | Shut down, Delete, type `demo-01` | The VM disappears from the list and from VirtualBox |

## Likely questions

**Does Docker create the VMs?** No. Docker only runs the web application. The agent asks
VirtualBox through `VBoxManage`.

**Why VirtualBox and not VMware?** The instructor accepted it. The rules are separate from
the drivers, so another hypervisor only needs one new file.

**Why can't CPU and RAM change while the VM runs?** VirtualBox gives the VM its virtual
hardware when it starts and locks the settings until it stops.

**What is the difference between Shut down and Power off?** Shut down asks Ubuntu to close
properly. Power off is like pulling the plug.

**How is the communication protected?** Everything listens on this PC only, and the backend
and the agent share a secret token stored in `.env`, which is not in Git.
