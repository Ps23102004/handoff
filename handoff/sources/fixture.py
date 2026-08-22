"""Deterministic fixture adapter for testing — never fires on real input."""
from __future__ import annotations

from handoff.models import Conversation, Turn
from handoff.sources.registry import Adapter

FIXTURE_MARKER = 'HANDOFF-FIXTURE-v1'

FIXTURE_TEXT = """HANDOFF-FIXTURE-v1
TITLE: Migrating Acme Web App to Next.js
USER: Hey, we need to migrate the Acme web app from Create React App to Next.js. The current SPA is getting slow on SEO and the client wants server-rendered pages for the marketing site. Timeline is end of Q3.
ASSISTANT: Got it. A few key decisions upfront: are we using the App Router or Pages Router? And do we want to keep the existing REST API backend or move to server actions where possible?
USER: App Router for sure, it's the future. Let's keep the REST API for now — the backend team doesn't have bandwidth for a rewrite. But we should use server actions for the marketing pages to cut round-trips.
ASSISTANT: Makes sense. I'd recommend we start with the marketing pages (about 12 routes) since they're the SEO-critical ones and have the simplest data needs. The dashboard can come in phase 2 since it's a heavy SPA and will need more careful migration.
USER: One constraint: we can't break the current staging environment. The QA team runs regressions every Thursday, so we need to keep the CRA build green until the Next.js version fully replaces it.
ASSISTANT: Understood. We can deploy Next.js alongside the CRA app behind a reverse proxy — route the marketing paths to Next.js and keep everything else on CRA until phase 2. That way staging stays intact.
USER: What about the component library? We're using a custom design system built on top of styled-components. I know Next.js App Router prefers CSS modules or Tailwind.
ASSISTANT: Good catch. styled-components does work with App Router but it requires the 'use client' directive on any component that uses it, which defeats some of the SSR benefit. We have two options: migrate the design system to Tailwind (big effort, better long-term fit) or wrap styled-components components in client boundaries (less work, but we're leaving tech debt). My preference would be Tailwind since the design system is only about 30 components and the team already expressed interest.
USER: Let's go with Tailwind. I'd rather take the hit now than drag styled-components forward. Can we convert the components incrementally?
ASSISTANT: Yes — we can set up a Tailwind config that coexists with styled-components during migration. New pages use Tailwind exclusively; old components get converted when they're touched. We should prioritize the 8 components used on marketing pages first.
USER: Sounds right. One more thing — the analytics team needs the same event tracking we have today. They use a custom hook that fires to our Segment instance.
ASSISTANT: That's straightforward. We can keep the Segment SDK on the client side and wrap it in a shared hook that works identically in both CRA and Next.js. For server-rendered marketing pages, we'll just include the Segment snippet in the layout. No change to the event taxonomy.
USER: Perfect. Let's kick off phase 1 planning next week. I'll get the marketing page Figma files from design. Open thread: we still need to decide on the caching strategy for the product data API — CDN vs ISR vs plain SSR. Let's table that for the architecture review.
ASSISTANT: Agreed. I'll put together a migration checklist and a branch strategy doc by Monday. The key milestone is having the first 3 marketing pages live on staging by mid-August."""


def _detect(data: bytes | str) -> bool:
    text = data if isinstance(data, str) else data.decode(errors='replace')
    return text.lstrip().startswith(FIXTURE_MARKER)


def _parse(data: bytes | str) -> list[Conversation]:
    text = data if isinstance(data, str) else data.decode(errors='replace')
    lines = text.splitlines()
    # Skip marker line.
    if lines and lines[0].startswith(FIXTURE_MARKER):
        lines = lines[1:]
    # Parse TITLE line.
    title = '(fixture)'
    if lines and lines[0].startswith('TITLE:'):
        title = lines[0][6:].strip()
        lines = lines[1:]
    # Group into USER/ASSISTANT blocks separated by blank lines.
    turns: list[Turn] = []
    current_role: str | None = None
    block_lines: list[str] = []

    def flush():
        nonlocal current_role, block_lines
        if current_role and block_lines:
            turns.append(Turn(role=current_role, text='\n'.join(block_lines).strip()))
        current_role = None
        block_lines = []

    for line in lines:
        if line.startswith('USER:'):
            flush()
            current_role = 'user'
            content = line[5:].strip()
            if content:
                block_lines.append(content)
        elif line.startswith('ASSISTANT:'):
            flush()
            current_role = 'assistant'
            content = line[10:].strip()
            if content:
                block_lines.append(content)
        elif line.strip() == '' and block_lines:
            flush()
        else:
            block_lines.append(line)
    flush()

    return [Conversation(id='fixture-0', title=title, source='fixture', turns=turns)]


ADAPTER = Adapter(kind='fixture', detect_fn=_detect, parse_fn=_parse)
