"""Feature-gate prompts: localized Beginner/Advanced questions per module.

Every question and explanation is localized in English and Spanish.
Beginner Mode asks per module with plain explanations, benefits, costs, risks
and a recommended default. Advanced Mode asks per sub-feature and shows
technical details.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from core.exceptions import ValidationError

from feature_gate import FeatureManifest

_ANSWERS = frozenset({"yes", "no", "later", "subset"})

# English texts keyed by module_id.
_EN = {
    "fleet": {
        "question": "Enable the Node & Wings Fleet Manager?",
        "explanation": "Lets you install, update and monitor Pterodactyl Wings nodes over SSH, see fleet status, and plan capacity.",
        "benefits": "Centralized control of game nodes; capacity guard stops selling on full nodes.",
        "costs": "High complexity: remote SSH installs, systemd, Docker, Panel v1/v2 differences.",
        "risks": "Medium: operations on real nodes; firewall/SSH mistakes can leave a node unreachable.",
        "recommended": "yes",
    },
    "network": {
        "question": "Enable Network & DDoS Protection?",
        "explanation": "Audits your network, manages firewalls (nftables/iptables/ufw), rate limits, and helps set up Minecraft proxies (TCPShield/Velocity) and Cloudflare for HTTP.",
        "benefits": "Safer network, controlled game-port exposure, attack detection with alerts.",
        "costs": "High: firewall changes on real nodes; risk of cutting SSH access.",
        "risks": "High: firewall misconfigurations can make a node unreachable; test in staging first.",
        "recommended": "yes",
    },
    "observability": {
        "question": "Enable Observability (metrics, logs, dashboards, alerts)?",
        "explanation": "Collects CPU/RAM/disk/queue metrics, centralizes logs with secret redaction, and provides dashboards and alerting in English and Spanish.",
        "benefits": "Real visibility of the stack; early alerts before customers are affected.",
        "costs": "Medium: the monitoring stack itself uses CPU/RAM/disk (a lightweight profile is available).",
        "risks": "Low-Medium: read-only, but exporters misconfigured can expose metrics publicly.",
        "recommended": "yes",
    },
    "minecraft_tools": {
        "question": "Enable Minecraft Client Tools?",
        "explanation": "Game-version manager, plugin/mod installer with inspection, world backups, config assistant, Java tuning, crash analyzer, and a simple Beginner client panel.",
        "benefits": "Direct value for Minecraft customers; fewer support tickets.",
        "costs": "High: large surface, third-party APIs with terms, checksums to verify.",
        "risks": "Medium: plugins/mods are untrusted code — inspect before installing.",
        "recommended": "yes",
    },
    "ai_assistant": {
        "question": "Enable AI Support & Admin Assistant?",
        "explanation": "Drafts ticket replies (EN/ES), suggests diagnoses, and answers fleet questions from real data. Humans approve every message by default.",
        "benefits": "Lower support load; consistent replies; diagnosis suggested, never auto-executed.",
        "costs": "High: you choose the model provider (local or cloud) and manage API costs and privacy.",
        "risks": "Medium: customer-data privacy when sending to models; accuracy unmeasured until tested.",
        "recommended": "later",
    },
    "listing_platform": {
        "question": "Enable Minecraft Server Listing Platform?",
        "explanation": "Server pages, votes, featured placements paid via Paymenter, owner dashboard, public API, moderation, SEO.",
        "benefits": "Monetization via featured listings; synergy with NexusNodes hosting.",
        "costs": "Medium-high: full web platform, vote system, API, moderation.",
        "risks": "Medium: fake votes and abuse require active moderation.",
        "recommended": "later",
    },
    "mail": {
        "question": "Enable Integrated Mail with BillionMail?",
        "explanation": "Connects Paymenter to your mail server (SMTP), helps with SPF/DKIM/DMARC, and provides branded localized email templates.",
        "benefits": "Billing and support mail with your own brand; delivery monitored.",
        "costs": "Medium: DNS setup, IP reputation warm-up; an external relay may be wiser.",
        "risks": "Medium: self-hosted mail deliverability is not guaranteed.",
        "recommended": "yes",
    },
    "resilience": {
        "question": "Enable High Availability & Disaster Recovery?",
        "explanation": "Database replication, standby servers, 3-2-1 backups, DR drills, bilingual runbooks, and tested recovery procedures.",
        "benefits": "Business continuity; defined RPO/RTO; tested recovery drills.",
        "costs": "High: second server, replicated storage, added operational complexity.",
        "risks": "Medium-High: HA misconfiguration can cause split-brain; drills in production require consent.",
        "recommended": "later",
    },
}

# Spanish texts keyed by module_id.
_ES = {
    "fleet": {
        "question": "¿Habilitar el Gestor de Flota de Nodos y Wings?",
        "explanation": "Permite instalar, actualizar y monitorear nodos Pterodactyl Wings por SSH, ver el estado de la flota y planificar capacidad.",
        "benefits": "Control centralizado de nodos de juego; el guard de capacidad detiene ventas en nodos llenos.",
        "costs": "Alta complejidad: instalaciones SSH remotas, systemd, Docker, diferencias Panel v1/v2.",
        "riesgos": "Medio: operaciones en nodos reales; errores de firewall/SSH pueden dejar un nodo inaccesible.",
        "recomendado": "yes",
    },
    "network": {
        "question": "¿Habilitar Red y Protección DDoS?",
        "explanation": "Audita tu red, gestiona cortafuegos (nftables/iptables/ufw), límites de tasa y ayuda a configurar proxies de Minecraft (TCPShield/Velocity) y Cloudflare para HTTP.",
        "benefits": "Red más segura, exposición controlada de puertos de juego, detección de ataques con alertas.",
        "costs": "Alta: cambios de cortafuegos en nodos reales; riesgo de cortar el acceso SSH.",
        "riesgos": "Alto: configuraciones erróneas de cortafuegos pueden hacer un nodo inaccesible; prueba primero en staging.",
        "recomendado": "yes",
    },
    "observability": {
        "question": "¿Habilitar Observabilidad (métricas, logs, paneles, alertas)?",
        "explanation": "Recopila métricas de CPU/RAM/disco/cola, centraliza los registros con redacción de secretos y ofrece paneles y alertas en inglés y español.",
        "benefits": "Visibilidad real de la pila; alertas tempranas antes de que afecten a los clientes.",
        "costs": "Media: la pila de monitoreo usa CPU/RAM/disco (hay un perfil ligero disponible).",
        "riesgos": "Bajo-Medio: solo lectura, pero exportadores mal configurados pueden exponer métricas públicamente.",
        "recomendado": "yes",
    },
    "minecraft_tools": {
        "question": "¿Habilitar Herramientas de Cliente Minecraft?",
        "explanation": "Gestor de versiones de juego, instalador de plugins/mods con inspección, copias de seguridad de mundos, asistente de configuración, ajuste Java, analizador de fallos y panel Beginner para clientes.",
        "benefits": "Valor directo para clientes de hosting Minecraft; menos tickets de soporte.",
        "costs": "Alta: gran superficie, APIs de terceros con términos, checksums que verificar.",
        "riesgos": "Medio: plugins/mods son código no confiable — inspección antes de instalar.",
        "recomendado": "yes",
    },
    "ai_assistant": {
        "question": "¿Habilitar Asistente de Soporte y Admin con IA?",
        "explanation": "Redacta respuestas a tickets (EN/ES), sugiere diagnósticos y responde preguntas de la flota con datos reales. Los humanos aprueban cada mensaje por defecto.",
        "benefits": "Menor carga de soporte; respuestas consistentes; diagnóstico sugerido, nunca autoejecutado.",
        "costs": "Alta: eliges el proveedor del modelo (local o cloud) y gestionas costos de API y privacidad.",
        "riesgos": "Medio: privacidad de datos de clientes al enviar a modelos; precisión sin medir hasta probarse.",
        "recomendado": "later",
    },
    "listing_platform": {
        "question": "¿Habilitar Plataforma de Listado de Servidores Minecraft?",
        "explanation": "Páginas de servidor, votos, colocaciones destacadas pagadas vía Paymenter, panel del dueño, API pública, moderación, SEO.",
        "benefits": "Monetización mediante colocaciones destacadas; sinergia con el hosting de NexusNodes.",
        "costs": "Medio-alta: plataforma web completa, sistema de votos, API, moderación.",
        "riesgos": "Medio: votos falsos y abuso requieren moderación activa.",
        "recomendado": "later",
    },
    "mail": {
        "question": "¿Habilitar Correo Integrado con BillionMail?",
        "explanation": "Conecta Paymenter a tu servidor de correo (SMTP), ayuda con SPF/DKIM/DMARC y proporciona plantillas de correo localizadas con tu marca.",
        "benefits": "Correo de facturación y soporte con tu propia marca; entrega monitoreada.",
        "costs": "Media: configuración de DNS, calentamiento de reputación de IP; un relay externo puede ser más sabio.",
        "riesgos": "Medio: la entregabilidad de correo autoalojado no está garantizada.",
        "recomendado": "yes",
    },
    "resilience": {
        "question": "¿Habilitar Alta Disponibilidad y Recuperación ante Desastres?",
        "explanation": "Replicación de bases de datos, servidores en espera, copias 3-2-1, simulacros de recuperación, guías bilingües y procedimientos de recuperación probados.",
        "benefits": "Continuidad del negocio; RPO/RTO definidos; simulacros de recuperación probados.",
        "costs": "Alta: segundo servidor, almacenamiento replicado, complejidad operativa añadida.",
        "riesgos": "Medio-Alto: configuración errónea de HA puede causar split-brain; los simulacros en producción requieren consentimiento.",
        "recomendado": "later",
    },
}


@dataclass
class ModulePrompt:
    """A localized per-module gate question and its metadata."""

    module_id: str
    question: str
    explanation: str
    benefits: str
    costs: str
    risks: str
    recommended: Literal["yes", "no", "later", "subset"]


def get_prompt(module_id: str, language: str = "en") -> ModulePrompt:
    """Return the localized prompt for a module."""
    bundle = _ES if language == "es" else _EN
    data = bundle.get(module_id)
    if data is None:
        raise KeyError(f"No prompt for module {module_id!r} in language {language!r}")
    return ModulePrompt(
        module_id=module_id,
        question=data["question"],
        explanation=data["explanation"],
        benefits=data["benefits"],
        costs=data["costs"],
        risks=data.get("riesgos", data.get("risks", "")),
        recommended=data.get("recommended", data.get("recomendado", "later")),
    )


def validate_answer(answer: str) -> Literal["yes", "no", "later", "subset"]:
    """Validate and normalize a user answer."""
    cleaned = answer.strip().lower()
    if cleaned not in _ANSWERS:
        raise ValidationError(
            f"Invalid answer: {answer!r}",
            remediation="Answer one of: yes, no, later, subset.",
        )
    return cleaned  # type: ignore[return-value]


__all__ = [
    "ModulePrompt",
    "get_prompt",
    "validate_answer",
]
