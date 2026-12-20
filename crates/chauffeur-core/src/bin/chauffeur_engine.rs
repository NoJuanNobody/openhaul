//! JSON engine for chauffeur matching, quotes, lease status, and ride safety.
//!
//! Reads one `EngineRequest` on stdin and writes one `EngineResponse` on stdout.

use std::io::{self, Read, Write};
use std::process::ExitCode;

use chauffeur_core::{handle_engine_request, EngineRequest, EngineResponse};

fn main() -> ExitCode {
    let mut raw = String::new();
    if let Err(err) = io::stdin().read_to_string(&mut raw) {
        eprintln!("chauffeur_engine: failed to read stdin: {err}");
        return ExitCode::FAILURE;
    }

    let request: EngineRequest = match serde_json::from_str(&raw) {
        Ok(request) => request,
        Err(err) => {
            eprintln!("chauffeur_engine: invalid input JSON: {err}");
            return ExitCode::FAILURE;
        }
    };

    let response = handle_engine_request(request);
    if let EngineResponse::Error { message } = &response {
        eprintln!("chauffeur_engine: {message}");
        let _ = write_response(&response);
        return ExitCode::FAILURE;
    }

    if write_response(&response).is_err() {
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}

fn write_response(response: &EngineResponse) -> io::Result<()> {
    let text = serde_json::to_string(response).map_err(|err| io::Error::other(err.to_string()))?;
    let mut stdout = io::stdout().lock();
    writeln!(stdout, "{text}")
}
