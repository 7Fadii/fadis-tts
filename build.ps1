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
