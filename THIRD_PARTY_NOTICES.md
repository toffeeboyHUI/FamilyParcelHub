# Third-party notices

## UI assets added in 0.2.0

- **ChillRound v3.0 / Family Parcel Rounded UI**: SIL Open Font License 1.1,
  ©2023 ChillType, with original font copyright and license metadata retained.
  A renamed subset is bundled for fixed UI headings and navigation. Full license:
  `app/static/assets/fonts/OFL.txt` and `android-client/res/raw/font_license.txt`.
  Source: https://github.com/Warren2060/ChillRound .
- **Microsoft Fluent UI Emoji**: the original Package, Delivery truck, and House
  with garden 3D PNG files, MIT, Copyright (c) Microsoft Corporation. Full license:
  `app/static/assets/illustrations/LICENSE` and
  `android-client/res/raw/fluent_emoji_license.txt`.
  Source: https://github.com/microsoft/fluentui-emoji .
- **Lucide 1.52.0**: selected icon shapes converted to Android VectorDrawable.
  The full ISC license and applicable Feather MIT notices are bundled in
  `android-client/res/raw/lucide_license.txt`.
  Source: https://github.com/lucide-icons/lucide .

See `docs/素材来源.md` for the exact files, modifications, verification script,
and usage. These upstream authors do not endorse this application.

Network protocol implementations were adapted with reference to the following MIT-licensed projects. These projects do not endorse this application. No upstream authors' credentials are used.

## pickup-assistant

Source: https://raw.githubusercontent.com/polygongfw/pickup-assistant/master/LICENSE

MIT License

Copyright (c) 2026 coldbrew

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

────────────────────────────────────────────────────────────────────────────
第三方组件 / 声明

1. app/src/main/assets/qrcode.js
   派生自 davidshimjs/qrcodejs（MIT License，Copyright (c) 2012 davidshimjs），
   并含 makeIcon（二维码中心贴图）扩展。原文件被压缩后丢失了许可头，
   按 MIT 要求在此重新声明。若上游另有约定，以上游为准。

2. 本项目与菜鸟裹裹（Cainiao）、淘宝（Taobao）、天猫（Tmall）及其权利人
   无任何关联，未获其授权或背书。项目中出现的接口名、字段名、协议细节均为
   为个人互操作性研究而逆向得到，不构成对其知识产权的授权。
   使用者应自行遵守目标服务的使用条款与当地法律。


## fengchao

Source: https://raw.githubusercontent.com/leizh25/fengchao/main/LICENSE

The MIT License (MIT)
Copyright © 2022 <copyright holders>

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the “Software”), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED “AS IS”, WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## ExpressAssistant

Source: https://raw.githubusercontent.com/Halo0sama/ExpressAssistant/main/LICENSE

MIT License

Copyright (c) 2026 Halo0sama

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Noto Sans CJK SC Regular

Bundled font: `app/assets/fonts/NotoSansCJKsc-Regular.otf` (unmodified).

Source: https://github.com/notofonts/noto-cjk/blob/main/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf

Upstream repository: https://github.com/notofonts/noto-cjk

License: SIL Open Font License, Version 1.1. The complete upstream license is bundled at `app/assets/fonts/OFL.txt`, copied from https://github.com/notofonts/noto-cjk/blob/main/Sans/LICENSE .

© 2014-2021 Adobe (http://www.adobe.com/).

Used for rendering Simplified Chinese text in generated pickup-list images. No system font installation is required.

SHA-256: `2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b`.

Verified upstream Git blob SHA-1: `dc15562470b4f842321894787a0d066879ccff8b`.

## Microsoft Playwright 1.64.0

The isolated consumer-browser worker uses the official `playwright` and
`playwright-core` packages, pinned to 1.64.0 in `browser-worker/package-lock.json`.
Upstream: [microsoft/playwright](https://github.com/microsoft/playwright/tree/v1.64.0).
License: [Apache License 2.0](https://github.com/microsoft/playwright/blob/v1.64.0/LICENSE).

The Docker base is the official `mcr.microsoft.com/playwright:v1.64.0-noble`
image; browser binaries and image dependencies retain their respective upstream
licenses. This project does not copy the Playwright implementation into its
Python provider and does not distribute an APK or a private browser profile in
the source archive. Microsoft does not endorse this application.
