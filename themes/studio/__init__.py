"""Theme Studio - Advanced visual customization system."""

from __future__ import annotations

import json
import logging
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from themes.studio.palettes import Palette, PaletteManager
from themes.studio.models import (
    Theme,
    ThemeMetadata,
    ThemeCategory,
    BrandingConfig,
    ColorScheme,
)


logger = logging.getLogger(__name__)

_SAFE_SLUG = re.compile(r"[^a-z0-9_-]+")
MAX_IMPORT_FILE_BYTES = 2 * 1024 * 1024
MAX_IMPORT_TOTAL_BYTES = 8 * 1024 * 1024


def _css_string(value: Any) -> str:
    """Escape a value for safe use inside a CSS quoted string."""
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", " ")
    )


def _css_token(value: Any) -> str:
    """Sanitize a value for use as a CSS token/declaration value."""
    return re.sub(r"[;{}\r\n]+", " ", str(value)).strip()


def _merge_root_declarations(css: str, declarations: List[str]) -> str:
    """Merge declarations into the first ``:root`` block (or prepend one)."""
    if not declarations:
        return css
    block = "\n".join(f"  {decl}" for decl in declarations)
    match = re.search(r":root\s*\{([^}]*)\}", css, re.DOTALL)
    if match:
        inner = match.group(1).rstrip()
        replacement = ":root {" + (inner + "\n" if inner else "\n") + block + "\n}"
        return css[: match.start()] + replacement + css[match.end() :]
    return ":root {\n" + block + "\n}\n\n" + css


def _slugify(name: str) -> str:
    slug = _SAFE_SLUG.sub("-", name.strip().lower()).strip("-")
    return slug or "custom-theme"


class ThemeStudio:
    """Main theme customization controller."""

    def __init__(self, library: Optional[Any] = None) -> None:
        from themes.dashboard_designer import DashboardDesigner
        from themes.library import ThemeLibrary
        from themes.login_designer import LoginDesigner

        self.library = library if library is not None else ThemeLibrary()
        self.palette_manager = PaletteManager()
        self.color_customizer = ColorCustomizer()
        self.typography_manager = TypographyManager()
        self.gradient_editor = GradientEditor()
        self.effect_manager = EffectManager()
        self.css_editor = CSSEditor()
        self.login_designer = LoginDesigner()
        self.dashboard_designer = DashboardDesigner()

    def create_custom_theme(
        self,
        name: str,
        base_theme_id: Optional[str] = None,
        category: str = "custom",
    ) -> Theme:
        """Create a new custom theme from base or scratch."""
        base_theme = None
        if base_theme_id:
            base_theme = self.library.get_theme(base_theme_id)

        if base_theme:
            metadata = base_theme.metadata.model_copy()
            metadata.name = name
            metadata.category = ThemeCategory.CUSTOM
            css_files = base_theme.css_files.copy()
        else:
            metadata = ThemeMetadata(
                name=name,
                description=f"Custom theme: {name}",
                category=ThemeCategory.CUSTOM,
                author="Custom",
                version="1.0.0",
                compatible_versions=["v1", "v2"],
                colors=ColorScheme().model_dump(),
            )
            css_files = {"theme.css": generate_base_css()}

        from themes.library import USER_THEMES_DIR

        slug = _slugify(name)
        theme = Theme(
            id=slug,
            metadata=metadata,
            css_files=css_files,
            builtin=False,
            path=USER_THEMES_DIR / slug,
        )
        return theme

    def apply_customizations(
        self,
        theme: Theme,
        color_scheme: Optional[ColorScheme] = None,
        branding: Optional[BrandingConfig] = None,
        typography: Optional[Dict[str, Any]] = None,
        effects: Optional[Dict[str, Any]] = None,
    ) -> Theme:
        """Apply customizations to a theme."""
        if color_scheme:
            theme.metadata.colors = color_scheme
            theme = self.color_customizer.apply(theme, color_scheme)

        if branding:
            theme = self.apply_branding(theme, branding)

        if typography:
            theme = self.typography_manager.apply(theme, typography)

        if effects:
            theme = self.effect_manager.apply(theme, effects)

        return theme

    def apply_branding(self, theme: Theme, branding: BrandingConfig) -> Theme:
        """Apply branding to theme."""
        css = theme.css_files.get("theme.css", "")
        css = self._inject_branding(css, branding)
        theme.css_files["theme.css"] = css
        return theme

    def _inject_branding(self, css: str, branding: BrandingConfig) -> str:
        """Inject branding variables into CSS."""
        branding_vars: List[str] = []
        if branding.company_name:
            branding_vars.append(f"--brand-name: '{_css_string(branding.company_name)}';")
        if branding.logo_url:
            branding_vars.append(f"--brand-logo: url('{_css_string(branding.logo_url)}');")
        if branding.favicon_url:
            branding_vars.append(f"--brand-favicon: url('{_css_string(branding.favicon_url)}');")
        if branding.primary_color:
            branding_vars.append(f"--brand-primary: {_css_token(branding.primary_color)};")

        return _merge_root_declarations(css, branding_vars)

    def save_theme(self, theme: Theme, overwrite: bool = False) -> bool:
        """Save theme to user directory."""
        return self.library.install_theme(theme, overwrite=overwrite)

    def export_theme(self, theme: Theme, output_path: Path) -> bool:
        """Export theme as portable package (zip with theme.json + CSS)."""
        try:
            output_path = Path(output_path)
            with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(
                    "theme.json",
                    json.dumps(theme.metadata.model_dump(mode="json"), indent=2),
                )
                for name, content in theme.css_files.items():
                    filename = name if name.endswith(".css") else f"{name}.css"
                    if "/" in filename or "\\" in filename or ".." in filename:
                        raise ValueError(f"Unsafe CSS filename: {name!r}")
                    zf.writestr(filename, content)
            logger.info(f"Exported theme to {output_path}")
            return True
        except Exception as e:
            logger.error(f"Failed to export theme: {e}")
            return False

    def import_theme(self, input_path: Path) -> Optional[Theme]:
        """Import theme from portable package, validating metadata and CSS."""
        try:
            with zipfile.ZipFile(Path(input_path), "r") as zf:
                total = 0
                for info in zf.infolist():
                    total += info.file_size
                    if info.file_size > MAX_IMPORT_FILE_BYTES or total > MAX_IMPORT_TOTAL_BYTES:
                        raise ValueError("Theme package exceeds size limits")
                metadata = ThemeMetadata.model_validate(
                    json.loads(zf.read("theme.json").decode("utf-8"))
                )
                css_files: Dict[str, str] = {}
                validator = CSSValidator()
                for info in zf.infolist():
                    name = Path(info.filename).name
                    if info.is_dir() or not name.endswith(".css"):
                        continue
                    content = zf.read(info).decode("utf-8")
                    result = validator.validate(content)
                    if not result["valid"]:
                        raise ValueError(f"Invalid CSS in {name}: {result['errors']}")
                    css_files[name] = content
            return Theme(
                id=_slugify(metadata.name),
                metadata=metadata,
                css_files=css_files,
                builtin=False,
            )
        except Exception as e:
            logger.error(f"Failed to import theme: {e}")
            return None


