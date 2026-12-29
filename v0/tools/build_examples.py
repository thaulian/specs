"""Rebuild the public sample packages using the supported packer."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import package
import authoring
from validate import load, encoded_result
from vocal_digest import digest


def curve_vector(source):
    vectors = source.parent / "tests/vectors"
    doc = load(source / "authoring.json")
    doc["singing"]["directions"] = load(vectors / "curve-directions.json")
    outputs, _, default = authoring.expand_with_default((source / "authoring.musicxml").read_bytes(), doc)
    result = {"vocal-lines.json": default[0], "directions.json": outputs["directions"],
              "practice-guide.json": outputs["practiceGuide"]}
    result["sha256"] = {name: digest(encoded_result(data)) for name, data in result.items()}
    (vectors / "curve.expected.json").write_bytes(encoded_result(result))


def main():
    source = Path(__file__).resolve().parents[1] / "examples"
    curve_vector(source)
    with TemporaryDirectory(dir=source) as folder:
        out = Path(folder)
        package.pack(source / "round.json", out / "round.thaulian",
                     "928ca610-7c5f-48f4-8a98-06046a7a29ec", "回聲", [])
        package.pack_authoring(source / "authoring.json", source / "authoring.musicxml",
                               out / "authoring.thaulian", "48e05f69-f202-4c70-ae89-2563372e9288")
        for archive in out.glob("*.thaulian"):
            archive.replace(source / archive.name)


if __name__ == "__main__":
    main()
