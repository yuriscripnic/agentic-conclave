"""Hit points as an immutable value object with clamping semantics."""

from __future__ import annotations

from dataclasses import dataclass

from domain.common.errors import ValidationError


@dataclass(frozen=True)
class HitPoints:
    current: int
    maximum: int
    temporary: int = 0

    def __post_init__(self) -> None:
        if self.maximum < 1:
            raise ValidationError(f"maximum hp must be at least 1, got {self.maximum}")
        if not 0 <= self.current <= self.maximum:
            raise ValidationError(
                f"current hp must be between 0 and {self.maximum}, got {self.current}"
            )
        if self.temporary < 0:
            raise ValidationError(
                f"temporary hp must be non-negative, got {self.temporary}"
            )

    @property
    def is_defeated(self) -> bool:
        return self.current == 0

    def apply_damage(self, amount: int) -> HitPoints:
        if amount < 0:
            raise ValidationError("damage amount must be non-negative")
        # SRD: temporary hp are lost first, leftover carries to current hp.
        absorbed = min(self.temporary, amount)
        remaining = amount - absorbed
        return HitPoints(
            current=max(0, self.current - remaining),
            maximum=self.maximum,
            temporary=self.temporary - absorbed,
        )

    def apply_healing(self, amount: int) -> HitPoints:
        if amount < 0:
            raise ValidationError("healing amount must be non-negative")
        return HitPoints(
            current=min(self.maximum, self.current + amount),
            maximum=self.maximum,
            temporary=self.temporary,
        )

    def with_temporary_hp(self, amount: int) -> HitPoints:
        """Grant temporary hp without stacking (keeps the larger pool)."""
        if amount < 0:
            raise ValidationError(
                f"temporary hp amount must be non-negative, got {amount}"
            )
        return HitPoints(
            current=self.current,
            maximum=self.maximum,
            temporary=max(self.temporary, amount),
        )

    def with_maximum_increase(self, amount: int) -> HitPoints:
        """Raise maximum and current hp by ``amount``; temporary is unchanged."""
        if amount < 0:
            raise ValidationError(
                f"maximum hp increase must be non-negative, got {amount}"
            )
        return HitPoints(
            current=self.current + amount,
            maximum=self.maximum + amount,
            temporary=self.temporary,
        )

    def with_maximum_decrease(self, amount: int) -> HitPoints:
        """Lower maximum hp (floor 1) and clamp current; temporary unchanged."""
        if amount < 0:
            raise ValidationError(
                f"maximum hp decrease must be non-negative, got {amount}"
            )
        maximum = max(1, self.maximum - amount)
        return HitPoints(
            current=min(self.current, maximum),
            maximum=maximum,
            temporary=self.temporary,
        )
