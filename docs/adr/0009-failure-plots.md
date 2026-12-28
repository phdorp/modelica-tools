# 9. Save a plot when a time-series comparison fails

## Status

accepted 2026-12-28

## Context

A failed signal, reference or repeat-run comparison in `mtools.testing` reports numbers only. Seeing where the signal leaves its tolerance band needs a second run and a hand-written script. The [reference model comparison spec](../specs/2026-10-30-reference-model-comparison-spec.md) left diff plots out of scope; issue #114 asks for them. A plot must never change whether an assertion passes, and projects that only use mtools must not have their pytest sessions affected.

## Decision

We will save one PNG for each failed time-series comparison and end the assertion message with `plot: <path>`, or with `no plot: <reason>` if saving fails. This reverses the spec's diff plot exclusion; comparison reports stay out of scope.

- Plots are on by default, so the first failing run already has the picture. They are made only on failure and never change the result. `MTOOLS_NO_PLOTS` switches them off.
- They go to `MTOOLS_PLOT_DIR` if set, otherwise to `mtools-plots/` in the working directory at the first import of mtools, normally the one pytest starts in. Outside a running test they need `MTOOLS_PLOT_DIR`.
- mtools adds no pytest plugin, so installing it changes nothing in other projects' test sessions. #114 asked for one and for plots below pytest's base temporary directory.
- In the plot directory, each test file gets a directory named after it, and each plot is `<test>-<signal>.png`. Outside a test it is `<signal>.png` in the top directory.
- The `testing` extra includes Matplotlib.
- Signals over 10,000 samples are drawn from selected real samples, which keep the extremes, gaps and the first violation.

## Consequences

- A failure can be inspected from its plot, also from CI if `MTOOLS_PLOT_DIR` is uploaded.
- Plots are written into the project, which needs a `.gitignore` entry for `mtools-plots/`.
- Nothing removes old plots. Later runs add numbered files.
- The `testing` extra is larger.
- A plot of a long signal does not show every sample. Very short finite runs may be missing, and the shape can distort if time goes backwards. Drawing every sample of a noisy signal took over 100 s at 500,000 samples and failed at 1,000,000; the reduced plot takes about 2 s at 1,000,000.

## Links

none
