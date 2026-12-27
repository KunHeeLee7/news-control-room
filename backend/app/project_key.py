"""Set up a local server key once. No network requests or command-line credentials."""

import os
from pathlib import Path

from dotenv import set_key

from . import rngd
from .sec_annual import secret

ENDPOINT = "https://endpoint.access.furiosa.dev/v1"


def configure():
    path = rngd.ENV_FILE
    if path.is_symlink() or ("RNGD_API_KEY" in os.environ and not os.environ["RNGD_API_KEY"].strip()):
        raise rngd.RngdError("unsafe_config")
    if not path.exists():
        example = Path(__file__).resolve().parents[1] / ".env.example"
        with path.open("xb") as f:
            f.write(example.read_bytes())
    if rngd.project_key(required=False):
        print("A local key is already configured. No change.")
        return
    # Check the non-secret settings before prompting. Do not store a credential for a different host.
    if rngd.RngdSettings.load(api_key="local-config-validation").base_url != ENDPOINT:
        raise rngd.RngdError("unexpected_endpoint")
    key = secret("Save RNGD key in backend/.env on this PC (hidden input, Enter cancels): ")
    if not key:
        raise rngd.RngdError("cancelled")
    cfg = rngd.RngdSettings.load(api_key=key)
    if cfg.base_url != ENDPOINT or "\\" in key or rngd.project_key(required=False):
        raise rngd.RngdError("check_config")
    if not set_key(os.fspath(path), "RNGD_API_KEY", cfg.api_key, quote_mode="always")[0]:
        raise rngd.RngdError("save_failed")
    if rngd.RngdSettings.load().api_key != key:
        raise rngd.RngdError("verify_failed")
    print("Local configuration saved and checked. Authentication not tested.")


if __name__ == "__main__":
    try:
        configure()
    except (rngd.RngdError, OSError, EOFError, UnicodeError, KeyboardInterrupt):
        print("Setup stopped. Check backend/.env and local permissions.")
        raise SystemExit(1) from None
