# Layout, system and motion

One strict system for the whole page: one grid, one spacing scale, one type scale, one radius family, one button
pair, one card recipe, one hairline, one link look. Never add a second of any of them.

## 1. Base and tokens

```css
*, *::before, *::after { box-sizing: border-box }
html, body { margin: 0 }
html { scroll-padding-top: 0; scroll-behavior: auto }
:root {
  /* palette tokens from palettes.md: --bg --surface --ink --muted --accent --accent-ink */
  --line: color-mix(in srgb, var(--ink) 13%, transparent);   /* the one hairline */
  --nav: 72px; --padt: 120px; --padb: 72px; --gut: 80px; --hpadb: 64px; --bar: 0px;
  --ease: cubic-bezier(.2,.8,.2,1); --ease-enter: cubic-bezier(.22,1,.36,1);
}
@media (max-width: 639px) { :root { --nav: 56px; --padt: 96px; --padb: 48px; --gut: 24px; --hpadb: 24px } }
```

- Viewport meta: `width=device-width, initial-scale=1, viewport-fit=cover`.
- Spacing scale for every margin, gap and padding: 4, 8, 12, 16, 24, 32, 48, 64, 96, 128. Heading to content
  48px (32 on a phone); cards 24px apart (12).
- `.wrap`: `max-width: 1280px` (1200 on a place), `margin: 0 auto`, `padding: 0 var(--gut)`. The tablet gutter
  (640 to 1023) is 48px.
- `.grid`: 12 columns, 24px gap (12 under 640). A wall of photographs is its own grid with a 0 or 2px gap.
- One height per card row and per tile kind across the page.

## 2. One section per screen

- `body` holds only `header.nav`, `main`, `footer.closing` and, on a phone, `nav.actionbar`.
- Every `main > section` and `footer.closing`: `height: calc(var(--h, 1) * 100svh)` with `--h` 1 or 2, padded
  `--padt` above and `calc(var(--padb) + var(--bar))` below. Under 640px non-hero sections use `100lvh`; when
  stacking makes the content taller, set a phone height of its own. Never `min-height` alone, never `dvh`, never a
  third screen, never a height set by script.
- `.wrap` is the section's only in-flow child; the h2 is its first content, top-aligned, never centred
  vertically; one h2 a section.
