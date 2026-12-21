"""Login Page Designer for Pterodactyl Panel."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from themes.studio.models import BrandingConfig, ColorScheme

logger = logging.getLogger(__name__)

LOGIN_TEMPLATES_DIR = Path(__file__).parent.parent / "resources" / "templates" / "login"


def _css_string(value: Any) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", " ")
    )


class LoginDesigner:
    """Customizes Pterodactyl Panel login page."""

    def __init__(self) -> None:
        self.presets = self._load_presets()

    def _load_presets(self) -> Dict[str, Dict[str, Any]]:
        """Load login page presets."""
        return {
            "minimal": {
                "name": "Minimal",
                "description": "Clean minimal login with centered card",
                "layout": "centered",
                "background_type": "solid",
                "background_color": "#f8fafc",
                "logo_position": "top",
                "card_style": "bordered",
                "show_brand_name": True,
            },
            "branded": {
                "name": "Branded",
                "description": "Full-branded login with background image",
                "layout": "split",
                "background_type": "image",
                "background_image": "",
                "background_overlay": "rgba(0,0,0,0.6)",
                "logo_position": "left",
                "card_style": "transparent",
                "show_brand_name": True,
            },
            "gaming": {
                "name": "Gaming",
                "description": "Gaming-themed login with animated background",
                "layout": "centered",
                "background_type": "gradient",
                "gradient": "linear-gradient(135deg, #0d061a 0%, #1a0a2e 50%, #2d1340 100%)",
                "logo_position": "top",
                "card_style": "glow",
                "show_brand_name": True,
                "particles": True,
            },
            "corporate": {
                "name": "Corporate",
                "description": "Professional corporate login",
                "layout": "split",
                "background_type": "solid",
                "background_color": "#0f172a",
                "logo_position": "left",
                "card_style": "elevated",
                "show_brand_name": True,
                "show_tagline": True,
            },
        }

    def list_presets(self) -> Dict[str, str]:
        """List available login presets."""
        return {k: v["description"] for k, v in self.presets.items()}

    def get_preset(self, name: str) -> Optional[Dict[str, Any]]:
        """Get preset configuration."""
        return self.presets.get(name)

    def generate_login_css(
        self,
        preset: str = "minimal",
        branding: Optional[BrandingConfig] = None,
        color_scheme: Optional[ColorScheme] = None,
        custom_css: str = "",
    ) -> str:
        """Generate CSS for login page customization."""
        preset_config = self.presets.get(preset, self.presets["minimal"])

        css_parts = []

        # Base login styles
        css_parts.append(self._generate_base_styles(preset_config, branding, color_scheme))

        # Layout-specific styles
        css_parts.append(self._generate_layout_styles(preset_config))

        # Card styles
        css_parts.append(self._generate_card_styles(preset_config))

        # Background styles
        css_parts.append(self._generate_background_styles(preset_config, color_scheme))

        # Animations
        if preset_config.get("particles"):
            css_parts.append(self._generate_particle_animation())

        # Custom CSS
        if custom_css:
            css_parts.append(f"\n/* Custom CSS */\n{custom_css}")

        return "\n".join(css_parts)

    def _generate_base_styles(
        self,
        config: Dict[str, Any],
        branding: Optional[BrandingConfig],
        color_scheme: Optional[ColorScheme],
    ) -> str:
        colors = color_scheme.model_dump() if color_scheme else {}
        brand_color = branding.primary_color if branding and branding.primary_color else colors.get("primary", "#3b82f6")

        return f"""
/* Login Page Base Styles */
:root {{
  --login-primary: {brand_color};
  --login-primary-hover: {colors.get('primary_hover', brand_color)};
  --login-background: {config.get('background_color', '#f8fafc')};
  --login-surface: {colors.get('surface', '#ffffff')};
  --login-text: {colors.get('text_primary', '#0f172a')};
  --login-text-muted: {colors.get('text_secondary', '#64748b')};
  --login-border: {colors.get('border', '#e2e8f0')};
  --login-success: {colors.get('success', '#10b981')};
  --login-error: {colors.get('error', '#ef4444')};
}}

.login-page {{
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background-color: var(--login-background);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
}}

.login-container {{
  width: 100%;
  max-width: 420px;
  padding: 1.5rem;
}}
"""

    def _generate_layout_styles(self, config: Dict[str, Any]) -> str:
        layout = config.get("layout", "centered")

        if layout == "split":
            return """
/* Split Layout */
.login-page {
  align-items: stretch;
}
.login-container {
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 3rem;
  max-width: 500px;
}
.login-branding {
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 3rem;
  background: var(--login-primary);
  color: white;
}
.login-branding .logo {
  width: 80px;
  height: 80px;
  margin-bottom: 1.5rem;
}
.login-branding h1 {
  font-size: 2.5rem;
  font-weight: 700;
  margin-bottom: 0.5rem;
}
.login-branding .tagline {
  font-size: 1.125rem;
  opacity: 0.9;
}
.login-form-wrapper {
  background: var(--login-surface);
  padding: 2.5rem;
}
"""
        return """
