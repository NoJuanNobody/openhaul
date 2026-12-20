use std::collections::HashSet;

use serde::{Deserialize, Serialize};
use stmp_core::{Coordinate, H3Cell};

use crate::economics::quote_ride;
use crate::lease::LeaseTerms;
use crate::ride::{RidePriority, VehicleClass};
use crate::{eta_seconds, CHAUFFEUR_DEADHEAD_CUTOFF_KM};

/// Availability of a leased vehicle for matching.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum VehicleAvailability {
    Available,
    OnTrip,
    Maintenance,
    OutOfService,
    InspectionHold,
}

/// Insurance / inspection coverage flag.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum CoverageStatus {
    Active,
    Pending,
    Lapsed,
    Expired,
}

impl CoverageStatus {
    pub const fn is_active(self) -> bool {
        matches!(self, CoverageStatus::Active)
    }
}

/// One matchable leased vehicle plus its assigned chauffeur.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FleetUnit {
    pub vehicle_id: String,
    pub chauffeur_id: String,
    pub vehicle_class: VehicleClass,
    pub availability: VehicleAvailability,
    pub chauffeur_online: bool,
    pub commercial_auto: CoverageStatus,
    pub hnoa_coverage: CoverageStatus,
    pub inspection_expires_epoch_s: u64,
    pub current_location: Coordinate,
    pub current_cell: H3Cell,
    pub lease: LeaseTerms,
    pub hourly_pay_usd: f64,
    pub per_mile_pay_usd: f64,
}

/// Incoming chauffeur ride request.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RideRequest {
    pub ride_id: String,
    pub pickup_location: Coordinate,
    pub pickup_cell: H3Cell,
    pub dropoff_location: Coordinate,
    pub dropoff_cell: H3Cell,
    pub vehicle_class: VehicleClass,
    pub passenger_count: u8,
    pub priority: RidePriority,
    pub scheduled_pickup_epoch_s: Option<u64>,
    pub payout_usd: f64,
}

