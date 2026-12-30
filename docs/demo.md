# Demonstration script

**Before:** prepare the template (see the README), start the agent without `--simulate`,
run `docker compose up -d` and open <http://localhost:8090>.

| Step | Do | Expected result |
| --- | --- | --- |
| 1. Architecture | Run `docker compose ps` and show the agent window | Two containers, and the agent on Windows |
| 2. Validation | New VM with the name `my vm!`, then with 999 CPU cores | Two clear error messages |
| 3. Creation | New VM `demo-01`, template, 2 cores, 4096 MB, 25 GB or more | `demo-01` is listed as powered off |
| 4. Start | Power on | The VM window opens and Ubuntu starts |
| 5. Locked settings | Edit while it runs | The fields are locked, with the reason |
| 6. Reboot | Wait for the Ubuntu desktop, then Reboot | Ubuntu restarts |
| 7. Shut down | Wait for the desktop again, then Shut down | Powered off |
| 8. Modification | Edit: 4 cores and 6144 MB, then Power on | `nproc` and `free -h` in Ubuntu show the new values |
| 9. Deletion | Shut down, Delete, type `demo-01` | The VM disappears from the list and from `VM_DIR` |

## Likely questions

**Does Docker create the VMs?** No. Docker only runs the web application. The agent asks
VMware through `vmrun`.

**Why can't CPU and RAM change while the VM runs?** The platform writes them to the `.vmx`
file, which VMware Workstation reads when the VM starts.

**What is the difference between Shut down and Power off?** Shut down asks Ubuntu to close
properly through VMware Tools. Power off is like pulling the plug.

**How is the communication protected?** Everything listens on this PC only, and the backend
and the agent share a secret token stored in `.env`, which is not in Git.