class ColorCustomizer:
    """Advanced color customization with live preview."""

    def __init__(self) -> None:
        self.color_wheel = ColorWheel()
        self.contrast_checker = ContrastChecker()

    def apply(self, theme: Theme, color_scheme: ColorScheme) -> Theme:
        """Apply color scheme to theme."""
        theme.metadata.colors = color_scheme
        css = theme.css_files.get("theme.css", "")
        css = self._update_css_variables(css, color_scheme)
        theme.css_files["theme.css"] = css
        return theme

    def _update_css_variables(self, css: str, color_scheme: ColorScheme) -> str:
        """Update CSS custom properties with new color scheme."""
        variables = color_scheme.model_dump()
        new_root = ":root {\n" + "\n".join(
            f"  --{k.replace('_', '-')}: {_css_token(v)};" for k, v in variables.items()
        ) + "\n}"
        match = re.search(r":root\s*\{[^}]*\}", css, re.DOTALL)
        if match:
            return css[: match.start()] + new_root + css[match.end() :]
        return new_root + "\n\n" + css

    def preview_color(self, color: str, background: str = "#ffffff") -> Dict[str, Any]:
        """Generate preview data for a color."""
        return {
            "hex": color,
            "rgb": self._hex_to_rgb(color),
            "hsl": self._hex_to_hsl(color),
            "contrast_on_white": self.contrast_checker.check(color, "#ffffff"),
            "contrast_on_black": self.contrast_checker.check(color, "#000000"),
            "accessibility": self.contrast_checker.get_rating(color, background),
        }

    @staticmethod
    def _normalize_hex(hex_color: str) -> str:
        if not isinstance(hex_color, str):
            raise ValueError(f"Invalid hex color: {hex_color!r}")
        value = hex_color.strip().lstrip("#")
        if len(value) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", value):
            value = "".join(ch * 2 for ch in value)
        if not re.fullmatch(r"[0-9a-fA-F]{6}", value):
            raise ValueError(f"Invalid hex color: {hex_color!r}")
        return value

    def _hex_to_rgb(self, hex_color: str) -> Tuple[int, int, int]:
        hex_color = self._normalize_hex(hex_color)
        return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))  # type: ignore[return-value]

    def _hex_to_hsl(self, hex_color: str) -> Tuple[int, int, int]:
        r, g, b = [x / 255.0 for x in self._hex_to_rgb(hex_color)]
        mx, mn = max(r, g, b), min(r, g, b)
        l = (mx + mn) / 2
        if mx == mn:
            h = s = 0
        else:
            d = mx - mn
            s = d / (2 - mx - mn) if l > 0.5 else d / (mx + mn)
            if mx == r: h = (g - b) / d + (6 if g < b else 0)
            elif mx == g: h = (b - r) / d + 2
            else: h = (r - g) / d + 4
            h *= 60
        return (round(h), round(s * 100), round(l * 100))


