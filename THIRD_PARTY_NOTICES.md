# Third-party notices

Eyecursor Sonar is licensed under **GPL-3.0-or-later** (see [LICENSE](LICENSE)
and [LICENSES/](LICENSES/)). It depends on the third-party packages below. This
list covers the **runtime** dependency closure recorded in `uv.lock`
(development, test, lint and documentation tools are excluded). Versions are
those locked for release 0.3.0; licenses were read from each package's
installed metadata (`License-Expression`, `License`, or trove classifiers) and
normalised to SPDX identifiers where one exists. Package files and their
license texts are installed from PyPI; Eyecursor Sonar does not vendor any of
them.

## Why GPL-3.0-or-later

- **EyeGestures 3.2.4** (the gaze-estimation SDK) is licensed under the GNU
  GPL version 3. Its metadata and license file do not grant "or any later
  version". Eyecursor Sonar imports and is combined with EyeGestures, so the
  combined work must be distributable under GPL-3.0, and the project's own code
  must be under a license compatible with it.
- **GPL-3.0-or-later** for the project's own code is compatible with a
  GPL-3.0 dependency (the combination is distributed under GPLv3), and keeps
  the "or later" option for the project's own files.
- **PySide6 / Qt for Python** is offered as `LGPL-3.0-only OR GPL-2.0-only OR
  GPL-3.0-only`. Eyecursor Sonar uses it under LGPL-3.0 / GPL-3.0, both
  compatible with GPL-3.0. (GPL-2.0-only alone would not be compatible, which
  is why that option is not used.)
- All other dependencies are under permissive licenses (Apache-2.0, BSD,
  MIT, MIT-0, MIT-CMU, PSF-style) that are compatible with GPL-3.0. Apache-2.0
  is compatible with GPLv3 (but not GPLv2).
- The `opencv-contrib-python` wheel bundles FFmpeg and Qt 5 shared libraries
  under the LGPL; their notices ship inside the wheel as
  `LICENSE-3RD-PARTY.txt`.

This summary is engineering guidance, not legal advice.

## Runtime dependencies

"direct" packages are declared in `pyproject.toml`; "transitive" packages are
pulled in by them. Entries marked *classifier only* or *Unknown* are not
declared as an SPDX expression upstream and should be confirmed from the
package's own license file before relying on them.

| Package | Version | Kind | License | Project |
| --- | --- | --- | --- | --- |
| absl-py | 2.5.1 | transitive | Apache-2.0 | <https://github.com/abseil/abseil-py> |
| attrs | 26.1.0 | transitive | MIT | <https://github.com/python-attrs/attrs> |
| cffi | 2.1.1 | transitive | MIT-0 | <https://pypi.org/project/cffi/> |
| cloudpickle | 3.1.3 | transitive | BSD-3-Clause | <https://github.com/cloudpipe/cloudpickle> |
| contourpy | 1.3.3 | transitive | BSD-3-Clause | <https://github.com/contourpy/contourpy> |
| cycler | 0.12.1 | transitive | BSD-3-Clause | <https://github.com/matplotlib/cycler> |
| eyegestures | 3.2.4 | direct | GPL-3.0 (GPLv3 text and classifier; no "or later" grant declared) | <https://github.com/NativeSensors/EyeGestures> |
| flatbuffers | 26.12.11 | transitive | Apache-2.0 | <https://github.com/google/flatbuffers> |
| fonttools | 4.69.1 | transitive | MIT | <https://github.com/fonttools/fonttools> |
| jax | 0.7.1 | transitive | Apache-2.0 | <https://github.com/jax-ml/jax> |
| jaxlib | 0.7.1 | transitive | Apache-2.0 | <https://github.com/jax-ml/jax> |
| joblib | 1.6.0 | transitive | BSD-3-Clause | <https://joblib.readthedocs.io> |
| kiwisolver | 1.5.1 | transitive | BSD-3-Clause | <https://github.com/nucleic/kiwi> |
| matplotlib | 3.11.2 | transitive | Matplotlib License (PSF-based; no SPDX id) | <https://matplotlib.org> |
| mediapipe | 0.10.21 | direct | Apache-2.0 | <https://github.com/google/mediapipe> |
| ml-dtypes | 0.5.4 | transitive | Apache-2.0 | <https://github.com/jax-ml/ml_dtypes> |
| narwhals | 2.31.0 | transitive | MIT | <https://github.com/narwhals-dev/narwhals> |
| numpy | 1.26.4 | direct | BSD-3-Clause (bundled components under other permissive licenses) | <https://numpy.org> |
| opencv-contrib-python | 4.11.0.86 | direct | Apache-2.0 (wheel also bundles FFmpeg and Qt 5 under LGPL) | <https://github.com/opencv/opencv-python> |
| opt-einsum | 3.4.0 | transitive | MIT | <https://github.com/dgasmith/opt_einsum> |
| packaging | 26.4 | transitive | Apache-2.0 OR BSD-2-Clause | <https://github.com/pypa/packaging> |
| pillow | 13.0.0 | transitive | MIT-CMU | <https://python-pillow.org> |
| protobuf | 4.25.9 | transitive | BSD-3-Clause | <https://github.com/protocolbuffers/protobuf> |
| pycparser | 3.12 | transitive | BSD-3-Clause | <https://github.com/eliben/pycparser> |
| pyparsing | 3.3.3 | transitive | MIT | <https://github.com/pyparsing/pyparsing/> |
| pyside6 | 6.12.1 | direct | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | <https://pyside.org> |
| pyside6-addons | 6.12.1 | transitive | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | <https://pyside.org> |
| pyside6-essentials | 6.12.1 | transitive | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | <https://pyside.org> |
| pyside6-pdf | 6.12.1.140 | transitive | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | <https://pyside.org> |
| pyside6-webengine | 6.12.1.140 | transitive | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | <https://pyside.org> |
| python-dateutil | 4.0.0 | transitive | BSD-3-Clause | <https://github.com/dateutil/dateutil> |
| scikit-learn | 1.10.0 | direct | BSD-3-Clause | <https://scikit-learn.org> |
| scipy | 1.17.1 | transitive | BSD-3-Clause (bundled components under other permissive licenses) | <https://scipy.org> |
| sentencepiece | 0.2.3 | transitive | Apache-2.0 | <https://github.com/google/sentencepiece> |
| shiboken6 | 6.12.1 | transitive | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | <https://pyside.org> |
| sounddevice | 0.5.6 | transitive | MIT | <https://github.com/spatialaudio/python-sounddevice/> |
| threadpoolctl | 3.8.0 | transitive | BSD-3-Clause | <https://github.com/joblib/threadpoolctl> |
| tzdata | 2026.6 | transitive | Apache-2.0 | <https://github.com/python/tzdata> |

## Keeping this file current

Regenerate the table whenever `uv.lock` changes the runtime dependency set
(`uv lock`, then re-read `.dist-info/METADATA` of the changed packages), and
mention dependency license changes in the pull request.
