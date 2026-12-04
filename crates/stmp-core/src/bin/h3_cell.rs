//! Converts geographic coordinates to H3 cell index hex strings using `h3o`.
//!
//! Reads a JSON array of `{"lat": <f64>, "lng": <f64>, "res": <u8>}` objects on stdin
//! (`res` defaults to 8 if omitted) and writes a JSON array of H3 hex strings on stdout.

use std::io::{self, Read, Write};
use std::process::ExitCode;

use h3o::{LatLng, Resolution};
use serde::Deserialize;

fn default_res() -> u8 {
    8
}

#[derive(Debug, Deserialize)]
struct CoordQuery {
    lat: f64,
    lng: f64,
    #[serde(default = "default_res")]
    res: u8,
}

fn main() -> ExitCode {
    let mut raw = String::new();
    if let Err(err) = io::stdin().read_to_string(&mut raw) {
        eprintln!("h3_cell: failed to read stdin: {err}");
        return ExitCode::FAILURE;
    }

    let queries: Vec<CoordQuery> = match serde_json::from_str(&raw) {
        Ok(q) => q,
        Err(err) => {
            eprintln!("h3_cell: invalid input JSON: {err}");
            return ExitCode::FAILURE;
        }
    };

    let mut cells = Vec::with_capacity(queries.len());
    for (idx, q) in queries.iter().enumerate() {
        let latlng = match LatLng::new(q.lat, q.lng) {
            Ok(ll) => ll,
            Err(err) => {
                eprintln!("h3_cell: invalid coordinate at index {idx}: {err}");
                return ExitCode::FAILURE;
            }
        };
        let res = match Resolution::try_from(q.res) {
            Ok(r) => r,
            Err(err) => {
                eprintln!("h3_cell: invalid resolution {} at index {idx}: {err}", q.res);
                return ExitCode::FAILURE;
            }
        };
        cells.push(latlng.to_cell(res).to_string());
    }

    let text = match serde_json::to_string(&cells) {
        Ok(t) => t,
        Err(err) => {
            eprintln!("h3_cell: failed to serialize output: {err}");
            return ExitCode::FAILURE;
        }
    };

    let mut stdout = io::stdout().lock();
    if writeln!(stdout, "{text}").is_err() {
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}
