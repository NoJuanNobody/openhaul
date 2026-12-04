use ark_std::rand::{CryptoRng, RngCore};
use ed25519_dalek::{Signature, Signer};
pub use ed25519_dalek::{SigningKey, VerifyingKey};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fmt;

pub mod zk;
pub use zk::{
    commit, setup, to_centi, BandCommitmentCircuit, CustodyKeys, CustodyStatement, CustodyWitness,
    CustodyZkProof, ZkError, RANGE_BITS, READINGS,
};

/// Hired and Non-Owned Auto (HNOA) insurance state machine states.
/// Transition flow: IDLE -> EN_ROUTE -> IN_CUSTODY_RFID_VERIFIED -> COMPLETED
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum HnoaState {
    Idle,
    EnRoute,
    InCustodyRfidVerified,
    Completed,
    DisputedExcursion,
}

impl fmt::Display for HnoaState {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            HnoaState::Idle => write!(f, "IDLE"),
            HnoaState::EnRoute => write!(f, "EN_ROUTE"),
            HnoaState::InCustodyRfidVerified => write!(f, "IN_CUSTODY_RFID_VERIFIED"),
            HnoaState::Completed => write!(f, "COMPLETED"),
            HnoaState::DisputedExcursion => write!(f, "DISPUTED_EXCURSION"),
        }
    }
}

/// RFID Scan Event payload used to cryptographically bind physical custody handover.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RfidScanEvent {
    pub tag_id: String,
    pub package_id: String,
    pub driver_id: String,
    pub timestamp_epoch_s: u64,
    pub reader_public_key: String,
    pub signature_hex: String,
    pub location_h3: String,
}

impl RfidScanEvent {
    /// Computes SHA-256 event commitment digest.
    pub fn compute_commitment(&self) -> String {
        let mut hasher = Sha256::new();
        hasher.update(self.tag_id.as_bytes());
        hasher.update(self.package_id.as_bytes());
        hasher.update(self.driver_id.as_bytes());
        hasher.update(self.timestamp_epoch_s.to_le_bytes());
        hasher.update(self.reader_public_key.as_bytes());
        hasher.update(self.location_h3.as_bytes());
        let result = hasher.finalize();
        format!("{:x}", result)
    }

    /// Domain-separated canonical byte payload signed by the RFID reader's Ed25519 key.
    /// Binds `tag_id`, `package_id`, `driver_id`, `timestamp_epoch_s`, and `location_h3`
    /// using length-prefixed fields to prevent boundary-ambiguity collisions.
    pub fn signing_bytes(&self) -> Vec<u8> {
        const DOMAIN: &[u8] = b"openhaul:rfid:v1";
        let mut buf = Vec::with_capacity(
            DOMAIN.len()
                + 4 * 4
                + 8
                + self.tag_id.len()
                + self.package_id.len()
                + self.driver_id.len()
                + self.location_h3.len(),
        );
        buf.extend_from_slice(DOMAIN);
        for field in [
            self.tag_id.as_bytes(),
            self.package_id.as_bytes(),
            self.driver_id.as_bytes(),
        ] {
            buf.extend_from_slice(&(field.len() as u32).to_le_bytes());
            buf.extend_from_slice(field);
        }
        buf.extend_from_slice(&self.timestamp_epoch_s.to_le_bytes());
        let loc = self.location_h3.as_bytes();
        buf.extend_from_slice(&(loc.len() as u32).to_le_bytes());
        buf.extend_from_slice(loc);
        buf
    }

    /// Signs this RFID scan event with the reader's Ed25519 signing key, populating
    /// `reader_public_key` (hex-encoded 32-byte verifying key) and `signature_hex`
    /// (hex-encoded 64-byte Ed25519 signature).
    pub fn sign(&mut self, signing_key: &SigningKey) {
        self.reader_public_key = hex::encode(signing_key.verifying_key().to_bytes());
        let signature = signing_key.sign(&self.signing_bytes());
        self.signature_hex = hex::encode(signature.to_bytes());
    }

    /// Verifies the Ed25519 signature (`signature_hex`) against `reader_public_key`
    /// over `self.signing_bytes()` using strict verification.
    pub fn verify_signature(&self) -> bool {
        let Ok(pk_bytes) = hex::decode(&self.reader_public_key) else {
            return false;
        };
        let Ok(pk_array): Result<[u8; 32], _> = pk_bytes.try_into() else {
            return false;
        };
        let Ok(verifying_key) = VerifyingKey::from_bytes(&pk_array) else {
            return false;
        };

        let Ok(sig_bytes) = hex::decode(&self.signature_hex) else {
            return false;
        };
        let Ok(sig_array): Result<[u8; 64], _> = sig_bytes.try_into() else {
            return false;
        };
        let signature = Signature::from_bytes(&sig_array);

        verifying_key
            .verify_strict(&self.signing_bytes(), &signature)
            .is_ok()
    }
}

