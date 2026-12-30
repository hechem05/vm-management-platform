"""Backend API. Validates requests and forwards them to the VMware host agent."""

import os
from typing import Annotated, Literal

import httpx
from fastapi import FastAPI, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

AGENT_URL = os.environ.get("AGENT_URL", "http://host.docker.internal:8765")
AGENT_TOKEN = os.environ.get("AGENT_TOKEN", "")
NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9-]{1,38}[A-Za-z0-9]$"

Name = Annotated[str, Field(pattern=NAME_PATTERN)]
PathName = Annotated[str, Path(pattern=NAME_PATTERN)]

app = FastAPI(title="VM Management Platform", version="1.0.0",
              docs_url="/api/docs", openapi_url="/api/openapi.json")


class Resources(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    # The upper limits depend on the host PC and are checked by the agent.
    cpu: int = Field(ge=1)
    ram_mb: int = Field(ge=1024, multiple_of=4)
    disk_gb: int = Field(ge=10)


class NewVM(Resources):
    name: Name
    source: Literal["iso", "template"]


class Deletion(BaseModel):
    confirm: str


MESSAGES = {
    "name": "The name must have 3 to 40 characters: letters, digits and hyphens, "
            "starting with a letter and not ending with a hyphen.",
    "cpu": "CPU must be a whole number of at least 1.",
    "ram_mb": "Memory must be a whole number of at least 1024 MB and a multiple of 4.",
    "disk_gb": "Disk must be a whole number of at least 10 GB.",
    "source": "Choose 'iso' or 'template' as the installation source.",
    "confirm": "Type the exact VM name to confirm the deletion.",
}


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, error: RequestValidationError):
    fields = dict.fromkeys(str(item["loc"][-1]) for item in error.errors())
    detail = " ".join(MESSAGES.get(f, f"Invalid value: {f}.") for f in fields)
    return JSONResponse({"detail": detail}, 422)


@app.middleware("http")
async def block_cross_site_changes(request: Request, call_next):
    """Another website cannot add this header, so it cannot trigger VM actions."""
    if request.method not in ("GET", "HEAD") and "x-requested-with" not in request.headers:
        return JSONResponse({"detail": "The X-Requested-With header is missing."}, 403)
    return await call_next(request)


def ask_agent(method, path, body=None):
    try:
        # Cloning a template copies a whole disk, so reads may take long.
        response = httpx.request(
            method, AGENT_URL + path, json=body, headers={"X-Agent-Token": AGENT_TOKEN},
            timeout=httpx.Timeout(1900, connect=5), trust_env=False)
        return JSONResponse(response.json(), response.status_code)
    except (httpx.HTTPError, ValueError):
        return JSONResponse({"detail": "The VMware agent is not reachable. Start it on the "
                             "Windows host with: python agent/agent.py"}, 503)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/info")
def info():
    return ask_agent("GET", "/info")


@app.get("/api/vms")
def list_vms():
    return ask_agent("GET", "/vms")


@app.post("/api/vms", status_code=201)
def create_vm(vm: NewVM):
    return ask_agent("POST", "/vms", vm.model_dump())


@app.patch("/api/vms/{name}")
def update_vm(name: PathName, resources: Resources):
    return ask_agent("PATCH", f"/vms/{name}", resources.model_dump())


@app.delete("/api/vms/{name}")
def delete_vm(name: PathName, deletion: Deletion):
    return ask_agent("DELETE", f"/vms/{name}", deletion.model_dump())


@app.post("/api/vms/{name}/power/{action}")
def power(name: PathName,
          action: Literal["start", "shutdown", "reboot", "poweroff", "suspend"]):
    return ask_agent("POST", f"/vms/{name}/power/{action}")
