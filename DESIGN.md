# FireWatch Design System

> Status: Authoritative UI and UX specification for the FireWatch project.
>
> Scope: Web frontend, responsive web/PWA, and future mobile interfaces.
>
> Product name: **FireWatch**
>
> Primary language: **Thai**

---

## 1. Purpose

This document defines the visual language, interaction rules, component behavior, responsive layout, accessibility requirements, and implementation constraints for FireWatch.

All future UI work must follow this file so that pages created by developers or AI coding agents remain consistent.

This document is the source of truth for design decisions. When an existing screen conflicts with this specification, new work must follow `DESIGN.md` unless the user explicitly approves an exception.

---

## 2. Product Experience

FireWatch is a monitoring and decision-support system for detecting, analyzing, and responding to possible wildfire events.

The interface must feel:

- Trustworthy
- Calm under pressure
- Professional
- Operational rather than decorative
- Easy to scan quickly
- Clear for Thai-speaking users
- Suitable for desktop control rooms and mobile field use
- Data-first and map-first

The interface must not feel like:

- A generic AI-generated template
- A marketing landing page
- A gaming dashboard
- A social media application
- A decorative glass or neon interface

---

## 3. Core Design Principles

### 3.1 Clarity before decoration

Every visual element must help users understand status, risk, location, priority, or the next action.

### 3.2 Calm emergency interface

Critical information must be prominent, but the entire screen must not be red, flashing, or visually aggressive.

### 3.3 Data-first hierarchy

Numbers, risk levels, locations, timestamps, map markers, and action status must be easier to scan than supporting text.

### 3.4 Consistent interaction

The same action must use the same component style, label pattern, and status color everywhere.

### 3.5 Progressive detail

Show the operational summary first. Reveal technical details, AI reasons, satellite values, and history when the user opens an event or detail panel.

### 3.6 Thai-first content

Thai labels are the default. English may be used for accepted technical terms such as AI, FRP, NASA FIRMS, API, and satellite names.

---

## 4. Explicitly Avoid

Do not introduce any of the following unless the user explicitly requests it:

- Gradients
- Glassmorphism
- Frosted-glass cards
- Excessive backdrop blur
- Neon effects
- Large decorative illustrations on operational screens
- Excessive floating cards
- Excessive shadows
- Strong glow effects
- Large animated backgrounds
- Auto-playing decorative animation
- Multiple competing primary buttons
- Generic AI-template layouts
- Inconsistent border radii
- Inline duplicated color values across components
- Risk communicated by color alone

### 4.1 Existing-reference exception

Some early UI reference code may contain a sidebar gradient or translucent blurred header. These are not the preferred FireWatch design direction. New and revised production UI must use solid surfaces and restrained borders instead.

---

## 5. Brand and Naming

Use the product name consistently:

```text
FireWatch
```

Recommended Thai application title:

```text
ศูนย์เฝ้าระวังไฟป่า
```

Recommended supporting description:

```text
ระบบเฝ้าระวังและวิเคราะห์ความเสี่ยงไฟป่าจากข้อมูลดาวเทียม
```

Do not mix `FireWatch`, `ForestWatch AI`, or other product names in the same production interface.

---

## 6. Design Tokens

All reusable visual values must be centralized as CSS variables or design tokens. Components must not independently redefine the same color, radius, shadow, or spacing value.

Recommended token namespace:

```css
:root {
  --fw-color-...;
  --fw-space-...;
  --fw-radius-...;
  --fw-shadow-...;
  --fw-size-...;
  --fw-z-...;
}
```

---

## 7. Color System

### 7.1 Core surfaces

| Token | Value | Usage |
|---|---:|---|
| `--fw-bg` | `#F3F6F5` | Main page background |
| `--fw-surface` | `#FFFFFF` | Cards, panels, modals |
| `--fw-surface-subtle` | `#F8FAF9` | Table headers, secondary areas |
| `--fw-text` | `#173129` | Primary text |
| `--fw-text-muted` | `#6E817A` | Secondary text |
| `--fw-border` | `#DFE7E3` | Borders and dividers |

