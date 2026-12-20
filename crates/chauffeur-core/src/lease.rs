use serde::{Deserialize, Serialize};

use crate::km_to_miles;

/// Commercial lease terms attached to a fleet vehicle.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LeaseTerms {
    pub lease_provider: String,
    pub monthly_cost_usd: f64,
    pub monthly_mileage_cap: f64,
    pub overage_per_mile_usd: f64,
    pub miles_used_this_month: f64,
    pub odometer_miles: f64,
}

/// Utilization band for mileage-cap alerts.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum LeaseAlertLevel {
    Ok,
    Watch,
    Critical,
    Exceeded,
}

/// Computed lease utilization snapshot.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LeaseStatus {
    pub remaining_miles: f64,
    pub utilization_pct: f64,
    pub cost_per_allowed_mile_usd: f64,
    pub alert_level: LeaseAlertLevel,
    pub projected_overage_miles: f64,
}

impl LeaseTerms {
    pub fn remaining_miles(&self) -> f64 {
        (self.monthly_mileage_cap - self.miles_used_this_month).max(0.0)
    }

    pub fn utilization_pct(&self) -> f64 {
        if self.monthly_mileage_cap <= 0.0 {
            return 100.0;
        }
        (self.miles_used_this_month / self.monthly_mileage_cap) * 100.0
    }

    pub fn cost_per_allowed_mile_usd(&self) -> f64 {
        if self.monthly_mileage_cap <= 0.0 {
            return 0.0;
        }
        self.monthly_cost_usd / self.monthly_mileage_cap
    }

    pub fn alert_level(&self) -> LeaseAlertLevel {
        let pct = self.utilization_pct();
        if self.miles_used_this_month >= self.monthly_mileage_cap {
            LeaseAlertLevel::Exceeded
        } else if pct >= 95.0 {
            LeaseAlertLevel::Critical
        } else if pct >= 80.0 {
            LeaseAlertLevel::Watch
        } else {
            LeaseAlertLevel::Ok
        }
    }

    /// True when the remaining monthly allowance can cover `trip_km` of driving.
    pub fn can_cover_km(&self, trip_km: f64) -> bool {
        self.remaining_miles() + 1e-9 >= km_to_miles(trip_km)
    }

    pub fn status_after_km(&self, trip_km: f64) -> LeaseStatus {
        let added = km_to_miles(trip_km);
        let projected_used = self.miles_used_this_month + added;
        let projected_overage = (projected_used - self.monthly_mileage_cap).max(0.0);
        LeaseStatus {
            remaining_miles: self.remaining_miles(),
            utilization_pct: self.utilization_pct(),
            cost_per_allowed_mile_usd: self.cost_per_allowed_mile_usd(),
            alert_level: self.alert_level(),
            projected_overage_miles: projected_overage,
        }
    }

    pub fn status(&self) -> LeaseStatus {
        self.status_after_km(0.0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> LeaseTerms {
        LeaseTerms {
            lease_provider: "Meridian Fleet Lease".into(),
            monthly_cost_usd: 2_400.0,
            monthly_mileage_cap: 2_000.0,
            overage_per_mile_usd: 0.45,
            miles_used_this_month: 1_620.0,
            odometer_miles: 18_440.0,
        }
    }

    #[test]
    fn watch_alert_at_eighty_percent() {
        let status = sample().status();
        assert_eq!(status.alert_level, LeaseAlertLevel::Watch);
        assert!((status.remaining_miles - 380.0).abs() < 1e-9);
        assert!((status.cost_per_allowed_mile_usd - 1.2).abs() < 1e-9);
    }

    #[test]
    fn remaining_cap_blocks_long_trip() {
        let lease = sample();
        assert!(lease.can_cover_km(100.0));
        assert!(!lease.can_cover_km(800.0));
    }

    #[test]
    fn exceeded_when_over_cap() {
        let mut lease = sample();
        lease.miles_used_this_month = 2_010.0;
        assert_eq!(lease.alert_level(), LeaseAlertLevel::Exceeded);
        assert_eq!(lease.remaining_miles(), 0.0);
    }
}
