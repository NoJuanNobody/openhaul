use serde::{Deserialize, Serialize};

use crate::km_to_miles;
use crate::lease::LeaseTerms;
use crate::ride::{RidePriority, VehicleClass};
use crate::{eta_seconds, CRUISE_SPEED_KMH};

/// Inputs for a transparent rider quote.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QuoteRequest {
    pub vehicle_class: VehicleClass,
    pub priority: RidePriority,
    pub trip_km: f64,
    pub scheduled: bool,
    pub passenger_count: u8,
}

/// Itemized quote shown in the rider portal.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QuoteBreakdown {
    pub base_fare_usd: f64,
    pub distance_usd: f64,
    pub time_usd: f64,
    pub airport_surcharge_usd: f64,
    pub vip_surcharge_usd: f64,
    pub executive_surcharge_usd: f64,
    pub scheduling_fee_usd: f64,
    pub extra_passenger_usd: f64,
    pub total_usd: f64,
    pub estimated_minutes: f64,
    pub trip_miles: f64,
    pub trip_km: f64,
}

/// Inputs for trip unit-economics after assignment.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TripEconomicsInput {
    pub revenue_usd: f64,
    pub trip_km: f64,
    pub deadhead_km: f64,
    pub duration_s: u64,
    pub lease: LeaseTerms,
    pub hourly_pay_usd: f64,
    pub per_mile_pay_usd: f64,
    pub priority: RidePriority,
}

/// Per-trip unit economics after assignment.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TripEconomics {
    pub revenue_usd: f64,
    pub trip_miles: f64,
    pub deadhead_miles: f64,
    pub billed_miles: f64,
    pub lease_cost_per_mile_usd: f64,
    pub allocated_lease_cost_usd: f64,
    pub overage_cost_usd: f64,
    pub chauffeur_pay_usd: f64,
    pub gross_margin_usd: f64,
    pub gross_margin_pct: f64,
}

struct ClassRates {
    base: f64,
    per_mile: f64,
    per_minute: f64,
    included_passengers: u8,
}

fn rates(class: VehicleClass) -> ClassRates {
    match class {
        VehicleClass::ExecutiveSedan => ClassRates {
            base: 45.0,
            per_mile: 3.25,
            per_minute: 0.85,
            included_passengers: 2,
        },
        VehicleClass::LuxurySuv => ClassRates {
            base: 65.0,
            per_mile: 4.10,
            per_minute: 1.05,
            included_passengers: 4,
        },
        VehicleClass::SprinterVipVan => ClassRates {
            base: 95.0,
            per_mile: 5.40,
            per_minute: 1.35,
            included_passengers: 6,
        },
    }
}

fn round_cents(value: f64) -> f64 {
    (value * 100.0).round() / 100.0
}

/// Transparent live quote used by the booking portal and matcher payout fallback.
pub fn quote_ride(req: &QuoteRequest) -> QuoteBreakdown {
    let rates = rates(req.vehicle_class);
    let trip_miles = km_to_miles(req.trip_km.max(0.0));
    let estimated_minutes = if req.trip_km <= 0.0 {
        0.0
    } else {
        (req.trip_km / CRUISE_SPEED_KMH) * 60.0
    };
    let extra_pax = req
        .passenger_count
        .saturating_sub(rates.included_passengers) as f64;
    let extra_passenger_usd = extra_pax * 8.0;
    let airport = if req.priority == RidePriority::AirportFlightTracked {
        18.0
    } else {
        0.0
    };
    let vip = if req.priority == RidePriority::VipSecurity {
        75.0
    } else {
        0.0
    };
    let executive = if req.priority == RidePriority::Executive {
        20.0
    } else {
        0.0
    };
    let scheduling = if req.scheduled { 8.0 } else { 0.0 };
    let distance_usd = trip_miles * rates.per_mile;
    let time_usd = estimated_minutes * rates.per_minute;
    let subtotal = rates.base
        + distance_usd
        + time_usd
        + airport
        + vip
        + executive
        + scheduling
        + extra_passenger_usd;
    let minimum = rates.base + 12.0;
    let total = subtotal.max(minimum);

    QuoteBreakdown {
        base_fare_usd: round_cents(rates.base),
        distance_usd: round_cents(distance_usd),
        time_usd: round_cents(time_usd),
        airport_surcharge_usd: round_cents(airport),
        vip_surcharge_usd: round_cents(vip),
        executive_surcharge_usd: round_cents(executive),
        scheduling_fee_usd: round_cents(scheduling),
        extra_passenger_usd: round_cents(extra_passenger_usd),
        total_usd: round_cents(total),
        estimated_minutes: round_cents(estimated_minutes),
        trip_miles: round_cents(trip_miles),
        trip_km: round_cents(req.trip_km),
    }
}

