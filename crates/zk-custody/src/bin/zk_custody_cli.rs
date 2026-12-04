//! CLI bridge for `zk-custody` cryptographic verification and Groth16 cold-chain proofs.
//!
//! Reads a JSON command on stdin and writes a JSON response on stdout.
//! Exits non-zero with a message on stderr if stdin is unreadable, JSON is malformed,
//! or an unrecoverable error occurs.

use std::io::{self, Read, Write};
use std::process::ExitCode;
use std::time::{SystemTime, UNIX_EPOCH};

use ark_bn254::Fr;
use ark_serialize::CanonicalSerialize;
use ark_std::rand::{rngs::StdRng, RngCore, SeedableRng};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use zk_custody::{
    setup, to_centi, CustodyStatement, CustodyWitness, CustodyZkProof, RfidScanEvent, SigningKey,
    ZkError, READINGS,
};

#[derive(Debug, Deserialize)]
#[serde(tag = "action", rename_all = "snake_case")]
enum Command {
    VerifyRfid {
        event: RfidScanEvent,
    },
    SignAndVerifyRfid {
        tag_id: String,
        package_id: String,
        driver_id: String,
        timestamp_epoch_s: u64,
        location_h3: String,
        #[serde(default)]
        tamper: bool,
        #[serde(default)]
        seed: Option<u64>,
    },
    ProveAndVerifyColdChain {
        readings_celsius: Vec<f64>,
        min_celsius: f64,
        max_celsius: f64,
        #[serde(default)]
        seed: Option<u64>,
    },
}

#[derive(Debug, Serialize)]
#[serde(tag = "action", rename_all = "snake_case")]
enum Response {
    VerifyRfid {
        signature_valid: bool,
        commitment: String,
    },
    SignAndVerifyRfid {
        event: RfidScanEvent,
        signature_valid: bool,
        commitment: String,
        tampered: bool,
    },
    ProveAndVerifyColdChain {
        in_band: bool,
        proof_verified: bool,
        commitment_hex: String,
        proof_bytes_len: usize,
        proof_type: Option<String>,
        error: Option<String>,
    },
}

fn make_rng(seed: Option<u64>) -> StdRng {
    match seed {
        Some(s) => StdRng::seed_from_u64(s),
        None => {
            let nanos = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_nanos())
                .unwrap_or(0);
            let mut hasher = Sha256::new();
            hasher.update(nanos.to_le_bytes());
            hasher.update(std::process::id().to_le_bytes());
            let digest: [u8; 32] = hasher.finalize().into();
            StdRng::from_seed(digest)
        }
    }
}

fn fr_to_hex(value: &Fr) -> Result<String, String> {
    let mut buf = Vec::new();
    value
        .serialize_compressed(&mut buf)
        .map_err(|e| format!("failed to serialize field element: {e:?}"))?;
    Ok(hex::encode(buf))
}

fn pad_or_truncate_readings(readings: &[f64]) -> Result<[i64; READINGS], String> {
    if readings.is_empty() {
        return Err("readings_celsius must contain at least one reading".to_string());
    }
    let mut out = [0i64; READINGS];
    let last = *readings.last().unwrap();
    for (i, slot) in out.iter_mut().enumerate() {
        let val = readings.get(i).copied().unwrap_or(last);
        if !val.is_finite() {
            return Err(format!("reading at index {i} is not finite"));
        }
        *slot = to_centi(val);
    }
    Ok(out)
}

