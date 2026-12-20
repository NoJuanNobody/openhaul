use serde::{Deserialize, Serialize};
use stmp_core::Coordinate;

use crate::ride::RidePriority;

/// Terminal approach radius reused from OpenHaul waypoint obfuscation (800 m).
pub const TERMINAL_THRESHOLD_KM: f64 = 0.8;
/// Intermediate corridor step, matching `graph_loop.WaypointObfuscator`.
pub const INTERMEDIATE_STEP_KM: f64 = 2.0;

/// How aggressively dropoff and rider PII are withheld.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum PrivacyTier {
    Open,
    Progressive,
    VipHold,
}

impl PrivacyTier {
    pub fn from_priority(priority: RidePriority) -> Self {
        match priority {
            RidePriority::Standard => PrivacyTier::Open,
            RidePriority::Executive | RidePriority::AirportFlightTracked => {
                PrivacyTier::Progressive
            }
            RidePriority::VipSecurity => PrivacyTier::VipHold,
        }
    }
}

/// Navigation disclosure returned to a chauffeur client.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NavDisclosure {
    pub coordinate: Coordinate,
    pub is_terminal: bool,
    pub destination_withheld: bool,
    pub rider_pii_withheld: bool,
    pub distance_to_destination_km: f64,
}

fn interpolate(pickup: Coordinate, destination: Coordinate, ratio: f64) -> Coordinate {
    Coordinate::new(
        pickup.lat + ratio * (destination.lat - pickup.lat),
        pickup.lng + ratio * (destination.lng - pickup.lng),
    )
}

/// Progressive waypoint disclosure. VIP and executive rides withhold the true
/// dropoff until the vehicle enters the 800 m terminal ring. Standard rides
/// still hide the exact door until 800 m so the same safety rule applies, but
/// rider PII is released at dispatch for Standard only.
pub fn obfuscate_nav(
    pickup: Coordinate,
    destination: Coordinate,
    current: Coordinate,
    priority: RidePriority,
    ride_in_transit: bool,
) -> NavDisclosure {
    let dist = current.distance_to(&destination);
    let tier = PrivacyTier::from_priority(priority);
    let rider_pii_withheld = match tier {
        PrivacyTier::Open => false,
        PrivacyTier::Progressive | PrivacyTier::VipHold => !ride_in_transit,
    };

    if dist <= TERMINAL_THRESHOLD_KM {
        return NavDisclosure {
            coordinate: destination,
            is_terminal: true,
            destination_withheld: false,
            rider_pii_withheld: false,
            distance_to_destination_km: dist,
        };
    }

    let total = pickup.distance_to(&destination).max(0.001);
    let traveled = pickup.distance_to(&current).min(total);
    let steps = (total / INTERMEDIATE_STEP_KM).max(2.0);
    let ratio = ((traveled / total) * steps).floor() / steps;
    let corridor = interpolate(pickup, destination, ratio.clamp(0.0, 0.92));

    NavDisclosure {
        coordinate: corridor,
        is_terminal: false,
        destination_withheld: true,
        rider_pii_withheld,
        distance_to_destination_km: dist,
    }
}

/// Public rider label for dispatch boards before PII release.
pub fn redacted_rider_label(priority: RidePriority, rider_name: &str, released: bool) -> String {
    if released || !priority.requires_privacy() {
        return rider_name.to_string();
    }
    match priority {
        RidePriority::VipSecurity => "VIP rider".to_string(),
        RidePriority::AirportFlightTracked => "Airport guest".to_string(),
        RidePriority::Executive => "Executive guest".to_string(),
        RidePriority::Standard => rider_name.to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn vip_destination_withheld_until_terminal_ring() {
        let pickup = Coordinate::new(29.9934, -90.2580);
        let dropoff = Coordinate::new(29.9511, -90.0715);
        let far = obfuscate_nav(pickup, dropoff, pickup, RidePriority::VipSecurity, false);
        assert!(far.destination_withheld);
        assert!(!far.is_terminal);
        assert!(far.rider_pii_withheld);
        assert_ne!(far.coordinate, dropoff);

        let near = Coordinate::new(29.9514, -90.0718);
        let disclosed = obfuscate_nav(pickup, dropoff, near, RidePriority::VipSecurity, true);
        assert!(disclosed.is_terminal);
        assert!(!disclosed.destination_withheld);
        assert_eq!(disclosed.coordinate, dropoff);
    }

    #[test]
    fn standard_releases_rider_name() {
        assert_eq!(
            redacted_rider_label(RidePriority::Standard, "Jordan Hale", false),
            "Jordan Hale"
        );
        assert_eq!(
            redacted_rider_label(RidePriority::VipSecurity, "Jordan Hale", false),
            "VIP rider"
        );
    }
}
