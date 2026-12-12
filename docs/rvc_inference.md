# Internal RVC inference

Project Akira owns the complete voice-conversion route. The TTS stage produces
a `SynthesizedAudio` buffer, RVC converts that buffer in memory, and Akira plays
the final result directly through the selected output device or the Windows
system default.

## Optional runtime

RVC has a large machine-learning dependency tree, so it is kept separate from
Akira's base requirements:

`infer-rvc-python==1.2.0` pulls in `fairseq==0.12.2`. Fairseq requires an
old OmegaConf release whose package metadata is rejected by pip 24.1 and
newer. Use pip 24.0 inside Akira's virtual environment for this optional
runtime:

```powershell
python -m pip install pip==24.0
python -m pip --version
python -m pip install -r requirements-rvc.txt
```

`requirements-rvc.txt` pins NumPy 1.26.4 because the wrapper pins
`faiss-cpu==1.7.3`, whose Windows wheel uses the NumPy 1.x binary ABI. NumPy 2
causes `_ARRAY_API not found` or `numpy.core.multiarray failed to import` while
importing RVC.

The wrapper's normal dependency resolution may install CPU-only PyTorch. On an
NVIDIA system, install Akira's matching CUDA 12.8 wheel set after the base RVC
requirements:

```powershell
python -m pip install --force-reinstall -r requirements-rvc-cuda.txt
```

Verify the runtime before loading a real voice model:

```powershell
python -c "import torch; import infer_rvc_python; print('RVC import: OK'); print('Torch:', torch.__version__); print('CUDA:', torch.cuda.is_available(), torch.version.cuda)"
```

Do not add `pip==24.0` to `requirements-rvc.txt`: pip should be downgraded as
a separate bootstrap step before resolving the legacy dependency tree.

The pinned wrapper requires Python 3.10 and may also require FFmpeg and the
Microsoft C++ build tools on Windows. Keeping it optional means normal Akira
installs and unit tests do not import PyTorch or load voice models unless voice
conversion is enabled.

The pinned RVC wrapper and Fairseq use legacy pickled checkpoints. PyTorch 2.6
and newer default to restricted `weights_only=True` loading, which rejects the
Fairseq objects stored in `hubert_base.pt`. During RVC model loading and
inference, Akira temporarily enables PyTorch's documented
`TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1` compatibility behavior, then restores the
previous environment value. This permits Python pickle execution, so only place
`.pth` or `.pt` checkpoints from sources you trust in Akira's model paths.


## No virtual audio device required

The internal path is:

```text
text -> pyttsx3 WAV -> SynthesizedAudio -> RVC -> final SynthesizedAudio -> output device
```

No stage records from a virtual microphone or sends source speech through a
loopback cable. VB-CABLE, VoiceMeeter, and an external voice changer are not
runtime requirements. They remain optional only for users who intentionally
route Akira's final audio into unrelated third-party software.

## Converting and playing TTS directly

`TextToSpeech` accepts any object with a `convert(SynthesizedAudio)` method.
Passing an `RVCConverter` makes `speak()` synthesize the source voice, convert
it in memory, and play the converted buffer directly without VB-CABLE or an
external voice changer:

```python
from audio.rvc import RVCConverter, RVCModelConfig
from audio.tts import TextToSpeech

config = RVCModelConfig(
    model_path="data/voice_models/akira/akira.pth",
    index_path="data/voice_models/akira/akira.index",
)

with RVCConverter(config) as converter:
    speaker = TextToSpeech(
        output_device=None,  # system default; an explicit device index also works
        audio_converter=converter,
    )
    speaker.speak("Testing Akira's internal voice conversion.")
```

For diagnostics, call `speaker.render(text)` inside the converter context. It returns the
converted `SynthesizedAudio` without playback, or `None` for empty input. Then
`speaker.play_audio(buffer)` plays an existing synthesized or converted buffer.
Playback adapts channel count and sample rate to the chosen endpoint and blocks
until the utterance finishes.

The `.pth` model is required. The `.index` file is optional. A converter keeps
one configured model preloaded across calls; call `close()` when switching
models or shutting down so the backend can release CPU/GPU resources.

`hubert_path` and `rmvpe_path` can be passed to `RVCConverter` for a fully local
offline setup when those support model files are managed by Akira.