/// Revenue vs lease cost per mile, chauffeur pay, and gross margin.
pub fn trip_economics(input: &TripEconomicsInput) -> TripEconomics {
    let trip_miles = km_to_miles(input.trip_km.max(0.0));
    let deadhead_miles = km_to_miles(input.deadhead_km.max(0.0));
    let billed_miles = trip_miles + deadhead_miles;
    let lease_cpm = input.lease.cost_per_allowed_mile_usd();
    let projected_used = input.lease.miles_used_this_month + billed_miles;
    let overage_miles = (projected_used - input.lease.monthly_mileage_cap).max(0.0)
        - (input.lease.miles_used_this_month - input.lease.monthly_mileage_cap).max(0.0);
    let allocated_lease = billed_miles * lease_cpm;
    let overage_cost = overage_miles.max(0.0) * input.lease.overage_per_mile_usd;
    let hours = input.duration_s as f64 / 3600.0;
    let chauffeur_pay = hours * input.hourly_pay_usd
        + billed_miles * input.per_mile_pay_usd
        + input.priority.chauffeur_bonus_usd();
    let total_cost = allocated_lease + overage_cost + chauffeur_pay;
    let margin = input.revenue_usd - total_cost;
    let margin_pct = if input.revenue_usd.abs() < 1e-9 {
        0.0
    } else {
        (margin / input.revenue_usd) * 100.0
    };

    TripEconomics {
        revenue_usd: round_cents(input.revenue_usd),
        trip_miles: round_cents(trip_miles),
        deadhead_miles: round_cents(deadhead_miles),
        billed_miles: round_cents(billed_miles),
        lease_cost_per_mile_usd: round_cents(lease_cpm),
        allocated_lease_cost_usd: round_cents(allocated_lease),
        overage_cost_usd: round_cents(overage_cost),
        chauffeur_pay_usd: round_cents(chauffeur_pay),
        gross_margin_usd: round_cents(margin),
        gross_margin_pct: round_cents(margin_pct),
    }
}

/// Duration estimate helper used when a trip has not finished yet.
pub fn estimated_duration_s(trip_km: f64, deadhead_km: f64) -> u64 {
    eta_seconds(trip_km + deadhead_km)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sedan_quote_includes_distance_and_time() {
        let quote = quote_ride(&QuoteRequest {
            vehicle_class: VehicleClass::ExecutiveSedan,
            priority: RidePriority::Standard,
            trip_km: 16.09344, // ~10 miles
            scheduled: false,
            passenger_count: 2,
        });
        assert!(quote.total_usd > 45.0);
        assert!((quote.trip_miles - 10.0).abs() < 0.05);
        assert_eq!(quote.airport_surcharge_usd, 0.0);
    }

    #[test]
    fn vip_airport_quote_adds_surcharges() {
        let quote = quote_ride(&QuoteRequest {
            vehicle_class: VehicleClass::SprinterVipVan,
            priority: RidePriority::VipSecurity,
            trip_km: 20.0,
            scheduled: true,
            passenger_count: 8,
        });
        assert_eq!(quote.vip_surcharge_usd, 75.0);
        assert_eq!(quote.scheduling_fee_usd, 8.0);
        assert_eq!(quote.extra_passenger_usd, 16.0);
        assert!(quote.total_usd > 95.0 + 75.0);
    }

    #[test]
    fn margin_subtracts_lease_and_pay() {
        let lease = LeaseTerms {
            lease_provider: "Meridian".into(),
            monthly_cost_usd: 2_000.0,
            monthly_mileage_cap: 2_000.0,
            overage_per_mile_usd: 0.50,
            miles_used_this_month: 100.0,
            odometer_miles: 9_000.0,
        };
        let econ = trip_economics(&TripEconomicsInput {
            revenue_usd: 120.0,
            trip_km: 16.09344,
            deadhead_km: 3.218688,
            duration_s: 1_800,
            lease,
            hourly_pay_usd: 30.0,
            per_mile_pay_usd: 0.50,
            priority: RidePriority::Standard,
        });
        assert!((econ.lease_cost_per_mile_usd - 1.0).abs() < 0.01);
        assert!(econ.allocated_lease_cost_usd > 11.0);
        assert!(econ.chauffeur_pay_usd > 15.0);
        assert!(econ.gross_margin_usd < 120.0);
        assert!(econ.gross_margin_pct < 100.0);
    }
}
