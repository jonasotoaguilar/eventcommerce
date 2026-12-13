---
version: alpha
name: eventcommerce-ux
description: Target UX flows, screen inventory, and visual contract for the eventcommerce portfolio project.
colors:
  brand-primary: "#2563EB"
  brand-primary-contrast: "#FFFFFF"
  brand-secondary: "#0F172A"
  brand-secondary-contrast: "#F8FAFC"
  success: "#16A34A"
  success-subtle: "#DCFCE7"
  warning: "#D97706"
  warning-subtle: "#FEF3C7"
  danger: "#DC2626"
  danger-subtle: "#FEE2E2"
  info: "#0891B2"
  info-subtle: "#CFFAFE"
  surface: "#FFFFFF"
  surface-muted: "#F1F5F9"
  surface-inverse: "#0F172A"
  text-primary: "#0F172A"
  text-secondary: "#475569"
  text-tertiary: "#94A3B8"
  text-inverse: "#F8FAFC"
  border: "#E2E8F0"
  border-strong: "#CBD5E1"
  focus-ring: "#2563EB"
typography:
  display:
    fontFamily: Inter
    fontSize: 2.25rem
    fontWeight: 700
    lineHeight: 1.2
  heading-lg:
    fontFamily: Inter
    fontSize: 1.875rem
    fontWeight: 700
    lineHeight: 1.25
  heading-md:
    fontFamily: Inter
    fontSize: 1.5rem
    fontWeight: 600
    lineHeight: 1.3
  heading-sm:
    fontFamily: Inter
    fontSize: 1.25rem
    fontWeight: 600
    lineHeight: 1.35
  body:
    fontFamily: Inter
    fontSize: 1rem
    fontWeight: 400
    lineHeight: 1.6
  body-sm:
    fontFamily: Inter
    fontSize: 0.875rem
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: Inter
    fontSize: 0.75rem
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: 0.04em
    fontFeature: "case"
  code:
    fontFamily: "JetBrains Mono"
    fontSize: 0.875rem
    fontWeight: 400
    lineHeight: 1.5
spacing:
  0: 0
  1: 4px
  2: 8px
  3: 12px
  4: 16px
  5: 24px
  6: 32px
  7: 48px
  8: 64px
  9: 96px
rounded:
  none: 0
  sm: 4px
  md: 8px
  lg: 12px
  xl: 16px
  full: 9999px
shadows:
  none: "none"
  sm: "0 1px 2px 0 rgba(15, 23, 42, 0.05)"
  md: "0 4px 6px -1px rgba(15, 23, 42, 0.08), 0 2px 4px -2px rgba(15, 23, 42, 0.04)"
  lg: "0 10px 15px -3px rgba(15, 23, 42, 0.08), 0 4px 6px -4px rgba(15, 23, 42, 0.04)"
breakpoints:
  sm: 640px
  md: 768px
  lg: 1024px
  xl: 1280px
components:
  button-primary:
    backgroundColor: "{colors.brand-primary}"
    textColor: "{colors.brand-primary-contrast}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "{spacing.3} {spacing.4}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text-primary}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "{spacing.3} {spacing.4}"
  status-badge:
    backgroundColor: "{colors.info-subtle}"
    textColor: "{colors.info}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.full}"
    padding: "{spacing.1} {spacing.3}"
  card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.lg}"
    padding: "{spacing.4}"
---

# Design

> **Shopper Storefront and Operator Console Delivered**
> The React/Vite shopper storefront in `frontend/` is delivered: catalog browse/detail, authenticated persisted cart, cart-backed synchronous checkout (`{cart_id}` + fresh `Idempotency-Key` per attempt), and order tracking at `/orders/:id` with the exact five statuses, chronological timeline, and manual refresh rather than live polling. The operator console in `frontend/` is delivered: catalog list including inactive products with product creation, edit, and stock-adjust actions (`/operator/catalog`), order queue with status/date filters and confirm/cancel actions (`/operator/orders`), and payment simulation panel (`/operator/payments`), all behind the `operator` role with on-demand reads and manual refresh rather than live updates. The backend exposes catalog, cart, checkout (inline and `cart_id` shapes), orders HTTP APIs including operator-only confirm/cancel routes, the three operator reads (`GET /api/v1/operator/orders`, `GET /api/v1/operator/catalog`, `GET /api/v1/operator/payments/simulation`), and the delivered five-state event-driven order path. Product scope lives in [PRD.md](./PRD.md), domain vocabulary in [docs/GLOSSARY.md](./docs/GLOSSARY.md), and decisions in the [ADR index](./docs/adr/README.md).

