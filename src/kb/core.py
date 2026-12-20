"""The C++ kernel (`_kbcore`): all computations (baselines, lineup, trade search) live there.

It is built by the Docker image and in CI. Without it (e.g. a Windows machine without a compiler)
the rest of the code still imports; calling a computation raises. Run the tests with
`docker compose run --rm test`.
"""

from __future__ import annotations

try:
    import _kbcore
except ImportError:  # not built on this machine
    _kbcore = None


def kernel():
    if _kbcore is None:
        raise RuntimeError(
            "C++ kernel not built; use `docker compose run --rm test` or the Docker image"
        )
    return _kbcore


def kernel_version() -> str:
    return kernel().version()