/// Candidate or selected chauffeur assignment.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChauffeurMatchEdge {
    pub vehicle_id: String,
    pub chauffeur_id: String,
    pub ride_id: String,
    pub deadhead_km: f64,
    pub trip_km: f64,
    pub pickup_eta_s: u64,
    pub welfare_score: f64,
    pub quoted_payout_usd: f64,
    pub is_feasible: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChauffeurMatchInput {
    pub vehicles: Vec<FleetUnit>,
    pub rides: Vec<RideRequest>,
    pub now_epoch_s: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChauffeurMatchOutput {
    pub matches: Vec<ChauffeurMatchEdge>,
    pub unmatched_ride_ids: Vec<String>,
}

fn class_upgrade_penalty(vehicle: VehicleClass, requested: VehicleClass) -> f64 {
    let delta = vehicle.rank().saturating_sub(requested.rank()) as f64;
    delta * 8.0
}

/// Feasibility: class, seats, coverage, inspection, lease cap, deadhead, SLA.
pub fn is_feasible(
    unit: &FleetUnit,
    ride: &RideRequest,
    now_epoch_s: u64,
) -> Option<(f64, f64, u64)> {
    if unit.availability != VehicleAvailability::Available || !unit.chauffeur_online {
        return None;
    }
    if !unit.commercial_auto.is_active() || !unit.hnoa_coverage.is_active() {
        return None;
    }
    if unit.inspection_expires_epoch_s < now_epoch_s {
        return None;
    }
    if !unit.vehicle_class.can_serve(ride.vehicle_class) {
        return None;
    }
    if ride.passenger_count > unit.vehicle_class.passenger_capacity() {
        return None;
    }

    let deadhead_km = unit.current_location.distance_to(&ride.pickup_location);
    if deadhead_km > CHAUFFEUR_DEADHEAD_CUTOFF_KM {
        return None;
    }
    let trip_km = ride.pickup_location.distance_to(&ride.dropoff_location);
    if !unit.lease.can_cover_km(deadhead_km + trip_km) {
        return None;
    }

    let pickup_eta_s = eta_seconds(deadhead_km);
    if let Some(scheduled) = ride.scheduled_pickup_epoch_s {
        let latest_arrival = scheduled.saturating_add(300);
        if now_epoch_s.saturating_add(pickup_eta_s) > latest_arrival && scheduled > now_epoch_s {
            // Still allow pre-assignment when the pickup is more than two hours out.
            if scheduled.saturating_sub(now_epoch_s) < 7_200 {
                return None;
            }
        }
    } else if pickup_eta_s > ride.priority.max_pickup_eta_s() {
        return None;
    }

    Some((deadhead_km, trip_km, pickup_eta_s))
}

fn welfare_score(
    unit: &FleetUnit,
    ride: &RideRequest,
    deadhead_km: f64,
    trip_km: f64,
    pickup_eta_s: u64,
) -> f64 {
    let payout = if ride.payout_usd > 0.0 {
        ride.payout_usd
    } else {
        quote_ride(&crate::economics::QuoteRequest {
            vehicle_class: ride.vehicle_class,
            priority: ride.priority,
            trip_km,
            scheduled: ride.scheduled_pickup_epoch_s.is_some(),
            passenger_count: ride.passenger_count,
        })
        .total_usd
    };

    let sla_slack = ride
        .priority
        .max_pickup_eta_s()
        .saturating_sub(pickup_eta_s) as f64
        / 60.0;
    let utilization = unit.lease.utilization_pct();
    let mileage_pressure = if utilization >= 95.0 {
        45.0
    } else if utilization >= 85.0 {
        22.0
    } else if utilization >= 80.0 {
        10.0
    } else {
        0.0
    };
    let h3_bonus = {
        let d = unit.current_cell.grid_distance(&ride.pickup_cell);
        if d == u32::MAX {
            0.0
        } else {
            (6.0 - d.min(6) as f64) * 0.4
        }
    };

    (payout * ride.priority.welfare_multiplier()) - (deadhead_km * 1.25) + (trip_km * 0.15)
        - class_upgrade_penalty(unit.vehicle_class, ride.vehicle_class)
        - mileage_pressure
        + sla_slack * 0.2
        + h3_bonus
}

/// Score feasible edges and greedily assign highest welfare first.
pub fn run_chauffeur_matching(input: ChauffeurMatchInput) -> ChauffeurMatchOutput {
    let mut edges = Vec::new();
    for unit in &input.vehicles {
        for ride in &input.rides {
            let Some((deadhead_km, trip_km, pickup_eta_s)) =
                is_feasible(unit, ride, input.now_epoch_s)
            else {
                continue;
            };
            let quoted = if ride.payout_usd > 0.0 {
                ride.payout_usd
            } else {
                quote_ride(&crate::economics::QuoteRequest {
                    vehicle_class: ride.vehicle_class,
                    priority: ride.priority,
                    trip_km,
                    scheduled: ride.scheduled_pickup_epoch_s.is_some(),
                    passenger_count: ride.passenger_count,
                })
                .total_usd
            };
            edges.push(ChauffeurMatchEdge {
                vehicle_id: unit.vehicle_id.clone(),
                chauffeur_id: unit.chauffeur_id.clone(),
                ride_id: ride.ride_id.clone(),
                deadhead_km,
                trip_km,
                pickup_eta_s,
                welfare_score: welfare_score(unit, ride, deadhead_km, trip_km, pickup_eta_s),
                quoted_payout_usd: quoted,
                is_feasible: true,
            });
        }
    }

    edges.sort_by(|a, b| {
        b.welfare_score
            .partial_cmp(&a.welfare_score)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| a.vehicle_id.cmp(&b.vehicle_id))
            .then_with(|| a.ride_id.cmp(&b.ride_id))
    });

    let mut used_vehicles = HashSet::new();
    let mut used_rides = HashSet::new();
    let mut matches = Vec::new();
    for edge in edges {
        if used_vehicles.contains(&edge.vehicle_id) || used_rides.contains(&edge.ride_id) {
            continue;
        }
        used_vehicles.insert(edge.vehicle_id.clone());
        used_rides.insert(edge.ride_id.clone());
        matches.push(edge);
    }

    let unmatched_ride_ids = input
        .rides
        .iter()
        .filter(|r| !used_rides.contains(&r.ride_id))
        .map(|r| r.ride_id.clone())
        .collect();

    ChauffeurMatchOutput {
        matches,
        unmatched_ride_ids,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lease::LeaseTerms;

    fn cell_at(coord: Coordinate) -> H3Cell {
        H3Cell::from_coordinate(&coord, 8).expect("cell")
    }

    fn lease(used: f64, cap: f64) -> LeaseTerms {
        LeaseTerms {
            lease_provider: "Crescent Lease Co".into(),
            monthly_cost_usd: 2_200.0,
            monthly_mileage_cap: cap,
            overage_per_mile_usd: 0.40,
            miles_used_this_month: used,
            odometer_miles: 12_000.0,
        }
    }

    fn unit(id: &str, class: VehicleClass, loc: Coordinate, used: f64) -> FleetUnit {
        FleetUnit {
            vehicle_id: id.into(),
            chauffeur_id: format!("ch_{id}"),
            vehicle_class: class,
            availability: VehicleAvailability::Available,
            chauffeur_online: true,
            commercial_auto: CoverageStatus::Active,
            hnoa_coverage: CoverageStatus::Active,
            inspection_expires_epoch_s: 2_000_000_000,
            current_location: loc,
            current_cell: cell_at(loc),
            lease: lease(used, 2_000.0),
            hourly_pay_usd: 32.0,
            per_mile_pay_usd: 0.55,
        }
    }

    fn ride(
        id: &str,
        class: VehicleClass,
        priority: RidePriority,
        pickup: Coordinate,
    ) -> RideRequest {
        let dropoff = Coordinate::new(29.9511, -90.0715);
        RideRequest {
            ride_id: id.into(),
            pickup_location: pickup,
            pickup_cell: cell_at(pickup),
            dropoff_location: dropoff,
            dropoff_cell: cell_at(dropoff),
            vehicle_class: class,
            passenger_count: 2,
            priority,
            scheduled_pickup_epoch_s: None,
            payout_usd: 90.0,
        }
    }

    #[test]
    fn vip_ride_beats_standard_for_same_vehicle() {
        let pickup = Coordinate::new(29.9934, -90.2580);
        let output = run_chauffeur_matching(ChauffeurMatchInput {
            vehicles: vec![unit("veh_s", VehicleClass::ExecutiveSedan, pickup, 400.0)],
            rides: vec![
                ride(
                    "ride_std",
                    VehicleClass::ExecutiveSedan,
                    RidePriority::Standard,
                    pickup,
                ),
                ride(
                    "ride_vip",
                    VehicleClass::ExecutiveSedan,
                    RidePriority::VipSecurity,
                    pickup,
                ),
            ],
            now_epoch_s: 1_800_000_000,
        });
        assert_eq!(output.matches.len(), 1);
        assert_eq!(output.matches[0].ride_id, "ride_vip");
        assert_eq!(output.unmatched_ride_ids, vec!["ride_std".to_string()]);
    }

    #[test]
    fn mileage_cap_blocks_assignment() {
        let pickup = Coordinate::new(29.9934, -90.2580);
        let output = run_chauffeur_matching(ChauffeurMatchInput {
            vehicles: vec![unit("veh_capped", VehicleClass::LuxurySuv, pickup, 1_999.0)],
            rides: vec![ride(
                "ride_long",
                VehicleClass::LuxurySuv,
                RidePriority::Standard,
                pickup,
            )],
            now_epoch_s: 1_800_000_000,
        });
        assert!(output.matches.is_empty());
        assert_eq!(output.unmatched_ride_ids, vec!["ride_long".to_string()]);
    }

    #[test]
    fn sedan_cannot_take_sprinter_request() {
        let pickup = Coordinate::new(29.9511, -90.0715);
        let output = run_chauffeur_matching(ChauffeurMatchInput {
            vehicles: vec![unit(
                "veh_sedan",
                VehicleClass::ExecutiveSedan,
                pickup,
                100.0,
            )],
            rides: vec![ride(
                "ride_van",
                VehicleClass::SprinterVipVan,
                RidePriority::Executive,
                pickup,
            )],
            now_epoch_s: 1_800_000_000,
        });
        assert!(output.matches.is_empty());
    }

    #[test]
    fn lapsed_hnoa_is_infeasible() {
        let pickup = Coordinate::new(29.9511, -90.0715);
        let mut vehicle = unit("veh_ins", VehicleClass::LuxurySuv, pickup, 100.0);
        vehicle.hnoa_coverage = CoverageStatus::Lapsed;
        let output = run_chauffeur_matching(ChauffeurMatchInput {
            vehicles: vec![vehicle],
            rides: vec![ride(
                "ride_ok",
                VehicleClass::LuxurySuv,
                RidePriority::Standard,
                pickup,
            )],
            now_epoch_s: 1_800_000_000,
        });
        assert!(output.matches.is_empty());
    }
}
