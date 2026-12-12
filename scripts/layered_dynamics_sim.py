"""Offline #850 experiment. Run: PYTHONPATH=src python scripts/layered_dynamics_sim.py"""

from dataclasses import dataclass
from itertools import cycle, islice

from stiracore.core.neural_state import BASELINES, DIMS, EMOTION_MATRIX, NeuralState

if __package__:
    from . import saturation_report as ref
else:
    import saturation_report as ref

OUTPUT = ref.DEFAULT_OUTPUT.with_name("neural-layered-dynamics-2026-12-12.md")
FAST = 3 * ref.HOUR
SLOW = 14 * 24 * ref.HOUR
SHARE = {"trust": 0.30, "attachment": 0.30, "curiosity": 0.05}
ZERO = (0.0,) * len(DIMS)


@dataclass(frozen=True)
class Layers:
    time: float
    fast: tuple[float, ...] = ZERO
    slow: tuple[float, ...] = ZERO
    last_kind: str | None = None
    last_time: float = 0.0
    repeats: int = 0
    vigilant: bool = False

    def values(self):
        return {
            dim: min(1.0, max(0.0, BASELINES[dim] + s + f))
            for dim, s, f in zip(DIMS, self.slow, self.fast)
        }


def _limit(x, bound):
    return max(-bound, min(bound, x))


def step(state: Layers, now: float, event: ref.Verdict = None) -> Layers:
    """Advance to injected seconds, then optionally apply one classified stimulus."""
    dt = now - state.time
    if dt < 0:
        raise ValueError("simulation requires monotonic time")
    fast = [x * 2 ** (-dt / FAST) for x in state.fast]
    slow = [x * 2 ** (-dt / SLOW) for x in state.slow]
    kind, last, repeats = state.last_kind, state.last_time, state.repeats
    if event is not None:
        label, intensity = event
        repeats = repeats + 1 if label == kind and now - last <= 600 else 0
        kind, last = label, now
        for i, dim in enumerate(DIMS):
            x = BASELINES[dim] + slow[i] + fast[i]
            delta = EMOTION_MATRIX[label][i] * intensity
            room = max(0.0, 1 - x if delta > 0 else x)
            delta = _limit(delta * min(1, room / 0.3) * 0.6**repeats, 0.15)
            share = SHARE.get(dim, 0.15)
            fast[i] = _limit(fast[i] + (1 - share) * delta, 0.4)
            slow[i] = _limit(slow[i] + share * delta, 0.2)
    i = DIMS.index("vigilance")
    v = BASELINES["vigilance"] + slow[i] + fast[i]
    vigilant = v > 0.5 if state.vigilant else v >= 0.7
    return Layers(now, tuple(fast), tuple(slow), kind, last, repeats, vigilant)


class _Projection(NeuralState):
    """Simulation-only adapter: keep real BC sampling, breaker and heartbeat."""

    def __init__(self, now):
        super().__init__(last_decay_check=now, last_stimulus_time=now)
        self.layers = Layers(now)

    def _advance(self, now, event=None):
        self.layers = step(self.layers, now, event)
        changes = {}
        for dim, value in self.layers.values().items():
            delta = value - getattr(self, dim)
            if abs(delta) > 1e-6:
                changes[dim] = delta
            setattr(self, dim, value)
        return changes

    def apply_decay(self, *, now_fn, min_interval_sec):
        now = now_fn()
        if now - self.last_decay_check < min_interval_sec:
            return {}
        self.last_decay_check = now
        return self._advance(now)

    def apply_stimulus(self, stimulus, intensity=1.0, *, now_fn):
        self.last_stimulus_time = now_fn()
        return self._advance(self.last_stimulus_time, (stimulus, intensity))


def conversation(events, turns, minutes, layered):
    run = ref._new_run()
    if layered:
        run.engine.state = _Projection(run.clock[0])
    samples = []
    for event in islice(cycle(events), turns):
        ref._turn(run, event, minutes * 60)
        samples.append(run.engine.state.snapshot())
    return run, samples


def _saturated():
    return conversation(ref.HOSTILE, 240, 1, True)[0]


def _table(header, rows):
    return ["", f"| {header} |", "|" + " --- |" * (header.count("|") + 1), *rows, ""]


