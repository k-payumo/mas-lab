# NDM Query Validation Procedure

When retrieving data from the Network Digital Map (NDM) via AQL queries, ensure the following validation steps are taken to avoid empty results due to semantic mismatch.

## Prerequisites
- The query must be syntactically valid AQL.
- The target collection names must be verified against the schema.

## Validation Steps

1. **Verify Collection Existence**:
   - Check if the collections (e.g., `device`, `interface`, `acl`) exist in the current snapshot.
   - Use `get_node_collection_properties` to confirm field names.

2. **Verify Edge Direction**:
   - Ensure `OUTBOUND` vs `INBOUND` traversal matches the graph schema (e.g., `device -> interface` via `L3_owns`).

3. **Validate Result Format**:
   - If a query returns an empty list `[]`, check if the filtering criteria (e.g., IP address format) matches the stored data.
   - Example: Determine if IPs are stored as `10.0.0.1` or `10.0.0.1/32` before filtering with `==`.

4. **Use Validation Tool**:
   - Invoke `validate_ndm_query` with your proposed AQL query *before* execution if unsure about schema correctness.
   - If execution returns empty, invoke `validate_ndm_query` on the failed query to get schema hints.
