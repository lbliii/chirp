"""Collect Chirp for a frozen app.

PyInstaller imports this hook when the app imports ``chirp``. The module list
comes from the installed package, not from a handwritten list of internals.
"""

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

datas = copy_metadata("bengal-chirp") + collect_data_files("chirp")
hiddenimports = collect_submodules("chirp", on_error="ignore")
