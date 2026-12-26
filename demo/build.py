"""Assemble the demo as one self-contained page.

The engines, the page script, the fonts and the export are inlined, so the
page works offline and always shows the export that is in the repo:

    python -m erasure_proof.demo --out demo/data   # demo/data/demo.json
    python demo/build.py                          # demo/dist/erasure-proof.html
"""

import base64
import json
import re
from pathlib import Path

HERE = Path(__file__).parent
VENDOR_EXPORTS = ("MemoryIndex", "chunkDocument", "currentVersions", "planUpdate")
IMPORT = re.compile(r"^import \{([^}]*)\} from \"\./vendor/retrieval-ci-engine\.js\";\n", re.M)
EXPORT = re.compile(r"^export (?:async function|function|class|const) (\w+)", re.M)


def inline_json(obj) -> str:
    # "</" inside inlined JSON could close the script element early.
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def engine_script() -> str:
    """Both engines as one classic script body that returns the demo engine's exports.

    They are ES modules for Node and the parity test. Each goes into a
    function of its own, so their top-level names cannot collide.
    """
    vendor = (HERE / "vendor" / "retrieval-ci-engine.js").read_text(encoding="utf-8")
    engine = (HERE / "engine.js").read_text(encoding="utf-8")
    imported = IMPORT.search(engine)
    if imported is None or {n.strip() for n in imported.group(1).split(",")} != set(VENDOR_EXPORTS):
        raise SystemExit("engine.js must import exactly what build.py takes from the vendored engine")
    exported = EXPORT.findall(engine)
    return "\n".join(
        [
            "const { " + ", ".join(VENDOR_EXPORTS) + " } = (() => {",
            re.sub(r"^export ", "", vendor, flags=re.M),
            "return { " + ", ".join(VENDOR_EXPORTS) + " };",
            "})();",
            re.sub(r"^export ", "", IMPORT.sub("", engine), flags=re.M),
            "return { " + ", ".join(exported) + " };",
        ]
    )


def main(out: Path = HERE / "dist" / "erasure-proof.html") -> None:
    data_path = HERE / "data" / "demo.json"
    if not data_path.exists():
        raise SystemExit("demo/data/demo.json not found; run `python -m erasure_proof.demo` first")
    page = (HERE / "page.html").read_text(encoding="utf-8")
    replacements = {
        "/*@ENGINE@*/": engine_script(),
        "/*@PAGE@*/": (HERE / "page.js").read_text(encoding="utf-8"),
        "/*@DATA@*/": inline_json(json.loads(data_path.read_text(encoding="utf-8"))),
    }
    for font in sorted((HERE / "fonts").glob("*.woff2")):
        replacements[f"/*@FONT {font.stem}@*/"] = base64.b64encode(font.read_bytes()).decode("ascii")
    for marker, value in replacements.items():
        if page.count(marker) != 1:
            raise SystemExit(f"{marker} must appear exactly once in page.html")
        page = page.replace(marker, value)
    leftover = re.findall(r"/\*@[^@]+@\*/", page)
    if leftover:
        raise SystemExit(f"page.html has markers with nothing to fill them: {', '.join(leftover)}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    print(f"wrote {out} ({len(page.encode()) // 1024} KB)")


if __name__ == "__main__":
    main()
