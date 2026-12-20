"""Access to the C++ kernel (`_kbcore`).

The computations run in C++ wherever the module is built (Docker image, CI). The Python versions
stay as the reference: they are used where there is no compiler (local development) and the parity
tests compare both. `KB_KERNEL=python` forces the Python version.
"""

from __future__ import annotations

import os

try:
    import _kbcore
except ImportError:  # kernel not built
    _kbcore = None


def kernel():
    """The kernel module, or None if the Python implementation is to be used."""
    return None if os.environ.get("KB_KERNEL") == "python" else _kbcore


def kernel_version() -> str:
    if _kbcore is None:
        raise RuntimeError("C++ kernel not built; install the package (uv pip install .)")
    return _kbcore.version()
