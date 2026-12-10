"""Every module imports. A module no test touches can still be broken (a dry run found one): this catches it."""

from __future__ import annotations

import importlib
import pkgutil

import pytest

import anchorline

MODULES = sorted(m.name for m in pkgutil.walk_packages(anchorline.__path__, "anchorline."))


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name):
    importlib.import_module(name)