class ColorWheel:
    """Color wheel utilities for palette generation."""

    @staticmethod
    def complementary(color: str) -> str:
        """Get complementary color."""
        r, g, b = ColorCustomizer()._hex_to_rgb(color)
        return f"#{255-r:02x}{255-g:02x}{255-b:02x}"

    @staticmethod
    def triadic(color: str) -> List[str]:
        """Get triadic colors."""
        h, s, l = ColorCustomizer()._hex_to_hsl(color)
        return [f"hsl({(h + i) % 360}, {s}%, {l}%)" for i in (0, 120, 240)]

    @staticmethod
    def analogous(color: str, count: int = 5) -> List[str]:
        """Get analogous colors."""
        h, s, l = ColorCustomizer()._hex_to_hsl(color)
        step = 30
        return [f"hsl({(h - step * (count // 2) + i * step) % 360}, {s}%, {l}%)" for i in range(count)]

    @staticmethod
    def shades(color: str, count: int = 5) -> List[str]:
        """Get shades of a color."""
        h, s, l = ColorCustomizer()._hex_to_hsl(color)
        step = 15
        return [f"hsl({h}, {s}%, {max(10, min(90, l - step * (count // 2) + i * step))}%)" for i in range(count)]


class ContrastChecker:
    """WCAG contrast ratio checker."""

    @staticmethod
    def check(foreground: str, background: str) -> float:
        """Calculate contrast ratio."""
        fg_lum = ContrastChecker._luminance(foreground)
        bg_lum = ContrastChecker._luminance(background)
        lighter = max(fg_lum, bg_lum)
        darker = min(fg_lum, bg_lum)
        return (lighter + 0.05) / (darker + 0.05)

    @staticmethod
    def _luminance(hex_color: str) -> float:
        r, g, b = [x / 255.0 for x in ColorCustomizer()._hex_to_rgb(hex_color)]
        r = r / 12.92 if r <= 0.03928 else ((r + 0.055) / 1.055) ** 2.4
        g = g / 12.92 if g <= 0.03928 else ((g + 0.055) / 1.055) ** 2.4
        b = b / 12.92 if b <= 0.03928 else ((b + 0.055) / 1.055) ** 2.4
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    @staticmethod
    def get_rating(foreground: str, background: str) -> Dict[str, bool]:
        """Get WCAG compliance ratings."""
        ratio = ContrastChecker.check(foreground, background)
        return {
            "aa_normal": ratio >= 4.5,
            "aa_large": ratio >= 3.0,
            "aaa_normal": ratio >= 7.0,
            "aaa_large": ratio >= 4.5,
            "ratio": ratio,
        }


class TypographyManager:
    """Typography customization manager."""

    DEFAULT_FONTS = {
        "sans": "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
        "mono": "'SF Mono', 'Fira Code', 'Monaco', monospace",
        "display": "'Inter', -apple-system, BlinkMacSystemFont, sans-serif",
    }

    def apply(self, theme: Theme, typography: Dict[str, Any]) -> Theme:
        """Apply typography settings to theme."""
        css = theme.css_files.get("theme.css", "")

        # Build typography declarations and merge into :root
        declarations = self._build_typography_css(typography)
        css = self._inject_typography(css, declarations)

        theme.css_files["theme.css"] = css
        return theme

    def _build_typography_css(self, typography: Dict[str, Any]) -> str:
        lines = []
        mapping = [
            ("font_family_sans", "--font-family-sans"),
            ("font_family_mono", "--font-family-mono"),
            ("font_family_display", "--font-family-display"),
            ("font_size_base", "--font-size-base"),
            ("line_height", "--line-height"),
            ("font_weight_normal", "--font-weight-normal"),
            ("font_weight_bold", "--font-weight-bold"),
        ]
        for key, var in mapping:
            if key in typography:
                lines.append(f"{var}: {_css_token(typography[key])};")
        return lines

    def _inject_typography(self, css: str, typography: str) -> str:
        return _merge_root_declarations(css, typography)


