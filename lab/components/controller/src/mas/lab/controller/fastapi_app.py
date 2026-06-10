"""
FastAPI server exposing mas-lab CLI commands as library-scoped REST endpoints.

Run via controller daemon:
    mas-lab control start --port 9000
    mas-lab serve -p 9000

Endpoints are scoped under /api/libraries/{library_name}/:
    /api/libraries/{name}/validate     — validate an agent or MAS manifest
    /api/libraries/{name}/run          — run an agent (single query)
    /api/libraries/{name}/run-mas      — run a MAS (single query)
    /api/libraries/{name}/tools        — list available tools
    /api/libraries/{name}/skills       — list available skills
    /api/libraries/{name}/overlays     — list overlay files
    /api/libraries/{name}/topologies   — list topology files
    /api/libraries/{name}/pipelines    — list pipeline files
    /api/libraries/{name}/benchmark/run — run a benchmark experiment
    /api/libraries/{name}/pipeline/run  — run an analysis pipeline
    /api/libraries/{name}/eval-output   — run LLM-as-judge evaluation

Job tracking:
    POST endpoints return a job_id. Use GET /api/jobs to list all jobs,
    GET /api/jobs/{job_id} to poll status, or DELETE /api/jobs/{job_id} to cancel.
    This allows a React client to recover state after a page refresh.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="MAS Lab API",
    description="REST interface for mas-lab CLI commands — library-scoped, sandboxed subprocess execution",
    version="0.3.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

LIBRARIES_DIR = Path(os.getenv(
    "MAS_LIBRARIES_DIR",
    str(Path.home() / "mas-lab"),
))

_manifest_store = None


@app.on_event("startup")
async def _log_registry_on_startup() -> None:
    """Emit discovery report once the API process starts."""
    try:
        store = _get_manifest_store()
        report = store._registry.discovery_report()
        logger.info("MAS Lab API startup discovery: %s", report)
    except Exception as exc:
        logger.warning("Startup discovery report failed: %s", exc)


def _get_manifest_store():
    """Lazy ManifestStore — discovers *.lab dirs and manifest_libraries."""
    global _manifest_store
    if _manifest_store is None:
        from mas.lab.controller.manifest_store import ManifestStore

        try:
            from mas.runtime.workspace_config import WorkspaceConfig

            ws = WorkspaceConfig.load()
        except Exception:
            ws = None
        _manifest_store = ManifestStore(ws)
    else:
        _manifest_store.refresh()
    return _manifest_store

MAX_TIMEOUT = 1200


# ═══════════════════════════════════════════════════════════════════════════════
# Job Tracking
# ═══════════════════════════════════════════════════════════════════════════════


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


@dataclass
class Job:
    id: str
    endpoint: str
    command: str
    status: JobStatus
    created_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    pid: Optional[int] = None
    exit_code: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    error: Optional[str] = None
    response: str = ""
    error_message: str = ""
    error_detail: str = ""
    session_id: str = ""
    request_body: dict = field(default_factory=dict)
    _proc: Optional[asyncio.subprocess.Process] = field(default=None, repr=False)
    _task: Optional[asyncio.Task] = field(default=None, repr=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "endpoint": self.endpoint,
            "command": self.command,
            "status": self.status.value,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "pid": self.pid,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "error": self.error,
            "response": self.response,
            "error_message": self.error_message,
            "error_detail": self.error_detail,
            "session_id": self.session_id,
            "request_body": self.request_body,
        }

    def to_summary(self) -> dict:
        return {
            "id": self.id,
            "endpoint": self.endpoint,
            "command": self.command,
            "status": self.status.value,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "pid": self.pid,
            "exit_code": self.exit_code,
        }


_jobs: dict[str, Job] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _run_job(
    job: Job,
    cmd: list[str],
    cwd: Path,
    timeout: int,
    env: dict,
    cleanup_paths: list[Path] | None = None,
) -> None:
    """Background coroutine that executes the command and updates the job."""
    job.status = JobStatus.RUNNING
    job.started_at = _now_iso()

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        job.pid = proc.pid
        job._proc = proc

        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)

        job.exit_code = proc.returncode
        job.stdout = stdout.decode(errors="replace")
        job.stderr = stderr.decode(errors="replace")
        job.status = JobStatus.COMPLETED if proc.returncode == 0 else JobStatus.FAILED
        if proc.returncode != 0:
            job.error = f"Command failed with exit code {proc.returncode}"

    except asyncio.TimeoutError:
        if job._proc:
            job._proc.kill()
            await job._proc.communicate()
        job.status = JobStatus.TIMEOUT
        job.error = f"Command timed out after {timeout}s"

    except asyncio.CancelledError:
        if job._proc and job._proc.returncode is None:
            job._proc.kill()
            await job._proc.communicate()
        job.status = JobStatus.CANCELLED
        job.error = "Job was cancelled"

    except FileNotFoundError:
        job.status = JobStatus.FAILED
        job.error = f"Command not found: {cmd[0]}. Ensure mas-runtime is on PATH."

    except Exception as exc:
        job.status = JobStatus.FAILED
        job.error = str(exc)

    finally:
        job.finished_at = _now_iso()
        job._proc = None
        if cleanup_paths:
            for p in cleanup_paths:
                p.unlink(missing_ok=True)


async def _run_agent_chat_job(
    job: Job,
    manifest_yaml: str,
    query: str,
    lib_dir: Path,
    flavour: Optional[str],
    session_id: str,
    timeout: int,
) -> None:
    """Background coroutine: run one agent turn in-process (no subprocess)."""
    from mas.lab.controller.agent_chat import run_agent_turn

    job.status = JobStatus.RUNNING
    job.started_at = _now_iso()

    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(
                run_agent_turn,
                manifest_yaml,
                query,
                base_dir=lib_dir,
                flavour=flavour,
                session_id=session_id,
            ),
            timeout=timeout,
        )
        job.response = result.response
        job.error_message = result.error_message
        job.error_detail = result.error_detail
        job.session_id = result.session_id

        if result.status == "ok":
            job.status = JobStatus.COMPLETED
            job.exit_code = 0
        else:
            job.status = JobStatus.FAILED
            job.exit_code = 1
            job.error = result.error_message

    except asyncio.TimeoutError:
        job.status = JobStatus.TIMEOUT
        job.error = f"Agent timed out after {timeout}s"
        job.error_message = job.error

    except asyncio.CancelledError:
        job.status = JobStatus.CANCELLED
        job.error = "Job was cancelled"
        job.error_message = job.error

    except Exception as exc:
        job.status = JobStatus.FAILED
        job.error = str(exc)
        job.error_message = str(exc)

    finally:
        job.finished_at = _now_iso()


def _submit_agent_chat_job(
    endpoint: str,
    manifest_yaml: str,
    query: str,
    lib_dir: Path,
    flavour: Optional[str] = None,
    session_id: Optional[str] = None,
    timeout: int = 60,
    request_body: dict | None = None,
) -> Job:
    """Create a chat job, launch in-process agent turn, return immediately."""
    sid = session_id or str(uuid.uuid4())

    job = Job(
        id=str(uuid.uuid4()),
        endpoint=endpoint,
        command=f"agent-chat({lib_dir.name})",
        status=JobStatus.PENDING,
        created_at=_now_iso(),
        session_id=sid,
        request_body=request_body or {},
    )
    _jobs[job.id] = job

    task = asyncio.create_task(
        _run_agent_chat_job(
            job, manifest_yaml, query, lib_dir, flavour, sid, timeout,
        )
    )
    job._task = task

    logger.info("Agent chat job %s submitted (session=%s)", job.id, sid)
    return job


def _submit_job(
    endpoint: str,
    cmd: list[str],
    cwd: Path,
    timeout: int = 60,
    env_override: dict[str, str] | None = None,
    request_body: dict | None = None,
    cleanup_paths: list[Path] | None = None,
) -> Job:
    """Create a job, launch it in the background, return immediately."""
    env = os.environ.copy()
    if env_override:
        env.update(env_override)

    job = Job(
        id=str(uuid.uuid4()),
        endpoint=endpoint,
        command=" ".join(cmd),
        status=JobStatus.PENDING,
        created_at=_now_iso(),
        request_body=request_body or {},
    )
    _jobs[job.id] = job

    task = asyncio.create_task(_run_job(job, cmd, cwd, timeout, env, cleanup_paths))
    job._task = task

    logger.info("Job %s submitted: %s", job.id, job.command)
    return job


async def _run_cli(
    cmd: list[str],
    cwd: Path,
    timeout: int = 60,
    env_override: dict[str, str] | None = None,
) -> dict:
    """Execute a CLI command synchronously (for quick operations like validate)."""
    env = os.environ.copy()
    if env_override:
        env.update(env_override)

    logger.info("Running: %s (cwd=%s)", " ".join(cmd), cwd)

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        raise HTTPException(
            status_code=504,
            detail=f"Command timed out after {timeout}s: {' '.join(cmd)}",
        )
    except FileNotFoundError:
        raise HTTPException(
            status_code=500,
            detail=f"Command not found: {cmd[0]}. Ensure mas-runtime is on PATH.",
        )

    result = {
        "exit_code": proc.returncode,
        "stdout": stdout.decode(errors="replace"),
        "stderr": stderr.decode(errors="replace"),
        "command": " ".join(cmd),
    }

    if proc.returncode != 0:
        result["error"] = f"Command failed with exit code {proc.returncode}"

    return result


# ─── Job management endpoints ─────────────────────────────────────────────────


@app.get("/api/jobs", tags=["Jobs"])
async def list_jobs(status: Optional[str] = None):
    """List all jobs. Optionally filter by status (running, completed, failed, etc.)."""
    jobs = _jobs.values()
    if status:
        jobs = [j for j in jobs if j.status.value == status]
    else:
        jobs = list(jobs)
    jobs.sort(key=lambda j: j.created_at, reverse=True)
    return {"jobs": [j.to_summary() for j in jobs]}


@app.get("/api/jobs/{job_id}", tags=["Jobs"])
async def get_job(job_id: str):
    """Get full details of a specific job (including stdout/stderr)."""
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    return job.to_dict()


@app.delete("/api/jobs/{job_id}", tags=["Jobs"])
async def cancel_job(job_id: str):
    """Cancel a running job."""
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    if job.status not in (JobStatus.PENDING, JobStatus.RUNNING):
        return {"message": f"Job already in terminal state: {job.status.value}"}
    if job._task and not job._task.done():
        job._task.cancel()
    return {"message": "Cancellation requested", "job_id": job_id}


@app.delete("/api/jobs", tags=["Jobs"])
async def clear_finished_jobs():
    """Remove all completed/failed/cancelled/timeout jobs from the list."""
    terminal = {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.TIMEOUT}
    to_remove = [jid for jid, j in _jobs.items() if j.status in terminal]
    for jid in to_remove:
        del _jobs[jid]
    return {"removed": len(to_remove)}


# ═══════════════════════════════════════════════════════════════════════════════
# Library helpers
# ═══════════════════════════════════════════════════════════════════════════════


def _get_library_path(library_name: str) -> Path:
    """Resolve a library name to its directory path."""
    store = _get_manifest_store()
    try:
        return store.library_root(library_name)
    except KeyError:
        pass
    lib_dir = LIBRARIES_DIR / library_name
    if not lib_dir.exists() or not lib_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Library '{library_name}' not found")
    return lib_dir


def _discover_tools(base_dir: Path) -> list[dict]:
    """Discover tools from a library directory.

    Checks two patterns:
      1. infra/*.yaml files with kind: ToolProvider -> keys in spec.tools
      2. tools/*.tool.yaml (kind: Tool) -> metadata.name + metadata.description
    """
    import yaml as _yaml

    tools: dict[str, str] = {}

    infra_dir = base_dir / "infra"
    if infra_dir.exists():
        for infra_file in infra_dir.glob("*.yaml"):
            with open(infra_file, encoding="utf-8") as f:
                data = _yaml.safe_load(f)
            if (data or {}).get("kind") == "ToolProvider":
                for name in (data or {}).get("spec", {}).get("tools", {}).keys():
                    tools.setdefault(name, "")

    tools_dir = base_dir / "tools"
    if tools_dir.exists():
        for tf in tools_dir.glob("*.tool.yaml"):
            with open(tf, encoding="utf-8") as f:
                data = _yaml.safe_load(f)
            meta = (data or {}).get("metadata", {})
            name = meta.get("name")
            if name:
                desc = meta.get("description", "")
                tools[name] = desc

    return sorted(
        [{"name": n, "description": d} for n, d in tools.items()],
        key=lambda t: t["name"],
    )


def _discover_skills(base_dir: Path) -> list[dict]:
    """Discover skills from a library directory.

    Skills follow the AgentSkills.io layout: skills/<name>/SKILL.md
    The SKILL.md may have YAML frontmatter with name and description,
    or just a markdown heading (first # line used as description).
    """
    import yaml as _yaml

    skills_dir = base_dir / "skills"
    if not skills_dir.exists():
        return []

    skills: list[dict] = []
    for skill_path in sorted(skills_dir.iterdir()):
        if not skill_path.is_dir():
            continue
        skill_md = skill_path / "SKILL.md"
        if not skill_md.exists():
            continue

        content = skill_md.read_text(encoding="utf-8")
        name = skill_path.name
        description = ""

        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:
                try:
                    frontmatter = _yaml.safe_load(parts[1])
                    if frontmatter:
                        name = frontmatter.get("name", name)
                        description = frontmatter.get("description", "").strip()
                except Exception:
                    pass

        if not description:
            for line in content.splitlines():
                if line.startswith("# "):
                    description = line[2:].strip()
                    break

        skills.append({"name": name, "description": description})

    return skills


# ═══════════════════════════════════════════════════════════════════════════════
# Library-scoped endpoints
# ═══════════════════════════════════════════════════════════════════════════════


@app.get("/api/registry", tags=["Registry"])
async def list_registry():
    """Unified lab + runtime registry catalog."""
    from mas.lab.controller.lab_registry import get_lab_registry

    ws = getattr(_get_manifest_store(), "_workspace", None)
    return {"registry": get_lab_registry(ws).catalog()}


@app.get("/api/defaults", tags=["Registry"])
async def get_defaults():
    """Agent and infra defaults (design pattern, model) for UI and playground."""
    from mas.lab.controller.lab_registry import get_lab_registry

    ws = getattr(_get_manifest_store(), "_workspace", None)
    reg = get_lab_registry(ws)
    return {
        "agent": reg.agent_defaults(),
        "default_model": reg.default_model(),
    }


@app.get("/api/libraries", tags=["Libraries"])
async def list_libraries():
    """List available MAS libraries."""
    import yaml as _yaml

    discovered = _get_manifest_store().libraries()
    if discovered:
        return {"libraries": discovered}

    libraries = []
    if not LIBRARIES_DIR.exists():
        return {"libraries": libraries}
    for lib_dir in sorted(LIBRARIES_DIR.iterdir()):
        if not lib_dir.is_dir() or not lib_dir.name.startswith("library-"):
            continue
        lib_yaml = lib_dir / "library.yaml"
        name = lib_dir.name
        description = ""
        if lib_yaml.exists():
            with open(lib_yaml, encoding="utf-8") as f:
                data = _yaml.safe_load(f)
            if data:
                name = data.get("name", lib_dir.name)
                description = data.get("description", "").strip()
        libraries.append({
            "dir": lib_dir.name,
            "name": name,
            "description": description,
        })
    return {"libraries": libraries}


# ─── Resource discovery ───────────────────────────────────────────────────────


@app.get("/api/libraries/{library_name}/tools", tags=["Libraries"])
async def list_library_tools(library_name: str):
    """List available tools for a specific library."""
    lib_dir = _get_library_path(library_name)
    return {"tools": _discover_tools(lib_dir)}


@app.get("/api/libraries/{library_name}/skills", tags=["Libraries"])
async def list_library_skills(library_name: str):
    """List available skills for a specific library."""
    lib_dir = _get_library_path(library_name)
    return {"skills": _discover_skills(lib_dir)}


@app.get("/api/libraries/{library_name}/topologies", tags=["Libraries"])
async def list_library_topologies(library_name: str):
    """List available topology manifests in a library."""
    lib_dir = _get_library_path(library_name)
    topo_dir = lib_dir / "topologies"
    if not topo_dir.exists():
        return {"topologies": []}
    files = sorted(f.name for f in topo_dir.glob("*.yaml"))
    return {"topologies": files}


@app.get("/api/discovery", tags=["Registry"])
async def get_discovery_report():
    """Paths scanned, libraries resolved, and runtime entry points (debug)."""
    store = _get_manifest_store()
    return store._registry.discovery_report()


@app.get("/api/libraries/{library_name}/config-files", tags=["Libraries"])
async def get_library_config_files(library_name: str):
    """Return infra, flavour, and workspace config files for the control panel."""
    return _get_manifest_store().config_files(library_name)


PIPELINE_STEP_TYPES_PRE_PATH = Path(__file__).parent / "schemas" / "pipeline-step-types-pre.json"
PIPELINE_STEP_TYPES_POST_PATH = Path(__file__).parent / "schemas" / "pipeline-step-types-post.json"


def _validate_pipeline_yaml(content: str) -> dict:
    """Validate pipeline YAML content against the JSON schema and check DAG integrity.

    Returns {"valid": True} or {"valid": False, "errors": [...]}.
    """
    import json
    import jsonschema
    import yaml as _yaml

    errors: list[str] = []

    try:
        doc = _yaml.safe_load(content)
    except _yaml.YAMLError as exc:
        return {"valid": False, "errors": [f"YAML parse error: {exc}"]}

    if not isinstance(doc, dict):
        return {"valid": False, "errors": ["Document must be a YAML mapping"]}

    # JSON Schema validation (mas-lab-bench package: pipeline-manifest.schema.json)
    try:
        from mas.lab.controller.schema_registry import read_schema_text

        _, schema_text = read_schema_text("pipeline")
        schema = json.loads(schema_text)
        jsonschema.validate(doc, schema)
    except jsonschema.ValidationError as exc:
        errors.append(f"Schema: {exc.message} (at {'/'.join(str(p) for p in exc.absolute_path)})")
    except Exception as exc:
        errors.append(f"Schema validation error: {exc}")

    # DAG integrity checks
    steps = (doc.get("spec") or {}).get("steps") or []
    step_names = {s["name"] for s in steps if "name" in s}
    seen: set[str] = set()
    for s in steps:
        name = s.get("name", "<unnamed>")
        if name in seen:
            errors.append(f"Duplicate step name: '{name}'")
        seen.add(name)
        for dep in s.get("depends_on", []):
            if dep not in step_names:
                errors.append(f"Step '{name}' depends on unknown step '{dep}'")
            if dep == name:
                errors.append(f"Step '{name}' depends on itself")

    # Cycle detection (topological sort)
    if not errors:
        adj: dict[str, list[str]] = {s["name"]: s.get("depends_on", []) for s in steps}
        visited: set[str] = set()
        in_stack: set[str] = set()

        def _has_cycle(node: str) -> bool:
            if node in in_stack:
                return True
            if node in visited:
                return False
            visited.add(node)
            in_stack.add(node)
            for dep in adj.get(node, []):
                if _has_cycle(dep):
                    return True
            in_stack.discard(node)
            return False

        for step_name in adj:
            if _has_cycle(step_name):
                errors.append("Dependency cycle detected in pipeline steps")
                break

    return {"valid": len(errors) == 0, "errors": errors}


@app.get("/api/libraries/{library_name}/pipelines", tags=["Libraries"])
async def list_library_pipelines(library_name: str):
    """List available pipeline definitions with metadata."""
    pipelines = _get_manifest_store().list_pipelines(library_name)
    return {"pipelines": pipelines}


# ─── Validate ─────────────────────────────────────────────────────────────────


class ValidateRequest(BaseModel):
    manifest_yaml: str = Field(
        ...,
        description="Full YAML manifest content to validate (agent or MAS)",
    )


@app.post("/api/libraries/{library_name}/validate", tags=["Libraries"])
async def validate_manifest(library_name: str, req: ValidateRequest):
    """Validate an agent or MAS manifest. Resolves refs relative to the library dir."""
    lib_dir = _get_library_path(library_name)

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".yaml", prefix="validate-", delete=False, dir=str(lib_dir)
    ) as f:
        f.write(req.manifest_yaml)
        tmp_path = Path(f.name)

    try:
        cmd = ["mas-runtime", "validate", "--no-resolve-refs", str(tmp_path)]
        result = await _run_cli(cmd, cwd=lib_dir)
        tmp_str = str(tmp_path)
        result["stdout"] = result["stdout"].replace(tmp_str, "").strip()
        result["stderr"] = result["stderr"].replace(tmp_str, "").strip()
        result["command"] = "mas-runtime validate"
        return result
    finally:
        tmp_path.unlink(missing_ok=True)


# ─── Overlay Validate ─────────────────────────────────────────────────────────


@app.post("/api/libraries/{library_name}/overlays/validate", tags=["Libraries"])
async def validate_overlay(library_name: str, req: ValidateRequest):
    """Validate a kind: Overlay overlay manifest.

    Uses the same schema (overlay.schema.yaml) regardless of whether the overlay
    is intended for mas-ctl run-mas or mas-lab benchmark run — the schema does
    not differentiate between the two usage contexts.
    """
    lib_dir = _get_library_path(library_name)
    errors = await _validate_overlay_content(req.manifest_yaml, lib_dir)
    if errors is None:
        return {"status": "OK Patch", "errors": []}
    raise HTTPException(status_code=422, detail=errors)


# ─── Overlay CRUD ─────────────────────────────────────────────────────────────


@app.get("/api/libraries/{library_name}/overlays", tags=["Libraries"])
async def list_library_overlays(library_name: str):
    """List available overlay files with name and description (includes nested lab modules)."""
    return {"overlays": _get_manifest_store().list_overlays(library_name)}


class SaveOverlayRequest(BaseModel):
    name: str = Field(..., description="Overlay name (used as filename, without .yaml)")
    content: str = Field(..., description="Full overlay YAML content")
    run_validation: bool = Field(default=True, description="Validate against schema before saving")


@app.post("/api/libraries/{library_name}/overlays", tags=["Libraries"], status_code=201)
async def create_overlay(library_name: str, req: SaveOverlayRequest):
    """Create a new overlay definition in the library's overlays/ directory."""
    lib_dir = _get_library_path(library_name)
    overlay_dir = lib_dir / "overlays"
    overlay_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{req.name}.yaml" if not req.name.endswith(".yaml") else req.name
    file_path = overlay_dir / filename

    if file_path.exists():
        raise HTTPException(status_code=409, detail=f"Overlay '{req.name}' already exists")

    if req.run_validation:
        result = await _validate_overlay_content(req.content, lib_dir)
        if result is not None:
            raise HTTPException(status_code=422, detail=result)

    file_path.write_text(req.content, encoding="utf-8")
    return {"name": req.name, "filename": filename}


@app.get("/api/libraries/{library_name}/overlays/{overlay_name}", tags=["Libraries"])
async def get_overlay(library_name: str, overlay_name: str):
    """Return the content of a specific overlay definition."""
    lib_dir = _get_library_path(library_name)
    filename = f"{overlay_name}.yaml" if not overlay_name.endswith(".yaml") else overlay_name
    file_path = lib_dir / "overlays" / filename

    if not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Overlay '{overlay_name}' not found")

    return {"name": overlay_name, "filename": filename, "content": file_path.read_text(encoding="utf-8")}


@app.put("/api/libraries/{library_name}/overlays/{overlay_name}", tags=["Libraries"])
async def update_overlay(library_name: str, overlay_name: str, req: SaveOverlayRequest):
    """Update an existing overlay definition. Supports rename via req.name."""
    lib_dir = _get_library_path(library_name)
    overlay_dir = lib_dir / "overlays"

    old_filename = f"{overlay_name}.yaml" if not overlay_name.endswith(".yaml") else overlay_name
    old_path = overlay_dir / old_filename

    if not old_path.exists():
        raise HTTPException(status_code=404, detail=f"Overlay '{overlay_name}' not found")

    new_filename = f"{req.name}.yaml" if not req.name.endswith(".yaml") else req.name
    new_path = overlay_dir / new_filename

    if req.name != overlay_name and new_path.exists():
        raise HTTPException(status_code=409, detail=f"Overlay '{req.name}' already exists")

    if req.run_validation:
        result = await _validate_overlay_content(req.content, lib_dir)
        if result is not None:
            raise HTTPException(status_code=422, detail=result)

    if old_path != new_path:
        old_path.unlink()
    new_path.write_text(req.content, encoding="utf-8")
    return {"name": req.name, "filename": new_filename}


@app.delete("/api/libraries/{library_name}/overlays/{overlay_name}", tags=["Libraries"])
async def delete_overlay(library_name: str, overlay_name: str):
    """Delete an overlay definition."""
    lib_dir = _get_library_path(library_name)
    filename = f"{overlay_name}.yaml" if not overlay_name.endswith(".yaml") else overlay_name
    file_path = lib_dir / "overlays" / filename

    if not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Overlay '{overlay_name}' not found")

    file_path.unlink()
    return {"deleted": overlay_name}


async def _validate_overlay_content(content: str, lib_dir: Path) -> list[str] | None:
    """Validate overlay YAML content. Returns error list or None if valid."""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".yaml", prefix="overlay-val-", delete=False, dir=str(lib_dir)
    ) as f:
        f.write(content)
        tmp_path = Path(f.name)

    try:
        cmd = [
            "mas-runtime", "validate", "--kind", "overlay",
            "--no-resolve-refs", str(tmp_path),
        ]
        result = await _run_cli(cmd, cwd=lib_dir)
        if result["exit_code"] == 0:
            return None
        stderr = result["stderr"].replace(str(tmp_path), "").strip()
        errors = [line.strip("- ").strip() for line in stderr.splitlines() if line.strip()]
        return errors or [result["stdout"] or "Validation failed"]
    finally:
        tmp_path.unlink(missing_ok=True)


# ─── Run Agent ────────────────────────────────────────────────────────────────


WEB_SEARCH_CACHE_DIR = Path.home() / ".mas-cache" / "web_search"


class RunAgentRequest(BaseModel):
    manifest_yaml: str = Field(..., description="Full agent YAML manifest content to run")
    query: str = Field(..., description="The question to send to the agent")
    flavour: Optional[str] = Field(
        default=None,
        description="Flavour name (e.g., 'local', 'mock', 'prod')",
    )
    session_id: Optional[str] = Field(
        default=None,
        description="Stable session id for multi-turn chat memory",
    )
    verbose: bool = Field(
        default=False,
        description="Deprecated: chat runs in-process without CLI stdout",
    )
    no_cache: bool = Field(default=True, description="Clear web search cache before running")
    timeout: int = Field(default=60, ge=1, le=MAX_TIMEOUT, description="Timeout in seconds")


@app.post("/api/libraries/{library_name}/run", tags=["Libraries"], status_code=202)
async def run_agent(library_name: str, req: RunAgentRequest):
    """Run an agent with a single query in-process. Returns a job_id for polling."""
    lib_dir = _get_library_path(library_name)

    if req.no_cache and WEB_SEARCH_CACHE_DIR.exists():
        import shutil
        shutil.rmtree(WEB_SEARCH_CACHE_DIR, ignore_errors=True)

    job = _submit_agent_chat_job(
        endpoint=f"/api/libraries/{library_name}/run",
        manifest_yaml=req.manifest_yaml,
        query=req.query,
        lib_dir=lib_dir,
        flavour=req.flavour,
        session_id=req.session_id,
        timeout=req.timeout,
        request_body={"query": req.query, "flavour": req.flavour},
    )
    return {
        "job_id": job.id,
        "status": job.status.value,
        "session_id": job.session_id,
        "command": job.command,
    }


# ─── Run Agent Multi-turn ─────────────────────────────────────────────────────


class MultiTurnRequest(BaseModel):
    manifest_yaml: str = Field(..., description="Full agent YAML manifest content to run")
    queries: list[str] = Field(
        ...,
        min_length=1,
        description="Ordered list of queries for a multi-turn conversation",
    )
    overlays: list[str] = Field(
        default_factory=list,
        description="Overlay filenames to apply (relative to library dir)",
    )
    flavour: Optional[str] = Field(default=None, description="Flavour name")
    verbose: bool = Field(default=True, description="Enable verbose output")
    timeout: int = Field(default=90, ge=1, le=MAX_TIMEOUT, description="Timeout in seconds")


@app.post("/api/libraries/{library_name}/run/multi-turn", tags=["Libraries"], status_code=202)
async def run_agent_multi_turn(library_name: str, req: MultiTurnRequest):
    """Run an agent with multiple sequential queries. Returns a job_id for polling."""
    lib_dir = _get_library_path(library_name)

    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".yaml", prefix="agent-mt-", delete=False, dir=str(lib_dir)
    )
    tmp.write(req.manifest_yaml)
    tmp.close()
    tmp_path = Path(tmp.name)

    cmd = ["mas-runtime", "run-agent", tmp_path.name]
    if req.verbose:
        cmd.append("-v")
    for ov in req.overlays:
        cmd += ["--overlay", ov]
    if req.flavour:
        cmd += ["--flavour", req.flavour]
    for q in req.queries:
        cmd += ["-q", q]
    job = _submit_job(
        endpoint=f"/api/libraries/{library_name}/run/multi-turn",
        cmd=cmd,
        cwd=lib_dir,
        timeout=req.timeout,
        request_body=req.model_dump(),
        cleanup_paths=[tmp_path],
    )
    return {"job_id": job.id, "status": job.status.value, "command": job.command}


# ─── Run MAS ──────────────────────────────────────────────────────────────────


class RunMASRequest(BaseModel):
    manifest_yaml: str = Field(..., description="Full MAS YAML manifest content to run")
    query: str = Field(..., description="The question to send to the MAS")
    overlays: list[str] = Field(
        default_factory=list,
        description="Overlay filenames to apply (relative to library dir)",
    )
    flavour: Optional[str] = Field(default=None, description="Flavour name")
    verbose: bool = Field(default=True, description="Enable verbose output")
    timeout: int = Field(default=90, ge=1, le=MAX_TIMEOUT, description="Timeout in seconds")


@app.post("/api/libraries/{library_name}/run-mas", tags=["Libraries"], status_code=202)
async def run_mas(library_name: str, req: RunMASRequest):
    """Run a MAS with a single query. Returns a job_id for polling."""
    lib_dir = _get_library_path(library_name)

    # Write temp file inside mas-resources/ so agent ref paths
    # (e.g. "qa mas v2/planner.yaml") resolve as siblings.
    mas_resources_dir = lib_dir / "mas-resources"
    mas_resources_dir.mkdir(parents=True, exist_ok=True)

    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".yaml", prefix="mas-run-", delete=False, dir=str(mas_resources_dir)
    )
    tmp.write(req.manifest_yaml)
    tmp.close()
    tmp_path = Path(tmp.name)

    cmd = ["mas-ctl", "run-mas", str(tmp_path.relative_to(lib_dir))]
    if req.verbose:
        cmd.append("-v")
    for ov in req.overlays:
        cmd += ["--overlay", ov]
    if req.flavour:
        cmd += ["--flavour", req.flavour]
    # Auto-inject infra refs so tool providers are discovered
    infra_dir = lib_dir / "infra"
    if infra_dir.is_dir():
        for infra_file in sorted(infra_dir.glob("*.yaml")):
            cmd += ["--infra-ref", str(infra_file)]
    cmd += ["-q", req.query]
    job = _submit_job(
        endpoint=f"/api/libraries/{library_name}/run-mas",
        cmd=cmd,
        cwd=lib_dir,
        timeout=req.timeout,
        request_body={"query": req.query, "flavour": req.flavour},
        cleanup_paths=[tmp_path],
    )
    return {"job_id": job.id, "status": job.status.value, "command": job.command}


# ─── Scenarios & Datasets ─────────────────────────────────────────────────────


@app.get("/api/libraries/{library_name}/scenarios", tags=["Libraries"])
async def list_scenarios(library_name: str):
    """List available MAS scenario files (*.yaml in mas-resources/)."""
    lib_dir = _get_library_path(library_name)
    resources_dir = lib_dir / "mas-resources"

    if not resources_dir.exists():
        return {"scenarios": []}

    scenarios = []
    for f in sorted(resources_dir.glob("*.yaml")):
        scenarios.append({
            "name": f.stem,
            "path": f"mas-resources/{f.name}",
        })
    return {"scenarios": scenarios}


@app.get("/api/libraries/{library_name}/datasets", tags=["Libraries"])
async def list_datasets(library_name: str):
    """List available dataset files (*.yaml, *.json in datasets/)."""
    import json as _json

    datasets = _get_manifest_store().list_datasets_meta(library_name)
    return {"datasets": datasets}


class SaveDatasetRequest(BaseModel):
    name: str = Field(..., description="Dataset filename (e.g. my-dataset.json)")
    content: str = Field(..., description="Full dataset JSON content")


def _ensure_json_ext(name: str) -> str:
    """Append .json extension if not already present."""
    if not name.endswith(".json"):
        return name + ".json"
    return name


@app.post("/api/libraries/{library_name}/datasets", tags=["Libraries"], status_code=201)
async def create_dataset(library_name: str, req: SaveDatasetRequest):
    """Create a new dataset file in the library's datasets/ directory."""
    lib_dir = _get_library_path(library_name)
    datasets_dir = lib_dir / "datasets"
    datasets_dir.mkdir(parents=True, exist_ok=True)

    filename = _ensure_json_ext(req.name)
    file_path = datasets_dir / filename

    if file_path.exists():
        raise HTTPException(status_code=409, detail=f"Dataset '{filename}' already exists")

    file_path.write_text(req.content, encoding="utf-8")
    return {"name": filename}


@app.get("/api/libraries/{library_name}/datasets/{dataset_name}", tags=["Libraries"])
async def get_dataset(library_name: str, dataset_name: str):
    """Return the content of a specific dataset."""
    lib_dir = _get_library_path(library_name)
    file_path = lib_dir / "datasets" / dataset_name
    if not file_path.exists() and not dataset_name.endswith(".json"):
        file_path = lib_dir / "datasets" / f"{dataset_name}.yaml"
    if not file_path.exists() and not dataset_name.endswith(".json"):
        file_path = lib_dir / "datasets" / f"{dataset_name}.json"

    if not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Dataset '{dataset_name}' not found")

    return {"name": file_path.name, "content": file_path.read_text(encoding="utf-8")}


@app.put("/api/libraries/{library_name}/datasets/{dataset_name}", tags=["Libraries"])
async def update_dataset(library_name: str, dataset_name: str, req: SaveDatasetRequest):
    """Update an existing dataset. Supports rename via req.name."""
    lib_dir = _get_library_path(library_name)
    datasets_dir = lib_dir / "datasets"

    dataset_name = _ensure_json_ext(dataset_name)
    new_name = _ensure_json_ext(req.name)

    old_path = datasets_dir / dataset_name
    if not old_path.exists():
        raise HTTPException(status_code=404, detail=f"Dataset '{dataset_name}' not found")

    new_path = datasets_dir / new_name
    if new_name != dataset_name and new_path.exists():
        raise HTTPException(status_code=409, detail=f"Dataset '{new_name}' already exists")

    if old_path != new_path:
        old_path.unlink()
    new_path.write_text(req.content, encoding="utf-8")
    return {"name": new_name}


@app.delete("/api/libraries/{library_name}/datasets/{dataset_name}", tags=["Libraries"])
async def delete_dataset(library_name: str, dataset_name: str):
    """Delete a dataset file."""
    lib_dir = _get_library_path(library_name)
    dataset_name = _ensure_json_ext(dataset_name)
    file_path = lib_dir / "datasets" / dataset_name

    if not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Dataset '{dataset_name}' not found")

    file_path.unlink()
    return {"deleted": dataset_name}


# ─── Benchmark ────────────────────────────────────────────────────────────────


class BenchmarkRunRequest(BaseModel):
    experiment_yaml: str = Field(
        ...,
        description="Full experiment YAML content, or a filename relative to the library dir",
    )
    progress: bool = Field(default=True, description="Show progress bar")
    max_runs: Optional[int] = Field(default=None, description="Override n_runs from config")
    force: bool = Field(default=True, description="Force a new run even if a previous exists")
    flavour: Optional[str] = Field(default=None, description="Flavour name")
    timeout: int = Field(default=MAX_TIMEOUT, ge=1, le=MAX_TIMEOUT, description="Timeout in seconds")


@app.post("/api/libraries/{library_name}/benchmark/run", tags=["Libraries"], status_code=202)
async def benchmark_run(library_name: str, req: BenchmarkRunRequest):
    """Run a benchmark experiment. Returns a job_id for polling."""
    lib_dir = _get_library_path(library_name)

    cleanup_paths: list[Path] = []

    # If the value looks like YAML content (has newlines), write to a temp file
    if "\n" in req.experiment_yaml:
        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".yaml", prefix="experiment-", delete=False, dir=str(lib_dir)
        )
        tmp.write(req.experiment_yaml)
        tmp.close()
        experiment_path = Path(tmp.name).name
        cleanup_paths.append(Path(tmp.name))
    else:
        experiment_path = req.experiment_yaml

    cmd = ["mas-lab", "benchmark", "run", experiment_path]
    if req.progress:
        cmd.append("--progress")
    if req.force:
        cmd.append("--force")
    if req.max_runs is not None:
        cmd += ["--max-runs", str(req.max_runs)]
    if req.flavour:
        cmd += ["--flavour", req.flavour]
    job = _submit_job(
        endpoint=f"/api/libraries/{library_name}/benchmark/run",
        cmd=cmd,
        cwd=lib_dir,
        timeout=req.timeout,
        request_body=req.model_dump(),
        cleanup_paths=cleanup_paths,
    )
    return {"job_id": job.id, "status": job.status.value, "command": job.command}


MAS_LAB_ROOT = Path(os.environ.get("MAS_LAB_ROOT", Path.home() / ".mas-lab"))


HIDDEN_FILES = {".DS_Store", ".run_ref", ".gitkeep"}


def _build_tree(root: Path, base: Path) -> list[dict]:
    """Recursively build a file/folder tree structure."""
    entries = []
    try:
        children_iter = sorted(root.iterdir())
    except (PermissionError, OSError):
        return entries
    for child in children_iter:
        if child.name in HIDDEN_FILES:
            continue
        rel = str(child.relative_to(base))
        try:
            if child.is_dir():
                children = _build_tree(child, base)
                entries.append({"name": child.name, "path": rel, "type": "directory", "children": children})
            else:
                entries.append({"name": child.name, "path": rel, "type": "file", "size": child.stat().st_size})
        except (FileNotFoundError, PermissionError, OSError):
            entries.append({"name": child.name, "path": rel, "type": "file", "size": 0})
    return entries


@app.get("/api/experiments", tags=["Benchmark"])
async def list_experiments():
    """List all experiment runs with metadata."""
    labs_dir = MAS_LAB_ROOT / "labs"
    if not labs_dir.exists():
        return {"experiments": []}

    experiments = []
    for d in sorted(labs_dir.iterdir()):
        if not d.is_dir():
            continue
        entry: dict = {"name": d.name}
        meta_file = d / "metadata.yaml"
        if meta_file.exists():
            import yaml
            meta = yaml.safe_load(meta_file.read_text(encoding="utf-8"))
            entry["status"] = meta.get("status", "unknown")
            entry["description"] = meta.get("experiment_description", "")
            entry["started_at"] = meta.get("started_at")
            entry["completed_at"] = meta.get("completed_at")
            entry["duration_seconds"] = meta.get("duration_seconds")
            entry["n_scenarios"] = meta.get("n_scenarios")
            entry["completed_scenarios"] = meta.get("completed_scenarios")
            entry["failed_scenarios"] = meta.get("failed_scenarios")
        experiments.append(entry)
    return {"experiments": experiments}


@app.get("/api/experiments/definitions", tags=["Libraries"])
async def list_all_experiment_definitions():
    """All experiment definitions across discovered libraries."""
    experiments = _get_manifest_store()._registry.list_all_experiments()
    return {"experiments": experiments}


@app.get("/api/experiments/{experiment_name}", tags=["Benchmark"])
async def get_experiment(experiment_name: str):
    """Return experiment metadata and file tree."""
    exp_dir = MAS_LAB_ROOT / "labs" / experiment_name
    if not exp_dir.exists() or not exp_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Experiment '{experiment_name}' not found")

    metadata = {}
    meta_file = exp_dir / "metadata.yaml"
    if meta_file.exists():
        import yaml
        metadata = yaml.safe_load(meta_file.read_text(encoding="utf-8"))

    tree = _build_tree(exp_dir, exp_dir)

    return {
        "name": experiment_name,
        "metadata": metadata,
        "tree": tree,
    }


@app.get("/api/experiments/{experiment_name}/file", tags=["Benchmark"])
async def get_experiment_file(experiment_name: str, path: str):
    """Read a file from an experiment's output directory.

    Pass the relative path as a query parameter, e.g.
    ``?path=metrics/answer_relevancy.csv``
    """
    from fastapi.responses import FileResponse

    exp_dir = MAS_LAB_ROOT / "labs" / experiment_name
    if not exp_dir.exists():
        raise HTTPException(status_code=404, detail=f"Experiment '{experiment_name}' not found")

    file_path = (exp_dir / path).resolve()
    # Allow paths inside the experiment dir or the trace cache (symlinked runs)
    allowed_roots = [str(exp_dir.resolve()), str((MAS_LAB_ROOT / "data").resolve())]
    if not any(str(file_path).startswith(root) for root in allowed_roots):
        raise HTTPException(status_code=403, detail="Path traversal not allowed")
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {path}")

    # For text files, return content inline; for others, return as download
    text_suffixes = {".json", ".jsonl", ".yaml", ".yml", ".csv", ".txt", ".html", ".md", ".fingerprint"}
    if file_path.suffix in text_suffixes:
        content = file_path.read_text(encoding="utf-8")
        return {"path": path, "content": content}

    return FileResponse(file_path, filename=file_path.name)


@app.delete("/api/experiments/{experiment_name}", tags=["Benchmark"])
async def delete_experiment(experiment_name: str):
    """Delete an experiment's results and clear the trace cache."""
    import shutil

    exp_dir = MAS_LAB_ROOT / "labs" / experiment_name
    if not exp_dir.exists() or not exp_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Experiment '{experiment_name}' not found")

    shutil.rmtree(exp_dir)

    cache_dir = MAS_LAB_ROOT / "data" / "trace-cache"
    cache_cleared = False
    if cache_dir.exists():
        shutil.rmtree(cache_dir)
        cache_cleared = True

    return {
        "deleted": experiment_name,
        "experiment_path": str(exp_dir),
        "trace_cache_cleared": cache_cleared,
    }


# ─── Pipeline ─────────────────────────────────────────────────────────────────


class PipelineRunRequest(BaseModel):
    pipeline_yaml: str = Field(
        default="pipelines/full-pipeline-topology-comparison.yaml",
        description="Pipeline YAML path (relative to library dir)",
    )
    only: list[str] = Field(
        default_factory=list,
        description="Run only these steps (e.g., ['extract', 'evaluate'])",
    )
    timeout: int = Field(default=MAX_TIMEOUT, ge=1, le=MAX_TIMEOUT, description="Timeout in seconds")


@app.post("/api/libraries/{library_name}/pipeline/run", tags=["Libraries"], status_code=202)
async def pipeline_run(library_name: str, req: PipelineRunRequest):
    """Run an analysis pipeline. Returns a job_id for polling."""
    lib_dir = _get_library_path(library_name)

    cleanup_paths: list[Path] = []

    # Support inline YAML content (has newlines) or a filename
    if "\n" in req.pipeline_yaml:
        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".yaml", prefix="pipeline-", delete=False, dir=str(lib_dir)
        )
        tmp.write(req.pipeline_yaml)
        tmp.close()
        pipeline_path = Path(tmp.name).name
        cleanup_paths.append(Path(tmp.name))
    else:
        pipeline_path = req.pipeline_yaml

    cmd = ["mas-lab", "benchmark", "pipeline", "run", pipeline_path]
    if req.only:
        cmd += ["--only"] + req.only
    job = _submit_job(
        endpoint=f"/api/libraries/{library_name}/pipeline/run",
        cmd=cmd,
        cwd=lib_dir,
        timeout=req.timeout,
        request_body=req.model_dump(),
        cleanup_paths=cleanup_paths,
    )
    return {"job_id": job.id, "status": job.status.value, "command": job.command}


# ─── Pipeline Validate & CRUD ────────────────────────────────────────────────


@app.post("/api/libraries/{library_name}/pipelines/validate", tags=["Libraries"])
async def validate_pipeline(library_name: str, req: ValidateRequest):
    """Validate a pipeline manifest against the schema and check DAG integrity."""
    _get_library_path(library_name)
    result = _validate_pipeline_yaml(req.manifest_yaml)
    if result["valid"]:
        return {"status": "OK Pipeline", "errors": []}
    raise HTTPException(status_code=422, detail=result["errors"])


class SavePipelineRequest(BaseModel):
    name: str = Field(..., description="Pipeline name (used as filename, without .yaml)")
    content: str = Field(..., description="Full pipeline YAML content")
    run_validation: bool = Field(default=True, description="Validate against schema before saving")


@app.post("/api/libraries/{library_name}/pipelines", tags=["Libraries"], status_code=201)
async def create_pipeline(library_name: str, req: SavePipelineRequest):
    """Create a new pipeline definition in the library's pipelines/ directory."""
    lib_dir = _get_library_path(library_name)
    pipe_dir = lib_dir / "pipelines"
    pipe_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{req.name}.yaml" if not req.name.endswith(".yaml") else req.name
    file_path = pipe_dir / filename

    if file_path.exists():
        raise HTTPException(status_code=409, detail=f"Pipeline '{req.name}' already exists")

    if req.run_validation:
        result = _validate_pipeline_yaml(req.content)
        if not result["valid"]:
            raise HTTPException(status_code=422, detail=result["errors"])

    file_path.write_text(req.content, encoding="utf-8")
    return {"name": req.name, "filename": filename}


@app.get("/api/libraries/{library_name}/pipelines/{pipeline_name}", tags=["Libraries"])
async def get_pipeline(library_name: str, pipeline_name: str):
    """Return the content of a specific pipeline definition."""
    lib_dir = _get_library_path(library_name)
    filename = f"{pipeline_name}.yaml" if not pipeline_name.endswith(".yaml") else pipeline_name
    file_path = lib_dir / "pipelines" / filename

    if not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Pipeline '{pipeline_name}' not found")

    return {"name": pipeline_name, "filename": filename, "content": file_path.read_text(encoding="utf-8")}


@app.put("/api/libraries/{library_name}/pipelines/{pipeline_name}", tags=["Libraries"])
async def update_pipeline(library_name: str, pipeline_name: str, req: SavePipelineRequest):
    """Update an existing pipeline definition. Supports rename via req.name."""
    lib_dir = _get_library_path(library_name)
    pipe_dir = lib_dir / "pipelines"

    old_filename = f"{pipeline_name}.yaml" if not pipeline_name.endswith(".yaml") else pipeline_name
    old_path = pipe_dir / old_filename

    if not old_path.exists():
        raise HTTPException(status_code=404, detail=f"Pipeline '{pipeline_name}' not found")

    new_filename = f"{req.name}.yaml" if not req.name.endswith(".yaml") else req.name
    new_path = pipe_dir / new_filename

    if req.name != pipeline_name and new_path.exists():
        raise HTTPException(status_code=409, detail=f"Pipeline '{req.name}' already exists")

    if req.run_validation:
        result = _validate_pipeline_yaml(req.content)
        if not result["valid"]:
            raise HTTPException(status_code=422, detail=result["errors"])

    if old_path != new_path:
        old_path.unlink()
    new_path.write_text(req.content, encoding="utf-8")
    return {"name": req.name, "filename": new_filename}


@app.delete("/api/libraries/{library_name}/pipelines/{pipeline_name}", tags=["Libraries"])
async def delete_pipeline(library_name: str, pipeline_name: str):
    """Delete a pipeline definition."""
    lib_dir = _get_library_path(library_name)
    filename = f"{pipeline_name}.yaml" if not pipeline_name.endswith(".yaml") else pipeline_name
    file_path = lib_dir / "pipelines" / filename

    if not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Pipeline '{pipeline_name}' not found")

    file_path.unlink()
    return {"deleted": pipeline_name}


# ─── Experiments CRUD ──────────────────────────────────────────────────────────


@app.get("/api/libraries/{library_name}/experiments", tags=["Libraries"])
async def list_library_experiments(library_name: str):
    """List available experiment definitions with metadata."""
    experiments = _get_manifest_store().list_experiments(library_name)
    return {"experiments": experiments}


class SaveExperimentRequest(BaseModel):
    name: str = Field(..., description="Experiment name (used as filename, without .yaml)")
    content: str = Field(..., description="Full experiment YAML content")


@app.post("/api/libraries/{library_name}/experiments", tags=["Libraries"], status_code=201)
async def create_experiment(library_name: str, req: SaveExperimentRequest):
    """Create a new experiment definition in the library's experiments/ directory."""
    lib_dir = _get_library_path(library_name)
    exp_dir = lib_dir / "experiments"
    exp_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{req.name}.yaml" if not req.name.endswith(".yaml") else req.name
    file_path = exp_dir / filename

    if file_path.exists():
        raise HTTPException(status_code=409, detail=f"Experiment '{req.name}' already exists")

    file_path.write_text(req.content, encoding="utf-8")
    return {"name": req.name, "filename": filename}


@app.get("/api/libraries/{library_name}/experiments/{experiment_name}", tags=["Libraries"])
async def get_experiment(library_name: str, experiment_name: str):
    """Return the content of a specific experiment definition."""
    store = _get_manifest_store()
    lib_dir = _get_library_path(library_name)
    filename = f"{experiment_name}.yaml" if not experiment_name.endswith(".yaml") else experiment_name
    candidates = [
        lib_dir / "experiments" / filename,
        lib_dir / filename,
    ]
    candidates.extend(
        p for p in store._registry._iter_experiment_files(lib_dir)
        if p.name == filename or p.stem == experiment_name
    )
    file_path = next((p for p in candidates if p.exists()), None)

    if file_path is None:
        raise HTTPException(status_code=404, detail=f"Experiment '{experiment_name}' not found")

    return {
        "name": experiment_name,
        "filename": file_path.name,
        "content": file_path.read_text(encoding="utf-8"),
    }


@app.put("/api/libraries/{library_name}/experiments/{experiment_name}", tags=["Libraries"])
async def update_experiment(library_name: str, experiment_name: str, req: SaveExperimentRequest):
    """Update an existing experiment definition. Supports rename via req.name."""
    lib_dir = _get_library_path(library_name)
    exp_dir = lib_dir / "experiments"

    old_filename = f"{experiment_name}.yaml" if not experiment_name.endswith(".yaml") else experiment_name
    old_path = exp_dir / old_filename

    if not old_path.exists():
        raise HTTPException(status_code=404, detail=f"Experiment '{experiment_name}' not found")

    new_filename = f"{req.name}.yaml" if not req.name.endswith(".yaml") else req.name
    new_path = exp_dir / new_filename

    if req.name != experiment_name and new_path.exists():
        raise HTTPException(status_code=409, detail=f"Experiment '{req.name}' already exists")

    if old_path != new_path:
        old_path.unlink()
    new_path.write_text(req.content, encoding="utf-8")
    return {"name": req.name, "filename": new_filename}


@app.delete("/api/libraries/{library_name}/experiments/{experiment_name}", tags=["Libraries"])
async def delete_experiment(library_name: str, experiment_name: str):
    """Delete an experiment definition."""
    lib_dir = _get_library_path(library_name)
    filename = f"{experiment_name}.yaml" if not experiment_name.endswith(".yaml") else experiment_name
    file_path = lib_dir / "experiments" / filename

    if not file_path.exists():
        raise HTTPException(status_code=404, detail=f"Experiment '{experiment_name}' not found")

    file_path.unlink()
    return {"deleted": experiment_name}


# ─── Eval Output ──────────────────────────────────────────────────────────────


class EvalOutputRequest(BaseModel):
    events_file: str = Field(
        ...,
        description="Path to events.jsonl (relative to library dir or absolute)",
    )
    metrics: list[str] = Field(
        default=["AnswerRelevancyMetric"],
        description="Metric names to compute",
    )
    model: str = Field(default="azure/gpt-4o", description="LLM judge model")
    timeout: int = Field(default=90, ge=1, le=MAX_TIMEOUT, description="Timeout in seconds")


@app.post("/api/libraries/{library_name}/eval-output", tags=["Libraries"], status_code=202)
async def eval_output(library_name: str, req: EvalOutputRequest):
    """Run LLM-as-judge evaluation on an events file. Returns a job_id for polling."""
    lib_dir = _get_library_path(library_name)

    cmd = [
        "mas-lab", "eval-output",
        req.events_file,
        "--metrics", ",".join(req.metrics),
        "--model", req.model,
    ]
    job = _submit_job(
        endpoint=f"/api/libraries/{library_name}/eval-output",
        cmd=cmd,
        cwd=lib_dir,
        timeout=req.timeout,
        request_body=req.model_dump(),
    )
    return {"job_id": job.id, "status": job.status.value, "command": job.command}


# ─── MAS Resources ────────────────────────────────────────────────────────────
#
# Layout on disk (compatible with configs_dir for benchmark runner):
#
#   mas-resources/
#     moderator.yaml              ← MAS manifest (scenario file, named after MAS)
#     linear.yaml                 ← MAS manifest
#     moderator/                  ← agent YAMLs referenced by moderator.yaml
#       itinerary-agent.yaml
#       schedule-agent.yaml
#     linear/
#       agent1.yaml


class SaveMASResourceRequest(BaseModel):
    mas_name: str = Field(..., description="MAS name (becomes both the .yaml filename and agent subfolder name)")
    mas_yaml: str = Field(..., description="MAS manifest YAML content")
    agents: dict[str, str] = Field(
        default_factory=dict,
        description="Map of agent name → agent YAML content (stored in mas_name/ subfolder)",
    )


def _write_mas_resource(resources_dir: Path, mas_name: str, mas_yaml: str, agents: dict[str, str]) -> dict:
    """Write a MAS manifest + agent files to disk. Returns summary."""
    resources_dir.mkdir(parents=True, exist_ok=True)

    mas_file = resources_dir / f"{mas_name}.yaml"
    mas_file.write_text(mas_yaml, encoding="utf-8")

    created_agents = []
    if agents:
        agents_dir = resources_dir / mas_name
        agents_dir.mkdir(parents=True, exist_ok=True)
        for agent_name, agent_content in agents.items():
            filename = f"{agent_name}.yaml" if not agent_name.endswith(".yaml") else agent_name
            (agents_dir / filename).write_text(agent_content, encoding="utf-8")
            created_agents.append(filename)

    return {
        "mas_name": mas_name,
        "mas_file": f"{mas_name}.yaml",
        "agents": sorted(created_agents),
    }


@app.post("/api/libraries/{library_name}/mas-resources", tags=["Libraries"], status_code=201)
async def save_mas_resource(library_name: str, req: SaveMASResourceRequest):
    """Save a MAS manifest + agent files under mas-resources/."""
    lib_dir = _get_library_path(library_name)
    resources_dir = lib_dir / "mas-resources"
    mas_file = resources_dir / f"{req.mas_name}.yaml"

    if mas_file.exists():
        raise HTTPException(
            status_code=409,
            detail=f"MAS resource '{req.mas_name}' already exists",
        )

    result = _write_mas_resource(resources_dir, req.mas_name, req.mas_yaml, req.agents)
    return result


@app.put("/api/libraries/{library_name}/mas-resources/{old_mas_name}", tags=["Libraries"])
async def update_mas_resource(library_name: str, old_mas_name: str, req: SaveMASResourceRequest):
    """Replace a MAS resource: remove old files, write new ones."""
    import shutil

    lib_dir = _get_library_path(library_name)
    resources_dir = lib_dir / "mas-resources"
    old_file = resources_dir / f"{old_mas_name}.yaml"
    old_agents_dir = resources_dir / old_mas_name

    if not old_file.exists():
        raise HTTPException(
            status_code=404,
            detail=f"MAS resource '{old_mas_name}' not found",
        )

    if req.mas_name != old_mas_name:
        new_file = resources_dir / f"{req.mas_name}.yaml"
        if new_file.exists():
            raise HTTPException(
                status_code=409,
                detail=f"MAS resource '{req.mas_name}' already exists",
            )

    old_file.unlink()
    if old_agents_dir.exists():
        shutil.rmtree(old_agents_dir)

    result = _write_mas_resource(resources_dir, req.mas_name, req.mas_yaml, req.agents)
    return result


@app.get("/api/libraries/{library_name}/mas-resources", tags=["Libraries"])
async def list_mas_resources(library_name: str):
    """List all MAS resources with their manifests and agents."""
    return {"mas_resources": _get_manifest_store().collect_mas_resources(library_name)}


@app.get("/api/libraries/{library_name}/mas-resources/{mas_name}", tags=["Libraries"])
async def get_mas_resource(library_name: str, mas_name: str):
    """Return a single MAS resource (manifest + agents)."""
    resources = _get_manifest_store().collect_mas_resources(library_name)
    entry = resources.get(mas_name)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail=f"MAS resource '{mas_name}' not found",
        )

    return {
        "mas_name": mas_name,
        "mas_yaml": entry["mas_yaml"],
        "agents": entry.get("agents", {}),
    }


@app.delete("/api/libraries/{library_name}/mas-resources/{mas_name}", tags=["Libraries"])
async def delete_mas_resource(library_name: str, mas_name: str):
    """Delete a MAS resource (manifest file + agents subfolder)."""
    import shutil

    lib_dir = _get_library_path(library_name)
    resources_dir = lib_dir / "mas-resources"
    mas_file = resources_dir / f"{mas_name}.yaml"
    agents_dir = resources_dir / mas_name

    if not mas_file.exists():
        raise HTTPException(
            status_code=404,
            detail=f"MAS resource '{mas_name}' not found",
        )

    mas_file.unlink()
    if agents_dir.exists():
        shutil.rmtree(agents_dir)
    return {"deleted": mas_name}


# ═══════════════════════════════════════════════════════════════════════════════
# Health & Info
# ═══════════════════════════════════════════════════════════════════════════════


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/api/health")
async def api_health():
    return {"status": "ok"}


@app.get("/api/info")
async def info():
    """Return server configuration and paths."""
    return {
        "libraries_dir": str(LIBRARIES_DIR),
        "libraries_dir_exists": LIBRARIES_DIR.exists(),
    }


@app.get("/api/schemas", tags=["Schemas"])
async def list_manifest_schemas():
    """List manifest schemas resolved from installed packages (runtime, bench, core).

    mas-lab-ui should fetch schemas here instead of bundling copies.
    """
    from mas.lab.controller.schema_registry import list_schemas

    return {"schemas": list_schemas()}


@app.get("/api/schemas/{schema_id}", tags=["Schemas"])
async def get_manifest_schema(schema_id: str, format: str | None = None):
    """Return a manifest schema file (YAML or JSON) by registry id.

    Query ``format=json`` converts YAML schemas to JSON for tools that expect
    ``application/json``. mas-lab-ui should fetch YAML and parse with js-yaml
    (same as bundled ``src/schemas/*.yaml``); no conversion required for Ajv.
    """
    import json as _json

    import yaml as _yaml
    from fastapi.responses import PlainTextResponse

    from mas.lab.controller.schema_registry import read_schema_text

    try:
        entry, text = read_schema_text(schema_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown schema: {schema_id}")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    want_json = (format or "").strip().lower() == "json"
    if want_json and entry.format == "yaml":
        text = _json.dumps(_yaml.safe_load(text), indent=2)
        media = "application/json"
    elif entry.format == "json" or want_json:
        media = "application/json"
    else:
        media = "text/yaml"
    return PlainTextResponse(content=text, media_type=media)


@app.get("/api/pipeline-step-types")
async def get_pipeline_step_types(phase: str | None = None):
    """Return the registry of all pipeline step types with config schemas for the React UI.

    Query params:
        phase: "pre" | "post" — return only pre-phase or post-phase step types.
               If omitted, returns the post-phase step types.
    """
    import json as _json
    if phase == "pre":
        path = PIPELINE_STEP_TYPES_PRE_PATH
    else:
        path = PIPELINE_STEP_TYPES_POST_PATH
    return _json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/metrics/eval", tags=["Pipelines"])
async def get_eval_metrics():
    """Return available metrics for the annotate_metrics pipeline step.

    Keys are the metric_class values to use in pipeline YAML config.
    Values are human-readable display names.
    Used by step type: annotate_metrics (config.metric_class).
    """
    return {
        "mas.lab.dataset.evaluator.AnswerRelevancyMetric": "Answer Relevancy",
        "mas.lab.dataset.evaluator.BiasMetric": "Bias",
    }


@app.get("/api/metrics/mce", tags=["Pipelines"])
async def get_mce_metrics():
    """Return available MCE metrics for eval_mce_batch / eval_mce_neo4j_batch steps.

    Keys are the metric name strings to use in pipeline YAML config.metrics array.
    Values are human-readable display names.
    Used by step types: eval_mce_batch, eval_mce_neo4j_batch (config.metrics).
    """
    return {
        "answer_relevancy": "Answer Relevancy",
        "goal_success_rate": "Goal Success Rate",
        "groundedness": "Groundedness",
        "response_completeness": "Response Completeness",
        "task_delegation": "Task Delegation Accuracy",
        "tool_utilization_accuracy": "Tool Utilization Accuracy",
        "duration": "Duration",
    }
