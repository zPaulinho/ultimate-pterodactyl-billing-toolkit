"""Guided step runner implementing explain -> validate -> confirm -> execute -> verify -> rollback."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Protocol

from core.exceptions import HostingDeployerError
from core.logger import AuditLogger


@dataclass(frozen=True)
class InstallerStep:
    """Single atomic deployment step with pre-validation, execution, and rollback."""

    step_id: str
    title: str
    what_will_happen: str
    why_necessary: str
    config_summary: dict[str, str]
    execute: Callable[[], None]
    validate: Callable[[], bool] | None = None
    rollback: Callable[[], None] | None = None
    destructive: bool = False


class StepPresenter(Protocol):
    """UI adapter contract decoupling workflow orchestration from Rich/CLI."""

    def show_step_intro(self, step: InstallerStep) -> None: ...
    def confirm_step(self, step: InstallerStep) -> bool: ...
    def show_step_success(self, step: InstallerStep) -> None: ...
    def show_step_error(self, step: InstallerStep, error: str) -> None: ...


@dataclass
class PhaseExecutionReport:
    """Summary of executed and rolled-back steps."""

    completed_steps: list[str] = field(default_factory=list)
    failed_step: str | None = None
    rolled_back_steps: list[str] = field(default_factory=list)
    cancelled: bool = False


class InstallerEngine:
    """Executes ordered InstallerStep pipelines with confirmation and rollback."""

    def __init__(
        self,
        *,
        presenter: StepPresenter,
        audit_logger: AuditLogger,
        target_label: str,
        dry_run: bool = False,
        require_confirmation: bool = True,
    ) -> None:
        self.presenter = presenter
        self.audit = audit_logger
        self.target_label = target_label
        self.dry_run = dry_run
        self.require_confirmation = require_confirmation

    def run_steps(self, steps: list[InstallerStep]) -> PhaseExecutionReport:
        """Run steps sequentially; roll back completed steps in reverse on failure."""
        report = PhaseExecutionReport()
        executed_stack: list[InstallerStep] = []

        for step in steps:
            self.presenter.show_step_intro(step)
            if self.require_confirmation and not self.presenter.confirm_step(step):
                report.cancelled = True
                self.audit.record(
                    action=f"step:{step.step_id}",
                    target=self.target_label,
                    outcome="cancelled",
                    dry_run=self.dry_run,
                )
                return report

            try:
                step.execute()
                if step.validate is not None and not step.validate():
                    raise HostingDeployerError(
                        f"Post-step validation failed for '{step.title}'."
                    )
                executed_stack.append(step)
                report.completed_steps.append(step.step_id)
                self.presenter.show_step_success(step)
                self.audit.record(
                    action=f"step:{step.step_id}",
                    target=self.target_label,
                    outcome="success",
                    dry_run=self.dry_run,
                )
            except Exception as exc:
                report.failed_step = step.step_id
                self.presenter.show_step_error(step, str(exc))
                self.audit.record(
                    action=f"step:{step.step_id}",
                    target=self.target_label,
                    outcome="failed",
                    dry_run=self.dry_run,
                    details={"error": str(exc)},
                )
                for done_step in reversed(executed_stack):
                    if done_step.rollback is not None:
                        try:
                            done_step.rollback()
                            report.rolled_back_steps.append(done_step.step_id)
                        except Exception:
                            pass
                break

        return report
