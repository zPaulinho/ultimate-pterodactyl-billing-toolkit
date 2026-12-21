"""Egg data models for Pterodactyl egg management.

The models accept both the official Panel export format (PTDL_v2) and the
older PTDL_v1 layout where possible. Real eggs may use ``rules`` as a
pipe-delimited string and ``config.startup`` / ``config.files`` as JSON
strings, so validators normalise those inputs into structured fields while
preserving the original values for Panel API payloads.
"""

from __future__ import annotations

import json
import re
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator


class EggCategory(str, Enum):
    """Official egg categories from eggs.pterodactyl.io"""

    GAMES_MINECRAFT = "games/minecraft"
    GAMES_STEAM = "games/steam"
    GAMES_OTHER = "games/other"
    APPLICATIONS_BOTS_DISCORD = "applications/bots/discord"
    APPLICATIONS_DATABASES = "applications/databases"
    APPLICATIONS_VOICE = "applications/voice"
    APPLICATIONS_WEB = "applications/web"
    APPLICATIONS_PROGRAMMING = "applications/programming"
    APPLICATIONS_OTHER = "applications/other"
    PROXIES = "proxies"
    UTILITIES = "utilities"


class EggFeature(str, Enum):
    """Known egg features (unknown values are kept as plain strings)."""

    EULA = "eula"
    JAVA_VERSION = "java_version"
    PID_LIMIT = "pid_limit"
    AUTO_UPDATE = "auto_update"
    STEAM = "steam"
    STEAM_DISK_SPACE = "steam_disk_space"


class VariableType(str, Enum):
    """Variable field types"""

    TEXT = "text"
    PASSWORD = "password"
    SELECT = "select"
    NUMBER = "number"
    BOOLEAN = "boolean"


def _coerce_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