/// Temperature telemetry point for cold-chain monitoring.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TemperatureTelemetry {
    pub package_id: String,
    pub timestamp_epoch_s: u64,
    pub temperature_celsius: f64,
}

/// Cold-chain temperature invariant checker.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TemperatureInvariantChecker {
    pub min_allowed_celsius: f64,
    pub max_allowed_celsius: f64,
    pub max_excursion_duration_s: u64,
    pub consecutive_breach_count: u32,
    pub excursion_detected: bool,
}

impl TemperatureInvariantChecker {
    pub fn new(min_celsius: f64, max_celsius: f64, max_excursion_duration_s: u64) -> Self {
        Self {
            min_allowed_celsius: min_celsius,
            max_allowed_celsius: max_celsius,
            max_excursion_duration_s,
            consecutive_breach_count: 0,
            excursion_detected: false,
        }
    }

    pub fn record_observation(&mut self, telemetry: &TemperatureTelemetry) -> bool {
        let temp = telemetry.temperature_celsius;
        if temp < self.min_allowed_celsius || temp > self.max_allowed_celsius {
            self.consecutive_breach_count += 1;
            // Breach sustained longer than tolerance threshold
            if self.consecutive_breach_count >= 3 {
                self.excursion_detected = true;
            }
        } else {
            self.consecutive_breach_count = 0;
        }
        !self.excursion_detected
    }
}

/// HNOA (Hired and Non-Owned Auto) Insurance Policy & State Machine Tracker.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HnoaCustodyTracker {
    pub package_id: String,
    pub driver_id: String,
    pub current_state: HnoaState,
    pub rfid_commitment: Option<String>,
    pub zk_proof: Option<CustodyZkProof>,
    pub temp_checker: TemperatureInvariantChecker,
    pub state_history: Vec<(HnoaState, u64)>,
}

impl HnoaCustodyTracker {
    pub fn new(package_id: &str, driver_id: &str, min_temp: f64, max_temp: f64) -> Self {
        Self {
            package_id: package_id.to_string(),
            driver_id: driver_id.to_string(),
            current_state: HnoaState::Idle,
            rfid_commitment: None,
            zk_proof: None,
            temp_checker: TemperatureInvariantChecker::new(min_temp, max_temp, 300),
            state_history: vec![(HnoaState::Idle, 0)],
        }
    }

