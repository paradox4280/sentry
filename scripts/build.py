"""Build the executable with PyInstaller.

Arguments replace the default --onefile --windowed.
"""

import os
import sys
from importlib.metadata import version
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TYPE = ['--onefile', '--windowed']


def pyinstaller_args(build_type: list[str], app_version: str) -> list[str]:
    assets = ROOT / 'assets'
    return [
        '--clean',
        '--noupx',
        *(build_type or DEFAULT_TYPE),
        f'--icon={assets / "icon.ico"}',
        f'--name=Sentry-{app_version}',
        f'--add-data={assets / "icon.png"}{os.pathsep}./assets/',
        f'--add-data={ROOT / "app" / "web"}{os.pathsep}./app/web/',
        # The built app reads its version from this metadata.
        '--copy-metadata=sentry',
        f'--distpath={ROOT / "dist"}',
        f'--workpath={ROOT / "build"}',
        f'--specpath={ROOT}',
        str(ROOT / 'app' / 'main.py'),
    ]


def main() -> None:
    PyInstaller.__main__.run(pyinstaller_args(sys.argv[1:], version('sentry')))


if __name__ == '__main__':
    main()
