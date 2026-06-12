from __future__ import annotations

from pathlib import Path

from mas.apps import get_app
from mas.lab.lab.config import MASSpec
from mas.runtime.package_refs import resolve_path_ref


def test_trip_planner_manifest_via_app_registry() -> None:
    path = get_app("trip-planner") / "mas.yaml"
    assert path.is_file()
    assert path.name == "mas.yaml"
    assert path.parent.name == "trip-planner"


def test_resolve_path_ref_pkg_user_emulation_manifest() -> None:
    path = resolve_path_ref("pkg://user_emulation_mas_statemachine/mas.yaml", Path.cwd())
    assert path.is_file()
    assert path.name == "mas.yaml"
    assert path.parent.name == "user_emulation_mas_statemachine"


def test_masspec_from_dict_supports_app_locator() -> None:
    spec = MASSpec.from_dict(
        {"app": "trip-planner", "base_scenario": "baseline"},
        Path.cwd(),
    )
    assert spec.manifest is not None
    assert spec.manifest.is_file()
    assert spec.effective_configs_dir is not None
    assert spec.effective_configs_dir.name == "overlays"
    assert spec.effective_configs_dir.is_dir()