    /// Transition to EN_ROUTE when driver accepts dispatch and heads to pickup.
    pub fn transition_to_en_route(&mut self, timestamp: u64) -> Result<(), &'static str> {
        if self.current_state != HnoaState::Idle {
            return Err("Invalid transition: must be in IDLE to transition to EN_ROUTE");
        }
        self.current_state = HnoaState::EnRoute;
        self.state_history.push((HnoaState::EnRoute, timestamp));
        Ok(())
    }

    /// Transition to IN_CUSTODY_RFID_VERIFIED upon physical RFID scan & ZK proof generation.
    /// The caller supplies the private readings and blinding; the proof shows they lie
    /// within this tracker's band and open the returned commitment `C`.
    pub fn transition_to_in_custody<R: RngCore + CryptoRng>(
        &mut self,
        rfid_event: &RfidScanEvent,
        timestamp: u64,
        keys: &CustodyKeys,
        witness: &CustodyWitness,
        rng: &mut R,
    ) -> Result<CustodyZkProof, &'static str> {
        if self.current_state != HnoaState::EnRoute {
            return Err(
                "Invalid transition: must be EN_ROUTE to transition to IN_CUSTODY_RFID_VERIFIED",
            );
        }
        if !rfid_event.verify_signature() {
            return Err("Invalid RFID cryptographic signature; proof generation failed");
        }
        if self.temp_checker.excursion_detected {
            return Err("Temperature invariant breached; cannot generate compliant proof");
        }

        let statement = CustodyStatement::for_witness(
            witness,
            to_centi(self.temp_checker.min_allowed_celsius),
            to_centi(self.temp_checker.max_allowed_celsius),
        );
        let proof =
            CustodyZkProof::generate_proof(keys, witness, &statement, rng).map_err(|_| {
                "ZK proof generation failed: reading outside band or commitment mismatch"
            })?;

        if !proof.verify(&keys.verifying_key, &statement) {
            return Err("ZK proof verification failed");
        }

        self.rfid_commitment = Some(rfid_event.compute_commitment());
        self.zk_proof = Some(proof.clone());
        self.current_state = HnoaState::InCustodyRfidVerified;
        self.state_history
            .push((HnoaState::InCustodyRfidVerified, timestamp));
        Ok(proof)
    }

    /// Ingest temperature telemetry and update state if cold chain breached.
    pub fn ingest_telemetry(&mut self, telemetry: &TemperatureTelemetry) -> bool {
        let is_ok = self.temp_checker.record_observation(telemetry);
        if !is_ok && self.current_state == HnoaState::InCustodyRfidVerified {
            self.current_state = HnoaState::DisputedExcursion;
            self.state_history
                .push((HnoaState::DisputedExcursion, telemetry.timestamp_epoch_s));
        }
        is_ok
    }

    /// Transition to COMPLETED upon drop-off delivery confirmation.
    pub fn complete_delivery(&mut self, timestamp: u64) -> Result<(), &'static str> {
        if self.current_state != HnoaState::InCustodyRfidVerified {
            return Err(
                "Invalid transition: must be IN_CUSTODY_RFID_VERIFIED to complete delivery",
            );
        }
        self.current_state = HnoaState::Completed;
        self.state_history.push((HnoaState::Completed, timestamp));
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_rng() -> ark_std::rand::rngs::StdRng {
        use ark_std::rand::SeedableRng;
        ark_std::rand::rngs::StdRng::seed_from_u64(7)
    }

    fn test_keys() -> CustodyKeys {
        setup(&mut test_rng()).expect("dev setup")
    }

    fn in_band_witness(temp_centi: i64) -> CustodyWitness {
        CustodyWitness {
            readings_centi: [temp_centi; READINGS],
            blinding: ark_bn254::Fr::from(12345u64),
        }
    }

    fn test_reader_key(seed: u8) -> SigningKey {
        SigningKey::from_bytes(&[seed; 32])
    }

    fn signed_rfid_event(
        tag_id: &str,
        package_id: &str,
        driver_id: &str,
        timestamp_epoch_s: u64,
        location_h3: &str,
        signing_key: &SigningKey,
    ) -> RfidScanEvent {
        let mut event = RfidScanEvent {
            tag_id: tag_id.to_string(),
            package_id: package_id.to_string(),
            driver_id: driver_id.to_string(),
            timestamp_epoch_s,
            reader_public_key: String::new(),
            signature_hex: String::new(),
            location_h3: location_h3.to_string(),
        };
        event.sign(signing_key);
        event
    }

    #[test]
    fn test_hnoa_state_machine_and_zk_proof() {
        let mut tracker = HnoaCustodyTracker::new("pkg_med_999", "drv_42", 2.0, 8.0);
        assert_eq!(tracker.current_state, HnoaState::Idle);

        // Transition to EN_ROUTE
        assert!(tracker.transition_to_en_route(100).is_ok());
        assert_eq!(tracker.current_state, HnoaState::EnRoute);

        // Scan RFID with real Ed25519 signature
        let reader_key = test_reader_key(1);
        let rfid_event = signed_rfid_event(
            "RFID-TAG-7762",
            "pkg_med_999",
            "drv_42",
            150,
            "8844594245fffff",
            &reader_key,
        );

        // Transition to IN_CUSTODY_RFID_VERIFIED
        let keys = test_keys();
        let witness = in_band_witness(450);
        let proof_res =
            tracker.transition_to_in_custody(&rfid_event, 150, &keys, &witness, &mut test_rng());
        assert!(proof_res.is_ok());
        let proof = proof_res.unwrap();
        let statement = CustodyStatement::for_witness(&witness, 200, 800);
        assert!(proof.verify(&keys.verifying_key, &statement));
        assert_eq!(tracker.current_state, HnoaState::InCustodyRfidVerified);

        // Record normal temperature
        let temp_ok = TemperatureTelemetry {
            package_id: "pkg_med_999".to_string(),
            timestamp_epoch_s: 200,
            temperature_celsius: 4.5,
        };
        assert!(tracker.ingest_telemetry(&temp_ok));

        // Complete delivery
        assert!(tracker.complete_delivery(300).is_ok());
        assert_eq!(tracker.current_state, HnoaState::Completed);
    }

    #[test]
    fn test_cold_chain_breach_detection() {
        let mut tracker = HnoaCustodyTracker::new("pkg_med_888", "drv_42", 2.0, 8.0);
        tracker.transition_to_en_route(100).unwrap();

        let reader_key = test_reader_key(2);
        let rfid_event = signed_rfid_event(
            "RFID-TAG-001",
            "pkg_med_888",
            "drv_42",
            110,
            "8844594245fffff",
            &reader_key,
        );
        tracker
            .transition_to_in_custody(
                &rfid_event,
                110,
                &test_keys(),
                &in_band_witness(450),
                &mut test_rng(),
            )
            .unwrap();

        // 3 consecutive spikes > 8.0 C
        let temp_spike = TemperatureTelemetry {
            package_id: "pkg_med_888".to_string(),
            timestamp_epoch_s: 120,
            temperature_celsius: 15.0,
        };
        tracker.ingest_telemetry(&temp_spike);
        tracker.ingest_telemetry(&temp_spike);
        let ok = tracker.ingest_telemetry(&temp_spike);
        assert!(!ok);
        assert_eq!(tracker.current_state, HnoaState::DisputedExcursion);
    }

    #[test]
    fn test_rfid_replay_attack_rejected() {
        let mut tracker = HnoaCustodyTracker::new("pkg_sec_01", "drv_evil", 0.0, 20.0);
        tracker.transition_to_en_route(100).unwrap();

        // 1. Forged/non-Ed25519 signature string is rejected
        let forged_rfid = RfidScanEvent {
            tag_id: "RFID-STOLEN".to_string(),
            package_id: "pkg_sec_01".to_string(),
            driver_id: "drv_evil".to_string(),
            timestamp_epoch_s: 110,
            reader_public_key: hex::encode(test_reader_key(3).verifying_key().to_bytes()),
            signature_hex: "REPLAY_ATTACK_INVALID_FORGED".to_string(),
            location_h3: "8844594245fffff".to_string(),
        };

        let keys = test_keys();
        let res = tracker.transition_to_in_custody(
            &forged_rfid,
            110,
            &keys,
            &in_band_witness(100),
            &mut test_rng(),
        );
        assert!(res.is_err());
        assert_eq!(tracker.current_state, HnoaState::EnRoute);

        // 2. Valid signature captured for another handover replayed onto a different driver/package
        let legitimate_key = test_reader_key(4);
        let mut replayed_rfid = signed_rfid_event(
            "RFID-TAG-LEGIT",
            "pkg_legit_99",
            "drv_legit",
            105,
            "8844594245fffff",
            &legitimate_key,
        );
        assert!(replayed_rfid.verify_signature());

        replayed_rfid.package_id = "pkg_sec_01".to_string();
        replayed_rfid.driver_id = "drv_evil".to_string();
        assert!(!replayed_rfid.verify_signature());

        let replay_res = tracker.transition_to_in_custody(
            &replayed_rfid,
            110,
            &keys,
            &in_band_witness(100),
            &mut test_rng(),
        );
        assert!(replay_res.is_err());
        assert_eq!(tracker.current_state, HnoaState::EnRoute);
    }

    #[test]
    fn test_ed25519_signature_verification_edge_cases() {
        let key_a = test_reader_key(10);
        let key_b = test_reader_key(11);

        let valid = signed_rfid_event(
            "RFID-TAG-555",
            "pkg_555",
            "drv_555",
            1_700_000_000,
            "8844594245fffff",
            &key_a,
        );
        assert!(valid.verify_signature());

        // Tampered signature byte (flip lowest bit of first byte)
        let mut tampered_sig = valid.clone();
        let mut sig_bytes = hex::decode(&tampered_sig.signature_hex).unwrap();
        sig_bytes[0] ^= 0x01;
        tampered_sig.signature_hex = hex::encode(sig_bytes);
        assert!(!tampered_sig.verify_signature());

        // Truncated / malformed signature
        let mut short_sig = valid.clone();
        short_sig.signature_hex = "deadbeef".to_string();
        assert!(!short_sig.verify_signature());

        // Wrong public key (valid 32-byte Ed25519 key, different from signer)
        let mut wrong_pk = valid.clone();
        wrong_pk.reader_public_key = hex::encode(key_b.verifying_key().to_bytes());
        assert!(!wrong_pk.verify_signature());

        // Malformed public key
        let mut bad_pk = valid.clone();
        bad_pk.reader_public_key = "not-valid-hex".to_string();
        assert!(!bad_pk.verify_signature());

        // Every bound payload field must invalidate the signature if altered
        let mut tampered_tag = valid.clone();
        tampered_tag.tag_id.push('X');
        assert!(!tampered_tag.verify_signature());

        let mut tampered_pkg = valid.clone();
        tampered_pkg.package_id.push('X');
        assert!(!tampered_pkg.verify_signature());

        let mut tampered_drv = valid.clone();
        tampered_drv.driver_id.push('X');
        assert!(!tampered_drv.verify_signature());

        let mut tampered_ts = valid.clone();
        tampered_ts.timestamp_epoch_s += 1;
        assert!(!tampered_ts.verify_signature());

        let mut tampered_h3 = valid.clone();
        tampered_h3.location_h3 = "8844594247fffff".to_string();
        assert!(!tampered_h3.verify_signature());
    }
}
