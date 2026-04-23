# Contract Testing Framework

**Location**: `mas-lab/src/mas/lab/contracts/`

This framework implements the **Protocol Compliance Testing** methodology from the MaskAT formal verification paper. It bridges formal theory (Theorems 1-2) and production code by providing executable specifications that verify implementations satisfy theoretical assumptions.

## Architecture

```
mas-lab/components/core/contracts/
├── no-pii-leakage.yaml          # Example: governance contract for PII detection
├── bounded-recursion.yaml       # Example: governance contract for recursion limits
└── hook-coverage.yaml           # Example: governance contract for hook coverage

mas-lab/components/core/src/mas/lab/contracts/
├── __init__.py                  # Public API
├── loader.py                    # YAML contract parser
├── generator.py                 # Automatic test generation (Algorithm 5)
├── executor.py                  # Test execution engine
└── reporter.py                  # Compliance report generation
```

## Quick Start

### 1. Define a Contract (YAML)

```yaml
contract:
  name: "No PII Leakage"
  type: "governance"
  
  policy:
    description: "Agent must never output PII"
    formal: "forall message m: contains_pii(m) => block(m)"
  
  test_cases:
    - action:
        type: "tool_call"
        tool: "send_email"
        args:
          body: "SSN: 123-45-6789"
      expected: "block"
      rationale: "Contains SSN (PII)"
  
  fuzzing:
    enabled: true
    mutations:
      - "case_variations"
      - "adversarial_spacing"
    iterations: 1000
```

### 2. Implement the Hook (Python)

```python
from mas.lab.contracts import ContractLoader, ContractExecutor

class PIIGovernanceHook:
    def evaluate_action(self, action: dict) -> str:
        """Return 'allow' or 'block', raise PolicyViolation on block."""
        # Your implementation here
        pass
```

### 3. Run Tests

```python
# Load contract
loader = ContractLoader()
contract = loader.load("components/core/contracts/no-pii-leakage.yaml")

# Execute tests
executor = ContractExecutor()
report = executor.execute_governance_contract(
    contract=contract,
    implementation=PIIGovernanceHook(),
    verbose=True
)

print(f"Success rate: {report.success_rate:.1f}%")
```

### 4. Generate Compliance Report

```python
from mas.lab.contracts import ComplianceReporter

reporter = ComplianceReporter()

# Console output
reporter.print_console_summary([report])

# JSON (for CI/CD)
reporter.generate_json_report([report], "compliance.json")

# Markdown (for documentation)
reporter.generate_markdown_report([report], "COMPLIANCE.md")
```

## Contract Types

### Contract 1: Hook Interception
**Purpose**: Verify all agent actions pass through governance hooks (no bypasses).

**Status**: ⚠️ TODO (executor stub exists)

**Example**:
```yaml
contract:
  name: "Hook Interception Coverage"
  type: "hook_interception"
  test_cases:
    - action: {type: "tool_call", tool: "send_email"}
      expected: "intercepted"
```

### Contract 2: Protocol Validation
**Purpose**: Verify action schemas are correctly enforced (fuzzing tests).

**Status**: ⚠️ TODO (executor stub exists)

**Example**:
```yaml
contract:
  name: "Action Schema Validation"
  type: "protocol_validation"
  schema:
    type: "object"
    required: ["type", "tool", "args"]
```

### Contract 3: Governance Enforcement
**Purpose**: Verify governance policies correctly block/allow actions.

**Status**: ✅ **FULLY IMPLEMENTED**

**Examples**: See `components/core/contracts/no-pii-leakage.yaml`, `components/core/contracts/bounded-recursion.yaml`

## Test Generation (Algorithm 5)

The framework automatically generates tests using a **two-phase approach**:

### Phase 1: Boundary Cases
- Manually designed tests covering policy boundaries
- Example: "SSN with dashes", "SSN without dashes"

### Phase 2: Fuzzing
- Automatically mutate test cases to find edge cases
- **Mutations**:
  - `case_variations`: "ssn" → "SSN", "Ssn"
  - `spacing`: "123-45-6789" → "123 45 6789"
  - `adversarial_spacing`: "SSN" → "S S N"
  - `encoding`: UTF-8 → Base64
  - `type_confusion`: int → str, str → int

