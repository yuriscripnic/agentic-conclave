import pytest

from domain.character.vitals import HitPoints
from domain.common.errors import ValidationError


def test_hit_points_validate_construction() -> None:
    with pytest.raises(ValidationError):
        HitPoints(current=-1, maximum=10)
    with pytest.raises(ValidationError):
        HitPoints(current=11, maximum=10)
    with pytest.raises(ValidationError):
        HitPoints(current=5, maximum=0)


def test_damage_clamps_at_zero() -> None:
    hp = HitPoints(current=3, maximum=10)
    reduced = hp.apply_damage(5)
    assert reduced.current == 0
    assert reduced.maximum == 10
    assert reduced.is_defeated is True


def test_damage_rejects_negative_amount() -> None:
    with pytest.raises(ValidationError):
        HitPoints(current=5, maximum=10).apply_damage(-1)


def test_healing_clamps_at_maximum_and_zero_hp_is_not_defeated_after_heal() -> None:
    hp = HitPoints(current=0, maximum=10)
    healed = hp.apply_healing(99)
    assert healed.current == 10
    assert healed.is_defeated is False


def test_damage_returns_new_immutable_value() -> None:
    hp = HitPoints(current=10, maximum=10)
    reduced = hp.apply_damage(4)
    assert hp.current == 10
    assert reduced.current == 6
    assert reduced.is_defeated is False


def test_temporary_hp_validates_non_negative() -> None:
    with pytest.raises(ValidationError):
        HitPoints(current=5, maximum=10, temporary=-1)


def test_temporary_hp_absorbs_damage_before_current_hp() -> None:
    hp = HitPoints(current=10, maximum=10, temporary=4)
    hit = hp.apply_damage(3)
    assert hit.current == 10
    assert hit.temporary == 1
    assert hit.maximum == 10

    depleted = hit.apply_damage(3)
    assert depleted.current == 8
    assert depleted.temporary == 0
    assert depleted.is_defeated is False

    overflow = hp.apply_damage(9)
    assert overflow.current == 5
    assert overflow.temporary == 0


def test_temporary_hp_does_not_stack_keeps_larger() -> None:
    hp = HitPoints(current=10, maximum=10, temporary=5)
    assert hp.with_temporary_hp(3).temporary == 5
    assert hp.with_temporary_hp(5).temporary == 5
    assert hp.with_temporary_hp(8).temporary == 8
    # Temporary hp is independent of maximum and may exceed it.
    assert hp.with_temporary_hp(20).temporary == 20
    assert hp.with_temporary_hp(20).current == 10
    assert hp.with_temporary_hp(20).maximum == 10
    with pytest.raises(ValidationError):
        hp.with_temporary_hp(-1)


def test_increase_and_decrease_max_hp_clamp_current() -> None:
    hp = HitPoints(current=6, maximum=10, temporary=3)
    increased = hp.with_maximum_increase(4)
    assert increased.current == 10
    assert increased.maximum == 14
    assert increased.temporary == 3

    decreased = increased.with_maximum_decrease(6)
    assert decreased.maximum == 8
    assert decreased.current == 8
    assert decreased.temporary == 3

    floored = HitPoints(current=8, maximum=8).with_maximum_decrease(20)
    assert floored.maximum == 1
    assert floored.current == 1
    with pytest.raises(ValidationError):
        hp.with_maximum_increase(-1)
    with pytest.raises(ValidationError):
        hp.with_maximum_decrease(-1)


def test_healing_preserves_temporary_hp() -> None:
    hp = HitPoints(current=4, maximum=10, temporary=3)
    healed = hp.apply_healing(99)
    assert healed.current == 10
    assert healed.maximum == 10
    assert healed.temporary == 3