/* Centered Layout (Default) */
.login-page {
  align-items: center;
  padding: 1rem;
}
"""

    def _generate_card_styles(self, config: Dict[str, Any]) -> str:
        card_style = config.get("card_style", "bordered")

        styles = {
            "bordered": """
.login-card {
  background: var(--login-surface);
  border: 1px solid var(--login-border);
  border-radius: 0.75rem;
  padding: 2rem;
  box-shadow: 0 4px 6px -1px rgb(0 0 0 / 0.1);
}
""",
            "elevated": """
.login-card {
  background: var(--login-surface);
  border: none;
  border-radius: 1rem;
  padding: 2.5rem;
  box-shadow: 0 20px 25px -5px rgb(0 0 0 / 0.1), 0 8px 10px -6px rgb(0 0 0 / 0.1);
}
""",
            "transparent": """
.login-card {
  background: rgba(255, 255, 255, 0.95);
  backdrop-filter: blur(10px);
  border: 1px solid rgba(255, 255, 255, 0.2);
  border-radius: 1rem;
  padding: 2rem;
  box-shadow: 0 25px 50px -12px rgb(0 0 0 / 0.25);
}
""",
            "glow": """
.login-card {
  background: var(--login-surface);
  border: 1px solid var(--login-border);
  border-radius: 1rem;
  padding: 2rem;
  box-shadow: 0 0 30px color-mix(in srgb, var(--login-primary) 30%, transparent), 0 4px 6px -1px rgb(0 0 0 / 0.1);
  animation: pulse-glow 3s ease-in-out infinite;
}
@keyframes pulse-glow {
  0%, 100% { box-shadow: 0 0 20px color-mix(in srgb, var(--login-primary) 30%, transparent); }
  50% { box-shadow: 0 0 40px color-mix(in srgb, var(--login-primary) 50%, transparent); }
}
""",
        }
        return styles.get(config.get("card_style", "bordered"), styles["bordered"])

    def _generate_background_styles(self, config: Dict[str, Any], color_scheme: Optional[ColorScheme]) -> str:
        bg_type = config.get("background_type", "solid")
        colors = color_scheme.model_dump() if color_scheme else {}

        if bg_type == "solid":
            color = config.get("background_color", "#f8fafc")
            return f"""
.login-page {{
  background-color: {color};
}}
"""
        elif bg_type == "gradient":
            gradient = config.get("gradient", "linear-gradient(135deg, #667eea 0%, #764ba2 100%)")
            return f"""
.login-page {{
  background: {gradient};
  min-height: 100vh;
}}
"""
        elif bg_type == "image":
            image = config.get("background_image", "")
            overlay = config.get("background_overlay", "rgba(0,0,0,0.5)")
            if image:
                return f"""
.login-page {{
  background-image: url('{_css_string(image)}');
  background-size: cover;
  background-position: center;
  background-repeat: no-repeat;
  min-height: 100vh;
  position: relative;
}}
.login-page::before {{
  content: '';
  position: absolute;
  inset: 0;
  background: {overlay};
  z-index: 0;
}}
.login-container, .login-branding {{
  position: relative;
  z-index: 1;
}}
"""
            return ""

        return ""

    def _generate_particle_animation(self) -> str:
        return """
/* Particle Animation for Gaming Preset */
@keyframes float {
  0%, 100% { transform: translateY(0) rotate(0deg); opacity: 0.5; }
  50% { transform: translateY(-20px) rotate(180deg); opacity: 1; }
}

.particle {
  position: fixed;
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--login-primary);
  opacity: 0.6;
  pointer-events: none;
  animation: float 6s ease-in-out infinite;
}

.particle:nth-child(odd) { animation-delay: -2s; }
.particle:nth-child(3n) { animation-delay: -4s; }
"""

    def apply_login_customization(
        self,
        panel_dir: Path,
        preset: str = "minimal",
        branding: Optional[BrandingConfig] = None,
        color_scheme: Optional[ColorScheme] = None,
        custom_css: str = "",
    ) -> bool:
        """Apply login customization to Panel installation."""
        try:
            css = self.generate_login_css(preset, branding, color_scheme, custom_css)

            # Write to custom CSS file
            css_dir = Path(panel_dir) / "public" / "assets" / "css"
            css_dir.mkdir(parents=True, exist_ok=True)

            login_css_file = css_dir / "login-custom.css"
            login_css_file.write_text(css, encoding="utf-8")

            # Inject into Panel layout
            self._inject_login_css(Path(panel_dir))

            return True
        except Exception as e:
            logger.error(f"Failed to apply login customization: {e}")
            return False

    def _inject_login_css(self, panel_dir: Path) -> None:
        """Inject login CSS into Panel layout."""
        # For v2, add to custom CSS that's auto-loaded
        custom_css = Path(panel_dir) / "public" / "assets" / "css" / "custom.css"
        login_css = Path(panel_dir) / "public" / "assets" / "css" / "login-custom.css"

        if login_css.exists():
            login_content = login_css.read_text()

            if custom_css.exists():
                existing = custom_css.read_text()
                if "login-custom.css" not in existing:
                    # Append import
                    custom_css.write_text(existing + "\n@import 'login-custom.css';\n")
            else:
                custom_css.write_text("@import 'login-custom.css';\n")