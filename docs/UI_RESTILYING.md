Redesign the existing AI Assistant & RAG workspace UI into a super-modern, minimalist, high-craft interface inspired by Linear, Raycast, and Claude. Keep all existing functionality, layout structure, and data intact, while overhauling the visual design system, spacing, typography, and micro-interactions.

### 1. Design System & Color Tokens
Replace heavy borders, drop shadows, and saturated blue blocks with subtle luminance layering and hairline `1px` dividers:
- **Canvas & Surfaces (Dark Mode Default, plus clean Light Mode toggle):**
  - Primary App Background: `#09090B`
  - Left Sidebar & Right Inspector Surface: `#0E0E11`
  - Elevated Interactive Elements / Cards: `#141418`
  - Hover Surface: `#1C1C22`
- **Borders & Hairlines:**
  - Subtle Structural Divider: `1px solid rgba(255, 255, 255, 0.07)`
  - Active / Focus Border: `1px solid rgba(255, 255, 255, 0.16)`
- **Typography:**
  - Primary Sans: `Inter` (clean geometric sans-serif with `-0.02em` tracking on headings).
  - Monospace (for file names, chunk indices, and metadata): `JetBrains Mono` with `tabular-nums`.
  - Text Colors: Primary `#F4F4F6`, Secondary `#A1A1AA`, Muted `#63636E`.
- **Restrained Accent Palette:**
  - Primary Accent (active states, citation badges, send button): `#6366F1` (Indigo) with subtle translucent fills (`rgba(99, 102, 241, 0.12)`).
  - Highlighted RAG Passage: Soft indigo/amber tint (`rgba(99, 102, 241, 0.14)`) with a `2px solid #6366F1` left border—never solid neon blue text highlights.

### 2. Layout & Structural Refinements
Preserve the three-pane workspace (`Sidebar` | `Main Chat Thread` | `Documents Inspector`) while reducing visual clutter:
- **Left Navigation Rail (`240px`, collapsible):**
  - Replace bulky icons and boxed active pills with quiet `8px` rounded items, refined `1.5px` stroke icons, and a subtle active indicator (`#18181D` fill + `#F4F4F6` text).
  - Keep sections clean: Brand header (`AskMe`), primary navigation (`AskMe`, `Documents`), `Recent chats` with a minimal `+` action button, and a compact user profile footer (`Demo Full Access`).
- **Top Header Bar (`48px` height):**
  - Minimal breadcrumb (`Sidebar Toggle` | `Chats / chat_rag`) on the left.
  - Right controls: Subtle theme switcher and a clean `Documents` toggle pill showing the active source count badge.
- **Main Chat Canvas:**
  - Center the conversation column (`max-width: 720px`) with generous vertical breathing room (`32px` between turns).
  - **User Prompt:** Replace the large bright blue `#3B82F6` bubble with a refined, right-aligned surface pill (`#18181D`, `1px solid rgba(255,255,255,0.08)`, `16px` radius) and crisp `#F4F4F6` text.
  - **Assistant Response:** Open typographic layout directly on the `#09090B` canvas (no outer card box), clear H1/H2 hierarchy (`22px` semi-bold title), `15px` body text with `1.65` line-height, and clean bullet lists.
  - **Inline Citations:** Style citation markers (`[3]`, `[4]`, etc.) as compact monospace pills (`20px` height, `rgba(99, 102, 241, 0.14)` fill, `#818CF8` text) that hover smoothly.
- **Floating Glass Composer (Bottom Center):**
  - Dock a floating, backdrop-blurred (`blur(16px)`) input bar (`max-width: 720px`, `16px` radius, `1px solid rgba(255,255,255,0.1)`) over the bottom of the chat stream with a soft top fade mask.
  - Place a minimal `+` attachment button on the left and a crisp circular/rounded send button on the right.
  - Keep the disclaimer caption (`Keep in mind that AskMe uses AI. Always double check important information.`) ultra-subtle (`11px`, `#52525B`) beneath the composer.

### 3. Right "Documents List" RAG Inspector (`380px–420px`)
- **Header & Source Selector:**
  - Clean header (`Documents list` + muted subtitle) with a collapse button (`»`).
  - Sleek document selector pill showing the file icon, monospace filename (`Destination_Guide_London.docx`), and matched chunk summary.
- **Document Reader & Highlighting:**
  - Render the document excerpt in a spacious, distraction-free reading container with comfortable padding (`20px`), `14px` text, and `1.7` line-height.
  - Style the active referenced passage with a subtle tinted background (`rgba(99, 102, 241, 0.12)`), a `2px` left accent bar, and a small floating `Chunk #4` badge—eliminating harsh full-line blue background highlights.
- **Chunk Pagination Footer:**
  - Replace bulky square buttons with a sleek horizontal segmented bar of compact monospace chunk pills (`1`, `3`, `4`, `5`, `6`, `7`, `9`, `14`) where the active chunk is highlighted with `#6366F1`.

### 4. Interactive Behaviors to Wire Up
- Clicking any inline citation badge (`[3]`, `[4]`, etc.) in the assistant response automatically opens the Documents drawer (if collapsed), switches to the corresponding chunk in the pagination bar, smoothly scrolls the passage into view, and applies a brief focus pulse.
- Clicking chunk numbers in the bottom pagination bar updates the highlighted passage in the document reader.
- Ensure smooth `180ms cubic-bezier(0.16, 1, 0.3, 1)` transitions when collapsing/expanding the left sidebar or right documents drawer.