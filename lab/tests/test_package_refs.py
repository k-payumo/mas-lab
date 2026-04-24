from __future__ import annotations

from pathlib import Path

from mas.lab.lab.config import MASSpec
from mas.runtime.package_refs import resolve_path_ref


def test_resolve_path_ref_pkg_trip_planner_manifest() -> None:
    path = resolve_path_ref("pkg://trip_planner/mas.yaml", Path.cwd())
    assert path.is_file()
    assert path.name == "mas.yaml"
    assert path.parent.name == "trip_planner"


def test_resolve_path_ref_pkg_user_emulation_manifest() -> None:
    path = resolve_path_ref("pkg://user_emulation_mas_statemachine/mas.yaml", Path.cwd())
    assert path.is_file()
    assert path.name == "mas.yaml"
    assert path.parent.name == "user_emulation_mas_statemachine"


def test_masspec_from_dict_supports_pkg_manifest() -> None:
    spec = MASSpec.from_dict(
        {"manifest": "pkg://trip_planner/mas.yaml", "base_scenario": "baseline"},
        Path.cwd(),
    )
    assert spec.manifest is not None
    assert spec.manifest.is_file()
    assert spec.effective_configs_dir is not None
    assert spec.effective_configs_dir.name == "overlays"
    assert spec.effective_configs_dir.is_dir()
