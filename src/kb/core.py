"""Access to the C++ kernel (kb._kbcore). Raises a clear error if it was not built."""

from __future__ import annotations

try:
    from kb import _kbcore
except ImportError:  # kernel not built (e.g. local dev with PYTHONPATH=src)
    _kbcore = None


def kernel_version() -> str:
    if _kbcore is None:
        raise RuntimeError("C++ kernel not built; install the package (uv pip install .)")
    return _kbcore.version()
