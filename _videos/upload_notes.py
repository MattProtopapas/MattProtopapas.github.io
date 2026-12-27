"""Writes UPLOAD_NOTES.md: a title, description, link and hashtags for each video, from the specs."""
import json, re
from pathlib import Path

HERE = Path(__file__).resolve().parent
out = ["# Upload notes", "", "One entry per post. The same file name is used in `youtube/` and `tiktok/`.", ""]
for spec_path in sorted((HERE / "specs").glob("*.json")):
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    name = spec_path.stem
    front = (HERE.parent / "_posts" / f"{name}.md").read_text(encoding="utf-8")
    # Jekyll builds the address from the front-matter date and the file-name slug
    date = re.search(r"^date:\s*(\d{4})-(\d\d)-(\d\d)", front, re.M)
    y, m, d = date.groups() if date else name.split("-")[:3]
    url = f"https://mattprotopapas.github.io/{y}/{m}/{d}/{name[11:]}/"
    out += [f"## {name}", "", f"**Title:** {spec['youtube_title']}", "",
            f"{spec['description']}", "", f"Read the full post: {url}", "Kedros Analytics: https://kedrosanalytics.com", "", " ".join(spec["hashtags"]), ""]
(HERE / "UPLOAD_NOTES.md").write_text("\n".join(out), encoding="utf-8")
print("Wrote UPLOAD_NOTES.md")