### 7.2 Brand colors

| Token | Value | Usage |
|---|---:|---|
| `--fw-primary` | `#176B4D` | Primary actions, selected navigation |
| `--fw-primary-hover` | `#0F513A` | Primary hover/pressed state |
| `--fw-primary-soft` | `#E8F4EF` | Selected backgrounds, soft emphasis |

Use a solid primary color. Do not use brand gradients.

### 7.3 Semantic colors

| Meaning | Main | Soft background |
|---|---:|---:|
| Critical / Danger | `#D83A3A` | `#FFF0F0` |
| High / Warning | `#E59A18` | `#FFF7E7` |
| Information / Medium | `#2474D8` | `#EDF5FF` |
| Success / Normal | `#2C9A62` | `#EAF7F0` |
| Neutral / Disabled | `#7B8782` | `#F1F4F3` |

### 7.4 Risk levels

FireWatch risk levels must use one shared mapping throughout cards, tables, map markers, legends, badges, and detail panels.

| Risk | Thai label | Color role |
|---|---|---|
| `critical` | วิกฤต | Danger red |
| `high` | สูง | Warning orange |
| `medium` | ปานกลาง | Information blue |
| `low` | ต่ำ | Success green |
| `watch` | เฝ้าระวัง | Neutral amber/gray |

Every risk indicator must include at least one non-color signal:

- Text label
- Icon
- Shape
- Pattern
- Accessible name

---

## 8. Typography

### 8.1 Font stack

Use:

```css
font-family: "Noto Sans Thai", "Segoe UI", Tahoma, sans-serif;
```

Do not mix multiple decorative fonts.

### 8.2 Weight rules

| Usage | Weight |
|---|---:|
| Page title | 800–900 |
| Section title | 700–800 |
| Body | 400–500 |
| Button | 700–800 |
| Table header | 700–800 |
| Numeric KPI | 800–900 |
| Muted metadata | 400–600 |

### 8.3 Type scale

| Role | Desktop | Mobile |
|---|---:|---:|
| Page title | 20–24 px | 18–20 px |
| Section title | 16–18 px | 15–17 px |
| Card KPI | 28–32 px | 22–26 px |
| Body | 14–16 px | 14–16 px |
| Table | 13–15 px | 13–14 px |
| Caption / metadata | 11–13 px | 11–13 px |
| Button | 13–15 px | 14–16 px |

Avoid body text smaller than 14 px on mobile unless it is nonessential metadata.

### 8.4 Numeric presentation

- Use tabular numerals where supported.
- Include units directly next to values, such as `31.4 MW`.
- Do not rely on unexplained abbreviations.
- Dates and times must follow one consistent Thai format.

---

## 9. Spacing System

Use a consistent 4 px base scale.

| Token | Value |
|---|---:|
| `--fw-space-1` | 4 px |
| `--fw-space-2` | 8 px |
| `--fw-space-3` | 12 px |
| `--fw-space-4` | 16 px |
| `--fw-space-5` | 20 px |
| `--fw-space-6` | 24 px |
| `--fw-space-8` | 32 px |
| `--fw-space-10` | 40 px |

Recommended usage:

- Control internal spacing: 8–12 px
- Card padding: 14–20 px
- Grid gap: 12–16 px
- Page padding desktop: 22–24 px
- Page padding mobile: 14–16 px
- Section separation: 16–24 px

Do not use random spacing values unless required by map geometry or a third-party library.

---

## 10. Borders, Radius, and Shadows

### 10.1 Borders

Use a 1 px solid border with `--fw-border` for cards, controls, tables, and dividers.

Borders are preferred over heavy shadows for separating surfaces.

### 10.2 Radius

