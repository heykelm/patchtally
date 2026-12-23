"""French notification formatting and mockable dispatcher."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


FRENCH_TEMPLATES: dict[str, str] = {
    "task_received": "Mission reçue ({task_id}) sur {project_id} : {objective}",
    "task_started": "Mission démarrée ({task_id}) — agent : {agent} (tentative {attempt}).",
    "simulation_finished": "Simulation terminée pour {task_id}. Aucun code validé.",
    "task_completed": "Mission terminée ({task_id}) : VERIFIED ({attempts_count} tentative(s), coût : {cost}).",
    "verification_failed": "Échec de vérification ({task_id}) : verdict {verdict}.",
    "retry_scheduled": "Nouvelle tentative planifiée ({task_id}) — tentative {attempt}/{max_attempts}.",
    "escalated_model": "Escalade vers un modèle supérieur ({task_id}) : {model}.",
    "budget_reached": "Budget atteint ({task_id}) : {reason}.",
    "approval_required": "Validation humaine requise ({task_id}) — diff {diff_sha256}.",
    "worker_unavailable": "Worker indisponible : {worker_id} (dernière activité : {last_seen}).",
    "task_uncertain": "Résultat incertain ({task_id}) : réponse perdue ou bail expiré après envoi. Aucune relance automatique ; réconciliation humaine requise.",
    "daily_report": "Rapport quotidien : {verified_runs}/{total_runs} runs vérifiés, coût API : {cost}.",
}


def format_notification(event_type: str, **context: Any) -> str:
    template = FRENCH_TEMPLATES.get(event_type)
    if template is None:
        raise ValueError(f"unknown notification type: {event_type}")
    return template.format(**context)


@dataclass
class NotificationLog:
    """In-memory notification sink for tests and dry-runs (no network calls)."""

    messages: list[dict[str, Any]] = field(default_factory=list)

    def send(self, event_type: str, **context: Any) -> str:
        text = format_notification(event_type, **context)
        self.messages.append({"event_type": event_type, "text": text, "context": context})
        return text
