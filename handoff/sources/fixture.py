"""Deterministic fixture adapter for testing — never fires on real input."""
from __future__ import annotations

from handoff.models import Conversation, Turn
from handoff.sources.registry import Adapter

FIXTURE_MARKER = 'HANDOFF-FIXTURE-v1'

_FIXTURE_BLOCKS = """HANDOFF-FIXTURE-v1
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
ASSISTANT: Agreed. I'll put together a migration checklist and a branch strategy doc by Monday. The key milestone is having the first 3 marketing pages live on staging by mid-August.
USER: Before you draft that, capture our deployment facts. Production is on Vercel, the REST API is on Fly.io, DNS is managed in Cloudflare, and preview deployments already receive isolated API credentials. The repository uses pnpm workspaces and Node 20. We should not introduce another package manager or require developers to run Docker for the frontend.
ASSISTANT: I'll treat those as fixed technical facts. The Next.js app will live in a new apps/web-next workspace, share types and analytics packages with CRA, and deploy through the existing Vercel project. Local development will remain pnpm dev with environment variables copied from the approved example file. No Docker dependency and no backend deployment changes are part of phase 1.
USER: There is also a hard accessibility requirement. Our enterprise contract says the migrated pages must keep WCAG 2.1 AA behavior, including keyboard navigation, visible focus, reduced-motion support, and useful screen-reader headings. Lighthouse scores are helpful, but manual keyboard and VoiceOver checks are the actual release gate. Please put that constraint beside the deadline, not in a footnote.
ASSISTANT: Noted as a release constraint. Each migrated route will need automated axe checks, a keyboard walkthrough, a reduced-motion check, and a VoiceOver smoke test before traffic moves. I'll add those checks to the route-level definition of done and make the QA owner explicit, so accessibility cannot disappear inside a generic acceptance checklist.
USER: For testing, preserve Playwright. We already have stable journeys for navigation, newsletter signup, pricing, and the contact form. I prefer extending those tests over replacing them with a new framework. Unit tests can use Vitest, but I don't want snapshot-heavy tests because they create review noise and hide meaningful layout changes.
ASSISTANT: That gives us a clear testing preference: Playwright remains the browser-level source of truth, Vitest covers focused utilities and server actions, and snapshots stay exceptional. We'll port each existing journey before switching its route, run it against both implementations during coexistence, then remove the CRA target only after the Next.js path has passed the same assertions.
USER: Security needs attention too. Marketing forms currently send directly to the REST API with a public client token. In Next.js, route handlers should proxy those submissions so the browser never receives service credentials. We still need rate limits, CSRF protection, input validation, and the existing consent fields. Do not log form bodies because some messages contain personal information.
ASSISTANT: I'll add a security workstream to phase 1. Route handlers will validate a narrow schema, enforce origin and CSRF checks, preserve consent, call the API with server-only credentials, and emit only request IDs plus outcome codes. Rate limits will be verified at both the edge and API layers. Logs, analytics payloads, and error reports will exclude names, emails, and message bodies.
USER: How do you want to release this? I don't want a midnight cutover, and the client wants a rollback they can understand. We can use Cloudflare routing weights if that makes the transition safer, but the team has never operated a percentage rollout for two frontends. Keep the mechanism simple enough that the on-call engineer can reverse it in minutes.
ASSISTANT: I recommend route-by-route cutover rather than percentage splitting. Each approved marketing path moves as a unit during staffed hours, while all other traffic stays on CRA. The rollback is one reviewed routing rule that sends that path back to the old origin. We'll rehearse the change on staging, capture screenshots and metrics before release, then observe each batch for one business day.
USER: That release approach is approved. Start with About, Careers, and Contact because they have modest traffic and exercise content, forms, and shared navigation. Pricing comes later because sales campaigns depend on it. The homepage is last because it has the largest business impact. No route moves on Thursday, when QA runs regressions, or on Friday afternoon.
ASSISTANT: I'll encode that sequence in the plan: batch one is About, Careers, and Contact; pricing waits for the campaign review; homepage is the final phase-1 route. Changes happen Monday through Wednesday during the shared support window. Each batch requires green checks, named approvers, a recorded rollback command, and a next-day review before another route can move.
USER: Budget is capped at six engineer-weeks for phase 1, excluding normal QA time. Tailwind conversion can consume at most two of those weeks. If the component work grows beyond that, keep compatible styled-components boundaries for the remaining low-use pieces and create a measured follow-up instead of slipping the client deadline.
ASSISTANT: That is the delivery constraint and fallback decision. We'll track effort by workstream each week, prioritize the eight marketing components, and stop broad conversion at the two-week limit. Any remaining compatible components stay behind narrow client boundaries with an inventory, usage counts, and an owner. We will not disguise a design-system rewrite as necessary migration work.
USER: One technical unknown remains: some product pages read personalized pricing from a cookie, which could make shared caching unsafe. We need evidence about which routes vary by identity before choosing ISR or CDN caching. Please do not copy the marketing-page cache policy onto product pages just because it performs well in a demo.
ASSISTANT: I'll keep that as an open architecture thread. We need a route inventory, cookie and header dependency trace, and confirmation from the API team about response variance. Public content can use revalidation once proven identity-independent; personalized routes default to uncached server rendering until tests demonstrate a safe key. The architecture review will decide with evidence, not a blanket rule.
USER: Finally, document what is explicitly out of scope: dashboard migration, REST API replacement, authentication redesign, internationalization expansion, and a full design-system rewrite. We can create follow-ups when phase 1 reveals useful work, but nobody should treat those projects as hidden acceptance criteria for the marketing migration.
ASSISTANT: Understood. The handoff will separate phase-1 commitments, constraints, facts, preferences, decisions, and open threads from that out-of-scope list. I'll include the first-week actions, owner matrix, route sequence, test and rollback evidence, budget checkpoints, and unresolved caching question. That gives the next engineer enough context to proceed without reopening settled calls or accidentally expanding the project."""

FIXTURE_TEXT = _FIXTURE_BLOCKS.replace("\nUSER:", "\n\nUSER:").replace(
    "\nASSISTANT:", "\n\nASSISTANT:"
)


def _detect(data: bytes | str) -> bool:
    try:
        text = data if isinstance(data, str) else data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    lines = text.splitlines()
    return bool(lines) and lines[0] == FIXTURE_MARKER


def _parse(data: bytes | str) -> list[Conversation]:
    text = data if isinstance(data, str) else data.decode("utf-8")
    lines = text.splitlines()
    if not lines or lines[0] != FIXTURE_MARKER:
        raise ValueError(f"fixture must start with exact marker line {FIXTURE_MARKER!r}")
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
