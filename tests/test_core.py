from kb import core


def test_kernel_version():
    assert core.kernel_version() == "0.0.0"
