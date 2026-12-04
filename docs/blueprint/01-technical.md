# 1. Technical Architecture

Status key: **Built** = present and tested in the repo. **Partial** = present but does not do what its name says. **Planned** = described, not in code.

## 1.1 System overview

OpenHaul matches parcel and freight requests to independent drivers using their own passenger vehicles. Three layers do the work:

| Layer | Location | Job | Status |
|---|---|---|---|
| Matching protocol (Rust) | `crates/stmp-core` | Capacity model, `h3o` spatial grid distance, bipartite welfare graph, `stmp_match` CLI | Built (greedy heuristic) |
| Custody and insurance (Rust) | `crates/zk-custody` | Ed25519 RFID verification, SHA-256 scan commitments, cold-chain invariant, HNOA state machine, Groth16 BN254 band-commitment proofs | Built (dev trusted setup) |
| Dispatch loop (Python) | `python/graph_loop` | 2 s tick matching (calls Rust `stmp_match`), waypoint obfuscation | Built (in simulation) |
| Chaos harness (Python) | `python/chaos_sim` | Synthetic metro and disaster scenarios, invariant checks | Built (in simulation) |

Rust `stmp-core` is the single matching source of truth. `python/graph_loop/matcher.py` serializes drivers and requests to JSON and invokes the compiled `stmp_match` binary (`crates/stmp-core/src/bin/stmp_match.rs`), with no Python fallback.

## 1.2 Spatio-Temporal Matching Protocol (STMP)

**Spatial index.** `stmp-core` uses `h3o` (v0.6) in `H3Cell::grid_distance`, parsing hex indices into `h3o::CellIndex` values and returning the true grid (k-ring) distance (or `u32::MAX` for invalid hex, mismatched resolutions, or undefined local IJ coordinate paths). **Built**, with unit tests. The Python side still supplies res-8 H3 strings in synthetic fixtures and uses Haversine distance for waypoint obfuscation.

**Capacity model.** `DriverCapacityMatrix` tracks weight, volume, and cold-chain capability for each driver, with `can_accommodate` and `reserve_capacity`. Python's generator draws drivers in the 500–1000 lb and 15–60 cu ft range. **Built**, with unit tests.

**Welfare matching.** `BipartiteGraph::compute_candidate_edges` scores driver-request edges (applying a 6.0× multiplier to `DisasterTriageFema` requests), and `solve_greedy_welfare_max` picks matches greedily. Python's `matcher.py` delegates all matching to the Rust `stmp_match` binary. **Built as greedy heuristic.** Greedy is fast and simple, but it is not globally optimal and has no approximation bound.

**Priority tiers.** `Standard`, `Expedited`, `MedicalCritical`, `DisasterTriageFema`. The tier set is mapped 1:1 between Python and the `stmp_match` JSON wire format.

**Timing.** The Python loop ticks every 2.0 s. Benchmarks in the README (4–10 ms per tick) come from the simulator with synthetic fleets. They are not measured against a real city's driver density or a real network.

## 1.3 Custody, cold chain, and insurance state (zk-custody)

**RFID commitment.** `RfidScanEvent::compute_commitment` is a SHA-256 hash over tag, package, driver, timestamp, reader key, and H3 location. **Built.** It is a hash commitment, not a hiding commitment scheme. Anyone who can guess the inputs can test them against it.

**Signature check.** `RfidScanEvent::verify_signature` performs real Ed25519 strict verification (`ed25519-dalek`) against `reader_public_key` (hex-encoded 32-byte verifying key) and `signature_hex` (hex-encoded 64-byte signature) over `RfidScanEvent::signing_bytes()` — a domain-separated (`openhaul:rfid:v1`), length-prefixed canonical encoding binding `tag_id`, `package_id`, `driver_id`, `timestamp_epoch_s`, and `location_h3`. `RfidScanEvent::sign` signs events with an `ed25519_dalek::SigningKey`. **Built**, with unit tests covering valid signatures, tampered signatures/payloads, wrong keys, and replay rejection. Production deployment still requires provisioned per-reader key management (PKI).

