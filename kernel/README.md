# kbcore (C++20)
Pure computation library: no network, no DB, no files. Python calls it through pybind11.
Contents: baselines (momentum, streak, points), lineup optimizer, exact trade search. Later: features, model
inference, Monte Carlo.

The Python versions in `src/kb/` stay as the reference; `tests/test_kernel_parity.py` checks that both give the
same results (ties included). `KB_KERNEL=python` switches back to Python.
