# kbcore (C++20)
Pure computation library: no network, no DB, no files. Python calls it through pybind11.
Contents: baselines (momentum, streak, points), lineup optimizer, exact trade search. Later: features, model
inference, Monte Carlo.

The computations exist only here; Python calls them through `kb.core`. Tests: `docker compose run --rm --build test`.