class VariableRule(BaseModel):
    """Validation rules for egg variables.

    Accepts either a structured object or Panel's pipe-delimited string such
    as ``"nullable|string|max:20"``.
    """

    required: bool = False
    nullable: bool = True
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    pattern: Optional[str] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    enum: Optional[List[str]] = None
    raw: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _parse_pipe_string(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        parsed: Dict[str, Any] = {"raw": value}
        tokens = [tok.strip() for tok in value.split("|") if tok.strip()]
        for token in tokens:
            lower = token.lower()
            if lower == "nullable":
                parsed["nullable"] = True
            elif lower == "required":
                parsed["required"] = True
                parsed["nullable"] = False
            elif lower == "integer":
                pass
            elif lower.startswith("min:"):
                raw_num = token.split(":", 1)[1]
                try:
                    num = float(raw_num)
                except ValueError:
                    continue
                parsed["min_value"] = num
                parsed["min_length"] = int(num)
            elif lower.startswith("max:"):
                raw_num = token.split(":", 1)[1]
                try:
                    num = float(raw_num)
                except ValueError:
                    continue
                parsed["max_value"] = num
                parsed["max_length"] = int(num)
            elif lower.startswith("between:"):
                parts = token.split(":", 1)[1].split(",")
                if len(parts) == 2:
                    try:
                        lo, hi = float(parts[0]), float(parts[1])
                        parsed["min_value"] = lo
                        parsed["max_value"] = hi
                        if lo.is_integer() and hi.is_integer():
                            parsed["min_length"] = int(lo)
                            parsed["max_length"] = int(hi)
                    except ValueError:
                        continue
            elif lower.startswith("in:"):
                values = [v.strip() for v in token.split(":", 1)[1].split(",") if v.strip()]
                if values:
                    parsed["enum"] = values
            elif lower.startswith("regex:"):
                pattern = token.split(":", 1)[1]
                if len(pattern) >= 2 and pattern.startswith("/") and pattern.endswith("/"):
                    pattern = pattern[1:-1]
                parsed["pattern"] = pattern
        return parsed

    def to_panel_string(self) -> str:
        """Return the Panel API pipe-delimited rule string."""
        if self.raw:
            return self.raw
        tokens: List[str] = []
        if self.required:
            tokens.append("required")
        else:
            tokens.append("nullable")
        if self.min_length is not None and self.max_length is not None:
            tokens.append(f"between:{self.min_length},{self.max_length}")
        else:
            if self.min_length is not None:
                tokens.append(f"min:{self.min_length}")
            elif self.min_value is not None:
                tokens.append(f"min:{self.min_value:g}")
            if self.max_length is not None:
                tokens.append(f"max:{self.max_length}")
            elif self.max_value is not None:
                tokens.append(f"max:{self.max_value:g}")
        if self.enum:
            tokens.append("in:" + ",".join(self.enum))
        if self.pattern:
            tokens.append(f"regex:/{self.pattern}/")
        return "|".join(tokens)


class EggVariable(BaseModel):
    """Egg variable definition"""

    name: str
    description: str = ""
    env_variable: str
    default_value: str = ""
    user_viewable: bool = True
    user_editable: bool = True
    field_type: VariableType = VariableType.TEXT
    rules: VariableRule = Field(default_factory=VariableRule)

    @field_validator("description", mode="before")
    @classmethod
    def _normalize_description(cls, value: Any) -> str:
        return _coerce_str(value, "")

    @field_validator("default_value", mode="before")
    @classmethod
    def _normalize_default(cls, value: Any) -> str:
        return _coerce_str(value, "")

    @field_validator("rules", mode="before")
    @classmethod
    def _normalize_rules(cls, value: Any) -> Any:
        if value is None:
            return {}
        return value

    def to_panel_dict(self) -> Dict[str, Any]:
        """Serialize back to the Panel API egg-variable shape."""
        return {
            "name": self.name,
            "description": self.description,
            "env_variable": self.env_variable,
            "default_value": self.default_value,
            "user_viewable": self.user_viewable,
            "user_editable": self.user_editable,
            "rules": self.rules.to_panel_string(),
            "field_type": self.field_type.value if isinstance(self.field_type, Enum) else str(self.field_type),
        }


class DockerImage(BaseModel):
    """Docker image mapping for egg"""

    tag: str
    image: HttpUrl


class StartupConfig(BaseModel):
    """Startup configuration.

    In Panel's egg JSON ``config.startup`` is a JSON string such as
    ``{"done": ")! For help, type \\"help\\""}``. Both that string form and
    a structured object are accepted.
    """

    command: str = ""
    done_marker: Optional[str] = None
    logs_config: Dict[str, Any] = Field(default_factory=dict)
    stop_command: str = "stop"
    raw: Optional[str] = Field(default=None, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, value: Any) -> Any:
        if value is None:
            return {}
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return {"raw": value}
            try:
                decoded = json.loads(text)
            except (ValueError, TypeError):
                return {"command": value, "raw": value}
            if isinstance(decoded, dict):
                data = dict(decoded)
                data["raw"] = value
                if "done" in data and "done_marker" not in data:
                    data["done_marker"] = data.pop("done")
                if "stop" in data and "stop_command" not in data:
                    data["stop_command"] = _coerce_str(data.pop("stop"), "stop")
                if "logs" in data and "logs_config" not in data:
                    logs = data.pop("logs")
                    data["logs_config"] = logs if isinstance(logs, dict) else {}
                return data
            return {"command": value, "raw": value}
        if isinstance(value, dict):
            data = dict(value)
            if "done" in data and "done_marker" not in data:
                data["done_marker"] = data.pop("done")
            if "stop" in data and "stop_command" not in data:
                data["stop_command"] = _coerce_str(data.pop("stop"), "stop")
            if "logs" in data and "logs_config" not in data:
                logs = data.pop("logs")
                data["logs_config"] = logs if isinstance(logs, dict) else {}
            return data
        return {"command": _coerce_str(value)}

    @field_validator("done_marker", "stop_command", mode="before")
    @classmethod
    def _coerce_marker(cls, value: Any) -> Any:
        if value is None:
            return None
        return _coerce_str(value)

    def to_panel_string(self) -> str:
        if self.raw:
            return self.raw
        payload: Dict[str, Any] = {}
        if self.done_marker is not None:
            payload["done"] = self.done_marker
        if self.command:
            payload["command"] = self.command
        if self.stop_command and self.stop_command != "stop":
            payload["stop"] = self.stop_command
        return json.dumps(payload)


class InstallationScript(BaseModel):
    """Installation script definition"""

    script: str
    container: str
    entrypoint: str


class EggScripts(BaseModel):
    """Egg scripts container"""

    installation: Optional[InstallationScript] = None


class EggConfig(BaseModel):
    """Egg configuration files and startup"""

    files: str = "{}"
    startup: StartupConfig = Field(default_factory=StartupConfig)
    logs: str = "{}"
    stop: str = "stop"

    @field_validator("files", "logs", mode="before")
    @classmethod
    def _stringify_json_fields(cls, value: Any) -> str:
        if value is None:
            return "{}"
        return _coerce_str(value, "{}")

    @field_validator("stop", mode="before")
    @classmethod
    def _stringify_stop(cls, value: Any) -> str:
        return _coerce_str(value, "stop")


class EggMetadata(BaseModel):
    """Core egg metadata from JSON"""

    name: str
    author: str = ""
    description: str = ""
    features: List[str] = Field(default_factory=list)
    docker_images: Dict[str, str] = Field(default_factory=dict)
    startup: str = ""
    config: EggConfig = Field(default_factory=EggConfig)
    scripts: EggScripts = Field(default_factory=EggScripts)
    variables: List[EggVariable] = Field(default_factory=list)
    file_denylist: List[str] = Field(default_factory=list)
    meta: Dict[str, Any] = Field(default_factory=dict)
    exported_at: Optional[str] = None

    @field_validator("features", mode="before")
    @classmethod
    def _normalize_features(cls, value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        result: List[str] = []
        if isinstance(value, (list, tuple, set)):
            for item in value:
                if isinstance(item, EggFeature):
                    result.append(item.value)
                elif item is not None:
                    result.append(str(item))
        return result

    @field_validator("file_denylist", mode="before")
    @classmethod
    def _normalize_denylist(cls, value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        return [str(item) for item in value if item is not None]

    @field_validator("docker_images", mode="before")
    @classmethod
    def _normalize_images(cls, value: Any) -> Any:
        if value is None:
            return {}
        if isinstance(value, list):
            return {f"image_{i}": str(v) for i, v in enumerate(value)}
        return value

    @field_validator("variables", mode="before")
    @classmethod
    def _normalize_variables(cls, value: Any) -> Any:
        return [] if value is None else value

    @field_validator("meta", mode="before")
    @classmethod
    def _normalize_meta(cls, value: Any) -> Any:
        return {} if value is None else value

    @field_validator("author", "description", "startup", mode="before")
    @classmethod
    def _normalize_text(cls, value: Any) -> str:
        return _coerce_str(value, "")

    def egg_format_version(self) -> Optional[str]:
        """Return the declared PTDL format version, if any."""
        version = self.meta.get("version") if isinstance(self.meta, dict) else None
        return str(version) if version is not None else None

    def to_panel_payload(self) -> Dict[str, Any]:
        """Build the JSON body accepted by Panel's egg create/update APIs."""
        scripts = self.scripts.model_dump() if self.scripts and self.scripts.installation else {}
        return {
            "name": self.name,
            "description": self.description,
            "docker_images": dict(self.docker_images),
            "startup": self.startup,
            "config": {
                "files": self.config.files,
                "startup": self.config.startup.to_panel_string(),
                "logs": self.config.logs,
                "stop": self.config.stop,
            },
            "scripts": scripts,
            "variables": [var.to_panel_dict() for var in self.variables],
        }


class EggRepositoryEntry(BaseModel):
    """Egg entry in repository index"""

    name: str
    category: str
    subcategory: str = ""
    author: str = ""
    description: str = ""
    updated_at: str = ""
    download_url: HttpUrl
    featured: bool = False
    steam_app_id: Optional[int] = None
    runtimes: List[str] = Field(default_factory=list)

    @field_validator("runtimes", mode="before")
    @classmethod
    def _normalize_runtimes(cls, value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return [str(v) for v in value]


class CompatibilityStatus(str, Enum):
    """v1/v2 compatibility status"""

    COMPATIBLE = "compatible"
    NEEDS_MIGRATION = "needs_migration"
    INCOMPATIBLE = "incompatible"
    UNKNOWN = "unknown"


class CompatibilityReport(BaseModel):
    """Compatibility analysis result"""

    egg_name: str
    panel_version: str = "v2"
    status: CompatibilityStatus
    issues: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)
    migration_steps: List[str] = Field(default_factory=list)

    @property
    def compatible(self) -> bool:
        """True only when no migration or incompatibility was detected."""
        return self.status == CompatibilityStatus.COMPATIBLE

    @property
    def needs_migration(self) -> bool:
        return self.status == CompatibilityStatus.NEEDS_MIGRATION


class OptimizationSuggestion(BaseModel):
    """Optimization suggestion for egg"""

    category: str
    title: str
    description: str
    impact: Literal["high", "medium", "low"]
    effort: Literal["low", "medium", "high"]
    current_value: Optional[str] = None
    recommended_value: Optional[str] = None
    references: List[str] = Field(default_factory=list)


class EggOptimizationReport(BaseModel):
    """Complete optimization analysis"""

    egg_name: str
    java_version_analysis: Optional[OptimizationSuggestion] = None
    startup_flags_analysis: Optional[OptimizationSuggestion] = None
    docker_image_analysis: Optional[OptimizationSuggestion] = None
    resource_estimates: Dict[str, Any] = Field(default_factory=dict)
    suggestions: List[OptimizationSuggestion] = Field(default_factory=list)
