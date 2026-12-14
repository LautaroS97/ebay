from dataclasses import dataclass
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent
ID_RE = re.compile(r"[0-9]{9,15}\Z")


def flag(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"true", "1", "yes"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    token: str
    autorun: bool
    network: bool
    live_enabled: bool
    permission_ref: str
    listing_ids: tuple[str, ...]
    live_config_error: str | None
    deployment: str

    @classmethod
    def from_env(cls):
        raw = [s.strip() for s in os.getenv("LAB_EBAY_LISTING_IDS", "").split(",") if s.strip()]
        ids = tuple(dict.fromkeys(raw))
        error = None
        if len(ids) > 3 or any(not ID_RE.fullmatch(x) for x in ids):
            error = "Use 1–3 numeric listing IDs, 9–15 digits each."
            ids = ()
        return cls(
            data_dir=Path(os.getenv("LAB_DATA_DIR", str(ROOT / "data"))),
            token=os.getenv("LAB_TOKEN", ""),
            autorun=flag("LAB_AUTORUN", True),
            network=flag("LAB_NETWORK_DIAGNOSTICS", True),
            live_enabled=flag("LAB_ENABLE_EBAY_LIVE"),
            permission_ref=os.getenv("LAB_EBAY_PERMISSION_REF", "").strip(),
            listing_ids=ids,
            live_config_error=error,
            deployment=os.getenv("RAILWAY_DEPLOYMENT_ID", "local"),
        )

    @property
    def live_allowed(self):
        return self.live_enabled and bool(self.permission_ref and self.listing_ids) and not self.live_config_error
