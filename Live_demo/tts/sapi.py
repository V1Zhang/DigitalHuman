"""离线兜底 TTS：调用 Windows 自带 System.Speech，不依赖任何在线服务。

用途：当 GPT-SoVITS 本地服务（默认 127.0.0.1:9880）没启动、edge-tts 又被
微软 403 拦住时，至少还能出声。音色是系统语音（需要系统里装了中文语音包，
例如 Microsoft Huihui），效果偏机械，仅作演示兜底。

启用方式：
    set LIVETALKING_LLM_TTS=sapi
"""

import os
import shutil
import subprocess
import tempfile
import time
from io import BytesIO

import numpy as np
import resampy
import soundfile as sf

from utils.logger import logger
from .base_tts import BaseTTS, State
from registry import register


_PS_SCRIPT = r"""param([string]$TextFile, [string]$OutFile)
Add-Type -AssemblyName System.Speech
$text = Get-Content -LiteralPath $TextFile -Raw -Encoding UTF8
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Name -match 'Chinese|Huihui|Xiaoxiao|Yunxi|Kangkang|zh-CN' } | Select-Object -First 1
if ($voice) { $synth.SelectVoice($voice.VoiceInfo.Name) }
$synth.Rate = 0
$synth.SetOutputToWaveFile($OutFile)
$synth.Speak($text)
$synth.Dispose()
"""


@register("tts", "sapi")
class SapiTTS(BaseTTS):
    def __init__(self, opt, parent):
        super().__init__(opt, parent)
        self._script_path = None

    def _ensure_script(self) -> str:
        if self._script_path and os.path.isfile(self._script_path):
            return self._script_path
        handle, path = tempfile.mkstemp(prefix="livetalking_sapi_", suffix=".ps1")
        os.close(handle)
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(_PS_SCRIPT)
        self._script_path = path
        return path

    def _synthesize(self, text: str):
        script = self._ensure_script()
        workdir = tempfile.mkdtemp(prefix="livetalking_sapi_")
        text_path = os.path.join(workdir, "text.txt")
        wav_path = os.path.join(workdir, "audio.wav")
        with open(text_path, "w", encoding="utf-8") as stream:
            stream.write(text)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    script,
                    "-TextFile",
                    text_path,
                    "-OutFile",
                    wav_path,
                ],
                check=False,
                capture_output=True,
                timeout=60,
                creationflags=creationflags,
            )
        except Exception:
            logger.exception("sapi tts 调用 powershell 失败")
        if not os.path.isfile(wav_path) or os.path.getsize(wav_path) <= 0:
            logger.error("sapi tts 没有生成音频（系统可能没装中文语音包）: %s", text[:40])
            shutil.rmtree(workdir, ignore_errors=True)
            return None, workdir
        return wav_path, workdir

    def txt_to_audio(self, msg: tuple[str, dict]):
        text, textevent = msg
        text = (text or "").strip()
        if not text:
            return
        started = time.time()
        wav_path = None
        workdir = None
        try:
            wav_path, workdir = self._synthesize(text)
            if not wav_path:
                return
            stream, sample_rate = sf.read(wav_path)
            stream = np.asarray(stream, dtype=np.float32)
            if stream.ndim > 1:
                stream = stream[:, 0]
            if sample_rate != self.sample_rate and stream.shape[0] > 0:
                logger.info(
                    "[WARN] sapi audio sample rate is %s, resampling into %s.",
                    sample_rate,
                    self.sample_rate,
                )
                stream = resampy.resample(
                    x=stream, sr_orig=sample_rate, sr_new=self.sample_rate
                )
            streamlen = stream.shape[0]
            idx = 0
            while streamlen >= self.chunk and self.state == State.RUNNING:
                eventpoint = {}
                streamlen -= self.chunk
                if idx == 0:
                    eventpoint = {"status": "start", "text": text}
                elif streamlen < self.chunk:
                    eventpoint = {"status": "end", "text": text}
                eventpoint.update(**textevent)
                self.parent.put_audio_frame(stream[idx: idx + self.chunk], eventpoint)
                idx += self.chunk
            logger.info("-------sapi tts time:%.4fs", time.time() - started)
        except Exception:
            logger.exception("sapi tts failed")
        finally:
            if workdir:
                shutil.rmtree(workdir, ignore_errors=True)

    def stop_tts(self):
        try:
            if self._script_path and os.path.isfile(self._script_path):
                os.remove(self._script_path)
        except Exception:
            pass