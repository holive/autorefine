"""Console entry points for the numbered Phase 1 scripts."""
from importlib import import_module


def label():
    return import_module('.3_label', __name__).main()


def validate():
    return import_module('.4_validate_judge', __name__).main()
