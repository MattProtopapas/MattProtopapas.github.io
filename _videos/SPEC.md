# Video script format

One JSON file per blog post: `specs/<post file name without .md>.json`. One script produces both the
YouTube and the TikTok video.

## Audience and tone
SME owners who are not analysts. Fun, warm, concrete, plain English, a light joke or two. No jargon without
a plain-words explanation. The guide is **Kedri**, a talking cedar tree. The owner is a fictional business owner
whose trade fits the post. The video explains what the post says the business can now do, and why it pays.

## Length and structure
7 or 8 scenes, 120-170 spoken words in total (about 60-75 seconds).
1. `hook`: the owner's problem as a question.
2. `pain`: what goes wrong today.
3. Three or four visual scenes explaining the capabilities in the post, using the post's own worked example.
   At least one scene must be `cards`, listing the capabilities the post names.
4. `checklist`: what the owner can do this week.
5. `outro`.

## Top level
```json
{"owner": "maria", "youtube_title": "...(max 90 chars)", "description": "1-2 sentences", "hashtags": ["#smallbusiness"],
 "scenes": [ ... ]}
```
`owner` is one of: `nick`, `george` (men, male voice), `maria`, `eleni` (women, female voice), `sam` (male voice).

## Every scene
`type`, `title` (max 45 characters; hook max 60), `say`: list of `[speaker, line]` with speaker `"guide"` or `"owner"`
(1-2 lines per scene, each max 130 characters; write numbers and symbols so a speech voice reads them well,
e.g. "100 thousand euros", "percent", no "/" or "~" or "vs").
Optional: `mood` (`sad`, `think`, `happy`, `shock`), `callout` (a takeaway pill, max 55 characters),
`note` (small footnote; use `"Illustrative example from the post"` on every scene showing example numbers).
`hook` and `outro` have no other fields. `callout` and `note` are ignored on them.

## Visual types and their fields
| type | fields |
|---|---|
| `pain` | `items`: 3 of `{"icon", "text" (max 40)}` |
| `cards` | `cards`: 3 or 4 of `{"icon", "title" (max 22), "text" (max 48)}` |
| `bars` | `bars`: 2-5 of `{"label" (max 14), "value": number, "highlight"?: true, "bad"?: true}`; `prefix`?, `suffix`? |
| `line` | `values`: 8-16 numbers; `caption` (max 40); `labels`? (2-4 axis labels); `forecast`? (how many trailing points are forecast); `limits`? (`[low, high]` dashed limit lines; points outside turn red) |
| `donut` | `slices`: 2-4 of `{"label" (max 28), "value": number}`; `center`? (max 6 chars) |
| `stats` | `stats`: 2-3 of `{"value" (max 9 chars, e.g. "€100k"), "label" (max 40)}` |
| `table` | `columns`: 2-3 names (max 14); `rows`: 3-5 lists of short strings (max 18); `highlight`? row index |
| `quadrant` | `quadrants`: 4 names (max 18) in order top-left, top-right, bottom-left, bottom-right; `x_label`, `y_label` (max 24) |
| `route` | `stops`: 5-10 |
| `timeline` | `rows`: 3-6 of `{"label" (max 12), "start": number, "length": number, "late"?: true}` |
| `checklist` | `items`: 3 strings (max 45) |

Icons: `money box clock chart people truck warning bulb check cart gear target calendar tag scale search factory phone star doc`.

## Accuracy
Use only facts and numbers that are in the post. Do not invent statistics, savings or results. Chart shapes that are only
illustrative (for example a weekly sales line) are fine if no invented figure is stated as a result.
