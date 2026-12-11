from PyInstaller.utils.hooks import collect_all, collect_submodules

ctk_data, ctk_bins, ctk_hidden = collect_all('customtkinter')
a = Analysis(['launcher.py'], pathex=[], binaries=ctk_bins,
             datas=ctk_data + [('flowforge/assets', 'flowforge/assets')],
             hiddenimports=ctk_hidden + collect_submodules('uvicorn') + ['flowforge.gui', 'flowforge.api'],
             hookspath=[], runtime_hooks=[], excludes=[], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='FlowForge', debug=False,
          strip=False, upx=False, console=True)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='FlowForge')
