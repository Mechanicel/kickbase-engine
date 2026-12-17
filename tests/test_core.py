import pytest

from kb import core


def test_kernel_version_if_built():
    if core._kbcore is None:
        pytest.skip("kernel not built in this environment")
    assert core.kernel_version() == "0.0.0"