## Overview

The design is built around two ideas: **trustworthy commerce** and **event-status transparency**. Shoppers must always know what happened, what is happening, and what will happen next. Store operators must see the same truth across inventory and orders. The UI favors clear hierarchy, calm feedback, and honest labels over decorative surfaces.

This document owns the target screen map, user flows, visual tokens, component states, and accessibility rules. It does not duplicate event choreography or ADR rationale; those are recorded in the [ADR index](./docs/adr/README.md).

## Flows

### Shopper browse-to-track journey

| Step | Now | MVP Target |
|---|---|---|
| Browse catalog | Catalog list and product detail pages with skeleton loading, retryable error, and empty states | Same (delivered) |
| Add to cart | Cart page with line items, quantities, and subtotal (authenticated, persisted) | Same (delivered) |
| Review checkout | Checkout page reviewing the persisted cart, then submitting `{cart_id}` with a fresh `Idempotency-Key` per attempt | Same (delivered) |
| Place order | `POST /api/v1/checkout` (synchronous, terminal `confirmed`/`cancelled` in one request), surfaced through the checkout form; recoverable errors keep form state | Same commerce path, surfaced through a checkout form (delivered) |
| View order status | Order tracking page at `/orders/:id` with exact five statuses and timeline; manual refresh, no live polling | Same (delivered) |
| Receive result | In-context success, failure, or pending message (cancelled checkouts show cancellation copy, never success copy) | Same (delivered) |

### Store operator inventory-and-order journey

| Step | Now | MVP Target |
|---|---|---|
| Review catalog | Operator catalog screen over `GET /api/v1/operator/catalog`; product creation and edits via the operator `POST`/`PATCH` catalog routes | Operator catalog list with product creation, edit and stock-adjust actions |
| Adjust stock | Inline stock editor with confirmation over the delivered `POST /api/v1/inventory/{product_id}/adjust` route | Inline stock editor with confirmation showing the resulting quantities; stock has no event-log endpoint |
| List orders | Operator queue screen over `GET /api/v1/operator/orders` | Order queue with filters by status and date |
| Confirm or cancel | Operator queue row triggers the delivered operator-only `POST /api/v1/orders/{order_id}/confirm` / `POST /api/v1/orders/{order_id}/cancel` routes | Operator queue row triggers the delivered operator routes |
| Inspect payment decision | Payment simulation panel over `GET /api/v1/operator/payments/simulation` | Payment simulation panel showing deterministic result for inputs |

### Checkout success / failure / pending flow

```mermaid
flowchart TD
    A[Shopper reviews cart] --> B{Inventory available?}
    B -->|Yes| C[Reserve inventory]
    B -->|No| D[Show stock error]
    C --> E{Payment authorized?}
    E -->|Yes| F[Confirm order]
    E -->|No| G[Cancel order]
    E -->|Still waiting| H[Show pending state]
    F --> I[Order confirmed screen]
    G --> J[Order cancelled with reason]
    H --> K[Manual refresh for update]
    K --> E
```

The synchronous `POST /api/v1/checkout` compatibility boundary still returns a terminal `confirmed` or `cancelled` order in one request; the event-driven path separately walks `pending` → `inventory_reserved` → `payment_authorized` → `confirmed`/`cancelled`. The tracker never claims live updates: it offers an honest manual refresh and preserves the last good snapshot when a refresh fails.

## Screen inventory

