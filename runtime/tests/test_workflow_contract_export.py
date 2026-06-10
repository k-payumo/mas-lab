"""Contract export and taxonomy tests for workflow/coordination."""

from mas.runtime.contracts import WorkflowContract, CoordinationContract
from mas.runtime.contracts.base import CapabilityContract, ContractRegistry


def test_workflow_contract_exported_from_package() -> None:
    from mas.runtime.contracts.workflow_contract import WorkflowContract as Direct
    from mas.runtime.contracts.coordination_contract import CoordinationContract as Base
    assert WorkflowContract is Direct
    assert WorkflowContract is Base
    assert WorkflowContract is CoordinationContract


def test_workflow_registered_as_orchestration_contract() -> None:
    assert ContractRegistry.get("workflow") is WorkflowContract


def test_workflow_not_capability_contract() -> None:
    cap_ids = [c.contract_id for c in ContractRegistry.all_capability()]
    assert "workflow" not in cap_ids
    assert not issubclass(WorkflowContract, CapabilityContract)
