# Design System: AI Review Agent

Dark operations console for a self-hosted review hub.

## Pattern

Split ops layout: left nav, dense main tables and forms. Status chips for job and connection state. No marketing hero.

Product match: Developer Tool / IDE. Style: Data-Dense Dashboard + Dark Mode + Swiss hierarchy. Glassmorphism was rejected because this is an internal ops console, not a marketing dashboard.

## Tokens

| Token | Value |
|---|---|
| `--color-primary` | `#1E293B` |
| `--color-on-primary` | `#FFFFFF` |
| `--color-secondary` | `#334155` |
| `--color-accent` | `#22C55E` |
| `--color-on-accent` | `#0F172A` |
| `--color-background` | `#0F172A` |
| `--color-foreground` | `#F8FAFC` |
| `--color-card` | `#1B2336` |
| `--color-muted` | `#272F42` |
| `--color-muted-foreground` | `#94A3B8` |
| `--color-border` | `#475569` |
| `--color-destructive` | `#EF4444` |
| `--color-on-destructive` | `#0F172A` |
| `--color-ring` | `#F8FAFC` |
| `--sidebar-width` | `240px` |
| `--radius-control` | `6px` |
| `--radius-card` | `8px` |
| `--space-1` | `4px` |
| `--space-2` | `8px` |
| `--space-3` | `12px` |
| `--space-4` | `16px` |
| `--space-5` | `24px` |
| `--motion-fast` | `160ms` |

## Typography

Fira Sans for UI, Fira Code for ids/SHA. Self-hosted under `app/static/fonts/` because the hub CSP is `default-src 'self'`. Fallback: Segoe UI, Consolas.

## Rules

- Contrast ≥ 4.5:1
- Touch targets ≥ 44×44px on labels and buttons; checkboxes stay native size inside the label hit area
- Visible `:focus-visible` ring
- `prefers-reduced-motion`
- SVG icons only, no emoji
- Active nav state with `aria-current="page"`
- Responsive at 375 / 768 / 1024 / 1440
- One primary CTA per screen
- Logout is a secondary action, separated from primary nav