| Route / screen | Purpose | Persona | Horizon | Empty | Loading | Error | Success |
|---|---|---|---|---|---|---|---|
| Catalog | Browse products, see availability | Shopper | Now (delivered) | No products yet | Skeleton grid | Retry if fetch fails | Results rendered |
| Cart | Review selected items before checkout | Shopper | Now (delivered) | Cart is empty | Spinner overlay | Item unavailable | Ready for checkout |
| Checkout | Review cart lines and totals, place the order | Shopper | Now (delivered) | — | Placing order… | Payment / stock failure | Order placed |
| Order tracking | Follow order status and timeline | Shopper | Now (delivered) | Order not found | Loading timeline | Fetch error | Status + events shown |
| Operator catalog | Create, edit, and stock products | Store Operator | Now (delivered) | No catalog entries | Skeleton list | Create or save failed | Creation, edit, or stock change confirmed |
| Operator orders | Review and act on order queue | Store Operator | Now (delivered) | No orders | Loading queue | Fetch error | Queue rendered |
| Operator payments | Inspect the deterministic payment decision for given inputs | Store Operator | Now (delivered) | Inputs start empty | Simulating… | Simulation failed | Decision rendered |
| Login / Register | Authenticate before protected flows | Shopper | Now (delivered) | — | Authenticating… | Invalid credentials | Logged in |

## Colors

Color intent follows semantic roles, not marketing names.

- **Brand primary** is reserved for the main action and focus ring; it must maintain at least 4.5:1 contrast against white for text.
- **Success / warning / danger / info** carry both a base and a subtle background so status surfaces can be accessible without relying on hue alone.
- **Surface** layers separate content from background: `surface` for cards, `surface-muted` for strips and secondary areas, `surface-inverse` for footer or high-contrast moments.
- **Text** uses three weights: primary for body, secondary for captions, tertiary for metadata.

## Typography

The type scale is designed for scanning.

- **Display** is used once per page for the screen title.
- **Heading lg/md/sm** structure sub-sections without skipping levels.
- **Body** is the workhorse for descriptions, labels, and form copy.
- **Label** is uppercase-styled for buttons, badges, and micro-copy.
- **Code** is used for order IDs, event names, and technical metadata.

## Layout

### Spacing and grid

- Use a 4 px base grid. All spacing tokens are multiples of 4 px.
- Page gutters start at `spacing.4` on mobile and grow to `spacing.6` at `md` and `spacing.8` at `lg`.
- Content max-width is `1280px` centered; reading widths stay under `75ch` for prose.
- Cards and forms use `rounded.lg` and `shadow.md` on elevated surfaces.

### Responsive strategy

- **Mobile first**: every screen works at `320px` width without horizontal scroll.
- **Breakpoints** are `sm: 640px`, `md: 768px`, `lg: 1024px`, `xl: 1280px`.
- Catalog grids go from 1 column on mobile to 2 on `sm`, 3 on `md`, 4 on `lg`.
- Tables become horizontally scrollable containers below `md` rather than being reflowed into cards.
- Forms stack fields on mobile and split into two columns at `lg`.

## States

Every interactive element and status surface defines at least these states:

| State | Visual rule | Interaction rule |
|---|---|---|
| Default | Rest tokens | Focusable, actionable |
| Hover | Slight elevation or background shift | Pointer cursor |
| Focus | `focus-ring` outline, 2 px offset | Visible even for mouse users |
| Active / pressed | Background darkens 8 % | Immediate feedback |
| Disabled | `text-tertiary` on `surface-muted`; no shadow | Not focusable, `aria-disabled="true"` |
| Loading | Spinner replaces or sits beside label | Suppress duplicate submission |
| Empty | Illustration + clear next step | Primary CTA to populate |
| Error | `danger` text + `danger-subtle` background | Recoverable action provided |
| Success | `success` text + `success-subtle` background | Auto-dismiss or explicit close |

### Async status language

Status copy is exact, not friendly-to-a-fault. Use the vocabulary defined in [docs/GLOSSARY.md](./docs/GLOSSARY.md):

- `pending` — order submitted, no reservation result yet.
- `inventory_reserved` — inventory held for the order.
- `payment_authorized` — payment authorized, awaiting confirmation.
- `confirmed` — order reached a successful terminal state.
- `cancelled` — order reached a terminal cancelled state with a reason.

