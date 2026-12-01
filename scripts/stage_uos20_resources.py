"""Shared explicit Tauri resource copying for Linux compatibility packages."""
from pathlib import Path
import shutil


def copy_resources(source, destination, resources):
    for name in resources:
        relative = Path(name)
        if relative.is_absolute() or '..' in relative.parts or '*' in name:
            raise ValueError(f'Unsupported resource path: {name}')
        origin, target = source / relative, destination / relative
        if origin.is_dir():
            shutil.copytree(origin, target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, target)
