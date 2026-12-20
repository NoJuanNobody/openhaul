use serde::{Deserialize, Serialize};

/// Bookable vehicle class for the leased chauffeur fleet.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum VehicleClass {
    ExecutiveSedan,
    LuxurySuv,
    SprinterVipVan,
}

impl VehicleClass {
    /// Rank used for upgrade matching. Higher classes may serve lower requests.
    pub const fn rank(self) -> u8 {
        match self {
            VehicleClass::ExecutiveSedan => 1,
            VehicleClass::LuxurySuv => 2,
            VehicleClass::SprinterVipVan => 3,
        }
    }

    pub const fn passenger_capacity(self) -> u8 {
        match self {
            VehicleClass::ExecutiveSedan => 3,
            VehicleClass::LuxurySuv => 6,
            VehicleClass::SprinterVipVan => 12,
        }
    }

    /// True when `self` can fulfill a request for `requested`.
    pub const fn can_serve(self, requested: VehicleClass) -> bool {
        self.rank() >= requested.rank()
    }

    pub const fn as_str(self) -> &'static str {
        match self {
            VehicleClass::ExecutiveSedan => "EXECUTIVE_SEDAN",
            VehicleClass::LuxurySuv => "LUXURY_SUV",
            VehicleClass::SprinterVipVan => "SPRINTER_VIP_VAN",
        }
    }
}

/// Dispatch priority tiers for private chauffeur rides.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RidePriority {
    Standard,
    Executive,
    AirportFlightTracked,
    VipSecurity,
}

impl RidePriority {
    pub const fn welfare_multiplier(self) -> f64 {
        match self {
            RidePriority::Standard => 1.0,
            RidePriority::Executive => 1.6,
            RidePriority::AirportFlightTracked => 2.2,
            RidePriority::VipSecurity => 3.5,
        }
    }

    /// Maximum on-demand pickup ETA in seconds.
    pub const fn max_pickup_eta_s(self) -> u64 {
        match self {
            RidePriority::Standard => 1_800,
            RidePriority::Executive => 1_200,
            RidePriority::AirportFlightTracked => 1_500,
            RidePriority::VipSecurity => 900,
        }
    }

    pub const fn chauffeur_bonus_usd(self) -> f64 {
        match self {
            RidePriority::Standard => 0.0,
            RidePriority::Executive => 12.0,
            RidePriority::AirportFlightTracked => 18.0,
            RidePriority::VipSecurity => 35.0,
        }
    }

    pub const fn requires_privacy(self) -> bool {
        matches!(
            self,
            RidePriority::Executive
                | RidePriority::AirportFlightTracked
                | RidePriority::VipSecurity
        )
    }
}

/// Ride lifecycle states for the chauffeur chain-of-custody machine.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RideState {
    Requested,
    Dispatched,
    ChauffeurEnRoute,
    Arrived,
    InTransit,
    Completed,
    Canceled,
    Disputed,
}

impl RideState {
    pub const fn as_str(self) -> &'static str {
        match self {
            RideState::Requested => "REQUESTED",
            RideState::Dispatched => "DISPATCHED",
            RideState::ChauffeurEnRoute => "CHAUFFEUR_EN_ROUTE",
            RideState::Arrived => "ARRIVED",
            RideState::InTransit => "IN_TRANSIT",
            RideState::Completed => "COMPLETED",
            RideState::Canceled => "CANCELED",
            RideState::Disputed => "DISPUTED",
        }
    }

    pub const fn is_terminal(self) -> bool {
        matches!(self, RideState::Canceled)
    }

    pub const fn is_active(self) -> bool {
        matches!(
            self,
            RideState::Dispatched
                | RideState::ChauffeurEnRoute
                | RideState::Arrived
                | RideState::InTransit
        )
    }
}

/// Returns true when `from` -> `to` is a legal ride transition.
pub fn can_transition(from: RideState, to: RideState) -> bool {
    use RideState::*;
    matches!(
        (from, to),
        (Requested, Dispatched)
            | (Requested, Canceled)
            | (Dispatched, ChauffeurEnRoute)
            | (Dispatched, Canceled)
            | (ChauffeurEnRoute, Arrived)
            | (ChauffeurEnRoute, Canceled)
            | (Arrived, InTransit)
            | (Arrived, Canceled)
            | (Arrived, Disputed)
            | (InTransit, Completed)
            | (InTransit, Disputed)
            | (Completed, Disputed)
            | (Disputed, Completed)
    )
}

/// Apply a transition or return a static error message.
pub fn transition(from: RideState, to: RideState) -> Result<RideState, &'static str> {
    if can_transition(from, to) {
        Ok(to)
    } else {
        Err("illegal ride state transition")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn happy_path_transitions() {
        let mut state = RideState::Requested;
        for next in [
            RideState::Dispatched,
            RideState::ChauffeurEnRoute,
            RideState::Arrived,
            RideState::InTransit,
            RideState::Completed,
        ] {
            state = transition(state, next).expect("legal step");
        }
        assert_eq!(state, RideState::Completed);
    }

    #[test]
    fn cannot_skip_handoff() {
        assert!(!can_transition(RideState::Arrived, RideState::Completed));
        assert!(!can_transition(RideState::Requested, RideState::InTransit));
        assert!(transition(RideState::Canceled, RideState::Dispatched).is_err());
    }

    #[test]
    fn luxury_suv_can_upgrade_sedan_request() {
        assert!(VehicleClass::LuxurySuv.can_serve(VehicleClass::ExecutiveSedan));
        assert!(!VehicleClass::ExecutiveSedan.can_serve(VehicleClass::SprinterVipVan));
        assert_eq!(VehicleClass::SprinterVipVan.passenger_capacity(), 12);
    }
}
