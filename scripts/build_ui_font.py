"""Build renamed OFL heading subsets from a separately obtained upstream font.

Run with fontTools and Brotli installed. The upstream file is deliberately not
vendored; see docs/素材来源.md for the pinned file hash and original license.
"""
from pathlib import Path
import argparse
import hashlib
import json
from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = "7dae804b344f7bc1a1c8426b9515e9b54d7baac3e123263d0bae94d0a305a732"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("original", type=Path)
    args = parser.parse_args()
    assert hashlib.sha256(args.original.read_bytes()).hexdigest() == EXPECTED
    text = "".join(chr(n) for n in range(32, 127))
    for folder, suffixes in ((ROOT / "app/static", {".html", ".js"}),
                             (ROOT / "android-client/src", {".java"})):
        for path in sorted(folder.rglob("*")):
            if path.suffix in suffixes:
                text += path.read_text("utf-8")
    chars = {ord(c) for c in text if c.isprintable()}
    font = TTFont(args.original)
    options = subset.Options()
    options.name_IDs = ["*"]
    options.name_languages = ["*"]
    options.name_legacy = True
    sub = subset.Subsetter(options=options)
    sub.populate(unicodes=chars)
    sub.subset(font)
    family = "Family Parcel Rounded UI"
    names = {1: family, 2: "Regular", 3: "FamilyParcelRoundedUI-3.000-subset",
             4: family + " Regular", 6: "FamilyParcelRoundedUI-Regular",
             16: family, 17: "Regular", 18: family + " Regular",
             21: family, 22: "Regular", 25: "FamilyParcelRoundedUI"}
    # Preserve copyright/license/vendor records while replacing ALL font names,
    # including localized names, to respect the upstream Reserved Font Names.
    for record in list(font["name"].names):
        if record.nameID in names:
            font["name"].setName(names[record.nameID], record.nameID,
                                 record.platformID, record.platEncID, record.langID)
    for name_id, value in names.items():
        font["name"].setName(value, name_id, 3, 1, 0x409)
    font.recalcTimestamp = False
    dest = ROOT / "app/static/assets/fonts"
    dest.mkdir(parents=True, exist_ok=True)
    results = []
    for extension, flavor in (("ttf", None), ("woff2", "woff2")):
        font.flavor = flavor
        path = dest / ("family-parcel-rounded-ui." + extension)
        font.save(path)
        check = TTFont(path)
        assert all("ChillRound" not in record.toUnicode()
                   for record in check["name"].names if record.nameID in names)
        results.append({"file": path.name, "bytes": path.stat().st_size,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "characters": len(check.getBestCmap())})
    print(json.dumps(results))


if __name__ == "__main__":
    main()
