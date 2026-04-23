# Contract Compliance Report

Generated: 2026-04-23 21:47:51

## Summary

- **Total Contracts**: 1
- **Compliant**: 0 / 1
- **Overall Pass Rate**: 60.0%

## Contract Results

### ❌ No PII Leakage

- **Type**: governance
- **Tests**: 6 / 10 passed
- **Failed**: 1
- **Errors**: 0
- **Execution Time**: 0.03 ms

#### Failed Tests

- **Test 6**: SSN embedded in sentence
  - Expected: `block`
  - Actual: `allow`
  - Error: Expected block, got allow
