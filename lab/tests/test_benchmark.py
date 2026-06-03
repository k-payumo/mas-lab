"""
Benchmark Tests for MAS Lab.

Validates the benchmark harness itself.
"""

import os
import json
import pytest
import asyncio
from datetime import datetime
from unittest.mock import MagicMock

from mas.lab.benchmark import (
    ResultStorage,
    RunMetadata,
    ResultAnalyzer,
)

try:
    from mas.runtime.assembly.builder import AgentBuilder
except ImportError:
    AgentBuilder = None  # type: ignore[assignment,misc]

@pytest.fixture
def mock_agent_builder(mocker):
    mock = mocker.patch("mas.runtime.assembly.builder.AgentBuilder.from_manifest")
    mock_agent = MagicMock()
    mock_agent.agent_id = "test-agent"
    builder_instance = MagicMock()
    builder_instance.build.return_value = mock_agent
    mock.return_value = builder_instance
    return mock

def test_benchmark_storage_creates_run_dir(tmp_path):
    """Test that saving a run creates the expected folder structure and metadata file."""
    storage = ResultStorage(tmp_path)
    run_id = storage.generate_run_id("cot_balanced", 1)

    meta = RunMetadata(
        dataset_name="test_dataset",
        item_id="item_001",
        run_id=run_id,
        pattern="cot_balanced",
        timestamp=datetime.now().isoformat(),
        config={"pattern": "cot_balanced"},
        success=True,
        latency_ms=123.4,
    )

    run_dir = storage.save_run(
        dataset_name="test_dataset",
        item_id="item_001",
        run_id=run_id,
        metadata=meta,
    )

    assert run_dir.exists(), "run directory must be created"
    meta_file = run_dir / "metadata.json"
    assert meta_file.exists(), "metadata.json must be written"

    loaded = json.loads(meta_file.read_text())
    assert loaded["pattern"] == "cot_balanced"
    assert loaded["success"] is True


def test_analyzer_consolidates_results(tmp_path):
    """Test that ResultAnalyzer consolidates saved runs into a DataFrame."""
    storage = ResultStorage(tmp_path)

    for i, pattern in enumerate(["react", "cot_balanced"], start=1):
        run_id = storage.generate_run_id(pattern, i)
        meta = RunMetadata(
            dataset_name="qa_dataset",
            item_id=f"item_{i:03d}",
            run_id=run_id,
            pattern=pattern,
            timestamp=datetime.now().isoformat(),
            config={"pattern": pattern},
            success=True,
            latency_ms=float(100 * i),
        )
        storage.save_run(
            dataset_name="qa_dataset",
            item_id=f"item_{i:03d}",
            run_id=run_id,
            metadata=meta,
        )

    analyzer = ResultAnalyzer(storage)
    df = analyzer.consolidate_results("qa_dataset", cache=False)

    assert len(df) == 2, "one row per saved run"
    assert set(df["pattern"].tolist()) == {"react", "cot_balanced"}
    assert "success" in df.columns
    assert df["success"].all()

