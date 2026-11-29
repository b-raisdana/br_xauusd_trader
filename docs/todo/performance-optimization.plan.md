# Performance optimization

## P1

- **[P1]** `SignalStageService.execute` rescans cumulative ticks and recomputes indicators on every snapshot. Measure runtime and peak memory at realistic snapshot frequency, then reuse invariant closed-candle projections and evaluate new events only once per stream. Coverage: recorded replay fixture and pullback deadline tests. Mutation safety: pending.

- **[P1]** Breakout selection in `candidates._direction_candidates` materializes every M15 close for every current zone and joins every eligible touch, although only the latest touch per visit matters. Measure peak memory on a broker day and characterize same-time quote ordering before attempting to reduce the join inputs. Mutation safety: pending.
