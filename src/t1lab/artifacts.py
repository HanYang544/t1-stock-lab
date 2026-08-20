"""Stable CSV and manifest writers for audit artifacts."""

import csv
import hashlib
import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence

from . import __version__


def load_config(path: Path) -> Dict[str, Any]:
    """Load the phase-one JSON-subset of YAML without a runtime dependency."""
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("configuration root must be a mapping")
    return value


def config_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_metadata(project_root: Path) -> Dict[str, Any]:
    try:
        top = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "--show-toplevel"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        if Path(top).resolve() != project_root.resolve():
            return {"git_commit": "not-a-git-repository", "git_dirty": False}
        commit = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "-C", str(project_root), "status", "--porcelain"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
        )
        return {"git_commit": commit, "git_dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"git_commit": "unavailable", "git_dirty": False}


def make_manifest(
    project_root: Path,
    config_path: Path,
    config: Mapping[str, Any],
    start_date: str,
    end_date: str,
    run_prefix: str = "demo",
) -> Dict[str, Any]:
    created_at = datetime.now().astimezone()
    manifest: Dict[str, Any] = {
        "run_id": "{}-{}".format(
            run_prefix, created_at.strftime("%Y%m%dT%H%M%S%z")
        ),
        "created_at": created_at.isoformat(),
        "project_version": __version__,
        "config_path": str(config_path),
        "config_hash": config_hash(config_path),
        "data_version": config["data_version"],
        "feature_set_version": config["feature_set_version"],
        "model_version": config["model_version"],
        "portfolio_version": config["portfolio_version"],
        "execution_version": config["execution_version"],
        "initial_cash": config["initial_cash"],
        "start_date": start_date,
        "end_date": end_date,
    }
    manifest.update(_git_metadata(project_root))
    return manifest


def write_csv(path: Path, rows: Sequence[Mapping[str, Any]], fields: List[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_artifacts(
    output_dir: Path,
    manifest: Mapping[str, Any],
    tables: Mapping[str, Sequence[Mapping[str, Any]]],
    schemas: Mapping[str, List[str]],
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "run_manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    for name, rows in tables.items():
        write_csv(output_dir / name, rows, schemas[name])
