# Standalone desktop app with a headless CLI using the same bundled libraries.
import os
import tomllib
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]
VERSION = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['version']
IDENTITY = os.environ.get('ONIGIRI_SIGN_IDENTITY')
DATA = collect_data_files('onigiri')
EXCLUDES = ['pytest', '_pytest', 'pytest_cov', 'coverage', 'tkinter',
            'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'gi',
            'webview.platforms.gtk', 'webview.platforms.qt',
            'webview.platforms.winforms', 'webview.platforms.android']
HIDDEN = ['uvicorn.loops.asyncio', 'uvicorn.protocols.http.h11_impl',
          'uvicorn.lifespan.on', 'anyio._backends._asyncio']

desktop = Analysis([str(ROOT / 'packaging/macos/launcher.py')],
    pathex=[str(ROOT / 'src')], datas=DATA,
    hiddenimports=collect_submodules('onigiri') + HIDDEN + ['webview.platforms.cocoa'],
    excludes=EXCLUDES)
cli = Analysis([str(ROOT / 'packaging/macos/oni.py')],
    pathex=[str(ROOT / 'src')], datas=DATA,
    hiddenimports=HIDDEN,
    excludes=EXCLUDES + ['onigiri.desktop', 'webview'])
app_exe = EXE(PYZ(desktop.pure), desktop.scripts, [], exclude_binaries=True,
    name='Onigiri', console=False, target_arch='arm64', codesign_identity=IDENTITY)
cli_exe = EXE(PYZ(cli.pure), cli.scripts, [], exclude_binaries=True,
    name='oni', console=True, target_arch='arm64', codesign_identity=IDENTITY)
collection = COLLECT(app_exe, cli_exe, desktop.binaries, desktop.datas,
    cli.binaries, cli.datas, name='Onigiri')
app = BUNDLE(collection, name='Onigiri.app', icon=str(ROOT / 'build/Onigiri.icns'),
    bundle_identifier='io.onigiri.desktop',
    info_plist={
        'CFBundleName': 'Onigiri', 'CFBundleDisplayName': 'Onigiri',
        'CFBundleShortVersionString': VERSION, 'CFBundleVersion': VERSION,
        'LSMinimumSystemVersion': '13.0', 'NSHighResolutionCapable': True,
        'NSPrincipalClass': 'NSApplication',
        'NSAppTransportSecurity': {'NSAllowsLocalNetworking': True},
    })
