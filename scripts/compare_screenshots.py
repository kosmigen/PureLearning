"""Advisory pixel comparisons. Content changes are legitimate and never block publishing."""
from pathlib import Path
from PIL import Image, ImageChops


def compare(reference, current, output):
    with Image.open(reference) as old, Image.open(current) as new:
        if old.size != new.size:
            return 1
        diff = ImageChops.difference(old.convert("RGB"), new.convert("RGB"))
        mask = diff.convert("L").point(lambda v: 255 if v > 15 else 0)
        ratio = mask.histogram()[255] / (mask.width * mask.height)
        if ratio > 0.01:
            output.parent.mkdir(parents=True, exist_ok=True)
            diff.save(output)
        return ratio


if __name__ == "__main__":
    for current in sorted(Path("reports/current").glob("*.png")):
        reference = Path("reports/previous") / current.name
        if not reference.exists():
            print(f"{current.name} 首次记录")
            continue
        ratio = compare(reference, current, Path("reports/diff") / current.name)
        level = "::warning::" if ratio > 0.01 else ""
        print(f"{level}{current.name} 画面变化 {ratio:.2%}")
