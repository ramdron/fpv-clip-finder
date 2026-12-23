# Build: python -m PyInstaller --clean clip-finder.spec
# PIL._avif is left out because the program does not open AVIF: it brings libaom and dav1d.
# If a version changes here, update THIRD_PARTY_NOTICES.txt.
a = Analysis(
    ["clip_finder.py"],
    datas=[("LICENSE", "."), ("THIRD_PARTY_NOTICES.txt", ".")],
    excludes=["pillow_heif", "tkinter", "PIL._avif", "PIL._imagingtk", "PIL.ImageTk"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="clip-finder", console=True, upx=False)
