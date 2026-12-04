# OpenHaul (PeerPath Logistics)

OpenHaul is a decentralized, high-resilience spatio-temporal logistics protocol and matching engine engineered for peer-to-peer parcel and freight delivery, featuring Zero-Knowledge chain-of-custody verification, anti-hijacking waypoint obfuscation, and FEMA disaster triage prioritization.

---

## Architecture & Monorepo Layout

```
openhaul/
├── Cargo.toml                          # Rust virtual workspace
├── crates/
│   ├── stmp-core/                      # Spatio-Temporal Matching Protocol (h3o, 1099 matrix, Bipartite Graph)
│   │   ├── Cargo.toml
│   │   └── src/
│   │       ├── lib.rs
│   │       └── bin/stmp_match.rs       # JSON CLI matcher binary invoked by Python
│   └── zk-custody/                     # Groth16 BN254 custody proofs, Ed25519 RFID verification, HNOA state machine
│       ├── Cargo.toml
│       └── src/
│           ├── lib.rs                  # HNOA state machine, Ed25519 RFID verification, cold-chain checker
│           └── zk.rs                   # ark-groth16 (BN254) BandCommitmentCircuit + Poseidon commitment
├── python/
│   ├── graph_loop/                     # Sub-2000ms periodic dispatch matching loop
│   │   ├── __init__.py
│   │   ├── matcher.py                  # Python bridge invoking Rust `stmp_match` binary (no Python fallback)
│   │   ├── obfuscator.py               # Dynamic progressive waypoint obfuscation engine
│   │   └── loop.py                     # 2.0s periodic tick loop
│   ├── chaos_sim/                      # Chaos engineering & disaster resilience framework
│   │   ├── __init__.py
│   │   ├── generator.py                # Synthetic telemetry generator (Normal Metro vs FEMA Disaster)
│   │   └── runner.py                   # Invariant checker (40% fleet dropouts, RFID replay attacks)
│   └── tests/
│       ├── test_graph_loop.py
│       ├── test_matcher_stmp.py
│       └── test_chaos_sim.py
├── pyproject.toml
└── README.md
```

---

## 1. Rust Crates

### `stmp-core` (Spatio-Temporal Matching Protocol)
- **H3 Spatial Indexing (`h3o`)**: Real `h3o` (v0.6) cell parsing and grid (k-ring) distance computation via `H3Cell::grid_distance`, returning `u32::MAX` on invalid hex, mismatched resolutions, or undefined local IJ paths.
- **1099 Capacity Matrix**: Models independent driver fleet constraints (500–1000 lbs, 15–60 cu ft, cold-chain refrigeration capability, and planned trajectory tracking).
- **Bipartite Social Welfare Graph & `stmp_match` CLI**: Scores candidate matching edges factoring in deadhead km, transit distance, and priority tiers (`Standard`, `Expedited`, `MedicalCritical`, `DisasterTriageFema`). Exposed via the `stmp_match` JSON binary (`crates/stmp-core/src/bin/stmp_match.rs`), which the Python dispatch loop calls directly as the single matching source of truth.

### `zk-custody` (Zero-Knowledge Chain-of-Custody)
- **HNOA State Machine**: Hired and Non-Owned Auto insurance transitions (`IDLE` -> `EN_ROUTE` -> `IN_CUSTODY_RFID_VERIFIED` -> `COMPLETED`, or `DISPUTED_EXCURSION`).
- **RFID Scan Commitment & Ed25519 Verification (`crates/zk-custody/src/lib.rs`)**: SHA-256 event commitment plus real Ed25519 strict signature verification (`ed25519-dalek`) in `RfidScanEvent::verify_signature` against `reader_public_key` (hex-encoded 32-byte verifying key) and `signature_hex` (hex-encoded 64-byte signature) over a domain-separated canonical payload binding `tag_id`, `package_id`, `driver_id`, `timestamp_epoch_s`, and `location_h3`.
- **Cold-Chain Invariant Monitoring**: Ingestion and verification of temperature telemetry thresholds (e.g. 2.0°C – 8.0°C).
- **Zero-Knowledge Groth16 Band-Commitment Proofs (`crates/zk-custody/src/zk.rs`)**: Real `ark-groth16` (BN254) `BandCommitmentCircuit` proving that 8 private centi-degree temperature readings lie inside a public `[min, max]` band and open a public Poseidon commitment `C = Poseidon(r_0..r_7, b)`. (`setup` uses a development trusted setup; production deployment requires a multi-party ceremony.)

---

## 2. Python Dispatch & Chaos Framework

### `graph_loop`
- **`matcher.py`**: Serializes drivers and requests to JSON and invokes the Rust `stmp_match` binary (`crates/stmp-core`) to enforce volume, weight, cold-chain constraints, and 6.0x FEMA disaster triage weighting (no Python fallback).
- **`obfuscator.py`**: Anti-hijacking waypoint obfuscation that withholds the final destination from the driver until entering the terminal H3 k-ring threshold (< 800m).
- **`loop.py`**: Periodic 2.0s tick loop managing active dispatches with sub-2000ms SLA.

### `chaos_sim`
- **`generator.py`**: Telemetry generator synthesizing normal metro days and severe disaster surges (e.g. Hurricane Katrina).
- **`runner.py`**: Injects 40% fleet dropouts, RFID replay attacks, and cold-chain breaches; asserts zero over-allocation, zero double-dispatch, and SLA compliance.

---

## Verification & Testing

### Running Rust Workspace Tests
```bash
cargo test --workspace
```
*Result: 13 unit tests passed (5 in `stmp-core`, 8 in `zk-custody`).*

### Building `stmp_match` & Running Python Test Suite
Python's `matcher.py` calls the compiled Rust `stmp_match` binary directly, so build it before running Python tests:
```bash
cargo build --bin stmp_match
python3 -m unittest discover -s python/tests -v
```
*Result: 14 unit/integration tests passed.*

### Benchmark Performance
*Benchmark numbers come from synthetic simulation (`chaos_sim`), not real telemetry.*
- **Matching Loop Latency**: ~4–10ms per tick (far below the 2,000ms threshold).
- **Normal Metro Match Rate**: 100% on-time matching.
- **Disaster Surge (40% Fleet Dropouts)**: 100% capacity invariant compliance, zero double dispatch, 100% malicious RFID replay rejection, and prioritizing FEMA critical cargo.