fn handle(cmd: Command) -> Result<Response, String> {
    match cmd {
        Command::VerifyRfid { event } => {
            let signature_valid = event.verify_signature();
            let commitment = event.compute_commitment();
            Ok(Response::VerifyRfid {
                signature_valid,
                commitment,
            })
        }
        Command::SignAndVerifyRfid {
            tag_id,
            package_id,
            driver_id,
            timestamp_epoch_s,
            location_h3,
            tamper,
            seed,
        } => {
            let mut rng = make_rng(seed);
            let mut key_bytes = [0u8; 32];
            rng.fill_bytes(&mut key_bytes);
            let signing_key = SigningKey::from_bytes(&key_bytes);

            let mut event = RfidScanEvent {
                tag_id,
                package_id,
                driver_id,
                timestamp_epoch_s,
                reader_public_key: String::new(),
                signature_hex: String::new(),
                location_h3,
            };
            event.sign(&signing_key);

            if tamper {
                if let Ok(mut sig_bytes) = hex::decode(&event.signature_hex) {
                    if let Some(first) = sig_bytes.first_mut() {
                        *first ^= 0x01;
                    }
                    event.signature_hex = hex::encode(sig_bytes);
                }
            }

            let signature_valid = event.verify_signature();
            let commitment = event.compute_commitment();
            Ok(Response::SignAndVerifyRfid {
                event,
                signature_valid,
                commitment,
                tampered: tamper,
            })
        }
        Command::ProveAndVerifyColdChain {
            readings_celsius,
            min_celsius,
            max_celsius,
            seed,
        } => {
            if !min_celsius.is_finite() || !max_celsius.is_finite() {
                return Err("min_celsius and max_celsius must be finite".to_string());
            }
            let readings_centi = pad_or_truncate_readings(&readings_celsius)?;
            let min_centi = to_centi(min_celsius);
            let max_centi = to_centi(max_celsius);
            let in_band = readings_centi
                .iter()
                .all(|&r| r >= min_centi && r <= max_centi);

            let mut rng = make_rng(Some(seed.unwrap_or(7)));
            let keys = setup(&mut rng).map_err(|e| format!("groth16 setup failed: {e}"))?;
            let blinding = Fr::from(rng.next_u64());
            let witness = CustodyWitness {
                readings_centi,
                blinding,
            };
            let statement = CustodyStatement::for_witness(&witness, min_centi, max_centi);
            let commitment_hex = fr_to_hex(&statement.commitment)?;

            match CustodyZkProof::generate_proof(&keys, &witness, &statement, &mut rng) {
                Ok(proof) => {
                    let verified = proof.verify(&keys.verifying_key, &statement);
                    let proof_bytes_len = proof.proof_bytes_hex.len() / 2;
                    Ok(Response::ProveAndVerifyColdChain {
                        in_band,
                        proof_verified: verified,
                        commitment_hex: proof.commitment_hex,
                        proof_bytes_len,
                        proof_type: Some(proof.proof_type),
                        error: None,
                    })
                }
                Err(ZkError::Unsatisfied) => Ok(Response::ProveAndVerifyColdChain {
                    in_band: false,
                    proof_verified: false,
                    commitment_hex,
                    proof_bytes_len: 0,
                    proof_type: None,
                    error: Some(ZkError::Unsatisfied.to_string()),
                }),
                Err(err) => Err(format!("proof generation error: {err}")),
            }
        }
    }
}

fn main() -> ExitCode {
    let mut raw = String::new();
    if let Err(err) = io::stdin().read_to_string(&mut raw) {
        eprintln!("zk_custody_cli: failed to read stdin: {err}");
        return ExitCode::FAILURE;
    }

    let cmd: Command = match serde_json::from_str(&raw) {
        Ok(cmd) => cmd,
        Err(err) => {
            eprintln!("zk_custody_cli: invalid input JSON: {err}");
            return ExitCode::FAILURE;
        }
    };

    let response = match handle(cmd) {
        Ok(resp) => resp,
        Err(err) => {
            eprintln!("zk_custody_cli: {err}");
            return ExitCode::FAILURE;
        }
    };

    let text = match serde_json::to_string(&response) {
        Ok(text) => text,
        Err(err) => {
            eprintln!("zk_custody_cli: failed to serialize output: {err}");
            return ExitCode::FAILURE;
        }
    };

    let mut stdout = io::stdout().lock();
    if writeln!(stdout, "{text}").is_err() {
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}
