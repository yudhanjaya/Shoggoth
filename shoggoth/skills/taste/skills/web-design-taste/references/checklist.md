# Checklist

Go through it line by line before saying the page is done, reading the HTML and CSS you wrote (and the
screenshots, when you could take them). Fix every line that fails, then check again. Report what you could not
check.

- **First screen:** says what is sold, for whom or where, with one hard fact; the hero fills it alone at every
  width; its main button is inside it.
- **One section per screen:** every section one or two screens at 1440x900, its h2 first and top-aligned; no
  neighbour's heading or picture shows in its screen; nothing sparse, no section half empty; the tablet (768x1024)
  too.
- **Equal edges:** every block on the `.wrap` lines or the grid's columns; nothing out to one side; no sideways
  scroll at 320.
- **Every visual draws** at 1440, 1024, 768 and 390; no empty frame, grey placeholder box or broken image.
- **No caption** under or on any picture; credits in one footer line; no placeholder text, "sample" note,
  bracket or link to `#`.
- **The right things for the kind:** outside tech, no effect ground, gradient, glow, loop or count; the product
  big, whole, in three sections at most, a new picture each time; real photographs where they fit, none twice;
  real icons in their colours; a place shows photographs and one type moment.
- **Motion:** every button, link, linked card and linked photograph answers the pointer; nothing tilts; the hero
  enters once; at most one or two moments; nothing fades in on scroll; reduced motion rests with nothing hidden.
- **Contacts:** street and district only; no house number, postcode, coordinates, register or VAT number; no
  phone unless given; no printed email; directions link to an OpenStreetMap search.
- **Keyboard and head:** every control named; alt on pictures; visible labels on fields; headings one level at a
  time; no positive tabindex; the skip link comes first on Tab; the focus ring shows at once and never under the
  header; the menu button says its state; `lang`, title, description and share tags set.
- **One system:** one button pair, one card style, one radius family, one link look; boxes two deep at most; one
  heading scale with its fonts loaded; text contrast 7:1 for reading text, 4.5:1 for muted.
- **Copy:** headings name things; buttons a verb and an object; at most two hero actions; the main action worded
  the same everywhere and never three times on a screen; each fact one wording; assumed facts marked
  `data-assumed`; no ban words, stock lines or residue; devices within their budgets (`copy.md` section 7).
- **Links and forms:** every link lands somewhere real; forms post somewhere real or to a `.example` mailto; a
  success line only after a real send; each error under its own field.
- **Fast:** images sized for their frames (`srcset`, `loading="lazy"` below the fold, `width` and `height` set);
  no layout shift as fonts and images load; at most four live canvases.
- **Phones (390 and 320):** sections on their screens and nothing lying on anything else or under a fixed bar;
  every control outside running text 44px tall; one column, full-width buttons, a full-screen menu.
- **Your eyes:** beside figma.com or x.ai it reads as a professional company's site; nothing tilted, staggered,
  cut or overlapping; the hero is the work, not a mood.