class GradientEditor:
    """CSS gradient builder and editor."""

    @staticmethod
    def linear(
        direction: str = "to right",
        stops: Optional[List[Tuple[str, float]]] = None,
    ) -> str:
        """Create linear gradient."""
        if not stops:
            stops = [("#667eea", 0), ("#764ba2", 1)]
        stops_str = ", ".join(f"{_css_token(color)} {int(float(pos) * 100)}%" for color, pos in stops)
        return f"linear-gradient({_css_token(direction)}, {stops_str})"

    @staticmethod
    def radial(
        shape: str = "circle",
        position: str = "center",
        stops: Optional[List[Tuple[str, float]]] = None,
    ) -> str:
        """Create radial gradient."""
        if not stops:
            stops = [("#667eea", 0), ("#764ba2", 1)]
        stops_str = ", ".join(f"{_css_token(color)} {int(float(pos) * 100)}%" for color, pos in stops)
        return f"radial-gradient({_css_token(shape)} at {_css_token(position)}, {stops_str})"

    @staticmethod
    def conic(from_angle: str = "0deg", stops: List[Tuple[str, float]] = None) -> str:
        """Create conic gradient."""
        if not stops:
            stops = [("#667eea", 0), ("#764ba2", 0.5), ("#667eea", 1)]
        stops_str = ", ".join(f"{_css_token(color)} {int(float(pos) * 100)}%" for color, pos in stops)
        return f"conic-gradient(from {_css_token(from_angle)}, {stops_str})"

    @staticmethod
    def mesh(gradients: List[str]) -> str:
        """Create mesh gradient (multiple overlapping gradients)."""
        return ", ".join(_css_token(g) for g in gradients)


class EffectManager:
    """Visual effects manager (shadows, borders, transitions)."""

    def apply(self, theme: Theme, effects: Dict[str, Any]) -> Theme:
        """Apply visual effects to theme."""
        css = theme.css_files.get("theme.css", "")
        css = self._inject_effects(css, effects)
        theme.css_files["theme.css"] = css
        return theme

    def _inject_effects(self, css: str, effects: Dict[str, Any]) -> str:
        mapping = [
            ("border_radius", "--border-radius"),
            ("border_radius_lg", "--border-radius-lg"),
            ("box_shadow", "--box-shadow"),
            ("box_shadow_lg", "--box-shadow-lg"),
            ("transition_duration", "--transition-duration"),
            ("transition_easing", "--transition-easing"),
            ("focus_ring", "--focus-ring"),
        ]
        declarations = [f"{var}: {_css_token(effects[key])};" for key, var in mapping if key in effects]
        return _merge_root_declarations(css, declarations)


class CSSEditor:
    """Advanced CSS editor with validation and live preview."""

    def __init__(self) -> None:
        self.validator = CSSValidator()
        self.minifier = CSSMinifier()

    def validate(self, css: str) -> Dict[str, Any]:
        """Validate CSS for syntax and compatibility."""
        return self.validator.validate(css)

    def minify(self, css: str) -> str:
        """Minify CSS for production."""
        return self.minifier.minify(css)

    def format(self, css: str) -> str:
        """Format CSS with consistent indentation."""
        return self.validator.format(css)

    def extract_variables(self, css: str) -> Dict[str, str]:
        """Extract CSS custom properties."""
        import re
        variables = {}
        root_match = re.search(r":root\s*\{([^}]*)\}", css, re.DOTALL)
        if root_match:
            for line in root_match.group(1).split("\n"):
                line = line.strip()
                if line and ":" in line:
                    key, value = line.split(":", 1)
                    variables[key.strip().lstrip("--")] = value.strip().rstrip(";")
        return variables

    def live_preview(self, css: str, template: str = "panel") -> str:
        """Generate HTML preview with CSS injected."""
        templates = {
            "panel": """
<!DOCTYPE html>
<html>
<head>
<style>{css}</style>
</head>
<body>
  <div class="p-panel-header">Panel Header</div>
  <div class="p-sidebar">Sidebar</div>
  <div class="p-card">Card Content</div>
  <button class="p-button--primary">Primary Button</button>
  <button class="p-button--secondary">Secondary Button</button>
  <input class="p-input" placeholder="Input field">
  <table class="p-table"><thead><tr><th>Header</th></tr></thead><tbody><tr><td>Cell</td></tr></tbody></table>
  <div class="p-alert--success">Success Alert</div>
  <div class="p-alert--warning">Warning Alert</div>
  <div class="p-alert--error">Error Alert</div>
</body>
</html>
""",
            "login": """
<!DOCTYPE html>
<html>
<head>
<style>{css}</style>
</head>
<body>
  <div class="p-login-card">
    <img class="p-login-logo" src="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><circle cx='50' cy='50' r='40' fill='var(--primary)'/></svg>">
    <h1 class="p-login-title">Sign In</h1>
    <form class="p-login-form">
      <input class="p-input" type="email" placeholder="Email">
      <input class="p-input" type="password" placeholder="Password">
      <button class="p-button--primary">Sign In</button>
    </form>
  </div>
</body>
</html>
""",
        }
        return templates.get(template, templates["panel"]).format(css=css)


