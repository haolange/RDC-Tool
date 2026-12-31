"""One shader replacement experiment: whatever it changes in the replay session is undone and verified."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from gpu_tool.sdk.errors import ExperimentNotRestored, OperationError, OperationValidationError
from gpu_tool.sdk.interrupts import interrupts_deferred

if TYPE_CHECKING:
    from gpu_tool.sdk.client import GpuTool, Result


class Experiment:
    """``with gpu.experiment(session_id) as exp:`` replace shaders, measure, and get the session back.

    With a ``measure`` function the session is measured before the first change,
    at every ``measure()`` call, and once more after everything is undone;
    ``comparisons`` then judges each change against both ends.
    """

    def __init__(self, gpu: "GpuTool", session_id: str, measure: Optional[Callable[[], "Result"]] = None) -> None:
        self.session_id = session_id
        self.comparisons: List["Result"] = []
        self._gpu = gpu
        self._measure = measure
        self._baseline: Optional["Result"] = None
        self._candidates: List["Result"] = []
        self._event_id = 0
        self._replacements: List[str] = []
        self._open = False

    def __enter__(self) -> "Experiment":
        present = self._replacement_ids()
        if present:
            raise OperationValidationError(
                "shader.list_replacements", "experiment_replacements_present", "validation",
                f"session {self.session_id} already has shader replacements; revert them before an experiment",
                {"session_id": self.session_id, "replacement_ids": present})
        # Read after the listing, which selects an event when the session has none yet.
        self._event_id = self._active_event()
        if self._measure is not None:
            self._baseline = self._measure()
        self._open = True
        return self

    def __exit__(self, kind: object, error: BaseException | None, traceback: object) -> None:
        try:
            self.restore()
        except ExperimentNotRestored as failure:
            if error is None:
                raise
            raise failure from error
        finally:
            self._open = False
        if error is None and self._measure is not None and self._candidates:
            restored = self._measure()
            self.comparisons = [self._gpu.call("metric.compare", baseline=self._baseline, candidate=candidate, restored=restored)
                                for candidate in self._candidates]

    def replace(self, /, **arguments: Any) -> "Result":
        """``shader.edit_and_replace`` in this session; takes its other arguments."""
        if not self._open:
            raise RuntimeError("replace() is only valid inside the experiment's `with` block")
        arguments.setdefault("replacement_id", f"exp_{uuid.uuid4().hex[:12]}")
        # Recorded before sending: an interrupted request may still have replaced the shader.
        self._replacements.append(arguments["replacement_id"])
        return self._gpu.call("shader.edit_and_replace", session_id=self.session_id, **arguments)

    def measure(self) -> "Result":
        """Measure the session as it is now; compared with the original once the ``with`` block ends."""
        if self._measure is None or not self._open:
            raise RuntimeError("measure() needs an open experiment that was given a `measure` function")
        self._candidates.append(self._measure())
        return self._candidates[-1]

    def restore(self) -> None:
        """Revert this experiment's replacements and return to the original event, then verify both.

        Raises ``ExperimentNotRestored`` if that cannot be proven. Safe to call
        again, and also done when the ``with`` block ends.
        """
        if not self._open:
            return
        errors: List[str] = []
        remaining: List[str] | None = None
        event_id: int | None = None
        with interrupts_deferred():
            for replacement_id in self._replacements:
                try:
                    self._gpu.call("shader.revert_replacement", session_id=self.session_id,
                                   replacement_id=replacement_id)
                except OperationError as exc:
                    if exc.code != "replacement_not_found":  # never applied, or already reverted
                        errors.append(str(exc))
                except Exception as exc:  # noqa: BLE001
                    errors.append(str(exc))
            try:
                if self._event_id:
                    self._gpu.call("event.set_active", session_id=self.session_id, event_id=self._event_id)
                remaining = self._replacement_ids()
                event_id = self._active_event()
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))
            if remaining != [] or event_id != self._event_id:
                details: Dict[str, Any] = {
                    "original_event_id": self._event_id, "active_event_id": event_id,
                    "remaining_replacement_ids": remaining, "errors": errors,
                }
                raise ExperimentNotRestored(self.session_id, details)
        self._replacements.clear()

    def _replacement_ids(self) -> List[str]:
        listed = self._gpu.call("shader.list_replacements", session_id=self.session_id)
        return [str(item["replacement_id"]) for item in listed["replacements"]]

    def _active_event(self) -> int:
        return int(self._gpu.call("event.get_active", session_id=self.session_id)["active_event_id"])
