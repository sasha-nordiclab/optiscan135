"""Where an owner's recordings are: local/owners/ (not in git, with the bulk data beside each log) when it is here,
else recordings/ (in the repository: the logs, reports and step files only, published with the owners' agreement;
no image data, so a test that needs a log's .bulk skips there). OPTISCAN_RECORDINGS=repo takes recordings/ always."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def owner(name: str) -> Path:
    local = ROOT / "local" / "owners" / name
    if local.exists() and os.environ.get("OPTISCAN_RECORDINGS") != "repo":
        return local
    return ROOT / "recordings" / name
