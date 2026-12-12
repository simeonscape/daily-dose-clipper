"""Is Claude connected? Used by the "Check Claude" workflow.

Checks the CLAUDE_CODE_OAUTH_TOKEN secret's shape (without printing it),
then asks Claude one tiny question with a small picture, exactly the way
the clipper's edit call does. Exits 1 with plain steps if it fails.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))
import yaml  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

import ai  # noqa: E402

FIX = """
How to fix it (about 2 minutes):
  1. On your computer, in a terminal: claude setup-token
     (sign in with the Claude account that has your Pro or Max plan, approve in the browser)
  2. Copy the whole token it prints. It starts with sk-ant-oat01- and is one long line;
     if your terminal wrapped it onto two lines, join them with no space.
  3. GitHub: this repo > Settings > Secrets and variables > Actions >
     CLAUDE_CODE_OAUTH_TOKEN > Update secret, paste it, save.
  4. Run this "Check Claude" workflow again."""

tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")
if not tok:
    sys.exit("No CLAUDE_CODE_OAUTH_TOKEN secret is set in this repo." + FIX)
problems = []
if tok != tok.strip():
    problems.append("it starts or ends with a space or line break")
if any(c.isspace() for c in tok.strip()):
    problems.append("it has a space or line break inside (a wrapped copy?)")
if not tok.strip().startswith("sk-ant-oat01-"):
    problems.append("it doesn't start with sk-ant-oat01- (is it the setup-token output, not an API key or something else?)")
print(f"Token: {len(tok)} characters, starts with {tok.strip()[:13]!r}.")
for p in problems:
    print(f"  Looks wrong: {p}")

with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.yaml")) as f:
    cfg = yaml.safe_load(f)
cfg.setdefault("ai", {})["max_calls_per_day"] = 10**6       # a check never counts against the clipper
ai.PATH = os.path.join(tempfile.mkdtemp(), "ai_state.json")  # and never touches the real ai_state.json

img = os.path.join(tempfile.mkdtemp(), "check.png")
im = Image.new("RGB", (200, 100), "white")
ImageDraw.Draw(im).rectangle((60, 20, 140, 80), fill="red")
im.save(img)

model = ai.model_for(cfg, "edit")
ans = ai.ask("edit", 'What colour is the square in the picture? Reply {"colour": "..."}', cfg, images=[img])
if not ans:
    if ai._auth_broken:
        sys.exit("\nCLAUDE IS NOT CONNECTED: the token was rejected." + FIX)
    sys.exit(f"\nClaude didn't answer (see the line above). The token may be fine; try again in a few minutes."
             f" If it keeps failing, check that the '{model}' model is on your plan.")
print(f"\nCLAUDE IS CONNECTED. Model {model} answered {ans}, and it can see pictures.")
print("The next Daily clips run will use it.")
