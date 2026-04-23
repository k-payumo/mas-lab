from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from typing import Optional, Dict, Any

from mas.lab.components.executor import AgentExecutor, InProcessExecutor, LocalExecutor, ExecutionContext
from mas.lab.components.package import MASPackage

logger = logging.getLogger("osi.mas_controller")
REPO_ROOT = Path(__file__).resolve().parents[3]
PID_FILE = REPO_ROOT / "logs" / "mas_lab_pids.json"

class MASController:
    """
    Manages the lifecycle of a specific MAS execution.
    Responsible for starting, stopping, and monitoring agents/runtimes.
    """
    
    def __init__(self):
        # Executors
        self.executor_lib = InProcessExecutor()
        self.executor_cli = LocalExecutor(pid_file=PID_FILE) # Fallback
        self._active_executor: AgentExecutor = self.executor_lib
        
        self.current_run_id: Optional[str] = None
        self.active_context: Optional[ExecutionContext] = None
        self.current_package: Optional[MASPackage] = None

    @property
    def executor(self) -> AgentExecutor:
        return self._active_executor

    def set_package(self, pkg: MASPackage) -> None:
        self.current_package = pkg

    def start(
        self, 
        pkg: MASPackage | None = None,
        prompt: Optional[str] = None, 
        scenario_id: Optional[str] = None,
        config_overrides: Optional[dict] = None,
        env_vars: Optional[dict] = None
    ) -> str:
        """Start the MAS."""
        target_pkg = pkg or self.current_package
        if not target_pkg:
            raise RuntimeError("No package specified for execution.")
        
        # Stop previous if running
        if self.current_run_id and self.is_running(self.current_run_id):
            self.stop(self.current_run_id)

        self.current_run_id = str(uuid.uuid4())
        
        # Prepare Logging Directory
        import datetime
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        run_name = f"{timestamp}_{self.current_run_id[:8]}"
        
        # We assume common output root at user's workspace root or MAS root
        # Ideally this should be configurable. For now, using MAS root / output
        output_root = target_pkg.path / "output"
        run_dir = output_root / run_name
        run_dir.mkdir(parents=True, exist_ok=True)
        
        feed_path = run_dir / "logs" / "ui_feed.jsonl"
        output_path = run_dir / "traces" / "events.jsonl"
        
        # Prepare Environment
        env = os.environ.copy()
        env.update(env_vars or {})
        env["MAS_PROMPT"] = prompt or ""
        if scenario_id:
            env["MAS_SCENARIO"] = scenario_id
        env["UI_RUN_ID"] = self.current_run_id
        
        # Inject standard logging paths for the agent to pickup
        env["MAS_LOG_FEED"] = str(feed_path)
        env["MAS_LOG_TRACE"] = str(output_path)
        env["MAS_RUN_DIR"] = str(run_dir)
        
        # Resolve config for Library Execution
        entry = target_pkg.get_library_entry()
        command = target_pkg.get_command()
        use_cli = entry is None
        if use_cli:
            logger.warning("Project does not support library execution mode; falling back to CLI.")
            
        # Load Config Logic
        config_data = {}
        config_path = ""
        
        manifest_path = target_pkg.manifest_path
        if manifest_path and manifest_path.exists():
            try:
                import json
                config_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                config_path = str(manifest_path)
            except Exception as e:
                logger.error(f"Failed to load manifest: {e}")
        
        if config_overrides:
            config_data.update(config_overrides)
            
        kwargs = {
            "config": config_data,
            "config_path": config_path,
            "prompt": prompt,
            "user_model": env.get("MAS_USER_MODEL", "manual"),
            "scenario": scenario_id
        }
        
        ctx = ExecutionContext(
            run_id=self.current_run_id,
            env=env,
            cwd=str(target_pkg.path),
            command=command if use_cli else [],
            entry_point=None if use_cli else entry,
            kwargs=None if use_cli else kwargs,
        )
        
        self.active_context = ctx
        self._active_executor = self.executor_cli if use_cli else self.executor_lib
        logger.info(f"Starting MAS run {self.current_run_id} via {'CLI' if use_cli else entry}")
        self.executor.start(ctx)
        
        return self.current_run_id

    def stop(self, run_id: Optional[str] = None) -> None:
        target = run_id or self.current_run_id
        if target:
            logger.info(f"Stopping execution {target}")
            self.executor.stop(target)

    def is_running(self, run_id: Optional[str] = None) -> bool:
        target = run_id or self.current_run_id
        if not target: return False
        return self.executor.is_running(target)

    def get_status(self) -> dict:
        return {
            "run_id": self.current_run_id,
            "is_running": self.is_running(),
            "package": self.current_package.metadata.name if self.current_package else None
        }