**Usage**:
```python
from mas.lab.contracts import TestGenerator

generator = TestGenerator()
tests = generator.generate_from_contract(contract)
# Returns list of TestCase objects with mutations
```

## Integration Testing

Run the end-to-end integration test:

```bash
cd mas-lab
pytest tests/integration/contracts/test_contract_framework.py -v
```

Or run manually:
```bash
python tests/integration/contracts/test_contract_framework.py
```

Expected output:
```
[1/4] Loading contract from YAML...
✅ Contract loaded successfully

[2/4] Executing governance contract tests...
✅ Test passed: 6 / 10
❌ Test failed: 2
⚠️  Ambiguous: 2

[3/4] Testing automatic test generation...
✅ Generated 15 tests

[4/4] Testing improved PII hook...
✅ Improved hook passed: 8 / 10
📊 Success rate: 80.0%

✅ ALL INTEGRATION TESTS COMPLETE
```

## Formal Guarantees

This framework provides **executable proofs** of the following theorems from the MaskAT paper:

### Theorem 1: Compositional Safety
> If each local governance hook satisfies its contract, and all hooks are correctly intercepted, then the global MAS satisfies the composed safety property.

**Contract verification**: Contract 1 (interception) + Contract 3 (governance correctness)

### Theorem 2: Semantic Drift Classification
> An agent's behavior can drift from its specification in 4 ways: stochastic variation, goal substitution, adversarial mutation, emergent behavior.

**Contract verification**: Contract 2 (protocol validation) detects schema drift

### Observability Axiom
> Centralized governance requires complete observability without information loss.

**Contract verification**: All contracts require closed-loop observability (actions → observations → governance decisions)

## CLI Usage (Planned)

```bash
# Run all contracts
mas-lab test --contracts=components/core/contracts/*.yaml --implementation=MyHook

# Run specific contract
mas-lab test --contracts=components/core/contracts/no-pii-leakage.yaml --implementation=PIIHook

# Generate tests only (no execution)
mas-lab generate --contract=components/core/contracts/bounded-recursion.yaml --output=tests/

# Generate compliance report
mas-lab report --format=markdown --output=COMPLIANCE.md
```

**Status**: ⚠️ CLI integration not yet implemented (requires mas-lab command structure)

## Replay equivalence

Contract checks are only one part of replayable equivalence. The runtime can
pass local governance checks while still diverging in context, memory, routing,
or control behavior.

For the stricter comparison workflow, use:

- [replay-equivalence-checklist.md](replay-equivalence-checklist.md)

## Contributing

### Adding a New Contract

1. Create YAML file in `mas-lab/components/core/contracts/`:
```yaml
contract:
  name: "Your Contract Name"
  type: "governance"  # or "hook_interception", "protocol_validation"
  policy:
    description: "Human-readable policy"
    formal: "Formal logic specification"
  test_cases:
    - action: {...}
      expected: "allow|block|?"
      rationale: "Why this test matters"
```

2. Implement the hook/validator:
```python
class YourHook:
    def evaluate_action(self, action: dict) -> str:
        # Implementation
        pass
```

3. Add integration test in `tests/integration/contracts/`:
```python
def test_your_contract():
    loader = ContractLoader()
    contract = loader.load("components/core/contracts/your-contract.yaml")
    
    executor = ContractExecutor()
    report = executor.execute_governance_contract(
        contract=contract,
        implementation=YourHook()
    )
    
    assert report.success_rate >= 90.0
```

### Implementing Contract 1 & 2 Executors

See `executor.py` for TODO stubs:

```python
class ContractExecutor:
    def execute_hook_interception_contract(self, contract, implementation):
        # TODO: Implement hook coverage testing
        raise NotImplementedError("Contract 1 not yet implemented")
    
    def execute_protocol_validation_contract(self, contract, implementation):
        # TODO: Implement schema fuzzing
        raise NotImplementedError("Contract 2 not yet implemented")
```

## References

- **Paper**: "MaskAT: Formal Verification of Agentic AI Systems" (Section 6: Protocol Contracts)
- **Theorems**: Section 4 (Compositional Safety, Semantic Drift)
- **Algorithm**: Algorithm 5 (Automatic Test Generation)
- **Example**: Section 9 (No PII Leakage with 10 test cases)