| Component | Radius |
|---|---:|
| Inputs and compact buttons | 10–12 px |
| Standard cards | 14–16 px |
| Large map/detail panels | 16–20 px |
| Modal | 18–20 px |
| Status pill | 999 px |

The same component type must use the same radius across all pages.

### 10.3 Shadows

Use shadows only when necessary to establish layering.

Recommended card shadow:

```css
box-shadow: 0 12px 28px rgba(26, 55, 45, 0.08);
```

Rules:

- Normal cards may use no shadow or one subtle shared shadow.
- Sticky headers should use a border before a shadow.
- Modals may use a stronger shadow.
- Do not apply shadows to every control.
- Do not use colored glow effects.

---

## 11. Application Layout

### 11.1 Desktop structure

Recommended layout:

```text
Sidebar | Main content
        | Top header
        | Summary
        | Map workspace + detail panel
        | Event table
```

Recommended values:

- Sidebar width: 250 px
- Detail panel width: 320–360 px
- Top header height: approximately 72–76 px
- Page padding: 22–24 px
- Main content must use `min-width: 0` to prevent overflow.

### 11.2 Sidebar

- Use a solid dark-green background.
- Keep navigation vertically grouped.
- Highlight one active item clearly.
- Use icons with text labels.
- Do not use gradients.
- Do not hide essential navigation labels on desktop.
- Show current system state in a compact footer area.

### 11.3 Top header

- Use a solid or nearly solid white surface.
- Use a bottom border.
- Avoid strong blur and glass effects.
- Display page title, optional subtitle, and page-level actions.
- Allow only one primary action per page header.

### 11.4 Content width

Operational dashboards may use the full available width. Do not force a narrow marketing-page container.

---

## 12. Responsive Breakpoints

Use the existing responsive direction as the baseline:

| Breakpoint | Purpose |
|---|---|
| `<= 1220 px` | Reduce detail-panel width and convert 4 KPI cards to 2 columns |
| `<= 980 px` | Collapse sidebar into an off-canvas menu and stack workspace columns |
| `<= 680 px` | Apply mobile padding, compact controls, and mobile-specific stacking |

### 12.1 Tablet behavior (`<= 980 px`)

- Sidebar becomes off-canvas.
- Mobile menu button becomes visible.
- Map and detail panel stack vertically.
- Sticky detail panel becomes a normal-flow section.
- Touch targets remain at least 44 px high where possible.

### 12.2 Mobile behavior (`<= 680 px`)

- Content padding: 14–16 px.
- Hide nonessential subtitle text when space is limited.
- Hide secondary header actions before hiding the primary action.
- KPI cards may remain two columns only when labels fit without clipping; otherwise use one column.
- Filters stack to full width.
- Modal option groups become one column.
- Detail actions become one column.
- Tables use horizontal scrolling or a dedicated mobile-card representation.
- Never scale the entire page down to fit.

---

## 13. Components

## 13.1 Buttons

### Primary button

Use for the single most important action in the current context.

Examples:

- เพิ่มเขตพื้นที่
- ส่งทีมตรวจสอบทันที
- บันทึก

Style:

- Solid primary green
- White text
- Strong but not fluorescent
- Clear hover and pressed state

### Secondary button

Use for neutral or supporting actions.

Examples:

- อัปเดตข้อมูล
- ยกเลิก
- ดูทั้งหมด

Style:

- White or subtle surface
- Border
- Primary text color

### Danger button

Use only for destructive or critical confirmation actions.

Examples:

- ยืนยันเหตุไฟ
- ลบเขตพื้นที่

Do not use danger styling for ordinary navigation.

### Icon button

- Minimum interactive size: 40–44 px.
- Must have `aria-label` when no visible text is present.
- Use a border or clear hover state.

### Button rules

- Do not place several primary buttons next to each other.
- Button text must describe the action.
- Do not use vague labels such as “ตกลง” when a specific action is available.
- Disabled buttons must remain readable and clearly inactive.

---

## 13.2 Inputs and Forms

