"""Bundle two independently authored behavior+resource pairs, unchanged."""
from tests.behavior_probe import build as build_hinge
from tests.test_behavior_native import trail_fixture

IDS = ("behavior_probe:hinge", "trail_lab:finch")
VARIANTS = ("hinge", "finch")


def build(root):
    build_hinge(root / VARIANTS[0])
    trail_fixture(root / VARIANTS[1])
    return root
