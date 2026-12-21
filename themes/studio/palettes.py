"""Palette management for theme colors."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from themes.studio.models import Palette

logger = logging.getLogger(__name__)

PALETTES_DIR = Path.home() / ".config" / "hosting-deployer" / "palettes"
BUILTIN_PALETTE_IDS = frozenset(
    {"emerald", "sapphire", "amethyst", "ruby", "amber", "slate", "rose", "indigo", "teal"}
)
_SAFE_PALETTE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

BUILTIN_PALETTES_FILE = Path(__file__).parent / "builtin_palettes.json"


class PaletteManager:
    """Manages color palettes for theme customization."""

    def __init__(self, palettes_dir: Optional[Path] = None) -> None:
        self.palettes_dir = Path(palettes_dir) if palettes_dir is not None else PALETTES_DIR
        self._cache: Dict[str, Palette] = {}
        self._load_builtin_palettes()

    @staticmethod
    def _valid_id(palette_id: str) -> bool:
        return bool(palette_id) and bool(_SAFE_PALETTE_ID.match(palette_id)) and ".." not in palette_id

    def _palette_file(self, palette_id: str) -> Optional[Path]:
        if not self._valid_id(palette_id):
            return None
        return self.palettes_dir / f"{palette_id}.json"

    def _load_builtin_palettes(self) -> None:
        """Load built-in palettes."""
        builtin = {
            "emerald": Palette(
                id="emerald",
                name="Emerald",
                description="Fresh green tones for a natural feel",
                colors=["#10b981", "#059669", "#047857", "#065f46", "#064e3b", "#ecfdf5", "#d1fae5", "#a7f3d0"],
                category="nature",
                author="HostingDeployer",
                source="builtin",
            ),
            "sapphire": Palette(
                id="sapphire",
                name="Sapphire",
                description="Deep blue professional palette",
                colors=["#3b82f6", "#2563eb", "#1d4ed8", "#1e40af", "#1e3a5f", "#eff6ff", "#dbeafe", "#bfdbfe"],
                category="professional",
                author="HostingDeployer",
                source="builtin",
            ),
            "amethyst": Palette(
                id="amethyst",
                name="Amethyst",
                description="Gaming-inspired purple tones",
                colors=["#a855f7", "#9333ea", "#7e22ce", "#6b21a8", "#581c87", "#faf5ff", "#f3e8ff", "#e9d5ff"],
                category="gaming",
                author="HostingDeployer",
                source="builtin",
            ),
            "ruby": Palette(
                id="ruby",
                name="Ruby",
                description="Bold red accents for high visibility",
                colors=["#ef4444", "#dc2626", "#b91c1c", "#991b1b", "#7f1d1d", "#fef2f2", "#fee2e2", "#fecaca"],
                category="alert",
                author="HostingDeployer",
                source="builtin",
            ),
            "amber": Palette(
                id="amber",
                name="Amber",
                description="Warm amber tones for creative spaces",
                colors=["#f59e0b", "#d97706", "#b45309", "#92400e", "#78350f", "#fffbeb", "#fef3c7", "#fde68a"],
                category="warm",
                author="HostingDeployer",
                source="builtin",
            ),
            "slate": Palette(
                id="slate",
                name="Slate",
                description="Neutral gray palette for minimal designs",
                colors=["#64748b", "#475569", "#334155", "#1e293b", "#0f172a", "#f8fafc", "#f1f5f9", "#e2e8f0"],
                category="neutral",
                author="HostingDeployer",
                source="builtin",
            ),
            "rose": Palette(
                id="rose",
                name="Rose",
                description="Soft pink tones for friendly interfaces",
                colors=["#f43f5e", "#e11d48", "#be123c", "#9f1239", "#881337", "#fff1f2", "#ffe4e6", "#fecdd3"],
                category="playful",
                author="HostingDeployer",
                source="builtin",
            ),
            "indigo": Palette(
                id="indigo",
                name="Indigo",
                description="Deep indigo for modern tech aesthetics",
                colors=["#6366f1", "#4f46e5", "#4338ca", "#3730a3", "#312e81", "#eef2ff", "#e0e7ff", "#c7d2fe"],
                category="tech",
                author="HostingDeployer",
                source="builtin",
            ),
            "teal": Palette(
                id="teal",
                name="Teal",
                description="Ocean-inspired teal palette",
                colors=["#14b8a6", "#0d9488", "#0f766e", "#115e59", "#134e4a", "#f0fdfa", "#ccfbf1", "#99f6e4"],
                category="nature",
                author="HostingDeployer",
                source="builtin",
            ),
        }

        for palette in builtin.values():
            self._cache[palette.id] = palette

    def get_palette(self, palette_id: str) -> Optional[Palette]:
        """Get palette by ID."""
        if palette_id in self._cache:
            return self._cache[palette_id]

        # Check user palettes
        palette_file = self._palette_file(palette_id)
        if palette_file is not None and palette_file.exists():
            try:
                data = json.loads(palette_file.read_text(encoding="utf-8"))
                palette = Palette.model_validate(data)
                self._cache[palette_id] = palette
                return palette
            except Exception as e:
                logger.warning(f"Failed to load palette {palette_id}: {e}")

        return None

    def list_palettes(self, category: Optional[str] = None) -> List[Palette]:
        """List all available palettes."""
        palettes = list(self._cache.values())

        # Load user palettes
        if self.palettes_dir.is_dir():
            seen = {p.id for p in palettes}
            for palette_file in sorted(self.palettes_dir.glob("*.json")):
                try:
                    data = json.loads(palette_file.read_text(encoding="utf-8"))
                    palette = Palette.model_validate(data)
                    if palette.id not in seen:
                        palettes.append(palette)
                        seen.add(palette.id)
                except Exception:
                    pass

        if category:
            palettes = [p for p in palettes if p.category == category]

        return palettes

    def get_categories(self) -> List[str]:
        """Get all palette categories."""
        palettes = self.list_palettes()
        return sorted(set(p.category for p in palettes))

    def create_palette(
        self,
        palette_id: str,
        name: str,
        colors: List[str],
        description: str = "",
        category: str = "custom",
        author: str = "User",
    ) -> Palette:
        """Create a new palette."""
        if not self._valid_id(palette_id):
            raise ValueError(f"Invalid palette id: {palette_id!r}")
        if palette_id in BUILTIN_PALETTE_IDS:
            raise ValueError(f"Palette id '{palette_id}' is reserved for a built-in palette")
        palette = Palette(
            id=palette_id,
            name=name,
            description=description,
            colors=colors,
            category=category,
            author=author,
            source="user",
        )
        self.save_palette(palette)
        return palette

    def save_palette(self, palette: Palette) -> bool:
        """Save palette to user directory."""
        palette_file = self._palette_file(palette.id)
        if palette_file is None:
            logger.warning("Refusing to save palette with invalid id: %r", palette.id)
            return False
        try:
            self.palettes_dir.mkdir(parents=True, exist_ok=True)
            tmp = palette_file.with_name(f".{palette_file.name}.tmp")
            tmp.write_text(json.dumps(palette.model_dump(), indent=2), encoding="utf-8")
            tmp.replace(palette_file)
            self._cache[palette.id] = palette
            logger.info(f"Saved palette: {palette.id}")
            return True
        except Exception as e:
            logger.error(f"Failed to save palette: {e}")
            return False

    def delete_palette(self, palette_id: str) -> bool:
        """Delete user palette."""
        if palette_id in BUILTIN_PALETTE_IDS:
            return False  # Cannot delete builtin

        palette_file = self._palette_file(palette_id)
        if palette_file is None:
            return False
        if palette_file.exists():
            palette_file.unlink()
            self._cache.pop(palette_id, None)
            return True
        return False

    def export_palette(self, palette_id: str, output_path: Path) -> bool:
        """Export palette as JSON file."""
        palette = self.get_palette(palette_id)
        if not palette:
            return False
        try:
            Path(output_path).write_text(json.dumps(palette.model_dump(), indent=2), encoding="utf-8")
            return True
        except Exception:
            return False

    def import_palette(self, input_path: Path) -> Optional[Palette]:
        """Import palette from JSON file."""
        try:
            data = json.loads(Path(input_path).read_text(encoding="utf-8"))
            palette = Palette.model_validate(data)
            if not self._valid_id(palette.id):
                return None
            if not self.save_palette(palette):
                return None
            return palette
        except Exception as e:
            logger.error(f"Failed to import palette: {e}")
            return None

    def generate_palette_from_image(self, image_path: Path, count: int = 8) -> Optional[List[str]]:
        """Generate palette from image (requires pillow)."""
        try:
            from PIL import Image
            img = Image.open(image_path)
            img = img.resize((100, 100))
            img = img.convert("RGB")

            # Simple color quantization
            pixels = list(img.getdata())
            color_counts = {}
            for pixel in pixels:
                color_counts[pixel] = color_counts.get(pixel, 0) + 1

            # Get most common colors
            sorted_colors = sorted(color_counts.items(), key=lambda x: x[1], reverse=True)
            top_colors = [f"#{r:02x}{g:02x}{b:02x}" for (r, g, b), _ in sorted_colors[:count]]

            return top_colors
        except ImportError:
            logger.warning("PIL not installed, cannot generate palette from image")
            return None
        except Exception as e:
            logger.error(f"Failed to generate palette from image: {e}")
            return None

    def get_palette_css_variables(self, palette_id: str, prefix: str = "palette") -> Dict[str, str]:
        """Generate CSS variables from palette."""
        palette = self.get_palette(palette_id)
        if not palette:
            return {}

        variables = {}
        for i, color in enumerate(palette.colors):
            variables[f"--{prefix}-{i+1}"] = color

        # Add semantic mappings
        if len(palette.colors) >= 5:
            variables[f"--{prefix}-primary"] = palette.colors[0]
            variables[f"--{prefix}-secondary"] = palette.colors[1]
            variables[f"--{prefix}-accent"] = palette.colors[2]
            variables[f"--{prefix}-light"] = palette.colors[-2]
            variables[f"--{prefix}-dark"] = palette.colors[2]

        return variables