- Inputs, selects, and textareas must use the same font as the application.
- Use visible labels above controls.
- Do not rely on placeholder text as the only label.
- Focus state must use a visible border and focus ring.
- Validation errors must include text, not only red borders.
- Required fields must be clearly indicated.
- Keep forms grouped by task rather than database table structure.

Recommended focus style:

```css
border-color: #73A995;
box-shadow: 0 0 0 3px rgba(23, 107, 77, 0.10);
```

---

## 13.3 Cards and Panels

Use cards only to group related operational information.

Valid uses:

- Summary KPI
- Map container
- Selected-event detail
- Event list
- Alert explanation

Avoid:

- One card per small text line
- Multiple nested floating cards
- Decorative cards with no functional grouping

Cards must use a shared surface, border, radius, and shadow token.

---

## 13.4 Summary Cards

Each summary card should contain:

- Short label
- Large value
- Optional supporting comparison/status
- One supporting icon

Rules:

- The value must be the strongest element.
- The icon must not compete with the value.
- Semantic color must match the data meaning.
- Do not display a trend without defining its comparison period.

---

## 13.5 Status Badges and Risk Pills

- Use rounded pills for compact status labels.
- Keep labels short.
- Use one centralized risk/status mapping.
- Include a dot or icon only when it improves scanning.
- Ensure contrast is sufficient.

Examples:

- วิกฤต
- สูง
- กำลังวิเคราะห์
- แจ้งเร่งด่วน
- เฝ้าระวัง
- ปกติ

---

## 13.6 Tables

Tables are appropriate for event history and operational records.

Rules:

- Use a subtle table-header background.
- Keep column labels concise.
- Align numeric values consistently.
- Use row hover only on interactive rows.
- Provide keyboard focus for clickable rows.
- Do not make an entire row clickable without an accessible action indication.
- Minimum desktop table width may use horizontal scrolling.
- Important mobile workflows should not depend solely on a very wide table.

Recommended desktop cell spacing:

- Horizontal padding: 14–16 px
- Vertical padding: 12–14 px
- Font size: 13–15 px

---

## 13.7 Modals

Use modals for short, focused tasks such as adding or editing a monitoring zone.

Rules:

- Width should be constrained, approximately 520–600 px on desktop.
- Maximum height must fit within the viewport.
- Body may scroll; header and actions should remain understandable.
- Provide an explicit close button with accessible name.
- Escape key and backdrop behavior must be intentional.
- Primary and secondary actions must be clearly separated.
- Avoid large multi-step workflows inside one modal.

---

## 13.8 Banners and Notices

Use banners for system-wide information, demo warnings, outages, or important limitations.

The demo-data notice must clearly state when satellite and AI results are simulated.

Banners must not look like primary action cards.

---

## 14. Map Design

The map is a primary operational surface, not a decorative background.

### 14.1 Base map

- OpenStreetMap or another approved provider may be used.
- Attribution must remain visible.
- Map controls must not cover critical information.
- Zoom controls should remain reachable on desktop and mobile.

### 14.2 Pilot-area boundary

Recommended style:

- Primary green outline
- Light green transparent fill
- Dashed outline when representing an administrative or sample boundary
- Low fill opacity so map labels remain visible

### 14.3 Monitoring zones

Use a stable color mapping by area type.

Recommended initial mapping:

| Zone type | Color |
|---|---:|
| Forest | `#2D8A57` |
| Factory | `#7B7D85` |
| Community | `#2E7DD7` |
| Agriculture | Dedicated centralized token |
| Waste/burning site | Dedicated centralized token |
| Other | Neutral centralized token |

These values must be centralized. Do not repeat the same hex values independently in map code, legends, controls, and CSS.

### 14.4 Hotspot and event markers

Markers must communicate risk clearly.

- Critical: red marker with restrained pulse only when necessary
- High: orange marker
- Medium: blue marker
- Low: green marker
- Selected marker: clear outline, size, or halo difference

