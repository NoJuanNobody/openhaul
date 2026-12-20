# OpenHaul (PeerPath Logistics)

OpenHaul is a decentralized, high-resilience spatio-temporal logistics protocol and matching engine engineered for peer-to-peer parcel and freight delivery, featuring Zero-Knowledge chain-of-custody verification, anti-hijacking waypoint obfuscation, and FEMA disaster triage prioritization.

---

## Architecture & Monorepo Layout

```
openhaul/
├── Cargo.toml                          # Rust virtual workspace
├── crates/
│   ├── stmp-core/                      # Spatio-Temporal Matching Protocol (H3, 1099 matrix, Bipartite Graph)
│   │   ├── Cargo.toml
│   │   └── src/lib.rs
│   ├── zk-custody/                     # Zero-Knowledge chain-of-custody, RFID verification, HNOA state machine
│   │   ├── Cargo.toml
│   │   └── src/lib.rs
│   └── chauffeur-core/                 # Leased-fleet chauffeur matching, ride lifecycle, unit economics
│       ├── Cargo.toml
│       └── src/lib.rs
├── python/
│   ├── graph_loop/                     # Sub-2000ms periodic dispatch matching loop
│   │   ├── __init__.py
│   │   ├── matcher.py                  # Bipartite welfare maximization solver
│   │   ├── obfuscator.py               # Dynamic progressive waypoint obfuscation engine
│   │   └── loop.py                     # 2.0s periodic tick loop
│   ├── chaos_sim/                      # Chaos engineering & disaster resilience framework
│   │   ├── __init__.py
│   │   ├── generator.py                # Synthetic telemetry generator (Normal Metro vs FEMA Disaster)
│   │   └── runner.py                   # Invariant checker (40% fleet dropouts, RFID replay attacks)
│   ├── chauffeur/                      # Private chauffeur API, SQLite store, and web app
│   └── tests/
│       ├── test_graph_loop.py
│       └── test_chaos_sim.py
├── docs/chauffeur/README.md            # Chauffeur service run instructions
├── pyproject.toml
└── README.md
```

---

## 1. Rust Crates

### `stmp-core` (Spatio-Temporal Matching Protocol)
- **H3 Spatial Indexing**: Spatial cell coordinate hashing and grid distance computations.
- **1099 Capacity Matrix**: Models independent driver fleet constraints (500–1000 lbs, 15–60 cu ft, cold-chain refrigeration capability, and planned trajectory tracking).
- **Bipartite Social Welfare Graph**: Scores candidate matching edges factoring in deadhead km, transit distance, and priority tiers (`Standard`, `Expedited`, `MedicalCritical`, `DisasterTriageFema`).

### `chauffeur-core` (Leased-fleet private chauffeur)
- Reuses `stmp-core` coordinates and H3 cells for chauffeur-to-ride matching.
- Feasibility covers vehicle class, passenger count, commercial auto / HNOA, inspection, remaining lease miles, deadhead, and pickup SLA.
- Priority tiers: `STANDARD`, `EXECUTIVE`, `AIRPORT_FLIGHT_TRACKED`, `VIP_SECURITY`.
- Ride state machine, SHA-256 handoff PIN commitments, VIP destination withholding, live quotes, and trip margin (revenue vs lease cost per mile vs chauffeur pay).
- JSON engine: `cargo build --bin chauffeur_engine`.

### `zk-custody` (Zero-Knowledge Chain-of-Custody)
- **HNOA State Machine**: Hired and Non-Owned Auto insurance transitions (`IDLE` -> `EN_ROUTE` -> `IN_CUSTODY_RFID_VERIFIED` -> `COMPLETED`, or `DISPUTED_EXCURSION`).
- **RFID Scan Commitment**: SHA-256 hash commitment binding driver identity, package RFID tag, reader public key, and H3 location. RFID signature verification is simulated (string-based check), not cryptographic.
- **Cold-Chain Invariant Monitoring**: Ingestion and verification of temperature telemetry thresholds (e.g. 2.0°C – 8.0°C).
- **Integrity commitment (SHA-256, simulated proof object — not zero-knowledge; real Groth16 circuit planned)**: `CustodyZkProof::generate_proof` produces a SHA-256 hash over custody and thermal data that anyone can recompute. Privacy (no leaking driver GPS routes or PII) is a planned property, not implemented.

---

## 2. Python Dispatch & Chaos Framework

### `graph_loop`
- **`matcher.py`**: Solves bipartite welfare maximization under volume, weight, and cold-chain constraints, weighting FEMA disaster triage at 6.0x.
- **`obfuscator.py`**: Anti-hijacking waypoint obfuscation that withholds the final destination from the driver until entering the terminal H3 k-ring threshold (< 800m).
- **`loop.py`**: Periodic 2.0s tick loop managing active dispatches with sub-2000ms SLA.

### `chaos_sim`
- **`generator.py`**: Telemetry generator synthesizing normal metro days and severe disaster surges (e.g. Hurricane Katrina).
- **`runner.py`**: Injects 40% fleet dropouts, RFID replay attacks, and cold-chain breaches; asserts zero over-allocation, zero double-dispatch, and SLA compliance.

---

## 3. Private Chauffeur Service

The chauffeur product is a leased-fleet overlay on OpenHaul, not a replacement for parcel/freight matching. Full run instructions: [`docs/chauffeur/README.md`](docs/chauffeur/README.md).

```bash
cargo build --bin stmp_match --bin chauffeur_engine
python3 -m pip install fastapi uvicorn pydantic
python3 -m python.chauffeur
```

Then open [http://127.0.0.1:8088](http://127.0.0.1:8088) for rider booking, dispatch, and the leased fleet registry. Demo vehicles, chauffeurs, and rides persist in `data/chauffeur.db`.

---

## Verification & Testing

### Running Rust Workspace Tests
```bash
cargo test --workspace
```

### Running Python Test Suite
```bash
cargo build --bin stmp_match --bin chauffeur_engine
python3 -m pip install pytest fastapi uvicorn httpx
python3 -m pytest python/tests -v
python3 -m unittest discover -s python/tests
```

### Benchmark Performance
*Benchmark numbers come from synthetic simulation (`chaos_sim`), not real telemetry.*
- **Matching Loop Latency**: ~4–10ms per tick (far below the 2,000ms threshold).
- **Normal Metro Match Rate**: 100% on-time matching.
- **Disaster Surge (40% Fleet Dropouts)**: 100% capacity invariant compliance, zero double dispatch, 100% malicious RFID replay rejection, and prioritizing FEMA critical cargo.
