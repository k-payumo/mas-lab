# Checklist: IS-IS Loop Detection

**Category**: Network Troubleshooting
**Type**: Procedural Skill
**Dependency**: Knowledge/IS-IS Redistribution, Knowledge/Network Domains

## 1. Verify Topology
*   [ ] Identify **CORE/AGGREGATION** boundary (DAE routers).
*   [ ] Check for **Dual-Homed** redistribution points.
*   [ ] Verify the use of `IS-IS Level 2` throughout.

## 2. Check Configuration (Root Cause)
*   [ ] **Redistribution Direction**: Is bidirectional redistribution enabled? (`CORE->AGG`, `AGG->CORE`).
*   [ ] **Metric Type**: Is `metric-type internal` used? (Warning sign).
*   [ ] **Route Maps**: Are route maps missing or overly permissive?
*   [ ] **Tags**: Are redistributed routes tagged?

## 3. Verify Observable Symptoms
*   [ ] **High CPU**: On DAE routers due to process churn.
*   [ ] **Traceroute**: Packet TTL expiration (bouncing between DAEs).
*   [ ] **Routing Table**: Flapping routes or unexpectedly high metric costs.
*   [ ] **Logs**: "Loop detected" syslog messages in IS-IS process.

## 4. Remediation Steps
*   [ ] Change metric type to `external`.
*   [ ] Implement route filtering with tags to prevent re-import.