def render_report():
    rows = []
    for name, events, turns in (
        ("hostile", ref.HOSTILE, 120),
        ("hostile", ref.HOSTILE, 240),
        ("mixed", ref.MIXED, 444),
    ):
        for gap in (1, 5, 30, 60, 180):
            for model in ("linear", "layers"):
                run, samples = conversation(events, turns, gap, model == "layers")
                low = min(s["stability"] for s in samples)
                high = max(s["vigilance"] for s in samples)
                peak = max(s["attachment"] for s in samples)
                rows.append(
                    f"| {name} {turns} | {gap} | {model} | {run.engine.state.stability:.3f} | "
                    f"{low:.3f} | {high:.3f} | {peak:.3f} | {run.attachment_pinned_turns} | "
                    f"{run.first_critical or '—'} | {run.critical_turns} |"
                )
    positive = [row.replace("| ", "| linear | ", 1) for row in ref._positive_recovery_rows()]
    for gap in (1, 30):
        run = _saturated()
        start = run.engine.state.stability
        exit_turn = released = normal = None
        for n, event in enumerate(islice(cycle(ref.POSITIVE), 2000), 1):
            level = ref._turn(run, event, gap * 60)
            if level != ref.BreakLevel.CRITICAL:
                exit_turn = exit_turn or n
            if level in (ref.BreakLevel.NORMAL, ref.BreakLevel.COHERENCE):
                released = released or n
            if level == ref.BreakLevel.NORMAL:
                normal = n
                break
        positive.append(
            f"| layers | {gap} min | {start:.3f} | {exit_turn} | {released} | {normal} | "
            f"{run.engine.state.stability:.3f} |"
        )
    idle = []
    for label, floor, ceil in ref.PACINGS:
        for model in ("linear", "layers"):
            run = _saturated() if model == "layers" else ref._conversation(ref.HOSTILE, 240, 60)
            result = ref._idle_with_heartbeat(run, floor, ceil)
            curve = " | ".join(f"{result['at'][h]:.3f}" for h in ref.CHECKPOINTS_H)
            first = result["first"]
            idle.append(
                f"| {label.split(' (')[0]} | {model} | {curve} | "
                f"{ref._fmt_hours(first['warning'])} | {ref._fmt_hours(first['normal'])} |"
            )
    lines = [
        "# Layered Neural State (#850, 2026-12-12)",
        "",
        "Generated by `scripts/layered_dynamics_sim.py` using the cyclic verdicts, injected clock,",
        "real engine and heartbeat of [#165](neural-saturation-2026-10-16.md). No classifier run.",
        "Both use BASELINES and EMOTION_MATRIX × original intensity. Isolated stability steps",
        "at baseline match; negative vigilance already softens at baseline (room 0.1).",
        "Layers: signed fast/slow offsets (3 h/14 d half-lives, limits ±0.4/0.2), no rounding.",
        "Slow share 15% (trust/attachment 30%, curiosity 5%). Multiply by min(1, room/0.3)",
        "and 0.6 per consecutive repeat (adjacent events ≤10 min apart; abstentions ignored),",
        "then cap at ±0.15 before splitting. Memo examples and interior half-lives, no tuning.",
        "Vigilance mode (enter ≥0.7, exit ≤0.5) does not control the breaker.",
        "",
        "## Interpretation",
        "",
        "Layers avoid attachment pinning (turns at exactly 1) and shorten idle release, but",
        "start recovery less depleted: this is not a decay-only comparison. At five-minute gaps",
        "hostile runs lose CRITICAL entirely. At three-hour gaps neither model enters CRITICAL,",
        "yet layers end farther below baseline stability and peak higher in vigilance.",
        "Fewer protected turns may be worse; these verdicts cannot establish naturalness.",
        "",
        "## Post-turn extremes and CRITICAL counts (gap in minutes; — = never)",
        *_table(
            "input N | gap | model | final stability | min stability | max vigilance | "
            "max attachment | pinned | first C | turns C",
            rows,
        ),
        "## Positive recovery after hostile 240 at 1 min (first qualifying turn, limit 2000)",
        *_table(
            "model | gap | start | not CRITICAL | NORMAL or COHERENCE | NORMAL | final stability",
            positive,
        ),
        "## Same prefix, idle: stability at first tick at/after hour; first release ticks (400 h)",
        *_table("pacing | model | +6 | +24 | +72 | +168 | +240 | not CRITICAL | NORMAL", idle),
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    OUTPUT.write_text(render_report(), encoding="utf-8")
