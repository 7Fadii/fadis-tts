<p align="center"><img src="icon.png" width="140" alt="Fadi's TTS icon"></p>

<h1 align="center">Fadi's TTS</h1>

<p align="center"><b>Talk in voice chat without a mic.</b><br>
Type a message, press Enter, and everyone in your Discord call or game lobby hears it in a natural voice.</p>

<p align="center">
  <a href="https://fadis-tts.netlify.app">Website</a> ·
  <a href="../../releases/latest">Download</a> ·
  <a href="https://www.virustotal.com/gui/file/5017396dab8ca569e39d7437cf3d4a6afc81e362240454d3b95eeab597a445c5">VirusTotal scan</a>
</p>

---

## What it does

- **Speaks what you type into any voice chat.** Discord, in-game voice, anything that lets you pick a microphone.
- **Natural voices.** 12 male neural voices (US, UK, Australian, Irish…), plus the offline Windows voices as a backup.
- **Meme voices.** Chipmunk, Demon, Robot, Squeaky Cartoon, Walkie-Talkie, Slowed + Reverb and more.
- **Fast.** Speech starts in well under a second.
- **Hear yourself.** Optionally plays on your headphones too, so you know what was said.
- **No bot, no server admin.** It runs on your PC, so it works in any server or game.
- Short texting words like `idk` or `brb` are read out in full.

## Download

Get **Fadis-TTS.zip** from the [latest release](../../releases/latest), unzip it and run **Fadi's TTS.exe**.

Windows may say *"Windows protected your PC"* because the app isn't signed with a paid certificate. Click **More info → Run anyway**. You can check the file yourself on [VirusTotal](https://www.virustotal.com/gui/file/5017396dab8ca569e39d7437cf3d4a6afc81e362240454d3b95eeab597a445c5), or build it from this code (below).

## Setup (one time)

1. Install the free **[VB-Audio Virtual Cable](https://vb-audio.com/Cable/)** and restart your PC.
2. Open Fadi's TTS, click the mic icon and set **Send to** to **CABLE Input**.
3. In Discord (or your game), set your **input device / microphone** to **CABLE Output**.
4. Type and press Enter.

Keys: **Enter** speak · **Up/Down** message history · **Esc** stop.

## Run or build from source

Needs Windows 10/11 and Python 3.11 or newer.

```powershell
pip install -r requirements.txt
python type_to_voice.py
```

Build the .exe:

```powershell
pyinstaller --noconfirm --onefile --windowed --name "Fadi's TTS" --icon icon.ico --add-data "icon.ico;." --hidden-import win32com.client --hidden-import pythoncom --collect-all soundfile --collect-all edge_tts --collect-data certifi type_to_voice.py
```

Settings are saved in `%APPDATA%\TypeToVoiceChat\settings.json`. Add your own words in `%APPDATA%\TypeToVoiceChat\abbreviations.json`.

## Good to know

- The natural voices use Microsoft's online speech service, so they need internet. If it's unreachable the app switches to the offline Windows voices automatically.
- Not affiliated with Discord or Microsoft. Virtual cable by VB-Audio.

## License

[MIT](LICENSE)
