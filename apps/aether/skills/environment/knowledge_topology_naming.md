# Environment Knowledge: Swisscom Topology & Naming

**Domain**: Environment/Swisscom
**Type**: Specific Knowledge (Facts & Schema)
**Tags**: naming, topology, regex, inventory

## Naming Convention
The network devices follow a strict naming schema identifying their role and location.

**Pattern**: `ipt-[location]-[role]-[name]-[id]`
*Example*: `ipt-lss933-o-dae-01`

| Segment | Meaning | Values observed |
| source | -- | -- |
| `ipt` | Organization/Net | Service Provider prefix |
| `lss933`| Location/Site | Geo-code (e.g., Lausanne area, Zurich `zhh931`) |
| `role` | Device Function | `o` (Core/Boundary), `g` (Global/Backbone), `a` (Access) |
| `name` | PoP/Function Code | `cme` (Core), `dae` (Dist/Agg), `mae` (Metro Agg), `mes`/`mrn` (Metro Edge) |
| `id` | Device Number | `01`, `02`, etc. |

## Topology Structure

### 0. The TITAN Domain (Backbone)
- **Protocol**: IS-IS Level 2.
- **Role**: Global Backbone connecting Metro Cores.
- **Key Devices**: Type `g` (e.g., `ipt-zhh931-g-cme-01`).
- **Isolation**: Typically separated from Metro Core by redistribution or separate process.

### 1. The Core Domain (Level 2)
- **Protocol**: IS-IS Level 2.
- **Role**: Backbone connectivity.
- **Key Devices**: Type `o` (e.g., `ipt-lss933-o-cme-01`).
- **Routing**: Contains Summary routes (e.g., `/40`). Does *not* contain specific Edge routes.

### 2. The Aggregation Domain (Level 1)
- **Protocol**: IS-IS Level 1.
- **Role**: Metro/Access aggregation.
- **Isolation**: Each Aggregation domain is isolated (different Areas).
- **Key Devices**: Type `a` (e.g., `ipt-lss933-a-mes-01` in Domain #1, `ipt-lss933-a-mrn-02` in Domain #2).

### 3. The Boundary (L1/L2)
- **Role**: Connects Aggregation to Core.
- **Key Devices**: Type `o` but acting as border (e.g., `ipt-lss933-o-dae-01`, `ipt-lss933-o-mae-02`).
- **Function**:
    - **Summarization**: Advertises `/40` to Core.
    - **Filtering**: Suppresses specific `/128` locators from Core.
    - **Redundancy**: Usually paired (e.g., DAE and MAE), serving the same Metro, but in this specific Blackhole case, they served *different* domains improperly summarized.

## Validation Expectations

### Baseline Connectivity
- **Core-to-Core**: `cme` <-> `dae` (Gi0/0/0/0)
- **Aggr-to-Edge**: `dae` <-> `mes` (Gi0/0/0/4)
- **Cross-Aggr**: `dae` and `mae` should usually have a peer link inside the Core.

### Critical Prefixes
- **SRv6 Range**: `fd7c:3f00:f00::/40` (The "Metro Summary").
- **Specific Locators**: `/64` or `/48` tailored per Edge group.
