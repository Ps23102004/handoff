# Handoff production surface brief

## Approved direction

Continuity Flow is the production shell. It makes the product's unique act—the
inspectable transformation from source conversation to authority-safe capsule—
the spatial center. The primary journey remains source → optical path → result,
with privacy, budget, and fallback status visible at the moment they matter.

The composition studies are synthetic demonstrations, not benchmark evidence.
Production screens must use real run data or retain an explicit “Synthetic demo”
label.

## Carry-forward decisions

- From Studio: the paper-like capsule editor, synchronized transcript selection,
  and claim-to-source evidence inspector become the Studio workspace reached from
  the capsule result.
- From Model Lens: model route, memory lifecycle, substitution events, and stage
  timeline become a secondary Run Inspector. They do not compete with the primary
  capsule workflow.
- Lens-style decorative telemetry and unsupported confidence percentages are not
  production patterns.

## Component inventory and implementation medium

| Ingredient | Production component | Implementation medium |
|---|---|---|
| App shell | compact brand bar, local/privacy state, workspace navigation | semantic HTML landmarks and vanilla JS state; CSS grid/flex |
| Source intake | sample/upload/paste controls, conversation picker, source summary | native buttons, file input, tabs/radios, server parse API |
| Optical path | ordered parse/select/extract/authority/synthesize stages | semantic ordered list plus RunEvent data; CSS continuity line |
| Budget control | 4K–72K evidence budget, 64K default | labeled native range with numeric output |
| Capsule result | exact seven-section result, savings, copy/download | article/section headings backed by Capsule JSON |
| Capsule Studio | paper editor with version/compare controls | semantic document surface and explicit local persistence APIs |
| Evidence inspector | selected claim, supporting user turn, authority status | support-edge API data; synchronized selection, no inferred score |
| Run Inspector | route ledger, RAM lifecycle, stage timeline, warnings | actual ModelRunner/RunEvent data; text labels duplicate color |
| Status and recovery | progress, cancellation, degraded/fallback explanations | progressbar/status/live-region semantics and bounded motion |

## Material system

- Use optical glass only for navigation, stage, inspector, and control surfaces;
  the capsule document is an opaque warm paper plane for contrast and hierarchy.
- Glass is CSS gradients, translucent borders, restrained backdrop blur, and one
  specular edge. Avoid nested blur stacks and ambient glow on every card.
- Use spectral cyan and lilac as light behavior, not generic dashboard accents.
  Mint is success, amber is warning, and neither is color-only.
- `prefers-reduced-transparency` swaps every glass surface for opaque navy;
  forced-colors restores solid system borders.

## Type and spacing

- Interface: system `-apple-system`/`SF Pro` stack; capsule document: Georgia or
  system serif. No remote font request.
- Display copy uses tight tracking and large scale only once per view. Eyebrows are
  short operational labels, never long instructions.
- Base rhythm is 4px with 8/12/16/24/32px steps. Desktop shell gutters are 24px;
  narrow gutters are 12px. Interactive targets remain at least 44px.

## Motion

- Motion explains state change: source acceptance, stage progression, selected
  evidence, panel transition. No ambient looping or gratuitous parallax.
- Use opacity/transform for 140–240ms transitions. The progress filament may pulse
  only during active work. `prefers-reduced-motion` removes every nonessential
  transition and animation.

## Responsive behavior

- At desktop width, preserve the Flow three-part narrative where content fits.
- Below 900px, stack source, optical path, and capsule in that exact order; Studio
  preserves its mobile navigation and stacks source, editor, then evidence.
- No component relies on clipped overflow to appear responsive. Acceptance uses
  exact CDP device emulation at 1440×960 and 390×844 and asserts no horizontal
  overflow.

## Accessibility and truth gates

- Native controls first; every icon-only action has an accessible name.
- Long work uses progressbar plus live status; focus remains visible and logical.
- Claims and decisions link only to user-authored evidence. Assistant proposals,
  confidence theater, and unsupported benchmark language are forbidden.
- Demo conversations, values, and routes are visibly labeled synthetic. Actual
  telemetry is allowed only when the stored run record can reproduce it.