Animation rules:

- Only critical active events may pulse.
- Pulse duration should be slow and restrained.
- Respect `prefers-reduced-motion`.
- Never animate all markers continuously.

### 14.5 Map legend

- Always show the meaning of marker and zone colors.
- Use text labels next to swatches.
- Keep the legend compact and wrap on small screens.
- Legend colors must come from the same token source as the map layers.

### 14.6 Popups

Map popups should show only the information needed to decide whether to open the full event detail:

- Event name
- Risk level
- AI score or priority
- Location
- Clear instruction or action

Avoid placing full technical analysis inside a popup.

---

## 15. Event Detail Panel

The selected-event panel should use this order:

1. Event title and event ID
2. Risk level and current status
3. Location and detection time
4. Satellite measurements such as FRP
5. AI score and confidence
6. Reasons for alerting
7. Recommended or available actions

The detail panel must clearly distinguish:

- Satellite observations
- Rule-engine results
- AI predictions
- Human confirmation
- Final operational status

Never present an AI probability as confirmed fact.

---

## 16. Interaction and Motion

### 16.1 Motion rules

- Use motion only to communicate state or navigation.
- Standard transition duration: 150–250 ms.
- Map fly-to may be used when selecting an event.
- Avoid large bouncing, spinning, or decorative motion.
- Respect the user’s reduced-motion preference.

Recommended reduced-motion behavior:

```css
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
    scroll-behavior: auto !important;
  }
}
```

### 16.2 Feedback

Every user action must provide a clear result:

- Loading
- Success
- Validation error
- Request error
- No permission
- Offline

Do not leave buttons appearing active after an action has completed.

---

## 17. Application States

Every data-driven screen must define the following states.

### 17.1 Loading

- Use skeletons for tables/cards when useful.
- Use a small spinner for compact actions.
- Preserve layout to reduce shifting.
- Include a readable loading label for important operations.

### 17.2 Empty

Explain:

- What is empty
- Why it may be empty
- What the user can do next

Example:

```text
ยังไม่พบจุดความร้อนในช่วงเวลาที่เลือก
```

### 17.3 Error

- State what failed in user language.
- Provide retry when appropriate.
- Keep technical details out of the main message.
- Log technical details separately.

### 17.4 Offline

- Clearly show that data may be outdated.
- Display the time of the last successful update.
- Disable actions that require a connection.

### 17.5 Permission denied

- Explain which action is unavailable.
- Do not reveal inaccessible sensitive data.

### 17.6 API unavailable

Do not silently replace failed real API data with mock data in production.

If fallback data is displayed, it must be visibly labeled as demo, cached, or simulated data.

---

## 18. Accessibility

FireWatch must target WCAG 2.1 AA practices where practical.

Requirements:

- Sufficient color contrast
- Visible keyboard focus
- Logical tab order
- Semantic headings
- Labels for form controls
- `aria-label` for icon-only buttons
- Accessible names for map controls
- Risk not communicated by color alone
- Text alternatives for meaningful icons
- Touch targets approximately 44 × 44 px where possible
- No essential information shown only on hover
- Tables must remain understandable with assistive technology
- Dialogs must manage focus correctly

---

## 19. Content and Microcopy

### 19.1 Tone

Use language that is:

- Clear
- Direct
- Professional
- Calm
- Actionable

Avoid dramatic or speculative wording.

### 19.2 AI wording

Preferred:

```text
ระบบประเมินว่ามีแนวโน้มเป็นไฟป่า 87%
```

Avoid:

```text
นี่คือไฟป่าแน่นอน
```

### 19.3 Time and freshness

Always make data freshness visible for operational data.

Examples:

- อัปเดตล่าสุด 13:45 น.
- ข้อมูลดาวเทียมรอบ 13:30 น.
- รอตรวจสอบโดยเจ้าหน้าที่

---

## 20. Static UI Text, Configuration, and Runtime Data

