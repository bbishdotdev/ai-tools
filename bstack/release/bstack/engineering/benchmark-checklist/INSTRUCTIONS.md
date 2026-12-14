---
name: benchmark-checklist
description: Check a benchmark before reporting a speedup, regression or performance tradeoff. Use directly or when measuring a Perf issue or Hillclimb.
disable-model-invocation: true
metadata:
  author: Brenden Bishop
  attribution: ../../ATTRIBUTION.md
---

# Benchmark checklist

State the claim, workload and unit before measuring. Read the harness to see where the timer starts and stops. Record machine load and available capacity. Use evidence from the runs for each check.

For a rough estimate the user explicitly requested, check completed work and errors, label the single run and investigate anything surprising. A decision between options needs the full comparison.

1. **Count completed work.** Confirm the timed code awaits results, consumes lazy output and completes the expected reads or writes. Compare equal amounts of useful work. A skipped batch can look like a speedup.
2. **Count errors.** Record attempts, successes, rejections, timeouts and retries. Check actual output against the expected result. A fast rejection earns no throughput credit.
3. **Match conditions.** Use the same data, workload, concurrency and dependencies except for the intended change. Tune both sides for production, including build flags, batching, pools and warm or cold caches.
4. **Find the bottleneck.** Profile separately from the timed runs. Trace the limiting resource to the hot path. Check that the load generator can keep up.
5. **Check the arithmetic.** Compare throughput with CPU, disk and network limits. For serial work with everything else unchanged, removing a step can save at most its original cost. If the gain is larger, look for evidence of secondary effects such as reduced queueing or contention. Rule out skipped work.
6. **Repeat.** Alternate baseline and change for at least five runs each. Report each median and range. If the gap falls inside ordinary variation, report no measurable difference.
7. **Measure user impact.** Time the full path under realistic load. Give the isolated operation's share of that time before generalizing a microbenchmark.

For Perf issue, validate the baseline before planning a fix and repeat after the change. For Hillclimb, check the harness before freezing it. Have it emit work and error counts on every attempt. Reject gains that sacrifice correctness or skip work.

Lead with faster, slower, no measurable difference or inconclusive. Call the comparison inconclusive if completed work or correctness is uncertain, errors distort the result, conditions differ unfairly, either side is untuned or a claimed change lacks a demonstrated bottleneck. Name the missing evidence. Give units, run counts, spread and the bottleneck. Keep raw samples and settings with the evidence. Use one primary number in a PR and link the supporting results.
