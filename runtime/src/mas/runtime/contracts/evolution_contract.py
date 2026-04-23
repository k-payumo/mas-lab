"""Evolution Contract — L8 self-modification boundary.

Governs how agents evolve at runtime: acquiring skills, mutating their
own manifest, tuning parameters, and spawning derivatives.

L8 is the highest layer in the KG architecture.  Every mutation
MUST pass through L6 governance (the ``on_pre_evolution`` hook is
blocking).  An agent cannot silently upgrade itself.

Design constraints
──────────────────
1. **Governance-gated**: every mutation fires ``pre_evolution`` /
   ``post_evolution`` hooks.  L6 governance contracts can deny any
   mutation by raising ``PolicyViolation``.
2. **Lineage tracking**: every mutation creates a lineage record
   linking the original manifest hash to the mutated one.
3. **Reversibility**: mutations produce a new manifest version;
   the previous version is never overwritten.

Hook points used (declared in hooks.py):
    pre_evolution    — blocking; governance can deny
    post_evolution   — non-blocking; observability / audit

Roadmap: F11.4
"""

from abc import abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.base import CapabilityContract


@dataclass
class EvolutionRecord:
    """Immutable record of a single evolution event."""

    mutation_type: str          # "acquire_skill" | "mutate_manifest" | "tune_parameter" | "spawn"
    agent_id: str = ""
    before_hash: str = ""       # SHA-256 of manifest before mutation
    after_hash: str = ""        # SHA-256 of manifest after mutation
    description: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    authorized_by: str = ""     # which governance plugin approved
    lineage_parent: str = ""    # agent_id of the parent (for spawn)


class EvolutionContract(CapabilityContract):
    """L8 evolution boundary — self-modification under governance.

    Plugins implementing this contract provide the mechanics of
    manifest mutation, skill acquisition, and agent spawning.
    All methods are governance-gated via pre_evolution / post_evolution
    hooks.
    """

    contract_id = "evolution"

    @abstractmethod
    def acquire_skill(
        self,
        skill_id: str,
        skill_manifest: Dict[str, Any],
    ) -> EvolutionRecord:
        """Add a new skill to the agent's capability set.

        Args:
            skill_id: Unique identifier for the skill.
            skill_manifest: Skill definition (tools, prompts, etc.).

        Returns:
            EvolutionRecord documenting the mutation.

        Raises:
            PolicyViolation: if L6 governance denies the acquisition.
        """
        ...

    @abstractmethod
    def mutate_manifest(
        self,
        patch: Dict[str, Any],
        reason: str = "",
    ) -> EvolutionRecord:
        """Apply a patch to the agent's own manifest.

        The patch is a dictionary of fields to update.  The contract
        implementation MUST:
        1. Snapshot the current manifest hash (before_hash).
        2. Fire ``pre_evolution`` hook (governance gate).
        3. Apply the patch.
        4. Compute after_hash.
        5. Fire ``post_evolution`` hook (audit).

        Args:
            patch: Fields to update in the manifest.
            reason: Human-readable justification.

        Returns:
            EvolutionRecord documenting the mutation.
        """
        ...

    @abstractmethod
    def tune_parameter(
        self,
        parameter: str,
        value: Any,
        reason: str = "",
    ) -> EvolutionRecord:
        """Adjust a runtime parameter (temperature, max_tokens, etc.).

        Args:
            parameter: Parameter name (e.g. "temperature", "top_p").
            value: New value.
            reason: Justification.

        Returns:
            EvolutionRecord.
        """
        ...

    @abstractmethod
    def authorize_spawn(
        self,
        child_manifest: Dict[str, Any],
        reason: str = "",
    ) -> EvolutionRecord:
        """Request authorization to spawn a derivative agent.

        The child inherits the parent's lineage chain.  L6 governance
        can deny based on depth limits, resource ceilings, or policy.

        Args:
            child_manifest: Proposed manifest for the child agent.
            reason: Justification for spawning.

        Returns:
            EvolutionRecord with lineage_parent set.
        """
        ...

    def get_lineage(self) -> List[EvolutionRecord]:
        """Return the full lineage chain for this agent.

        Default: empty list (no evolution history).
        """
        return []
