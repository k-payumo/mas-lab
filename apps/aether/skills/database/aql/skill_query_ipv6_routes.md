# Skill: Query IPv6 Routes (AQL)

**Category**: Database
**Type**: Query
**Language**: AQL
**Version**: 1.0

## Intent
Fetch IPv6 route entries from a specific device using ArangoDB AQL.

## Context
Used when validating routing state in the network knowledge graph.

## Inputs
*   `device_name`: The hostname of the device.
*   `snapshot_uuid`: The UUID of the snapshot to query.
*   `prefix`: The IPv6 prefix to search for.

## Template

Function: `database_tools.query_ipv6_routes`

## Example Usage
Invoke the tool `query_ipv6_routes` with the following parameters:
- `device_name`: The hostname of the device.
- `snapshot_uuid`: The UUID of the snapshot to query.
- `prefix`: The IPv6 prefix to search for (e.g., "fd7c:3f00:f00::/40").
