# Builds "dist\Fadi's TTS\" (a folder with Fadi's TTS.exe and its _internal files).
# A folder build with no UPX and a version resource trips far fewer antivirus heuristics than a one-file exe.
Set-Location $PSScriptRoot
py -m PyInstaller --noconfirm --clean --onedir --windowed --noupx `
  --name "Fadi's TTS" --icon icon.ico --add-data "icon.ico;." --version-file version_info.txt `
  --exclude-module PIL --exclude-module matplotlib --exclude-module scipy --exclude-module pandas `
  --exclude-module IPython --exclude-module pydoc --exclude-module unittest --exclude-module test `
  --hidden-import win32com.client --hidden-import pythoncom `
  --collect-all soundfile --collect-all edge_tts --collect-data certifi `
  type_to_voice.py

# Drop pip's install bookkeeping (WHEEL, RECORD, ...) from the bundled package metadata. The app never
# reads it, and its presence makes scanners mistake the whole download for a tampered Python package.
Get-ChildItem "dist\Fadi's TTS\_internal" -Directory -Filter *.dist-info | ForEach-Object {
  Get-ChildItem $_.FullName -File | Where-Object { $_.Name -in 'WHEEL','RECORD','INSTALLER','REQUESTED','DELVEWHEEL' } |
    Remove-Item -Force
}
