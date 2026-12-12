"""Offline dynamics experiment (#850)."""

import pytest

from stiracore.core.neural_state import BASELINES, EMOTION_MATRIX

sim = pytest.importorskip("scripts.layered_dynamics_sim")


def test_generated_report():
    if not sim.OUTPUT.parent.exists():
        pytest.skip("research excluded in release snapshot")
    report = sim.render_report()
    assert sim.OUTPUT.read_text(encoding="utf-8") == report


@pytest.mark.parametrize("kind", EMOTION_MATRIX)
def test_half_lives_and_single_step(kind):
    state = sim.step(sim.Layers(0), 0, (kind, 1.0))
    delta = state.values()["stability"] - BASELINES["stability"]
    assert delta == pytest.approx(EMOTION_MATRIX[kind][sim.DIMS.index("stability")])
    fast = sim.step(state, 3 * sim.FAST)
    slow = sim.step(state, sim.SLOW)
    assert fast.fast == pytest.approx([x / 8 for x in state.fast])
    assert slow.slow == pytest.approx([x / 2 for x in state.slow])


@pytest.mark.parametrize("events", [sim.ref.HOSTILE, sim.ref.MIXED, [("joy", 1), ("loss", 1)]])
def test_bounds_convergence_and_replay(events):
    def replay():
        state = sim.Layers(0)
        for i, event in enumerate(events * 50):
            state = sim.step(state, i * 60, event)
            assert all(abs(x) <= 0.4 for x in state.fast)
            assert all(abs(x) <= 0.2 for x in state.slow)
            assert all(0 <= x <= 1 for x in state.values().values())
        return state

    end = replay()
    assert end == replay()
    idle = sim.step(end, end.time + 60 * sim.SLOW)
    assert idle.values() == pytest.approx(BASELINES, abs=1e-12)


def test_refractory_cap_and_hysteresis():
    event = ("threat", 1.0)
    state = sim.step(sim.Layers(0), 0, event)
    assert sim.step(state, 0, event).fast == pytest.approx([x * 1.6 for x in state.fast])
    assert sim.step(state, 601, event).repeats == 0
    state = sim.Layers(0)
    for i in range(20):
        state = sim.step(state, i * 601, ("threat", 10))
        if i == 0:
            assert state.values()["vigilance"] == pytest.approx(0.25)
    assert state.vigilant
    assert sim.step(state, state.time + sim.FAST / 2).vigilant
    assert not sim.step(state, state.time + 2 * sim.FAST).vigilant
