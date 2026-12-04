---
name: web-design-taste
description: >-
  Builds websites that look made for the client by a good studio, not by a template or a model: plain copy that
  names what is sold, one strict design system, one section per screen, equal edges, real photographs and real
  product UI, a hero that enters once, quiet hover motion, and a checklist the page must pass. Use it whenever you
  build, design, redesign, restyle, polish or review a landing page or company, product, shop, cafe, hotel,
  studio, SaaS, AI, developer-tool or game site, as plain HTML/CSS or inside React, Next.js, Vue, Svelte, Astro or
  Tailwind, or when someone says a page looks generic, templated or "AI-made".
---

# Web design taste

Build the website a good company would ship: it says plainly what is sold, shows the real thing on every screen,
and looks made for this client. figma.com and x.ai are the bar: calm, exact, one idea a screen, the product itself
doing the selling.

This is tasteskill 2.5 by Leonxlnx (MIT), rewritten for Shoggoth without its image library and checking scripts.
You make the choices its scripts made, from the tables in `references/`, and you check the page against
`references/checklist.md` yourself.

Read before the first page: `references/copy.md` and `references/layout.md`. Pick from `references/palettes.md`
and `references/fonts.md`. Finish with `references/checklist.md`.

## House rules

These win over everything else here.

1. **No caption or description under any picture.** Photo credits go in one footer line.
2. **Every visual renders,** at 1440, 1024, 768 and 390 wide. Never an empty frame or a grey box waiting for a
   picture.
3. **One section per screen:** the hero alone on the first screen; every other section exactly one or two
   screens tall at 1440x900, with no next heading peeking in.
4. **Equal left and right content edges.** Everything sits on the page's one container or its grid columns.
5. **Quiet motion everywhere it is touched:** a linked card lifts 2px, a photo zooms 1.02 inside its frame,
   buttons step on hover and press on click, underlines draw. The hero enters once on load. Nothing fades in on
   scroll, nothing tilts, no carousels or timed tabs.
6. **Real photographs where they fit,** never mood stock; real product UI built in HTML for software.
7. **Real icons in their real colours** for real products and tools. Never a drawn look-alike of a logo.
8. **Effects only for technical subjects.** Shader grounds, glows, gradients, dark heroes and big animated
   scenes belong to software, AI, developer tools, gaming, fintech and hardware, never to a cafe, bakery,
   guesthouse or shop: those get photographs, flat colour and type.
9. **Contacts:** street and district only (no house number, postcode or coordinates); no register or VAT
   numbers; no phone number unless the brief gives one; email addresses on `.example` until the client gives one.

## 1. The kind of business decides everything

Write the kind on the plan's first line.

| Brief | Kind |
|---|---|
| App, SaaS, AI, developer tool, fintech app, a studio selling its own software | software |
| A game | gaming |
| Hardware or a tech device (a drone, a robot arm, a keyboard) | tech |
| Any other physical product or brand (a chair, a bike, coffee beans sold online) | product |
| People are hired: clinic, law firm, agency, creative studio, a trade | service |
| People come to it: cafe, bar, bakery, restaurant, guesthouse, hotel, shop, gym, local studio | place |

A maker that also opens its door (a ceramics studio, a bakery with a web shop) is a **place**. "Tech" below means
software, gaming or tech; everything else is "other". Effects, animated loops, counters, CSS gradient grounds and
dark pages are tech only. Other pages are photographs, flat colour, type, real icons, the hero's entrance and the
hover layer.

## 2. The page plan by kind

- **Place.** Photographs lead: 12 to 20 on a full page, 8 to 12 on a compact one; fewer than 8 good photographs
  means a short page of about three screens. The hero is a photograph whenever one fits (a remote place: its
  landscape). The visit block (street, district, hours, how to get there) on screen two, then the offer, the
  place, orders or booking. Flat grounds, square photographs, one button style, a fixed action bar on phones. One
  type moment (the name or the address set very large). No effect, gradient, loop, diagram or tab.
- **Product and service.** Photographs lead: the product, the people, the rooms, the work, two or more a screen on
  a product page. Flat grounds and one brand band. A physical product without photographs is still shown in
  photographs: licensed stand-ins of the same kind of thing (section 3), each listed in the report. Never a
  drawing, mood stock or a set of props in its place.
- **Every product page:** the product big where it stands whole, never mid-size in a grey rounded panel; a
  different picture in each section, never one view twice; every headline promise pictured (a family bike shows
  the child seat); every colour option shown once.
- **Tech.** The client's own subject leads at true size. Software: its own UI built as live HTML showing what it
  works on (a code-review tool: a red and green diff with its Accept button) in one app window frame, never a
  generic dashboard. Hardware: its photographs, else stand-ins of its kind. A game: its name and genre in the h1,
  its world as full-bleed key art. 60 to 80 words a screen outside the UI mocks. At most one effect (a shader or
  gradient ground in the hero, or one 3D part) and at most four live WebGL canvases.