**Zero-knowledge proof (`crates/zk-custody/src/zk.rs`).** `BandCommitmentCircuit` implements a real `ark-groth16` (BN254) SNARK (`PROOF_TYPE = "Groth16-BN254-Custody-Band-v2"`). Given 8 private fixed-point centi-degree temperature readings `r_0..r_7` and a blinding factor `b`, `CustodyZkProof::generate_proof` proves in zero knowledge that every `min <= r_i <= max` (via 16-bit range-check decompositions) and that the readings open the public Poseidon commitment `C = Poseidon(r_0..r_7, b)`. **Built (dev setup)**, with unit tests verifying valid proofs, rejecting out-of-band readings, rejecting mismatched commitments, and rejecting tampered proof bytes.

> **Production caveats:** `zk::setup` runs a development Groth16 trusted setup driven by the caller's RNG (anyone holding the toxic waste can forge proofs); production use requires a multi-party ceremony. In addition, this circuit proves thermal band compliance against a Poseidon commitment only — it does not prove GPS route privacy or PII redaction.

**Cold-chain invariant.** `TemperatureInvariantChecker` tracks excursions outside a band (README: 2.0–8.0 °C) over a maximum duration. **Built**, with unit tests.

**HNOA state machine.** `HnoaCustodyTracker` moves through `IDLE` → `EN_ROUTE` → `IN_CUSTODY_RFID_VERIFIED` → `COMPLETED`, with `DISPUTED_EXCURSION` as a side state. **Built.** The name HNOA (Hired and Non-Owned Auto) refers to an insurance coverage type. The state machine does not itself implement insurance; §4 covers that.

## 1.4 Anti-hijacking waypoint obfuscation (graph_loop)

`WaypointObfuscator` generates intermediate waypoints every 2.0 km and withholds the true destination until the driver is within 0.8 km of it. **Built, in simulation.** Caveats:

- The threshold stops a driver from seeing the drop-off address early. It does not stop a driver who already knows the address, or a driver who reads the pickup and drop-off from the dispatch screen. The obfuscation applies only to the route the app shows.
- The obfuscator and the RFID scan share no secret, so the destination is not cryptographically protected.

## 1.5 Verification status

| Check | Result |
|---|---|
| `cargo test --workspace` | 13 tests pass (5 in `stmp-core`, 8 in `zk-custody`) |
| `cargo build --bin stmp_match` | Pass (required before Python tests) |
| `cargo clippy --workspace --all-targets -- -D warnings` | Pass |
| `cargo fmt --check` | Pass |
| `python3 -m unittest discover -s python/tests -v` | 14 tests pass |
| `python3 -m python.chaos_sim.runner --verify-invariants` | Pass |

**What the tests cover:** `h3o` grid distance math, `stmp_match` Rust-to-Python integration, `ark-groth16` BN254 `BandCommitmentCircuit` soundness/tamper rejection, Ed25519 RFID signature verification and replay rejection, cold-chain breach detection, and chaos simulation invariants. **What the tests do not cover:** production Groth16 MPC ceremony keys, provisioned hardware reader PKI, global matching optimality, and real-world driver density or network latency.

## 1.6 Decisions the technical blueprint needs from the owner

1. **Proof system.** Decided & implemented: `ark-groth16` (BN254) `BandCommitmentCircuit` in `crates/zk-custody/src/zk.rs`. Remaining: budget for circuit audit and an MPC trusted-setup ceremony before production.
2. **Single matcher.** Decided & implemented: Rust `stmp-core` is the source of truth; Python calls `stmp_match`.
3. **Spatial index.** Decided & implemented in Rust: `H3Cell::grid_distance` uses `h3o` (v0.6). Remaining: derive H3 cells from coordinates in Python's generator rather than static strings.
4. **Signature scheme.** Decided & implemented: Ed25519 strict verification (`ed25519-dalek`) in `RfidScanEvent::verify_signature`. Remaining: define per-reader key provisioning and revocation (PKI) before any pilot.
5. **Privacy claims.** Route any GPS route and PII privacy claims through counsel before they appear in marketing (the current Groth16 circuit proves thermal band compliance only).
