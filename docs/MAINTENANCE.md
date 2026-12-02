# Maintenance

## How it works

`scripts/build_profile.py` (Python standard library only) reads `config/profile.json` and the public GitHub API, then writes SVG cards and the generated blocks of `README.md`. The workflow `.github/workflows/update-profile.yml` runs it:

- every day at 01:17 UTC (06:47 Sri Lanka time),
- manually from the Actions tab (`workflow_dispatch`),
- on every push that changes `config/**` or `scripts/**`.

It commits only when something changed, with the message `chore(bot): refresh profile data from GitHub API`.

## Everyday edits

Edit `config/profile.json` and push. Examples:

- **Add a contact button**: add `{ "label": "LinkedIn", "url": "https://www.linkedin.com/in/..." }` to `contacts`. Only `https://` links are accepted. For an email button use a Gmail compose link such as `https://mail.google.com/mail/?view=cm&fs=1&to=you@example.com`.
- **Change featured projects**: edit `featured`. `status` is optional: `planned`, `in development`, `released`, `maintained` or `archived`.
- **Current project**: add `{ "name": "Dulish", "phase": "in development", "notes": "..." }` to `building`. A project with no public repo must stay `planned` or `in development`, never `released`.
- **Learning topics**: add strings to `learning`.
- **Articles**: add `{ "title": "...", "url": "https://..." }` to `articles`. The section is hidden while the list is empty.

Hand-written text (About me, headings) is never touched by the script. Only the text between `<!-- PROFILE:NAME:START -->` and `<!-- PROFILE:NAME:END -->` markers is generated.

## Metric definitions

| Metric | Meaning |
|---|---|
| Public repos | `public_repos` from the user API. Includes the profile repo `pirakee/pirakee`. |
| Stars on my repos | Sum of stars on repos I own that are not forks. Not repos I have starred. |
| Followers | `followers` from the user API. |
| Contributions | 12-month contribution calendar total (GraphQL). Shown only when a token is available. |
| Languages | Bytes per language across my own non-fork repos, excluding the profile repo. |
| Last public push | Latest `pushed_at` of those repos. It is the last push, not a commit date. |
| Recent activity | Public events on my own repos: no forks, no profile repo, no bots, one entry per repo per day, at most 5. GitHub keeps public events for 90 days only. |

## Safety rules in the script

- Any API error: previous files are kept and the script exits 0.
- Every SVG is parsed as XML before it is written. Files are written atomically.
- All API text is escaped for SVG and Markdown.
- `assets/analytics/state.json` stores a hash of the generated output. The visible "Last changed" date moves only when the data changes, so running twice changes nothing.

## Run locally

```bash
python scripts/build_profile.py            # needs internet
python scripts/build_profile.py --offline  # static cards only
```
