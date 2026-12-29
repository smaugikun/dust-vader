# Third-party notices

Original controller code is offered under the [MIT license](LICENSE). Third-party work retains its own terms. This repository distributes source and automated tests along with the project owner’s supplied WAV files. Executables, model checkpoints and credentials are excluded.

## Included source

- [vacuum-map-parser-xiaomi](https://github.com/aronkahrs-us/Python-package-vacuum-map-parser-xiaomi/tree/fbb71318b9afac83f2bf67bbd4659740a4ac36a0), contributors to the Xiaomi map parser. [`hunt/xiaomi_parser_adapter.py`](hunt/xiaomi_parser_adapter.py) is a modified copy of `aes_decryptor.py` with unused helpers removed. It remains under [Apache License 2.0](licenses/xiaomi-parser-LICENSE.txt). No upstream NOTICE file was found at this revision.
- [go2rtc](https://github.com/AlexxIT/go2rtc/tree/085d6ab6dbccc86b41f6416ff6dd072ed557ca72), copyright 2022 Alexey Khit, [MIT](licenses/go2rtc-LICENSE.txt). The included patch contains upstream context and changes to stream playback, Xiaomi audio handling and timing. The Linux Opus binding is supplied alongside it. The build downloads upstream code and Go dependencies locally. Its [AAC](https://github.com/AlexxIT/go2rtc/blob/085d6ab6dbccc86b41f6416ff6dd072ed557ca72/pkg/aac/LICENSE.jaad) and [G.722](https://github.com/AlexxIT/go2rtc/blob/085d6ab6dbccc86b41f6416ff6dd072ed557ca72/pkg/g722/LICENSE) codecs have additional notices in the upstream tree.
- [Xiaomi Cloud Tokens Extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor), copyright 2020 Piotr Machowski, [MIT](licenses/Xiaomi-cloud-tokens-extractor-LICENSE.txt). The login and request flow in [setup/get_token.py](setup/get_token.py) follows this project.

The [python-miio](https://github.com/rytilahti/python-miio) packet layout and [MIoT specification](https://home.miot-spec.com/en/spec/xiaomi.vacuum.ov21gl) are protocol references. The controller implements its own packet handling. It does not import or ship python-miio. Map retrieval also draws on [this Xiaomi map discussion](https://github.com/PiotrMachowski/Home-Assistant-custom-components-Xiaomi-Cloud-Map-Extractor/issues/704).

## Models obtained separately

| Component | Architecture and code | Checkpoint |
| --- | --- | --- |
| YOLOX-S | Megvii [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX/blob/main/LICENSE), Apache-2.0 | The official [release](https://github.com/Megvii-BaseDetection/YOLOX/releases/tag/0.1.1rc0) provides the ONNX export. Separate weight redistribution rights remain [unclear](https://github.com/Megvii-BaseDetection/YOLOX/issues/1915). Check terms before use or redistribution |
| Depth Anything V2 | [Small architecture](https://github.com/DepthAnything/Depth-Anything-V2), Apache-2.0 | The [selected ONNX conversion](https://huggingface.co/Rishabh12j/depth-anything-v2-metric-indoor-small-ONNX) lists Apache-2.0 and identifies [Metric Indoor Small HF](https://huggingface.co/depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf) as its base. The base card has no separate license tag. The original [Metric Hypersim Small](https://huggingface.co/depth-anything/Depth-Anything-V2-Metric-Hypersim-Small) lists Apache-2.0 |
| Qwen3.5 (default) | [Qwen3.5](https://github.com/QwenLM/Qwen3.5) | The [9B model card](https://huggingface.co/Qwen/Qwen3.5-9B) and [Unsloth GGUF conversion](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF) list Apache-2.0 |
| Qwen3-VL (optional) | [Qwen3-VL](https://github.com/QwenLM/Qwen3-VL) | [8B Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct) is marked Apache-2.0. Check the terms of the GGUF files you choose |

The installer checks downloaded files against the hashes in [downloads.json](downloads.json). A checksum does not grant rights to the weights, datasets or outputs.

## Runtime dependencies installed separately

- [Python](https://docs.python.org/3/license.html) and Tk, [Requests](https://github.com/psf/requests) (Apache-2.0), [PyCryptodome](https://github.com/Legrandin/pycryptodome) (BSD-2-Clause, Unlicense and MIT components), [NumPy](https://numpy.org/doc/stable/license.html) (BSD and bundled notices).
- [PySDL3](https://github.com/Aermoss/PySDL3) (MIT), [SDL](https://github.com/libsdl-org/SDL) (zlib), [PyAV](https://github.com/PyAV-Org/PyAV) (BSD-3-Clause), [FFmpeg](https://ffmpeg.org/legal.html) (license varies by build) and [Opus](https://opus-codec.org/license/) (BSD-style notices).
- [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT), Microsoft DirectML on Windows (separate Microsoft terms), [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/b13799/LICENSE) (MIT and additional notices in the downloaded runtime), [Go](https://go.dev/LICENSE) (BSD-style) and [go2rtc dependencies](https://github.com/AlexxIT/go2rtc/blob/085d6ab6dbccc86b41f6416ff6dd072ed557ca72/go.mod).
- On compatible NVIDIA computers, the Hunt installer downloads the [llama.cpp CUDA build and supporting NVIDIA libraries](https://github.com/ggml-org/llama.cpp/releases/tag/b13799) separately. The CUDA runtime and cuBLAS have their own [NVIDIA license terms](https://docs.nvidia.com/cuda/eula/index.html).
- For ONNX Runtime, optional NVIDIA [CUDA and cuDNN](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html) and [TensorRT](https://onnxruntime.ai/docs/execution-providers/TensorRT-ExecutionProvider.html) are installed separately. Consult the license terms supplied with each NVIDIA package.
## Voices and Xiaomi services

Xiaomi Home, device firmware, services and installed voice packs remain with their respective owners. The WAV clips in `hunt_voice/` come from the project owner. The two HAL packs include separate copies of the same Slovenian clips. The MIT code license does not grant rights to the recordings, names or underlying voices. Confirm redistribution permissions before making the repository public or reusing the audio elsewhere. No voice model is bundled.

## Distribution

Retain the license texts, attribution and change notices when distributing this source. [Apache 2.0 section 4](https://www.apache.org/licenses/LICENSE-2.0#redistribution) applies to the adapted parser. It does not require relicensing unrelated original files. Review each artifact and its transitive dependencies separately before distributing compiled binaries, wheels or model bundles.
