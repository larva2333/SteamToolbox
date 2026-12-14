# -*- mode: python ; coding: utf-8 -*-

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('assets', 'assets'), ('bin', 'bin')],
    hiddenimports=['ui.player_worker'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'PyQt5.QtNetwork',
        'PyQt5.QtQml',
        'PyQt5.QtQuick',
        'PyQt5.QtSql',
        'PyQt5.QtPrintSupport',
        'PyQt5.QtXml',
        'PyQt5.QtOpenGL',
        'PyQt5.QtMultimedia',
        'PyQt5.QtTest',
        'PyQt5.QtSvg',
        'PyQt5.QtBluetooth',
        'PyQt5.QtDBus',
        'PyQt5.QtSensors',
        'PyQt5.QtWebSockets',
        'PyQt5.QtPositioning',
        'PyQt5.QtLocation',
        'tkinter',
        'unittest',
        'pydoc',
    ],
    noarchive=False,
)

# 剔除未使用的 Qt5 动态库、多国语言翻译包及多余插件以大幅缩减单文件 EXE 体积
_DROP_BIN_SUBSTRS = (
    'qt5network',
    'qt5qml',
    'qt5quick',
    'qt5sql',
    'qt5svg',
    'qt5printsupport',
    'qt5xml',
    'qt5opengl',
    'qt5websockets',
    'qt5dbus',
    'opengl32sw',
    'd3dcompiler',
    'qgif.dll',
    'qicns.dll',
    'qsvg.dll',
    'qtga.dll',
    'qtiff.dll',
    'qwbmp.dll',
    'qwebp.dll',
    'qsvgicon.dll',
    'qwindowsvistastyle.dll',
)

def _keep_binary(entry):
    name = entry[0].lower().replace('\\', '/')
    return not any(sub in name for sub in _DROP_BIN_SUBSTRS)

def _keep_data(entry):
    name = entry[0].lower().replace('\\', '/')
    if 'pyqt5/qt5/translations/' in name or 'qt5/translations/' in name:
        return False
    return True

a.binaries = [b for b in a.binaries if _keep_binary(b)]
a.datas = [d for d in a.datas if _keep_data(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='SteamToolbox',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets\\app.ico'],
)
