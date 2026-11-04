"""A task's output directory belongs to that task, never to another worker."""
from contextvars import ContextVar
from pathlib import Path

TASK_ROOT = ContextVar('motion_task_root', default=None)


def output_root(paths=None):
    root = TASK_ROOT.get()
    if root is not None:
        return Path(root)
    if paths is None:
        import folder_paths as paths
    return Path(paths.get_output_directory()) / 'sam3d_funscript'
