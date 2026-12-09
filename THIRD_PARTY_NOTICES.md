# Attribution and dependencies

`legends-seedance` is independent software by AVALON RESET LLC. It is not an
official ByteDance, BytePlus or Seedance product and is not affiliated with or
endorsed by ByteDance, BytePlus, or any Seedance host (ModelArk, fal.ai,
Replicate, WaveSpeedAI, Dreamina, TopView). Seedance is a trademark of its
respective owner and is named here only to describe compatibility.

- [FFmpeg](https://ffmpeg.org/) (`ffmpeg` and `ffprobe`) supplies decoding,
  encoding and probing. It is distributed under the
  [LGPL or GPL](https://ffmpeg.org/legal.html) depending on the build. It is an
  external prerequisite; its executables and source are not bundled here. The
  default H.264 encode path needs an FFmpeg build with libx264 (GPL).
- [rife-ncnn-vulkan](https://github.com/nihui/rife-ncnn-vulkan) optionally
  supplies frame interpolation for `finish`. It is maintained by its authors under
  the [MIT license](https://github.com/nihui/rife-ncnn-vulkan/blob/master/LICENSE).
  It is not bundled here.
- [NumPy](https://numpy.org/) and [Pillow](https://python-pillow.github.io/)
  are runtime dependencies installed from PyPI under their own licenses
  (NumPy: BSD-3-Clause, with wheels including components under 0BSD, MIT,
  Zlib and CC0-1.0; Pillow: MIT-CMU).
- [OpenCV](https://opencv.org/) (`opencv-python-headless`, `[opencv]` and
  `[sam2]` extras) is optional. OpenCV is licensed under Apache-2.0; the
  `opencv-python-headless` packaging scripts are MIT, and its wheels bundle
  FFmpeg under LGPL-2.1.
- [PyTorch](https://pytorch.org/) and Hugging Face
  [Transformers](https://github.com/huggingface/transformers) (`[sam2]` extra)
  are optional and installed separately under their own licenses (PyTorch:
  BSD-3-Clause-style with bundled components under Apache-2.0, MIT and others;
  Transformers: Apache-2.0). SAM 2.1 model weights (default `facebook/sam2.1-hiera-large`) are
  downloaded by `transformers` from the Hugging Face Hub under Apache-2.0
  (per the model card); no weights are bundled here. Each optional dependency
  also brings its own transitive dependencies (for example `huggingface_hub`,
  `safetensors` and `tokenizers`, Apache-2.0) under their own licenses.
- Python and its standard library supply the runtime. Python is distributed
  separately under the [Python license](https://docs.python.org/3/license.html).
- [cto-legends](https://github.com/avalonreset/cto-legends) (MIT) supplies module
  discovery and installation. The vendored central router skill
  (`skills/cto-legends/SKILL.md`) retains its upstream identity; its pinned
  source is recorded in `docs/router-provenance.json`.
- House artwork uses the owner's supplied Legends Regular font. The font
  file is not included. Rendered artwork does not grant a font license.