class CSSValidator:
    """CSS syntax and compatibility validator."""

    def validate(self, css: str) -> Dict[str, Any]:
        """Validate CSS."""
        errors = []
        warnings = []

        # Check for unclosed braces
        open_braces = css.count("{")
        close_braces = css.count("}")
        if open_braces != close_braces:
            errors.append(f"Unbalanced braces: {open_braces} open, {close_braces} close")

        # Check for vendor prefixes
        if "-webkit-" in css or "-moz-" in css:
            warnings.append("Vendor prefixes detected - consider using autoprefixer")

        # Check for deprecated properties
        deprecated = ["zoom", "behavior", "filter: progid:"]
        for prop in deprecated:
            if prop in css:
                warnings.append(f"Deprecated property detected: {prop}")

        # Check for !important overuse
        important_count = css.count("!important")
        if important_count > 10:
            warnings.append(f"High !important usage ({important_count} instances)")

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
        }

    def format(self, css: str) -> str:
        """Basic CSS formatting."""
        # Simple formatter
        lines = []
        indent = 0
        for char in css:
            if char == "{":
                lines.append(" " * indent + "{")
                indent += 2
            elif char == "}":
                indent = max(0, indent - 2)
                lines.append(" " * indent + "}")
            elif char == ";":
                if lines and not lines[-1].endswith("{"):
                    lines[-1] += ";"
            elif char != "\n" and char != "\r":
                if lines and lines[-1].endswith(("{", "}", ";")):
                    lines.append(" " * indent + char)
                elif lines:
                    lines[-1] += char
                else:
                    lines.append(char)
        return "\n".join(lines)


class CSSMinifier:
    """CSS minifier for production."""

    def minify(self, css: str) -> str:
        """Minify CSS."""
        import re
        # Remove comments
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
        # Remove whitespace
        css = re.sub(r"\s+", " ", css)
        # Remove spaces around operators
        css = re.sub(r"\s*([{}:;,])\s*", r"\1", css)
        # Remove trailing semicolons before }
        css = re.sub(r";\s*}", "}", css)
        return css.strip()


def generate_base_css() -> str:
    """Generate base CSS template."""
    return """:root {
  --primary: #3b82f6;
  --primary-hover: #2563eb;
  --secondary: #64748b;
  --background: #ffffff;
  --surface: #f8fafc;
  --surface-hover: #f1f5f9;
  --text-primary: #0f172a;
  --text-secondary: #475569;
  --border: #e2e8f0;
  --accent: #3b82f6;
  --success: #10b981;
  --warning: #f59e0b;
  --error: #ef4444;
}

body {
  background-color: var(--background);
  color: var(--text-primary);
  font-family: var(--font-family-sans, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif);
}

.p-panel-header {
  background-color: var(--surface);
  border-bottom: 1px solid var(--border);
}

.p-sidebar {
  background-color: var(--background);
  border-right: 1px solid var(--border);
}

.p-card {
  background-color: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--border-radius, 0.5rem);
}

.p-button--primary {
  background-color: var(--primary);
  color: white;
}
.p-button--primary:hover {
  background-color: var(--primary-hover);
}
"""


def __getattr__(name: str) -> Any:
    """Lazily expose sibling designer classes without import cycles."""
    if name == "LoginDesigner":
        from themes.login_designer import LoginDesigner

        return LoginDesigner
    if name == "DashboardDesigner":
        from themes.dashboard_designer import DashboardDesigner

        return DashboardDesigner
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
