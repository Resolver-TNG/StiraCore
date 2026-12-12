# ADR 0035: Layered Neural State dynamics

**Status:** Proposed (2026-12-12, #850). Evaluation only; no runtime setting or schema change.

## Context and evidence

[Linear saturation](../neural-saturation.md) is intentional. Can rapid recovery coexist
with similar single-event sensitivity? See the generated comparison
(development checkout; `PYTHONPATH=src python scripts/layered_dynamics_sim.py`).

After 240 hostile turns a minute apart, attachment pinned for 124 turns versus none.
At five-minute heartbeat intervals CRITICAL cleared in about 174 versus 4.8 hours,
NORMAL in 234 versus 105 hours. This includes a different starting stability (0.015
versus 0.195). Earlier release is not necessarily safer: first CRITICAL moved from
turn 63 to 103 and at five-minute **turn** spacing it disappeared entirely. At three-hour
spacing neither reached CRITICAL but layered stability ended lower (0.593 vs 0.697).
The slow tail can outlast linear recovery. Repeating a label can suppress meaningful
warnings; changing labels defeats that suppression. Numerical recovery does not measure
human perceptions of consistency or distinguish causes of similar states.

## Proposal if pursued

- Keep `linear` as default. An operator-only opt-in (candidate `neural_dynamics=layered`)
  would expose `clip(BASELINES + slow + fast, 0, 1)` for each dimension. Decay signed
  offsets lazily by `2 ** (-elapsed / half_life)` before events. Keep the matrix and
  attribution; soften near bounds, attenuate consecutive repeats, cap the event, split
  it and bound each layer as in the report. No propagation or external emotion model.
- Do **not** switch safety inputs on the strength of these results. The experiment feeds
  projected stability to the real breaker to measure the risk. First evaluate in shadow
  with linear safety state authoritative. Keep WARNING (entry below 0.5, exit above 0.6),
  CRITICAL (below 0.3, above 0.45 plus protected turns), BC history and cooldown rules
  independent of the vigilance latch. Heartbeats cannot serve turns. A mode change is
  never approval or permission to clear a restriction. Require separate safety review
  and reachability tests before any gate could consume the projection.
- Version both persisted Neural State (currently schema 2, distinct from `version`)
  and checkpoint payloads. Preserve the linear state, BC window, breaker latches and
  cooldown. Atomically save the two offset vectors, decay timestamp, last stimulus enum,
  time, repeat count, mode bit and dynamics revision; validate ranges and restore in place.
  Back up first. Old states have no unique decomposition: seed the shadow fast offset
  from the deviation and put the remainder in slow only if representable. Some extremes
  exceed combined caps; refuse migration rather than silently lift a gate. Reject unknown
  revisions or inconsistent state; rollback requires a compatible backup and operator
  review, not dropping fields. Test restart equivalence before deployment.

## Not decided

Adoption, setting name, half-lives, shares, bounds, repeat semantics, mode thresholds,
legacy initialization and the eventual safety signal remain open. Compare held-out
histories, repeated severe events and human judgements before deciding. Keeping linear
alone avoids extra persistence and remains the recommendation for production.
