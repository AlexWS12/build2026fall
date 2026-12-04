"""``uv run python -m vibe.modules.codegen "make it look like old film" clip.mp4 -o preview.mp4``

Generates ``edit_frame`` for the request (``VIBE_CODEGEN``: off / stub / gemini), checks it, and
writes a silent preview of a few seconds. ``--code`` prints the checked code and stops.
"""

import argparse
import sys
from pathlib import Path

from vibe.modules.cache import ModuleError
from vibe.modules.codegen.generate import generate
from vibe.modules.codegen.preview import DEFAULT_SECONDS, make_preview
from vibe.modules.codegen.sandbox import check
from vibe.render import RenderError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vibe.modules.codegen", description=__doc__)
    parser.add_argument("request", help='what to do, e.g. "make it black and white"')
    parser.add_argument("video", nargs="?", type=Path, help="clip to preview on")
    parser.add_argument("-o", "--out", type=Path, default=Path("codegen-preview.mp4"))
    parser.add_argument("--start", type=float, default=0.0, help="seconds")
    parser.add_argument("--seconds", type=float, default=DEFAULT_SECONDS)
    parser.add_argument("--backend", choices=("stub", "gemini"), help="overrides VIBE_CODEGEN")
    parser.add_argument("--code", action="store_true", help="print the checked code only")
    args = parser.parse_args(argv)
    try:
        if args.code or args.video is None:
            generated = generate(args.request, args.backend)
            print(check(generated.source).source, end="")
            if generated.cannot:
                print(f"\n(the model says it can't: {generated.cannot})", file=sys.stderr)
            return 0
        result = make_preview(
            args.request, args.video, args.out, args.start, args.seconds, args.backend
        )
    except (ModuleError, RenderError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if result.generated.cannot:
        print(f"the model says it can't: {result.generated.cannot}", file=sys.stderr)
    print(f"wrote {result.path} ({result.frames} frames, {result.generated.backend})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