- Content height decides the screens (one screen at 1440x900 holds about 708px of content, from the h2's top):
  under 360px, merge into the section above or add the picture it lacks; 360 to 708, one screen; 708 to 1,320, cut
  to one screen or split into two sections; 1,320 to 1,608, two screens; more, split.
- Fill at least 55% of the screen. A quote, logo row or FAQ that alone is short joins the section above as its
  last element, with no heading or ground of its own. No strip sections.
- Separate sections by a full-width ground change or by space only: no rules, shadows or inset coloured boxes. A
  list may close each row with the hairline.
- The close and the footer are one section: `footer.closing > .wrap` with row 1 the closing call to action and
  row 2 the link columns and the legal row (brand, current year, Privacy, Terms, the credits line).
- Check the tablet: at 768x1024 the stacked content must still fit its one or two screens; set `--h: 2` for a
  section there in a media query when it does not.

## 3. The hero

- Exactly the first screen (`100svh`), the fixed header over its top; padding-top `calc(var(--nav) + 48px)`,
  padding-bottom `calc(var(--hpadb) + var(--bar))`. Nothing of the next section shows at 1440, 1280, 1024, 820,
  768 or 390.
- Content: an optional one-line notice with a number (changed hours, a delivery cut-off), the h1, the sub-line, at
  most two buttons (one on a place) and the picture. The h1 is at most three lines at every width, never smaller
  than an h2 (28 to 60px on a phone).
- The picture ends inside the hero: a layer behind the words, beside them in a split, or below them only if the
  whole hero ends 24px above its foot. Never a first screen ending on a picture cut by the fold. At 768 the split
  stacks words first, then the picture in what is left, ending whole or clearly bleeding a large photograph.
- Types: a full-bleed still photograph, the product whole on a stage, an inset frame, a statement followed by the
  work. Tech only: a muted inline film with a poster and a pause button, or a 3D hero with a poster first. Never a
  slider, a crossfade, a loader or an entrance that hides words.
- Words on a photograph only in the hero and one closing band, on a calm dark part of the crop or a solid box;
  never with a scrim or gradient over the photograph; never on a place.
- Software and product may dock one row under the hero (real customer logos with permission, or three facts from
  the brief), 96px at most.

## 4. Type

- Tokens: `--t-h1`, `--t-h2`, `--t-h3`, `--t-lead`, `--t-card`, `--t-body` 16px, `--t-small` 14px, `--t-label`
  13px. Use `clamp()` so h1 and h2 scale between phone and desktop.
- Headings in the display face with its negative tracking from `fonts.md`; text in the text face.
- Text people read is 16px or more, line height 1.5 to 1.8, in `--ink` at 7:1 contrast or better. `--muted`
  (4.5:1 or better) only for labels, dates and a heading's grey second sentence. On a place all text is 4.5:1.
- Lines at most 62 characters. Sentence case everywhere; labels 13px at 500, never tracked capitals or small
  caps. Nothing under 13px. Curly quotes; a number never breaks from its unit (`&nbsp;`).
- Highlight by contrast, never by colour: no marker highlights, colour inside a word once a page at most.
- One size per kind of element across the page. Every word is live text, never baked into a picture.

## 5. Colour

- The interface stays 90 to 95% neutral; colour comes from the photographs, the product and real logos. One
  near-black ink (never `#000`) for text, hairlines (13% of it), borders and glyphs.
- One accent at most: the primary button (the only filled accent), the focus ring, links, small marks and one
  brand band; under 3% of a screen elsewhere; its label 4.5:1 on it.
- Three grounds at most: `--bg`, `--surface` and one dark or brand band. Dark pages, dark heroes and gradient
  grounds are tech only.
- Never violet or lavender (hue between about 270 and 330 degrees): move it to blue or rose.

## 6. Radius, buttons, nav, footer, cards

- Radius family on `<html data-radius>`: sharp 4/6/8, soft 8/12/20, round 10/16/24, as `--r-sm`, `--r-md`,
  `--r-lg`; a place uses 0 for photographs and cards and 2px for buttons.
- `.btn--primary` and `.btn--secondary`: 44px high (48 on a place and in the phone bar), 16px label, 24px side
  padding, at most two in a row, full width on a phone. Exactly one filled button marks the main action in any
  view. One look for the page (solid, pill, tonal, arrow or block). Never slanted, gradient, ghost or shadowed
  buttons, or a third style. Text links use `.link`.
- `header.nav`: fixed, full width, `--nav` tall, opaque ground, a hairline under it from the first paint, the same
  at every scroll depth (no blur, transparency, shrink, hide or colour flip). Logo on the left content edge, the
  main button ending on the right one, four to six one-word nouns that never wrap. 640 to 1023: the primary button
  stays beside a 44x44 menu button. Under 640: the menu opens a full-screen sheet with 56px rows; a place adds a
  fixed action bar at the foot (one 48px main action, or two buttons) shown once the hero's button has scrolled
  away; `--bar` is then its height plus `env(safe-area-inset-bottom)` and every bottom padding adds it.
- Footer: link columns with h3 heads and the legal row; `.socials` only when the brief gives accounts.
- Cards: one recipe (`--surface` or a hairline border, `--r-lg`, 24px padding), one height a row, never a box in
  a box. Open tiles for rooms, models and people; `.rows` (a hairline under each) for menus, prices and specs;
  FAQs open in full, no accordion.
- Opening hours: a `<dl class="hours">` of day and time pairs; today's row in weight 500 by script, and the page
  reads right without it. Assumed hours never drive an "open now" line.

## 7. Forms

- Fields 48px high, labels 14px above each field (`<label for>`, never a placeholder in its place), 16px text,
  six fields at most, one column under 640.
- The right field: `type="email"` with `autocomplete="email"`, `autocomplete="name"`, `inputmode="numeric"` for
  a count; `type="tel"` only when the brief asks for a phone.
- Errors on submit, never while typing: `aria-invalid="true"` and the reason in an element under the field named by
  `aria-describedby`; focus moves to the first failed field.
- One status line under the button (`role="status"`): "Sending", then the confirmation or the failure; a failure
  keeps everything typed. A success line only after a real send to the client's form address; a `mailto:`
  stand-in shows none. Never a modal.

## 8. Access and the head

- Every control has a name (an icon-only button gets `aria-label`); every content image has `alt`, decorative
  ones `alt=""`; headings step down one level at a time; no `tabindex` above 0.
- A skip link ("Skip to content") is the first thing in the header, hidden until focused.
- Focus shows at once: a 2px ring in the accent, 2px off the control, never animated, never under the fixed
  header (`scroll-margin-top: var(--nav)`).
- The menu button carries `aria-expanded`.
- `<html lang>` set; a `<title>` "Name: what it is for whom or where" and a one-sentence meta description;
  `og:title`, `og:description`, `og:image` and `twitter:card`; a favicon (the client's logo, else the mark);
  `theme-color` the page ground.

## 9. Motion

Every page moves in three places and nothing else moves:

1. **The hero's entrance,** once on load: the h1 rises line by line (700ms a line, 80ms apart), then the sub-line
   and buttons fade up 12px (520ms, 60ms apart); the picture settles from scale 1.05 to 1 over 1.1s, never hidden.
   Ease `--ease-enter`. Without script, under reduced motion and in print the hero simply stands.
2. **One moment** in a section of its own, with a purpose you can say in a line: on a place, product or service it
   is photo- or type-led (photographs that change in place as you click, a statement that lights up word by word
   as its section scrolls through); shaders and WebGL only on tech. A moment may hold its own section with
   `position: sticky`; nothing else is sticky.
3. **The hover and press layer,** fine pointers only (`@media (hover: hover) and (pointer: fine)`), the same state
   on keyboard focus:

| Part | Motion | Time |
|---|---|---|
| Button | fill steps toward the ink, box up 1px; press 1px down and scale .985 | 150ms in, 120ms out, 90ms press |
| Arrow in a button | moves 3px right | 150 / 120ms |
| Link | a 1px underline draws left to right | 150 / 120ms |
| Card with a link | lifts 2px, border darkens a step | 180 / 120ms |
| Photograph in a link | scales 1.02 to 1.03 inside its frame (`overflow: hidden`) | 600 / 400ms |
| Nav panel | opens after 150ms of hover, fades in with a 6px drop | 200 / 120ms |
| Field | accent border and a 3px soft ring | 140ms |

Move only `transform` and `opacity` (a hover may also change colours); never animate width, height, top, left,
margin or padding. No bounce or overshoot; no rotate, skew, glow or shine sweep. Tech pages may add loops inside a
card's visual (one cycle 2.5 to 4s, resting on the finished picture) and one count in the hero; anything moving
past 5s has a pause button. Under `prefers-reduced-motion: reduce` everything rests and nothing stays hidden.
