"""Localization validation helpers (Generation 2 Phase 9).

Provides dependency-free key-parity and completeness checks for the YAML
language bundles used by ``LocalizationManager``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Set

import yaml


def flatten_keys(bundle: Dict[str, Any], prefix: str = "") -> Dict[str, str]:
    """Flatten a nested language bundle into dot-notation keys."""
    flat: Dict[str, str] = {}
    if not isinstance(bundle, dict):
        return flat
    for key, value in bundle.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            flat.update(flatten_keys(value, path))
        else:
            flat[path] = "" if value is None else str(value)
    return flat


def _load_bundle(path: Path) -> Dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Language bundle is not a mapping: {path}")
    return data


def validate_language_directory(
    languages_dir: Path,
    languages: Iterable[str] = ("en", "es"),
    reference: str = "en",
) -> Dict[str, Any]:
    """Validate key parity and non-empty values across language bundles."""
    languages = tuple(languages)
    directory = Path(languages_dir)
    bundles: Dict[str, Dict[str, str]] = {}
    errors: List[str] = []

    for language in languages:
        path = directory / f"{language}.yaml"
        if not path.is_file():
            errors.append(f"Missing language file: {path}")
            continue
        try:
            bundles[language] = flatten_keys(_load_bundle(path))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            errors.append(f"Could not load {path}: {exc}")

    if reference not in bundles:
        return {
            "valid": False,
            "errors": errors or [f"Reference language not available: {reference}"],
            "missing": {},
            "extra": {},
            "empty": {},
            "key_count": 0,
        }

    ref_keys: Set[str] = set(bundles[reference])
    missing: Dict[str, List[str]] = {}
    extra: Dict[str, List[str]] = {}
    empty: Dict[str, List[str]] = {}

    for language, flat in bundles.items():
        keys = set(flat)
        if language != reference:
            if ref_keys - keys:
                missing[language] = sorted(ref_keys - keys)
            if keys - ref_keys:
                extra[language] = sorted(keys - ref_keys)
        blanks = sorted(key for key, value in flat.items() if not str(value).strip())
        if blanks:
            empty[language] = blanks

    if missing or extra or empty:
        errors.append("Language bundles are not in parity or contain empty values")

    return {
        "valid": not errors and not missing and not extra and not empty,
        "errors": errors,
        "missing": missing,
        "extra": extra,
        "empty": empty,
        "key_count": len(ref_keys),
    }


def find_missing_keys(reference_bundle: Dict[str, Any], candidate_bundle: Dict[str, Any]) -> List[str]:
    """Return dot-notation keys present in the reference but absent in candidate."""
    ref_keys = set(flatten_keys(reference_bundle))
    candidate_keys = set(flatten_keys(candidate_bundle))
    return sorted(ref_keys - candidate_keys)
