"""Small pieces shared by the rules and the hypervisor drivers."""

import subprocess

GUEST_OS = "Ubuntu 22.04 LTS"


class VMError(Exception):
    """An error with a message that can be shown to the user."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def run_tool(command, timeout):
    """Run a hypervisor command and return its exit code and output."""
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise VMError("The hypervisor did not answer in time. Check the VM in its "
                      "own window.", 504) from None
    except OSError as error:
        raise VMError(f"Could not run the hypervisor tool: {error}", 500) from None
    return result.returncode, (result.stdout + result.stderr).strip()