- **One object never carries the page.** The product or hero object leads the hero and two more sections at
  most; something else carries the rest: the product in use, its parts close up, a diagram card, a type moment.
- **The client's own assets get slots** that read finished now: a real `<video>` with a poster, screenshots,
  key art, each named in a comment for the client's file.

## 3. Pictures and icons, without a library

1. **The client's own** photographs, named in the brief, first.
2. **Licensed stand-ins** when the client has none and you can reach the web: Wikimedia Commons photographs (CC0,
   CC BY, CC BY-SA or public domain, 1600px wide or more). Search the subject in two or three plain words
   ("bakery counter", "cargo bicycle", "pottery wheel"):
   `https://commons.wikimedia.org/w/api.php?action=query&format=json&generator=search&gsrnamespace=6&gsrsearch=<words>&gsrlimit=20&prop=imageinfo&iiprop=url|extmetadata&iiurlwidth=1600`.
   Keep a result only when it is sharp, in plain colour, with no readable name or logo of another business and no
   face passed off as the client's staff or customers. Download the files into the project (never hotlink), write
   new alt text, and list each one in the report as a stand-in with the photograph the client should shoot.
   Credits go in one footer line: "Photographs via Wikimedia Commons" opening the list of authors and licences.
3. **Nothing:** the real UI, or type set large. Never a near fit, a grey box, a gradient blob or a drawn
   illustration in a photograph's place.

Icons: a real product's or tool's icon comes from its press kit or the Simple Icons set in its brand colour,
saved as a local SVG. Interface glyphs (arrows, menu, close) are simple 1.5px line icons in the ink colour.
Fonts: Google Fonts, self-hosted when the stack allows.

## 4. The run

1. **Read the brief.** Write down the kind, what is sold, who buys it, the one main action (the transaction:
   Book a room, Order a cake, Start a free trial; a place with neither: Get directions) and the real material:
   logo, screens, photographs, prices, address, hours.
2. **Write all the copy first,** by `references/copy.md`: the fact sheet, the voice, then every word on the
   page. The h1 names the category and the buyer or the place; one hard fact on the first screen; a noun in every
   heading; buttons are a verb and an object. Nothing is invented but a coined name and, on a place, plausible
   hours and prices, each marked `data-assumed` and listed in the report.
3. **Plan the page as screens.** Line 1: the kind. Line 2: the palette (one sentence on why it fits the trade),
   the font pairing, the radius, the button look. Then one line per section: its id, its one idea, its picture,
   its height (1 or 2 screens, from its content: `references/layout.md`), and the one motion it has, if any, with
   its purpose.
4. **Choose by the tables, not by habit.** Take the first palette in `references/palettes.md` whose trades
   include the client's and that you have not used in this conversation; the client's own colours (a logo, a
   painted shopfront) replace it. Take a font pairing from `references/fonts.md` that scores 3 for the kind and
   fits the mood. Radius: sharp (4/6/8) for fintech and developer tools, soft (8/12/20) by default, round
   (10/16/24) for consumer apps, square photographs and 2px buttons on a place. Button look: one of solid, pill,
   tonal, arrow or block for the whole page. Never violet or lavender anywhere in the page's own design.
5. **Build** with one stylesheet of tokens (`references/layout.md`): every section is `main > section` with one
   `.wrap`, its h2 first; one button pair, one card recipe, one radius family, one link look. Every icon and
   picture a local file. A form posts to the client's form address, else a `mailto:` on `.example`.
6. **Check** against `references/checklist.md`, line by line, reading your own HTML and CSS. When a headless
   Chrome or Chromium is on the computer, screenshot 1440x900 and 390x844 and look at them:
   `chromium --headless --disable-gpu --hide-scrollbars --window-size=1440,900 --screenshot=shot-1440.png file:///path/index.html`
   (then each further screen with a page scrolled by `#anchor`, or a taller window). Fix what fails; check again.
7. **Report:** the kind and the choices (palette and why, fonts, radius, buttons); every assumed fact; every
   stand-in photograph with the shot to replace it; the form's stand-in address; what you could not check.

## 5. Never

- A card, row or tile that fades in on scroll; parallax on text; scroll-jacking; smooth-scroll libraries;
  random blinking; a loader or an entry gate.
- Stock photographs passed off as the client's product, people or place; a product page that never shows the
  product.
- Invented reviews, quotes, ratings, customers, logos, figures or awards.
- Violet or lavender in the page's own design (a real third-party logo keeps its colours).
- Copying a reference site's code, copy, pictures or signature effect.
- A popup, newsletter modal, chat bubble, cookie wall, back-to-top button or anything fixed except the header
  and the phone action bar.
