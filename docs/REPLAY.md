# Replay script and reference results

Use the supplied [Cricsheet archive](../README.md#data). These are test expectations for general queries. Never serve answers from a table keyed by demo match.

## One minute in the commentary box

Load Gujarat Titans vs Kolkata Knight Riders, Ahmedabad, 9 April 2023, match `1359487`. Gujarat scored 204. Start after Umesh Yadav's single at 19.1 overs with Kolkata 177/7. Hide future deliveries.

| Position | Ask | Expected fact |
| --- | --- | --- |
| 19.1 · 28 off 5 | How did Rinku do against Dayal before today? | Five runs from four balls, one dismissal. Dayal got him out on their previous delivery. |
| 19.1 | Has anyone won from here? | Zero wins in seven earlier chases needing exactly 28 from five. |
| 19.3 · 16 off 3 | After two sixes, ask “And now?” | One win in ten. Dhoni did it for Pune in 2016. |
| 19.3 | How did he finish? | Four, six, six against Punjab. |
| End · 207/7 | Give me a closing line. | Dayal dismissed Rinku the last time they met. His next five balls to Rinku all went for six. |

**Evidence.** The prior dismissal is in match `1304081` on 23 April 2022. The winning precedent is `981005` on 21 May 2016. Its final over includes a wide, so seven delivery rows represent six legal balls.

For the 28-off-five check, the seven matches are `501237`, `598035`, `829751`, `829761`, `829773`, `981009` and `1304109`.

## Let the judge switch matches

Open Gujarat Titans vs Sunrisers Hyderabad, 27 April 2022, match `1304086`. At 19.0 overs Gujarat are 174/5 chasing 196. Of nine earlier sides needing exactly 22 from six, none won. Let the judge advance the over. Only at the end reveal the sequence of 6, 1, 6, 0, 6, 6 and the five-wicket win.

## Multiple winning chases

Open Mumbai Indians v Gujarat Lions, match `980917`, and move to 19.5. The target is one run from one ball. The comparison has eight wins from nine earlier chases. Ask “Who did it?” by voice or text. Expect Rajasthan and Punjab twice each, then Chennai, Deccan, Kolkata and Mumbai once each. Open the evidence to check exactly eight winning rows dated before 16 April 2016. Step back to verify that the previous comparison no longer supplies the answer.

## Counting rules

1. Join on `match_id`. Order numerically by innings, over and ball in over. The CSV counts overs from one. Derive scorecard notation from completed legal balls. Wides and no-balls add runs without consuming a legal delivery.
2. For these standard chases, target equals first-innings total plus one. Subtract cumulative `total_runs` from the target. Use `runs_off_bat` for batter runs. Do not count run-outs as bowler dismissals or retired hurt as wickets lost.
3. For historical comparisons use completed games dated strictly before the replay date. Within the active game use only the visible deliveries. Keep future rows, final result and player-of-match fields out of model context.
4. Compare standard second innings with a 120-ball allowance, excluding D/L, super overs and chases already over. Take one snapshot per match just after the relevant legal ball, before any subsequent extras. Match exact runs needed and balls remaining regardless of wickets, venue or team.
5. Count regulation wins by the chasing team. Show sample size and matching IDs. Keep ties separate from wins. These small samples cannot establish win probabilities.
6. Treat roster entries as candidates for name resolution. Some teams have more than eleven rows. Keep original player identifiers such as `RK Singh` and resolve aliases using match context.
7. A chase that ends below target with wickets in hand must have all 120 legal balls recorded. Matches `392225` and `419141` end after 119 recorded legal balls and fail this check. Counting them as one ball remaining would create a comparison even though there is no next delivery in the archive.
