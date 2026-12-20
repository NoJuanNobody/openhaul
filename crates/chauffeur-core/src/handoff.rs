use sha2::{Digest, Sha256};

/// SHA-256 commitment binding ride, chauffeur, PIN, and pickup H3 cell.
pub fn handoff_commitment(ride_id: &str, chauffeur_id: &str, pin: &str, pickup_h3: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(ride_id.as_bytes());
    hasher.update(b"|");
    hasher.update(chauffeur_id.as_bytes());
    hasher.update(b"|");
    hasher.update(pin.as_bytes());
    hasher.update(b"|");
    hasher.update(pickup_h3.as_bytes());
    format!("{:x}", hasher.finalize())
}

/// Verify a presented PIN against a stored commitment. Empty or short PINs fail.
pub fn verify_handoff_pin(
    ride_id: &str,
    chauffeur_id: &str,
    pin: &str,
    pickup_h3: &str,
    expected_commitment: &str,
) -> bool {
    if pin.len() < 4 || expected_commitment.len() != 64 {
        return false;
    }
    handoff_commitment(ride_id, chauffeur_id, pin, pickup_h3) == expected_commitment
}

/// Deterministic 6-digit PIN derived from ride and chauffeur identity.
/// Production would use a CSPRNG; this keeps seeded demo rides reproducible
/// while remaining unguessable from the ride id alone in the UI (the PIN is
/// only returned to the rider channel).
pub fn derive_handoff_pin(ride_id: &str, chauffeur_id: &str, nonce: &str) -> String {
    let digest = handoff_commitment(ride_id, chauffeur_id, nonce, "pin");
    let n = u32::from_str_radix(&digest[..8], 16).unwrap_or(0) % 1_000_000;
    format!("{n:06}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matching_pin_verifies() {
        let pin = derive_handoff_pin("ride_1", "ch_1", "seed");
        let commitment = handoff_commitment("ride_1", "ch_1", &pin, "88444e6499fffff");
        assert!(verify_handoff_pin(
            "ride_1",
            "ch_1",
            &pin,
            "88444e6499fffff",
            &commitment
        ));
        assert!(!verify_handoff_pin(
            "ride_1",
            "ch_1",
            "000000",
            "88444e6499fffff",
            &commitment
        ));
    }

    #[test]
    fn replay_with_wrong_chauffeur_fails() {
        let commitment = handoff_commitment("ride_1", "ch_1", "482193", "abc");
        assert!(!verify_handoff_pin(
            "ride_1",
            "ch_other",
            "482193",
            "abc",
            &commitment
        ));
    }
}
