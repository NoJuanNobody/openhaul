"""Run the chauffeur API and web app: python3 -m python.chauffeur"""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    host = os.environ.get("OPENHAUL_CHAUFFEUR_HOST", "127.0.0.1")
    port = int(os.environ.get("OPENHAUL_CHAUFFEUR_PORT", "8088"))
    uvicorn.run(
        "python.chauffeur.api:app",
        host=host,
        port=port,
        reload=False,
    )


if __name__ == "__main__":
    main()