### 20.1 Acceptable static UI text

Examples:

- ภาพรวม
- ช่วงเวลา
- ระดับความเสี่ยง
- ยกเลิก
- บันทึก

### 20.2 Configuration

These values should be centralized and eventually provided by configuration or backend data where appropriate:

- Pilot province and district
- Default map center and zoom
- Area-type options
- Risk definitions
- Zone colors
- Tile provider
- Feature flags

### 20.3 Runtime data

These values must eventually come from the backend API:

- Hotspot counts
- Fire events
- Detection time
- Coordinates
- Satellite source
- FRP
- AI scores
- Alert status
- Monitoring zones
- Notification state

### 20.4 Mock data

Mock data is allowed during early development only when:

- Stored in a clearly named mock module
- Clearly labeled in the UI
- Not silently mixed with real API data
- Easy to replace with services later
- Free of secrets or production credentials

---

## 21. Implementation Rules

### 21.1 Centralize tokens

Colors, spacing, radii, shadows, z-index values, risk mappings, and zone mappings must have one authoritative source.

### 21.2 Avoid inline design values

Do not add inline styles for reusable design rules.

Inline values are acceptable only for runtime geometry or third-party map data when they cannot reasonably be represented by a class or token.

### 21.3 Component reuse

Before creating a new button, badge, card, modal, table, or form style, check whether an existing shared component can be reused or extended.

### 21.4 CSS organization

Preferred approach:

- Shared global tokens
- Component-scoped styles
- Shared primitives for buttons, forms, badges, cards, and states
- No duplicated risk-color maps across files

### 21.5 No unrelated visual changes

When asked to modify one component, do not redesign unrelated screens or introduce additional visual systems.

---

## 22. Future Mobile Application

The future mobile application should preserve the same:

- Color roles
- Typography hierarchy
- Risk language
- Status mapping
- Button priority
- Map marker meaning
- Error and offline behavior

Mobile screens may change layout, but must not create a separate visual identity.

Field-use priorities:

- Large touch targets
- Fast access to current alerts
- Readable map markers outdoors
- Offline awareness
- Clear location-permission states
- Minimal typing

---

## 23. Design Review Checklist for Claude Code

Before completing any UI task, Claude Code must verify all items below.

### Scope

- [ ] I worked only inside the FireWatch project.
- [ ] I changed only files required by the request.
- [ ] I did not redesign unrelated screens.

### Consistency

- [ ] I read `DESIGN.md` before making UI changes.
- [ ] I reused existing components where appropriate.
- [ ] I used centralized design tokens.
- [ ] I did not duplicate risk or zone colors.
- [ ] I did not add a new gradient or glassmorphism effect.
- [ ] I kept the FireWatch product name consistent.

### Responsive behavior

- [ ] Desktop layout remains usable.
- [ ] Tablet/off-canvas navigation remains usable.
- [ ] Mobile layout has no unintended horizontal page overflow.
- [ ] Controls remain large enough for touch.
- [ ] Tables and maps remain accessible on small screens.

### Accessibility

- [ ] Keyboard focus is visible.
- [ ] Icon-only buttons have accessible labels.
- [ ] Risk is not communicated only through color.
- [ ] Form fields have visible labels.
- [ ] Text contrast remains sufficient.
- [ ] Motion respects reduced-motion preferences.

### Application states

- [ ] Loading state is defined.
- [ ] Empty state is defined.
- [ ] Error state is defined.
- [ ] Offline/API-unavailable behavior is not misleading.
- [ ] Real and mock data are clearly distinguished.

### Verification

- [ ] Lint passes.
- [ ] Tests pass where available.
- [ ] Production build passes.
- [ ] Browser console has no application errors.
- [ ] No unrelated files were modified.

---

## 24. Approval Rule

Any intentional exception to this design system must be explicitly approved by the user before implementation.

When requirements are unclear, preserve the current approved FireWatch interface and make the smallest possible change.
