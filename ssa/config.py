"""Configuration, lue uniquement dans l'environnement (aucun secret dans le code)."""
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Config:
    data_dir: Path
    st_url: str
    st_user: str
    st_password: str
    discos_url: str
    discos_token: str
    discos_max_requests: int  # plafond de requêtes DISCOS par exécution
    discos_refresh_days: int  # âge au-delà duquel une fiche DISCOS est relue
    history_max_requests: int  # plafond de requêtes gp_history par exécution
    history_satellites: list  # numéros NORAD à traiter en premier

    @property
    def db_path(self) -> Path:
        return self.data_dir / "ssa.sqlite"

    @property
    def tle_dir(self) -> Path:
        return self.data_dir / "tle"

    @property
    def page_path(self) -> Path:
        return self.data_dir / "index.html"


def load(data_dir=None) -> Config:
    e = os.environ.get
    return Config(
        data_dir=Path(data_dir or e("SSA_DATA_DIR", "data")),
        st_url=e("SPACETRACK_URL", "https://www.space-track.org").rstrip("/"),
        st_user=e("SPACETRACK_USER", ""),
        st_password=e("SPACETRACK_PASSWORD", ""),
        discos_url=e("DISCOS_URL", "https://discosweb.esoc.esa.int").rstrip("/"),
        discos_token=e("DISCOS_TOKEN", ""),
        discos_max_requests=int(e("DISCOS_MAX_REQUESTS", "400")),
        discos_refresh_days=int(e("DISCOS_REFRESH_DAYS", "90")),
        history_max_requests=int(e("HISTORY_MAX_REQUESTS", "10")),
        history_satellites=[int(n) for n in e("HISTORY_SATELLITES", "").replace(",", " ").split()],
    )
