"""
Compatibility import for the legacy checklist exporter.

The project plan reserves Stage 6 for assessment semantic modeling. Existing
callers may still import QuestionnaireBuilder from this module during the
transition, but new code should use legacy.atomic_checklist_exporter.
"""

from legacy.atomic_checklist_exporter import AtomicChecklistExporter


QuestionnaireBuilder = AtomicChecklistExporter

__all__ = ["AtomicChecklistExporter", "QuestionnaireBuilder"]
