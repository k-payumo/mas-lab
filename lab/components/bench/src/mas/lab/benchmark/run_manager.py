"""Benchmark run manager for stateful benchmark execution.

Manages benchmark runs with:
- Unique UUID and timestamp per run
- Persistent metadata and state
- Resume capability for interrupted runs
- List and show commands for run management
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Dict, Any
import logging

from mas.lab import paths as _paths

from mas.lab.benchmark.metadata import (
    BenchmarkMetadata,
    BenchmarkState,
    BenchmarkStatus,
    ScenarioState,
)
from mas.lab.benchmark.state import EnhancedBenchmarkState

logger = logging.getLogger(__name__)

# Pointer file written on every run start so `show last` always works,
# even for MAS experiments whose output_dir lives outside benchmarks_root.
_LAST_RUN_FILE = Path.home() / ".mas-lab" / ".last-run.json"


@dataclass
class BenchmarkRunInfo:
    """Summary information about a benchmark run."""
    
    benchmark_id: str
    short_id: str
    timestamp: datetime
    experiment_name: str
    name: Optional[str]
    tags: List[str]
    status: BenchmarkStatus
    completion_rate: float
    total_scenarios: int
    completed_scenarios: int
    failed_scenarios: int
    n_scenarios: int
    n_tests: int
    n_runs_per_test: int
    run_dir: Path
    experiment_yaml_path: str = ""
    
    @classmethod
    def from_metadata(cls, metadata: BenchmarkMetadata, run_dir: Path) -> "BenchmarkRunInfo":
        """Create from metadata.
        
        Args:
            metadata: Benchmark metadata
            run_dir: Run directory path
            
        Returns:
            Run info summary
        """
        return cls(
            benchmark_id=metadata.benchmark_id,
            short_id=metadata.short_id,
            timestamp=datetime.fromisoformat(metadata.timestamp),
            experiment_name=metadata.experiment_name,
            name=metadata.name,
            tags=metadata.tags,
            status=metadata.status,
            completion_rate=metadata.completion_rate,
            total_scenarios=metadata.total_scenarios,
            completed_scenarios=metadata.completed_scenarios,
            failed_scenarios=metadata.failed_scenarios,
            n_scenarios=metadata.n_scenarios,
            n_tests=metadata.n_tests,
            n_runs_per_test=metadata.n_runs_per_test,
            run_dir=run_dir,
            experiment_yaml_path=metadata.experiment_yaml_path or "",
        )


def count_cached_runs(run_dir: Path, trace_cache_root: Optional[Path] = None) -> tuple[int, int]:
    """Return (cached, total) run counts for *run_dir*.

    Walks *run_dir* for all ``run_info.json`` paths (including broken symlinks
    that indicate a run whose trace cache is not yet available), reads each
    ``run_hash``, and checks whether the corresponding entry exists under
    *trace_cache_root*.
    """
    import json as _json
    if trace_cache_root is None:
        trace_cache_root = _paths.trace_cache()
    total = 0
    cached = 0
    for run_info_path in run_dir.rglob("run_info.json"):
        # Count the path regardless of whether the target exists (handles broken symlinks)
        total += 1
        try:
            data = _json.loads(run_info_path.read_text())
            run_hash = data.get("run_hash")
            if run_hash and (trace_cache_root / run_hash).exists():
                cached += 1
        except Exception:
            pass
    return cached, total


def read_quality_stats(run_dir: Path) -> Optional[Dict[str, int]]:
    """Return W/E quality statistics from results.csv in *run_dir*.

    Looks for a ``results.csv`` (or ``results/results.csv``) containing the
    ``run_status`` column written by the ``collect_metrics`` pipeline step.
    Counts unique (scenario, item_id, run_idx) tuples per ``run_status`` value.

    Returns ``{"ok": N, "warn": N, "error": N, "total": N}`` or ``None`` when
    no usable CSV is found.
    """
    import csv as _csv

    candidates = [
        run_dir / "results.csv",
        run_dir / "results" / "results.csv",
    ]
    csv_path: Optional[Path] = None
    for c in candidates:
        if c.exists():
            csv_path = c
            break
    if csv_path is None:
        return None

    try:
        counts: Dict[str, int] = {"ok": 0, "warn": 0, "error": 0}
        seen: set = set()
        with open(csv_path, newline="", encoding="utf-8") as fh:
            reader = _csv.DictReader(fh)
            if "run_status" not in (reader.fieldnames or []):
                return None
            for row in reader:
                key = (row.get("scenario", ""), row.get("item_id", ""), row.get("run_idx", ""))
                if key in seen:
                    continue
                seen.add(key)
                status = row.get("run_status", "ok")
                counts[status] = counts.get(status, 0) + 1
        counts["total"] = sum(counts.values())
        return counts
    except Exception:
        return None


class BenchmarkRunManager:
    """Manages benchmark runs with persistent state."""
    
    def __init__(self, benchmarks_root: Optional[Path] = None):
        """Initialize run manager.

        Args:
            benchmarks_root: Root directory for benchmarks.
                Defaults to ``paths.benchmark_root()`` (``~/.mas-lab/benchmarks``
                unless ``MAS_DATA_ROOT`` or ``MAS_BENCHMARK_ROOT`` is set).
        """
        if benchmarks_root is None:
            benchmarks_root = _paths.benchmark_root()
        
        self.benchmarks_root = benchmarks_root
        self.benchmarks_root.mkdir(parents=True, exist_ok=True)
        
        logger.debug(f"Benchmark run manager initialized: {self.benchmarks_root}")
    
    def create_run(
        self,
        experiment_name: str,
        experiment_description: str,
        experiment_yaml_path: Path,
        total_scenarios: int,
    ) -> tuple[BenchmarkMetadata, EnhancedBenchmarkState, Path]:
        """Create a new benchmark run.
        
        Args:
            experiment_name: Name of experiment
            experiment_description: Description
            experiment_yaml_path: Path to experiment YAML
            total_scenarios: Total number of scenarios
            
        Returns:
            Tuple of (metadata, state, run_dir)
        """
        # Generate UUID and timestamp
        import uuid as uuid_lib
        benchmark_uuid = str(uuid_lib.uuid4())
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        
        # Create run directory with timestamp and UUID
        run_dir_name = f"{timestamp}_{benchmark_uuid[:8]}"
        run_dir = self.benchmarks_root / run_dir_name
        run_dir.mkdir(parents=True, exist_ok=True)
        
        # Create metadata
        metadata = BenchmarkMetadata(
            benchmark_id=benchmark_uuid,
            timestamp=datetime.now().isoformat(),
            experiment_name=experiment_name,
            experiment_description=experiment_description,
            experiment_yaml_path=str(experiment_yaml_path),
            status=BenchmarkStatus.RUNNING,
            total_scenarios=total_scenarios,
            started_at=datetime.now().isoformat(),
            run_dir=str(run_dir),
            results_file=str(run_dir / "results.csv"),
            plots_dir=str(run_dir / "plots"),
        )
        
        # Save metadata
        metadata_path = run_dir / "metadata.yaml"
        metadata.to_yaml(metadata_path)
        
        # Create initial state (empty, caller will initialize scenarios)
        state = EnhancedBenchmarkState(
            benchmark_id=metadata.benchmark_id,
            total_scenarios=total_scenarios,
        )
        
        logger.info(f"Created benchmark run: {metadata.short_id} in {run_dir}")
        
        return metadata, state, run_dir
    
    def list_runs(
        self,
        status_filter: Optional[BenchmarkStatus] = None,
        limit: Optional[int] = None,
    ) -> List[BenchmarkRunInfo]:
        """List all benchmark runs.
        
        Args:
            status_filter: Filter by status (None = all)
            limit: Maximum number of runs to return (None = all)
            
        Returns:
            List of run info, sorted by timestamp (newest first)
        """
        runs = []
        
        # Scan all directories in benchmarks root
        for run_dir in sorted(self.benchmarks_root.iterdir(), reverse=True):
            if not run_dir.is_dir():
                continue
            
            metadata_path = run_dir / "metadata.yaml"
            if not metadata_path.exists():
                continue
            
            try:
                metadata = BenchmarkMetadata.from_yaml(metadata_path)
                
                # Apply status filter
                if status_filter and metadata.status != status_filter:
                    continue
                
                run_info = BenchmarkRunInfo.from_metadata(metadata, run_dir)
                runs.append(run_info)
                
                # Apply limit
                if limit and len(runs) >= limit:
                    break
                
            except Exception as e:
                logger.warning(f"Failed to load metadata from {run_dir}: {e}")
                continue
        
        return runs
    
    def get_run(self, benchmark_id: str) -> Optional[tuple[BenchmarkMetadata, Path]]:
        """Get a specific benchmark run.
        
        Args:
            benchmark_id: Full or short (8-char) benchmark ID
            
        Returns:
            Tuple of (metadata, run_dir) or None if not found
        """
        # Search for matching run
        for run_dir in self.benchmarks_root.iterdir():
            if not run_dir.is_dir():
                continue
            
            metadata_path = run_dir / "metadata.yaml"
            if not metadata_path.exists():
                continue
            
            try:
                metadata = BenchmarkMetadata.from_yaml(metadata_path)
                
                # Match full or short ID
                if metadata.benchmark_id == benchmark_id or metadata.short_id == benchmark_id:
                    return metadata, run_dir
                
            except Exception as e:
                logger.warning(f"Failed to load metadata from {run_dir}: {e}")
                continue
        
        # Fallback: check last-run pointer (catches MAS runs outside benchmarks_root)
        return self._check_pointer_for_id(benchmark_id)

    def _check_pointer_for_id(self, benchmark_id: str) -> Optional[tuple[BenchmarkMetadata, Path]]:
        """Check the last-run pointer file for a matching benchmark ID (MAS runs live outside benchmarks_root)."""
        if not _LAST_RUN_FILE.exists():
            return None
        try:
            ptr = json.loads(_LAST_RUN_FILE.read_text())
            ptr_id = ptr.get("benchmark_id", "")
            if ptr_id == benchmark_id or ptr_id[:8] == benchmark_id:
                run_dir = Path(ptr["run_dir"])
                metadata_path = run_dir / "metadata.yaml"
                if metadata_path.exists():
                    meta = BenchmarkMetadata.from_yaml(metadata_path)
                    return meta, run_dir
        except Exception:
            pass
        return None

    def get_last_run(
        self,
        status_filter: Optional[BenchmarkStatus] = None,
    ) -> Optional[tuple[BenchmarkMetadata, Path]]:
        """Get the most recent benchmark run.

        Checks the global last-run pointer file first (updated by every run
        start, including MAS runs whose output_dir lives outside
        benchmarks_root), then falls back to scanning benchmarks_root.

        Args:
            status_filter: Filter by status (None = any)

        Returns:
            Tuple of (metadata, run_dir) or None if no runs found
        """
        # Try pointer file first — covers MAS experiments outside benchmarks_root
        if status_filter is None and _LAST_RUN_FILE.exists():
            try:
                import json as _json
                ptr = _json.loads(_LAST_RUN_FILE.read_text())
                run_dir = Path(ptr["run_dir"])
                metadata_path = run_dir / "metadata.yaml"
                if metadata_path.exists():
                    metadata = BenchmarkMetadata.from_yaml(metadata_path)
                    logger.debug("last-run pointer: %s", run_dir)
                    return metadata, run_dir
            except Exception as _e:
                logger.debug("Failed to read last-run pointer: %s", _e)

        # Fallback: scan benchmarks_root (single-agent runs)
        runs = self.list_runs(status_filter=status_filter, limit=1)
        if not runs:
            return None
        run_info = runs[0]
        return self.get_run(run_info.benchmark_id)

    def record_last_run(self, metadata: BenchmarkMetadata, run_dir: Path) -> None:
        """Write a pointer to the most recently started run.

        Called at run start by both single-agent and MAS benchmark paths so
        ``mas-lab benchmark show last`` always resolves correctly.
        """
        import json as _json
        try:
            _LAST_RUN_FILE.parent.mkdir(parents=True, exist_ok=True)
            _LAST_RUN_FILE.write_text(_json.dumps({
                "run_dir": str(run_dir),
                "benchmark_id": metadata.benchmark_id,
                "experiment_name": metadata.experiment_name,
                "experiment_yaml_path": metadata.experiment_yaml_path,
                "timestamp": metadata.timestamp,
            }))
        except Exception as _e:
            logger.debug("Failed to write last-run pointer: %s", _e)

    def get_last_run_for_experiment(
        self,
        experiment_yaml_path: Path,
    ) -> Optional[tuple[BenchmarkMetadata, Path]]:
        """Find the most recent run that used a specific experiment YAML.

        Searches benchmarks_root by matching the canonical (resolved) path of
        the stored ``experiment_yaml_path``.  Used to implement the
        Makefile-like default: ``run`` without ``--force`` resumes the latest
        run for the same YAML.

        Args:
            experiment_yaml_path: Path to the experiment YAML to match.

        Returns:
            Tuple of (metadata, run_dir) or None if not found.
        """
        canonical = str(experiment_yaml_path.resolve())
        for run_dir in sorted(self.benchmarks_root.iterdir(), reverse=True):
            if not run_dir.is_dir():
                continue
            metadata_path = run_dir / "metadata.yaml"
            if not metadata_path.exists():
                continue
            try:
                metadata = BenchmarkMetadata.from_yaml(metadata_path)
                if str(Path(metadata.experiment_yaml_path).resolve()) == canonical:
                    return metadata, run_dir
            except Exception:
                continue
        return None
    
    def load_state(self, run_dir: Path) -> Optional[EnhancedBenchmarkState]:
        """Load state from run directory.
        
        Loads EnhancedBenchmarkState. Falls back to legacy BenchmarkState
        format and converts automatically.
        
        Args:
            run_dir: Run directory
            
        Returns:
            Loaded state or None if not found
        """
        state_path = run_dir / "state.json"
        
        if not state_path.exists():
            return None
        
        try:
            return EnhancedBenchmarkState.from_json(state_path)
        except Exception:
            # Fallback: try loading as legacy BenchmarkState and convert
            try:
                legacy = BenchmarkState.from_json(state_path)
                state = EnhancedBenchmarkState(
                    benchmark_id=legacy.benchmark_id,
                    total_scenarios=legacy.total_scenarios,
                )
                # Migrate pending as TODO
                state.initialize_scenarios(legacy.pending)
                # Migrate completed
                for sid, result in legacy.completed.items():
                    result.state = ScenarioState.COMPLETED if result.success else ScenarioState.FAILED
                    state.scenarios[sid] = result
                logger.info(f"Migrated legacy state to enhanced format")
                return state
            except Exception as e:
                logger.warning(f"Failed to load state from {state_path}: {e}")
                return None
    
    def save_state(self, run_dir: Path, state: "EnhancedBenchmarkState | BenchmarkState") -> None:
        """Save state to run directory.
        
        Args:
            run_dir: Run directory
            state: State to save (EnhancedBenchmarkState or legacy BenchmarkState)
        """
        state_path = run_dir / "state.json"
        state.to_json(state_path)
    
    def save_metadata(self, run_dir: Path, metadata: BenchmarkMetadata) -> None:
        """Save metadata to run directory.
        
        Args:
            run_dir: Run directory
            metadata: Metadata to save
        """
        metadata_path = run_dir / "metadata.yaml"
        metadata.to_yaml(metadata_path)
    
    def update_metadata(
        self,
        benchmark_id: str,
        name: Optional[str] = None,
        tags: Optional[List[str]] = None,
        add_tags: Optional[List[str]] = None,
        remove_tags: Optional[List[str]] = None,
    ) -> bool:
        """Update benchmark metadata (name and/or tags).
        
        Args:
            benchmark_id: Benchmark ID (full or short)
            name: New name (None = no change)
            tags: Replace all tags with this list (None = no change)
            add_tags: Tags to add (None = no change)
            remove_tags: Tags to remove (None = no change)
            
        Returns:
            True if successful, False if benchmark not found
        """
        result = self.get_run(benchmark_id)
        if not result:
            logger.error(f"Benchmark not found: {benchmark_id}")
            return False
        
        metadata, run_dir = result
        
        # Update name
        if name is not None:
            metadata.name = name
        
        # Update tags
        if tags is not None:
            metadata.tags = tags
        elif add_tags or remove_tags:
            # Ensure tags is a list
            if metadata.tags is None:
                metadata.tags = []
            
            if add_tags:
                for tag in add_tags:
                    if tag not in metadata.tags:
                        metadata.tags.append(tag)
            
            if remove_tags:
                metadata.tags = [t for t in metadata.tags if t not in remove_tags]
        
        # Save updated metadata
        self.save_metadata(run_dir, metadata)
        logger.info(f"Updated benchmark {metadata.short_id}")
        
        return True
    
    def can_resume(self, benchmark_id: str) -> bool:
        """Check if a benchmark run can be resumed.
        
        A benchmark can be resumed if:
        - Status is INTERRUPTED, or
        - Status is RUNNING but the process is stale (not actively running)
        
        Args:
            benchmark_id: Benchmark ID
            
        Returns:
            True if can be resumed
        """
        result = self.get_run(benchmark_id)
        if not result:
            return False
        
        metadata, run_dir = result
        
        # Cannot resume completed or failed benchmarks
        if metadata.status not in [BenchmarkStatus.INTERRUPTED, BenchmarkStatus.RUNNING]:
            return False
        
        # If RUNNING, check if it's actually stale (process died)
        if metadata.status == BenchmarkStatus.RUNNING:
            if self.is_actively_running(benchmark_id):
                # Benchmark is actively running, cannot resume (it's already running!)
                return False
        
        # Must have state file
        state = self.load_state(run_dir)
        if not state:
            return False
        
        # Must have pending scenarios
        if state.pending_count == 0:
            return False
        
        return True
    
    def is_actively_running(self, benchmark_id: str) -> bool:
        """Check if a benchmark is actively running (has a live process).
        
        Checks multiple indicators:
        1. Benchmark lock file with active process
        2. Process PID in metadata (if available)
        
        Args:
            benchmark_id: Benchmark ID
            
        Returns:
            True if benchmark has an active process
        """
        result = self.get_run(benchmark_id)
        if not result:
            return False
        
        metadata, run_dir = result
        
        # Must be in RUNNING status
        if metadata.status != BenchmarkStatus.RUNNING:
            return False
        
        # Check lock file first (most reliable)
        lock_file = run_dir / ".benchmark.lock"
        if lock_file.exists():
            try:
                from mas.lab.benchmark.lock import BenchmarkLock
                lock = BenchmarkLock(run_dir)
                lock_info = lock.read_lock()
                if lock_info and lock_info.is_alive():
                    return True
            except Exception as e:
                logger.debug(f"Could not check lock file: {e}")
        
        # Fallback to checking process PID in metadata
        if metadata.process_pid:
            try:
                import psutil
                process = psutil.Process(metadata.process_pid)
                return process.is_running()
            except (ImportError, psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        
        # No active indicators found
        return False
    
    def find_resumable_run(self) -> Optional[tuple[BenchmarkMetadata, EnhancedBenchmarkState, Path]]:
        """Find the most recent resumable run.
        
        Returns:
            Tuple of (metadata, state, run_dir) or None
        """
        # Look for interrupted or running (crashed) runs
        for status in [BenchmarkStatus.INTERRUPTED, BenchmarkStatus.RUNNING]:
            runs = self.list_runs(status_filter=status, limit=10)
            
            for run_info in runs:
                result = self.get_run(run_info.benchmark_id)
                if not result:
                    continue
                
                metadata, run_dir = result
                
                # Check if can resume
                if not self.can_resume(metadata.benchmark_id):
                    continue
                
                # Load state
                state = self.load_state(run_dir)
                if not state:
                    continue
                
                logger.info(f"Found resumable run: {metadata.short_id}")
                return metadata, state, run_dir
        
        return None
    
    def format_run_summary(self, run_info: BenchmarkRunInfo) -> str:
        """Format a run summary for display.
        
        Args:
            run_info: Run information
            
        Returns:
            Formatted string
        """
        status_emoji = {
            BenchmarkStatus.RUNNING: "🔄",
            BenchmarkStatus.COMPLETED: "✅",
            BenchmarkStatus.FAILED: "❌",
            BenchmarkStatus.INTERRUPTED: "⏸️",
        }
        
        emoji = status_emoji.get(run_info.status, "❓")
        timestamp_str = run_info.timestamp.strftime("%Y-%m-%d %H:%M:%S")
        completion = f"{run_info.completion_rate*100:.1f}%"
        
        return (
            f"{emoji} {run_info.short_id} │ {timestamp_str} │ "
            f"{run_info.experiment_name[:30]:30s} │ "
            f"{run_info.status.value:11s} │ "
            f"{completion:6s} ({run_info.completed_scenarios}/{run_info.total_scenarios})"
        )
    
    def format_run_details(self, metadata: BenchmarkMetadata, run_dir: Path,
                           verbose: bool = False,
                           trace_cache_root: Optional[Path] = None) -> str:
        """Format run information.
        
        Args:
            metadata: Benchmark metadata
            run_dir: Run directory
            verbose: If True, show full details. If False, show concise summary.
            trace_cache_root: Override trace-cache directory for cache coverage
                display (default: paths.trace_cache()).
            
        Returns:
            Formatted string
        """
        lines = []
        
        if verbose:
            # Full detailed view
            lines.append("=" * 80)
            lines.append(f"Benchmark Run: {metadata.benchmark_id}")
            lines.append("=" * 80)
            lines.append(f"Short ID:     {metadata.short_id}")
            lines.append(f"Timestamp:    {metadata.timestamp}")
            lines.append(f"Status:       {metadata.status.value}")
            if metadata.name:
                lines.append(f"Name:         {metadata.name}")
            if metadata.tags:
                lines.append(f"Tags:         {', '.join(metadata.tags)}")
            lines.append("")
            lines.append("Experiment:")
            lines.append(f"  Name:        {metadata.experiment_name}")
            lines.append(f"  Description: {metadata.experiment_description}")
            lines.append(f"  YAML:        {metadata.experiment_yaml_path}")
            lines.append("")
            lines.append("Progress:")
            lines.append(f"  Total:       {metadata.total_scenarios} scenarios")
            lines.append(f"  Completed:   {metadata.completed_scenarios} ({metadata.completion_rate*100:.1f}%)")
            lines.append(f"  Failed:      {metadata.failed_scenarios}")
            lines.append(f"  Success:     {metadata.success_rate*100:.1f}%")

            # Quality stats (W/E) when available
            _qstats = read_quality_stats(run_dir)
            if _qstats is not None and _qstats["total"] > 0:
                lines.append(f"  Quality:     {_qstats['ok']} ok  {_qstats.get('warn', 0)} warn  {_qstats.get('error', 0)} error  (of {_qstats['total']} unique runs)")

            lines.append("")
            lines.append("Resources:")
            lines.append(f"  Tokens:      {metadata.total_tokens:,} ({metadata.total_tokens_input:,} in, {metadata.total_tokens_output:,} out)")
            lines.append(f"  Cost:        ${metadata.estimated_cost_usd:.4f}")
            
            if metadata.duration_seconds:
                duration = f"{metadata.duration_seconds:.1f}s"
                if metadata.duration_seconds > 60:
                    minutes = int(metadata.duration_seconds // 60)
                    seconds = int(metadata.duration_seconds % 60)
                    duration = f"{minutes}m{seconds}s"
                lines.append(f"  Duration:    {duration}")
            
            lines.append("")
            lines.append("Paths:")
            lines.append(f"  Run dir:     {run_dir}")
            lines.append(f"  Results:     {metadata.results_file}")
            lines.append(f"  Plots:       {metadata.plots_dir}")
            lines.append("=" * 80)
        else:
            # Concise view (default)
            status_emoji = {
                "running": "🔄",
                "completed": "✅",
                "failed": "❌",
                "interrupted": "⏸️",
            }.get(metadata.status.value, "❓")
            
            lines.append(f"{status_emoji} {metadata.short_id} - {metadata.status.value}")
            if metadata.name:
                lines.append(f"Name: {metadata.name}")
            if metadata.tags:
                lines.append(f"Tags: {', '.join(metadata.tags)}")
            lines.append(f"Experiment: {metadata.experiment_name}")
            
            # Show hierarchy if available
            if metadata.n_scenarios and metadata.n_tests and metadata.n_runs_per_test:
                n_items = metadata.n_tests // max(metadata.n_scenarios, 1)
                lines.append(f"Hierarchy: {metadata.n_scenarios} scenarios × {n_items} items × {metadata.n_runs_per_test} runs = {metadata.total_scenarios} total")
            
            lines.append(f"Progress: {metadata.completed_scenarios}/{metadata.total_scenarios} ({metadata.completion_rate*100:.0f}% success)")

            # Quality stats (W/E) from results.csv when available
            _qstats = read_quality_stats(run_dir)
            if _qstats is not None and _qstats["total"] > 0:
                _qparts = [f"{_qstats['ok']} ok"]
                if _qstats.get("warn", 0):
                    _qparts.append(f"{_qstats['warn']} warn")
                if _qstats.get("error", 0):
                    _qparts.append(f"{_qstats['error']} error")
                lines.append(f"Quality: {', '.join(_qparts)}")

            # Trace-cache coverage
            cached, total = count_cached_runs(run_dir, trace_cache_root=trace_cache_root)
            if total > 0:
                pct = int(cached / total * 100)
                lines.append(f"Cache: {cached}/{total} runs available ({pct}%)")
            
            # Show ETA for running benchmarks
            if metadata.status == BenchmarkStatus.RUNNING and metadata.eta_seconds:
                if metadata.eta_seconds < 60:
                    eta_str = f"{metadata.eta_seconds:.0f}s"
                elif metadata.eta_seconds < 3600:
                    minutes = int(metadata.eta_seconds // 60)
                    eta_str = f"{minutes}m"
                else:
                    hours = int(metadata.eta_seconds // 3600)
                    minutes = int((metadata.eta_seconds % 3600) // 60)
                    eta_str = f"{hours}h{minutes:02d}m"
                lines.append(f"ETA: {eta_str}")
            
            # Statistics (similar to execution summary)
            stats_parts = []
            
            # Duration and throughput (use intermediate stats for running benchmarks)
            elapsed = metadata.elapsed_seconds if metadata.elapsed_seconds else metadata.duration_seconds
            throughput = metadata.throughput_scenarios_per_sec
            
            if elapsed and elapsed > 0:
                # Format duration
                if elapsed < 60:
                    duration_str = f"{elapsed:.0f}s"
                elif elapsed < 3600:
                    minutes = int(elapsed // 60)
                    seconds = int(elapsed % 60)
                    duration_str = f"{minutes}m{seconds}s"
                else:
                    hours = int(elapsed // 3600)
                    minutes = int((elapsed % 3600) // 60)
                    duration_str = f"{hours}h{minutes:02d}m"
                
                # Use precomputed throughput or calculate it
                if not throughput and metadata.completed_scenarios > 0:
                    throughput = metadata.completed_scenarios / elapsed
                
                if throughput and throughput > 0:
                    stats_parts.append(f"{duration_str} @ {throughput:.2f} scenarios/sec")
                else:
                    stats_parts.append(duration_str)
            
            # Tokens
            if metadata.total_tokens > 0:
                # Format with K/M suffix
                if metadata.total_tokens >= 1_000_000:
                    tokens_str = f"{metadata.total_tokens/1_000_000:.1f}M"
                elif metadata.total_tokens >= 1_000:
                    tokens_str = f"{metadata.total_tokens/1_000:.1f}K"
                else:
                    tokens_str = str(metadata.total_tokens)
                stats_parts.append(f"{tokens_str} tokens")
                
                # Average tokens per run
                if metadata.completed_scenarios > 0:
                    avg_tokens = metadata.total_tokens / metadata.completed_scenarios
                    if avg_tokens >= 1_000:
                        avg_str = f"{avg_tokens/1_000:.1f}K"
                    else:
                        avg_str = f"{avg_tokens:.0f}"
                    stats_parts.append(f"~{avg_str}/run")
            
            # Cost
            if metadata.estimated_cost_usd and metadata.estimated_cost_usd > 0:
                stats_parts.append(f"${metadata.estimated_cost_usd:.4f}")
            
            if stats_parts:
                lines.append(f"Statistics: {', '.join(stats_parts)}")
            
            # Show last update time for running benchmarks with intermediate stats
            if metadata.status == BenchmarkStatus.RUNNING and metadata.last_update_at:
                try:
                    last_update = datetime.fromisoformat(metadata.last_update_at)
                    now = datetime.now()
                    age_seconds = (now - last_update).total_seconds()
                    if age_seconds < 60:
                        age_str = f"{age_seconds:.0f}s ago"
                    elif age_seconds < 3600:
                        age_str = f"{age_seconds/60:.0f}m ago"
                    else:
                        age_str = f"{age_seconds/3600:.1f}h ago"
                    lines.append(f"Last update: {age_str}")
                except (ValueError, TypeError):
                    pass
            
            lines.append(f"Output: {run_dir}")
        
        return "\n".join(lines)
