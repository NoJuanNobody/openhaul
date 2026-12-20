# OpenHaul Private Chauffeur Service

Private chauffeur operations on a commercially leased fleet, built on the same OpenHaul primitives as the parcel protocol: H3 spatial indexing, deadhead-aware matching, SLA windows, progressive waypoint obfuscation, and HNOA coverage state.

The parcel/freight path (`stmp-core`, `stmp_match`, `graph_loop`) is unchanged. Chauffeur matching lives in `crates/chauffeur-core` and is invoked through the `chauffeur_engine` binary.

## What runs

| Surface | Path | Role |
|---|---|---|
| Matching, quotes, lease caps, ride states, handoff PINs, VIP disclosure | `crates/chauffeur-core` | Source of truth |
| JSON engine | `cargo build --bin chauffeur_engine` | stdin/stdout process used by Python |
| Dispatch loop | `python/chauffeur/loop.py` | Tick matching + OpenHaul corridor obfuscation |
| HTTP API + SQLite | `python/chauffeur/api.py` | Persistent booking, dispatch, fleet registry |
| Web app | `python/chauffeur/static/` | Rider portal, dispatch console, fleet registry |

Demo data is seeded into `data/chauffeur.db` on first start: six leased vehicles, six chauffeurs, and sample rides in New Orleans.

## Run locally

From the repository root:

```bash
# 1. Build the engines the Python loop and API call
cargo build --bin stmp_match --bin chauffeur_engine

# 2. Install the API runtime
python3 -m pip install fastapi uvicorn pydantic

# 3. Start the chauffeur stack
python3 -m python.chauffeur
```

Open [http://127.0.0.1:8088](http://127.0.0.1:8088).

Optional environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `OPENHAUL_CHAUFFEUR_PORT` | `8088` | HTTP port |
| `OPENHAUL_CHAUFFEUR_HOST` | `127.0.0.1` | Bind address |
| `OPENHAUL_CHAUFFEUR_DB` | `data/chauffeur.db` | SQLite file (Postgres-ready SQL types) |
| `OPENHAUL_CHAUFFEUR_ENGINE_BIN` | `target/debug/chauffeur_engine` | Engine binary path |

## Using the three screens

1. **Rider booking** — choose pickup/dropoff, class, priority, and notes. The live quote is computed by the Rust economics engine. After booking, track the ride and read the handoff PIN.
2. **Dispatch console** — match open requests, advance ride states, enter the rider PIN at pickup, watch mileage-cap alerts, and review trip margin.
3. **Fleet registry** — add or edit leased vehicles, monthly obligations, odometer vs allowance, commercial auto / HNOA status, and chauffeur assignment.

Ride lifecycle:

`REQUESTED` → `DISPATCHED` → `CHAUFFEUR_EN_ROUTE` → `ARRIVED` → `IN_TRANSIT` → `COMPLETED`

`CANCELED` and `DISPUTED` are available from the legal predecessor states. `IN_TRANSIT` requires a verified handoff PIN.

## Matching and privacy

- Vehicle class, passenger count, commercial auto, HNOA, inspection, remaining lease miles, 25 km deadhead, and pickup SLA all gate feasibility.
- Priority tiers: `STANDARD`, `EXECUTIVE`, `AIRPORT_FLIGHT_TRACKED`, `VIP_SECURITY`.
- VIP and executive rides withhold rider PII and the exact dropoff from the chauffeur/ops board until terminal approach (800 m), reusing the OpenHaul obfuscation threshold. The rider portal still sees the full itinerary.

## Tests

```bash
cargo test --workspace
cargo build --bin stmp_match --bin chauffeur_engine
python3 -m pytest python/tests -v
python3 -m unittest discover -s python/tests
```

## Persistence

SQLite is the local store. Tables use `TEXT` / `REAL` / `INTEGER` columns so the same schema can move to Postgres. Delete `data/chauffeur.db` to reseed the demo fleet.
