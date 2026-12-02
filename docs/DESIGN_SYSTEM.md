# Design system

## Colours (GitHub-like)

| Token | Dark | Light |
|---|---|---|
| Background | `#0D1117` | `#FFFFFF` |
| Card | `#161B22` | `#F6F8FA` |
| Elevated | `#21262D` | `#EAEEF2` |
| Border | `#30363D` | `#D0D7DE` |
| Text | `#F0F6FC` | `#1F2328` |
| Muted | `#8B949E` | `#59636E` |
| Accent | `#58A6FF` | `#0969DA` |

Every SVG exists as `-dark.svg` and `-light.svg`, chosen in the README with `<picture>` and `prefers-color-scheme`.

## Type

- Sans: `Inter, 'Segoe UI', -apple-system, BlinkMacSystemFont, Helvetica, Arial, sans-serif`
- Mono: `'JetBrains Mono', Consolas, 'SFMono-Regular', Menlo, monospace` (repo names, numbers, dates)
- Card titles 16–18 px, body 14–15 px, labels 10.5–12 px uppercase with letter-spacing. Nothing below 10.5 px.

## Layout

The README column on a desktop profile is 831 px wide.

- Full width: `width="100%"` (banner, status, stack, analytics), drawn at 831 px.
- Two per row: `width="410"` (focus cards, project cards). They stack on phones.

## Rules

- No emojis, no animations, no external image services. All images live in this repo.
- Real text stays in Markdown where it matters (About me, activity lists). Every image has real `alt` text.
- Language dots use GitHub's linguist colours.

## Technology logos

The tech stack card shows brand logos only (names are in the image `alt` text and in each tile's `<title>`). Logos live in `assets/icons/tech-src/` (Devicon, MIT; Simple Icons, CC0) and are embedded as base64 data URIs, because SVGs shown through `<img>` cannot load external files. Black logos (Express, GitHub) have `-dark.svg` recoloured copies. Tools with no published logo (.NET MAUI) get a monogram tile. To add one, drop `<slug>.svg` in that folder and add `{ "name": "...", "icon": "<slug>", "color": "#hex" }` to `stack.used` in `config/profile.json`.
