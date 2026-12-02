"""Print the assembled context for one opportunity, and count its REAL tokens.

    uv run python -m app.brief_dump 42
    uv run python -m app.brief_dump 42 --count      # adds a real token count (free)

The cheap way to see exactly what the model will be given, BEFORE paying to find
out. `--count` calls `messages.count_tokens`, which costs nothing and needs the
API key; without it you get the measured-ratio estimate, which is good to about
a percent on this corpus but is not what to quote in a decision.

`007_phase_c_plan.md` §0 exists because `chars // 4` — the estimate this repo used
everywhere before Phase C — undercounts by ~25%. If a number matters, count it.
"""

import argparse
import sys

from app.services import brief as brief_service


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dump one opportunity's assembled context.")
    parser.add_argument("opportunity_id", type=int)
    parser.add_argument("--count", action="store_true", help="count real tokens via the API (free)")
    parser.add_argument(
        "--quiet", action="store_true", help="sizes only — do not print the context itself"
    )
    args = parser.parse_args(argv)

    ctx = brief_service.assemble(args.opportunity_id)
    if ctx is None:
        print(f"no opportunity with id {args.opportunity_id}", file=sys.stderr)
        return 1

    rendered = brief_service.render(ctx)

    if not args.quiet:
        print(rendered.instructions)
        print(rendered.profile)
        print("\n" + "=" * 72 + "  <- cache breakpoint\n")
        print(rendered.opportunity)
        print("\n" + "-" * 72)

    print(f"notes            {len(ctx.notes)}")
    print(f"profile docs     {len(ctx.profile)}")
    print(f"contacts         {len(ctx.contacts)}")
    print(f"status changes   {len(ctx.status_changes)}")
    print(f"emails           {len(ctx.emails)}")
    print(f"stable chars     {rendered.stable_chars:,}  (the cacheable prefix)")
    print(f"total chars      {rendered.total_chars:,}")
    print(f"est. tokens      {rendered.token_estimate:,}  (measured ratio 0.313)")

    if ctx.dropped_transcripts:
        # Loud, and on stderr: an answer built on a shortened context looks
        # exactly like a correct one.
        print(f"DROPPED TRANSCRIPTS for notes: {ctx.dropped_transcripts}", file=sys.stderr)

    if args.count:
        from app.anthropic_client import build_client

        client = build_client()
        real = client.messages.count_tokens(
            model="claude-opus-5",
            messages=[
                {
                    "role": "user",
                    "content": rendered.instructions + rendered.profile + rendered.opportunity,
                }
            ],
        ).input_tokens
        print(f"REAL tokens      {real:,}")
        print(f"ratio            {real / max(rendered.total_chars, 1):.3f} tokens/char")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
