//! Private chauffeur service primitives built on OpenHaul STMP spatial types.
//!
//! Matching, lease-cap feasibility, ride-state transitions, handoff commitments,
//! VIP waypoint privacy, and trip unit economics live in this crate. The
//! `chauffeur_engine` binary is the JSON stdin/stdout entry point used by the
//! Python API, mirroring `stmp_match`.

pub mod economics;
pub mod engine;
pub mod handoff;
pub mod lease;
pub mod matching;
pub mod privacy;
pub mod ride;

pub use economics::{
    quote_ride, trip_economics, QuoteBreakdown, QuoteRequest, TripEconomics, TripEconomicsInput,
};
pub use engine::{handle_engine_request, EngineRequest, EngineResponse};
pub use handoff::{handoff_commitment, verify_handoff_pin};
pub use lease::{LeaseAlertLevel, LeaseStatus, LeaseTerms};
pub use matching::{
    run_chauffeur_matching, ChauffeurMatchEdge, ChauffeurMatchInput, ChauffeurMatchOutput,
    FleetUnit, RideRequest,
};
pub use privacy::{obfuscate_nav, NavDisclosure, PrivacyTier};
pub use ride::{can_transition, RidePriority, RideState, VehicleClass};

/// Mean Earth-radius conversion used for lease mileage accounting.
pub const KM_TO_MILES: f64 = 0.621_371;

/// Urban chauffeur cruise speed used for ETA and duration quotes (km/h).
pub const CRUISE_SPEED_KMH: f64 = 32.0;

/// Deadhead cutoff for chauffeur matching. Tighter than parcel STMP (40 km).
pub const CHAUFFEUR_DEADHEAD_CUTOFF_KM: f64 = 25.0;

/// Convert kilometers to statute miles.
pub fn km_to_miles(km: f64) -> f64 {
    km * KM_TO_MILES
}

/// Estimated drive time in seconds at the urban cruise speed.
pub fn eta_seconds(distance_km: f64) -> u64 {
    if distance_km <= 0.0 {
        return 0;
    }
    ((distance_km / CRUISE_SPEED_KMH) * 3600.0).round() as u64
}
