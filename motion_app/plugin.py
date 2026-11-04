"""Load the CPU library without importing ComfyUI's custom-node entry point."""
import importlib
from pathlib import Path
import sys
import types

NAME = '_motion_workspace_plugin'
if NAME not in sys.modules:
    package = types.ModuleType(NAME)
    package.__path__ = [str(Path(__file__).resolve().parent.parent)]
    sys.modules[NAME] = package


def module(name):
    return importlib.import_module(NAME + '.' + name)
