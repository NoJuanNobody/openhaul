use serde::{Deserialize, Serialize};
use stmp_core::{Coordinate, H3Cell};

use crate::economics::{
    quote_ride, trip_economics, QuoteBreakdown, QuoteRequest, TripEconomics, TripEconomicsInput,
};
use crate::handoff::{derive_handoff_pin, handoff_commitment, verify_handoff_pin};
use crate::lease::{LeaseStatus, LeaseTerms};
use crate::matching::{run_chauffeur_matching, ChauffeurMatchInput, ChauffeurMatchOutput};
use crate::privacy::{obfuscate_nav, redacted_rider_label, NavDisclosure};
use crate::ride::{can_transition, RidePriority, RideState};

/// JSON operations accepted by `chauffeur_engine`.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum EngineRequest {
    Match(ChauffeurMatchInput),
    Quote {
        quote: QuoteRequest,
    },
    Economics {
        revenue_usd: f64,
        trip_km: f64,
        deadhead_km: f64,
        duration_s: u64,
        lease: LeaseTerms,
        hourly_pay_usd: f64,
        per_mile_pay_usd: f64,
        priority: RidePriority,
    },
    Cell {
        lat: f64,
        lng: f64,
        #[serde(default = "default_resolution")]
        resolution: u8,
    },
    LeaseStatus {
        lease: LeaseTerms,
        #[serde(default)]
        trip_km: f64,
    },
    CanTransition {
        from: RideState,
        to: RideState,
    },
    HandoffIssue {
        ride_id: String,
        chauffeur_id: String,
        pickup_h3: String,
        nonce: String,
    },
    HandoffVerify {
        ride_id: String,
        chauffeur_id: String,
        pin: String,
        pickup_h3: String,
        commitment: String,
    },
    Obfuscate {
        pickup: Coordinate,
        dropoff: Coordinate,
        current: Coordinate,
        priority: RidePriority,
        ride_in_transit: bool,
        rider_name: String,
    },
}

fn default_resolution() -> u8 {
    8
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum EngineResponse {
    Match(ChauffeurMatchOutput),
    Quote {
        quote: QuoteBreakdown,
    },
    Economics {
        economics: TripEconomics,
    },
    Cell {
        cell: H3Cell,
    },
    LeaseStatus {
        status: LeaseStatus,
    },
    CanTransition {
        allowed: bool,
    },
    HandoffIssue {
        pin: String,
        commitment: String,
    },
    HandoffVerify {
        valid: bool,
    },
    Obfuscate {
        nav: NavDisclosure,
        rider_label: String,
    },
    Error {
        message: String,
    },
}

/// Execute one engine operation.
pub fn handle_engine_request(request: EngineRequest) -> EngineResponse {
    match request {
        EngineRequest::Match(input) => EngineResponse::Match(run_chauffeur_matching(input)),
        EngineRequest::Quote { quote } => EngineResponse::Quote {
            quote: quote_ride(&quote),
        },
        EngineRequest::Economics {
            revenue_usd,
            trip_km,
            deadhead_km,
            duration_s,
            lease,
            hourly_pay_usd,
            per_mile_pay_usd,
            priority,
        } => EngineResponse::Economics {
            economics: trip_economics(&TripEconomicsInput {
                revenue_usd,
                trip_km,
                deadhead_km,
                duration_s,
                lease,
                hourly_pay_usd,
                per_mile_pay_usd,
                priority,
            }),
        },
        EngineRequest::Cell {
            lat,
            lng,
            resolution,
        } => match H3Cell::from_coordinate(&Coordinate::new(lat, lng), resolution) {
            Some(cell) => EngineResponse::Cell { cell },
            None => EngineResponse::Error {
                message: "invalid coordinate or H3 resolution".into(),
            },
        },
        EngineRequest::LeaseStatus { lease, trip_km } => EngineResponse::LeaseStatus {
            status: lease.status_after_km(trip_km),
        },
        EngineRequest::CanTransition { from, to } => EngineResponse::CanTransition {
            allowed: can_transition(from, to),
        },
        EngineRequest::HandoffIssue {
            ride_id,
            chauffeur_id,
            pickup_h3,
            nonce,
        } => {
            let pin = derive_handoff_pin(&ride_id, &chauffeur_id, &nonce);
            let commitment = handoff_commitment(&ride_id, &chauffeur_id, &pin, &pickup_h3);
            EngineResponse::HandoffIssue { pin, commitment }
        }
        EngineRequest::HandoffVerify {
            ride_id,
            chauffeur_id,
            pin,
            pickup_h3,
            commitment,
        } => EngineResponse::HandoffVerify {
            valid: verify_handoff_pin(&ride_id, &chauffeur_id, &pin, &pickup_h3, &commitment),
        },
        EngineRequest::Obfuscate {
            pickup,
            dropoff,
            current,
            priority,
            ride_in_transit,
            rider_name,
        } => {
            let nav = obfuscate_nav(pickup, dropoff, current, priority, ride_in_transit);
            let rider_label = redacted_rider_label(priority, &rider_name, !nav.rider_pii_withheld);
            EngineResponse::Obfuscate { nav, rider_label }
        }
    }
}