Never describe an unwired consumer or partial backend flow as if it were live in the UI.

## Accessibility

- **WCAG target**: WCAG 2.2 Level AA for color contrast, focus visibility, and form error association.
- **Keyboard / focus**: every interactive element is reachable by Tab; focus order matches visual order; skip link provided on every page.
- **Semantic structure**: one `h1` per page, headings never skip levels, tables use `th`/`scope`, buttons are not links.
- **Live status**: regions with `aria-live="polite"` announce async status changes (`pending` → `inventory_reserved` → `payment_authorized` → `confirmed`) without stealing focus.
- **Reduced motion**: honor `prefers-reduced-motion` by disabling entrance animations and limiting motion to opacity-only transitions.
- **Forms / errors**: every input has an associated `label`; errors are linked with `aria-describedby`; error text explains how to fix, not just what failed.
- **Color independence**: status is never communicated by color alone; icons and text accompany every semantic color.

## Components

Components are described by responsibility and states, not by framework-specific implementation. The delivered shopper UI implements them in React/Vite under `frontend/src/` (auth session, route-guarded pages, `ProductCard`, `CartLineRow`, `CheckoutSummary`, `StatusBadge`, `OrderTimeline`). The delivered operator console implements `OperatorProductCreateForm`, `OperatorOrderRow` and `StockEditor` behind `OperatorRoute` (`/operator/catalog`, `/operator/orders`, `/operator/payments`) with on-demand reads and manual refresh rather than live updates.

- **Button**: primary, secondary, danger, ghost variants; loading state with `aria-busy`.
- **StatusBadge**: maps to `pending`, `inventory_reserved`, `payment_authorized`, `confirmed`, `cancelled`; includes icon + text.
- **ProductCard**: product name linking to the detail page, description, price, and a text availability signal, plus a view-details action to the detail page; empty/loading/error/success states. The card renders no image (`Product` at `backend/app/modules/catalog/domain/entities.py` has no image field) and no add-to-cart action (adding to the cart happens on the product detail page).
- **CartLine**: product snapshot, quantity stepper, remove action, subtotal.
- **CheckoutSummary**: cart lines, totals, place-order CTA, validation errors.
- **OrderTimeline**: chronological event list using the canonical event vocabulary from [docs/GLOSSARY.md](./docs/GLOSSARY.md).
- **OperatorOrderRow**: order id, customer, total, status badge, confirm/cancel actions; disabled when action is in flight.
- **OperatorProductCreateForm**: new-product form over the operator-only `POST /api/v1/catalog` route (id, name, description, price, currency, active), checking the field rules before it submits — required name, numeric non-negative price, 3-letter uppercase currency — so a bad draft fails locally instead of round-tripping to a `422`, with the backend `ProductCreateRequest` still authoritative (`409` for a duplicate id, `422` past its own bounds); a rejected create keeps the draft and the form open, a confirmed create clears it and reloads the catalog read because creation also seeds the inventory row the form cannot know about.
- **StockEditor**: current quantity, signed delta input, explicit save action, and the confirmed adjust result (before and after quantities) stays visible; `backend/app/modules/inventory/api/routes.py` exposes no event-log endpoint, so it never claims a log.

## Do's and Don'ts

- **Do** label every status with the exact event-commerce vocabulary from [docs/GLOSSARY.md](./docs/GLOSSARY.md).
- **Do** show the same order status to the shopper and the operator; a single source of truth builds trust.
- **Do** reserve primary color for the main action on a screen; do not paint every CTA primary.
- **Do** provide an empty state with a clear next action instead of a blank area.
- **Do** present delivered shopper and operator screens in the present tense; keep present-tense claims off undelivered screens.
- **Don't** duplicate backend topology diagrams.
- **Don't** rely on color alone to communicate status; pair it with text and icons.
- **Don't** claim live polling on the tracker or the operator screens; the delivered experience is manual refresh with the last good snapshot preserved on refresh failure.
