# Third-party software and models

The MIT licence in this repository covers this application's original code. It does not relicense third-party software, model weights or downloaded model code. A container image is an aggregation of components with their own licences.

## PhoneticXeus

- Publisher: ChangeLing Lab.
- Model: <https://huggingface.co/changelinglab/PhoneticXeus>.
- Pinned revision: `ed64f14aeb0e903a80a825cf67a079aa8f93d3ac`.
- Declared model licence: **Creative Commons Attribution–NonCommercial–ShareAlike 4.0**: <https://creativecommons.org/licenses/by-nc-sa/4.0/>.

Model weights and the inference implementation are downloaded from the pinned upstream repository at setup time, rather than bundled in this application's source release or container image. Upstream notices remain in the model cache. This application's MIT licence does not remove the model's noncommercial restriction. Obtain the relevant permission from the authors before commercial use.

The optional legacy Allosaurus model is not downloaded by default. Its source and model notices apply separately if enabled: <https://github.com/xinjli/allosaurus>.

## Local Whisper on CPU

The Docker image uses [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and [CTranslate2](https://github.com/OpenNMT/CTranslate2) for the multilingual tiny, base and small models in automatic mode. The converted model files are downloaded into the model volume at setup time. The exact revisions and SHA-256 values are in `model_catalog.py`.

| Model | Pinned upstream snapshot |
|---|---|
| tiny | [Systran/faster-whisper-tiny](https://huggingface.co/Systran/faster-whisper-tiny/tree/d90ca5fe260221311c53c58e660288d3deb8d356) |
| base | [Systran/faster-whisper-base](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66) |
| small | [Systran/faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120) |

The original Whisper implementation remains available. The sample phrases are synthesized on demand by eSpeak NG. The documentation screenshots show generated examples.

## Other major components

| Component | Upstream |
|---|---|
| Whisper, MIT | <https://github.com/openai/whisper> |
| faster-whisper, MIT | <https://github.com/SYSTRAN/faster-whisper> |
| CTranslate2, MIT | <https://github.com/OpenNMT/CTranslate2> |
| PyAV, BSD-3-Clause | <https://github.com/PyAV-Org/PyAV> |
| ONNX Runtime, MIT | <https://github.com/microsoft/onnxruntime> |
| PyTorch and torchaudio | <https://github.com/pytorch/pytorch>, <https://github.com/pytorch/audio> |
| Transformers | <https://github.com/huggingface/transformers> |
| eSpeak NG, GPL | <https://github.com/espeak-ng/espeak-ng> |
| Phonemizer | <https://github.com/bootphon/phonemizer> |
| FFmpeg, LGPL/GPL depending on build | <https://ffmpeg.org/legal.html> |
| Python | <https://docs.python.org/3/license.html> |
| Flask and Waitress | <https://github.com/pallets/flask>, <https://github.com/Pylons/waitress> |

Dependency versions are listed in `requirements.lock`, `requirements-server.txt` and `requirements-cpu.txt`. Their installed package metadata contains the corresponding notices. Debian system-package notices are available inside the image under `/usr/share/doc`. Debian package sources are available through the corresponding Debian source repositories, including <https://sources.debian.org/>. Consult each component's terms when redistributing modified builds.

## Optional MCP connector

The connector uses the [Model Context Protocol Python SDK](https://github.com/modelcontextprotocol/python-sdk) under the MIT licence. The direct dependency versions are listed in `mcp_bridge/requirements.txt`. The client installs these packages separately. Their package metadata and distribution files include the licence notices. The browser integration uses the native WebMCP API.

## Online transcription

The optional online mode calls the OpenAI API using a server-held API key. OpenAI service terms and data policies apply independently of the licences above. No API key is provided with this project.
