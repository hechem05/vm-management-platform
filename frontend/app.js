"use strict";

const $ = (id) => document.getElementById(id);
const form = $("form");
const deleteForm = $("delete-form");
const RESOURCES = ["cpu", "ram_mb", "disk_gb"];
const STATUS = { running: "Powered on", stopped: "Powered off", suspended: "Suspended", creating: "Creating…" };
const ACTIONS = {
  start: { label: "Power on", from: ["stopped", "suspended"], busy: "Powering on", done: "is powered on" },
  shutdown: { label: "Shut down", from: ["running"], busy: "Shutting down", done: "was shut down" },
  reboot: { label: "Reboot", from: ["running"], busy: "Rebooting", done: "is rebooting" },
  suspend: { label: "Suspend", from: ["running"], busy: "Suspending", done: "is suspended" },
  poweroff: { label: "Power off", from: ["running"], busy: "Powering off", done: "was powered off",
    confirm: "Power off cuts the power immediately and unsaved work is lost. Use Shut down when possible. Continue?" },
};

let info = null;
let vms = [];
let editing = null;       // VM shown in the form, or null when creating
let deleting = null;
const busy = new Map();   // VM name -> text shown while an action runs

async function api(method, path, body) {
  let response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: { "Content-Type": "application/json", "X-Requested-With": "vm-platform" },
      body: body && JSON.stringify(body),
    });
  } catch {
    throw new Error("The platform is not reachable. Check that the containers are running.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `The server answered with error ${response.status}.`);
  return data;
}

function toast(message, isError = false) {
  const box = document.createElement("div");
  box.className = isError ? "toast error" : "toast";
  box.textContent = message;
  $("toasts").append(box);
  setTimeout(() => box.remove(), isError ? 10000 : 5000);
}

function showError(id, message) {
  $(id).textContent = message;
  $(id).hidden = !message;
}

// ---- list ----

function formatRam(mb) {
  return mb % 1024 ? `${mb} MB` : `${mb / 1024} GB`;
}

function render() {
  const focused = document.activeElement?.dataset?.key;
  $("rows").replaceChildren(...vms.map((vm) => {
    const row = document.createElement("tr");
    const cell = (label, text) => {
      const td = document.createElement("td");
      if (label) td.dataset.label = label;
      td.append(text);
      row.append(td);
      return td;
    };
    cell("", vm.name);
    const status = document.createElement("span");
    status.className = `status ${vm.status}`;
    status.textContent = busy.get(vm.name) || STATUS[vm.status];
    cell("Status", status);
    cell("System", vm.os);
    cell("CPU", String(vm.cpu));
    cell("RAM", formatRam(vm.ram_mb));
    cell("Disk", vm.disk_gb === null ? "Unknown" : `${vm.disk_gb} GB`);

    const actions = document.createElement("div");
    actions.className = "actions";
    const button = (label, onClick, className = "") => {
      const element = document.createElement("button");
      element.textContent = label;
      element.className = className;
      element.dataset.key = `${vm.name}/${label}`;
      element.setAttribute("aria-label", `${label} ${vm.name}`);
      element.disabled = busy.has(vm.name);
      element.addEventListener("click", onClick);
      actions.append(element);
    };
    if (vm.status !== "creating") {
      for (const [action, { label, from }] of Object.entries(ACTIONS)) {
        if (from.includes(vm.status)) button(label, () => runPower(vm, action));
      }
      button("Edit", () => openForm(vm));
      if (vm.status !== "running") button("Delete", () => openDelete(vm), "quiet-danger");
    }
    cell("", actions);
    return row;
  }));
  if (focused) document.querySelector(`[data-key="${CSS.escape(focused)}"]`)?.focus();
  $("table").hidden = vms.length === 0;
  $("empty").hidden = vms.length > 0;
  const on = vms.filter((vm) => vm.status === "running").length;
  $("summary").textContent = `${vms.length} managed, ${on} powered on`;
}

async function refresh() {
  try {
    [info, vms] = await Promise.all([api("GET", "/info"), api("GET", "/vms")]);
    showError("offline", "");
    $("simulation").hidden = !info.simulation;
    render();
  } catch (error) {
    info = null;
    showError("offline", error.message);
    $("summary").textContent = "Not connected";
  }
  $("new").disabled = !info;
}

async function track(name, text, work) {
  busy.set(name, text);
  render();
  try {
    return await work();
  } finally {
    busy.delete(name);
    await refresh();
  }
}

async function runPower(vm, action) {
  const { confirm: question, busy: text, done } = ACTIONS[action];
  if (question && !confirm(question)) return;
  try {
    await track(vm.name, `${text}…`, () => api("POST", `/vms/${vm.name}/power/${action}`));
    toast(`${vm.name} ${done}.`);
  } catch (error) {
    toast(error.message, true);
  }
}

// ---- create and edit ----

function updateHints() {
  const { limits, sources } = info;
  const source = form.source.value;
  const templateDisk = !editing && source === "template" ? sources.template.disk_gb : 0;
  const lowestDisk = Math.ceil(Math.max(limits.disk_gb.min, editing?.disk_gb || 0, templateDisk || 0));
  $("cpu-hint").textContent = `${limits.cpu.min} to ${limits.cpu.max}`;
  $("ram_mb-hint").textContent = `${limits.ram_mb.min} to ${limits.ram_mb.max}`;
  $("disk_gb-hint").textContent = editing ? "Can only grow" : `${lowestDisk} to ${limits.disk_gb.max}`;
  if (!editing) {
    $("source-hint").textContent = sources[source].problem
      || (source === "iso" ? (sources.iso.automatic
        ? "Power on the VM and Ubuntu installs itself. This takes about 20 to 30 minutes."
        : "Power on the VM, then finish the Ubuntu installer in its window.")
        : "Copies the template. This can take a few minutes.");
  }
}

function openForm(vm = null) {
  if (!info) return;
  editing = vm;
  form.reset();
  showError("form-error", "");
  const locked = vm !== null && vm.status !== "stopped";
  $("form-title").textContent = vm ? `Edit ${vm.name}` : "New virtual machine";
  $("name-field").hidden = $("source-field").hidden = vm !== null;
  $("form-submit").textContent = vm ? "Save changes" : "Create VM";
  $("form-submit").disabled = locked;
  if (!vm) {
    $("form-note").textContent = `Guest operating system: ${info.guest_os}`;
  } else if (locked) {
    $("form-note").textContent = `This VM is ${vm.status}. ${info.hypervisor} fixes CPU, memory and disk when a VM starts, `
      + "so shut it down completely to change them.";
  } else {
    $("form-note").textContent = "After growing the disk, extend the partition inside Ubuntu to use the new space.";
  }
  for (const option of form.source.options) option.disabled = Boolean(info.sources[option.value].problem);
  form.source.value = info.sources.template.problem ? "iso" : "template";
  const values = vm || { cpu: 2, ram_mb: 4096, disk_gb: Math.max(25, Math.ceil(info.sources.template.disk_gb || 0)) };
  for (const key of RESOURCES) {
    form[key].value = values[key];
    form[key].disabled = locked;
  }
  updateHints();
  $("form-dialog").showModal();
}

function validate(values) {
  if (!editing && !/^[A-Za-z][A-Za-z0-9-]{1,38}[A-Za-z0-9]$/.test(values.name)) {
    return "The name must have 3 to 40 characters: letters, digits and hyphens, starting with a letter and not ending with a hyphen.";
  }
  if (!editing && vms.some((vm) => vm.name.toLowerCase() === values.name.toLowerCase())) {
    return `A VM named '${values.name}' already exists.`;
  }
  const labels = { cpu: "CPU", ram_mb: "RAM", disk_gb: "Disk" };
  for (const key of RESOURCES) {
    const { min, max } = info.limits[key];
    if (editing && values[key] === editing[key]) continue;
    if (!Number.isInteger(values[key]) || values[key] < min || values[key] > max) {
      return `${labels[key]} must be a whole number between ${min} and ${max}.`;
    }
  }
  return "";
}

form.source.addEventListener("change", updateHints);
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!info) return showError("form-error", "The host agent is not connected.");
  const values = Object.fromEntries(RESOURCES.map((key) => [key, form[key].value === "" ? NaN : Number(form[key].value)]));
  if (!editing) Object.assign(values, { name: form.name.value.trim(), source: form.source.value });
  const problem = validate(values);
  showError("form-error", problem);
  if (problem) return;

  const vm = editing;
  const submit = $("form-submit");
  const label = submit.textContent;
  submit.disabled = true;
  submit.textContent = vm ? "Saving…" : "Creating…";
  try {
    if (vm) await api("PATCH", `/vms/${vm.name}`, values);
    else await api("POST", "/vms", values);
    $("form-dialog").close();
    toast(vm ? `${vm.name} was updated.` : `${values.name} was created.`);
  } catch (error) {
    // The dialog may have been closed while waiting.
    if ($("form-dialog").open) showError("form-error", error.message);
    else toast(error.message, true);
  } finally {
    submit.disabled = false;
    submit.textContent = label;
    refresh();
  }
});

// ---- delete ----

function openDelete(vm) {
  deleting = vm;
  deleteForm.reset();
  showError("delete-error", "");
  $("delete-name").textContent = vm.name;
  $("delete-submit").disabled = true;
  $("delete-dialog").showModal();
}

deleteForm.confirm.addEventListener("input", () => {
  $("delete-submit").disabled = deleteForm.confirm.value !== deleting.name;
});
deleteForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const { name } = deleting;
  if (deleteForm.confirm.value !== name) return;
  $("delete-submit").disabled = true;
  try {
    await track(name, "Deleting…", () => api("DELETE", `/vms/${name}`, { confirm: name }));
    $("delete-dialog").close();
    toast(`${name} was deleted.`);
  } catch (error) {
    showError("delete-error", error.message);
    $("delete-submit").disabled = false;
  }
});

// ---- start ----

$("new").addEventListener("click", () => openForm());
for (const button of document.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => button.closest("dialog").close());
}
refresh();
setInterval(() => { if (!document.hidden && busy.size === 0) refresh(); }, 5000);
