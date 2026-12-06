#!/usr/bin/env python3
"""Print the user's display preferences from the composed policy.

    python3 -I render_gate.py --prefs   -> lang=<code> (default en; a layer's policy.json can set it)

`visual-guides` reads `lang` from here. The script keeps its name for that reason: it used to render the HTML gate pages too."""
import json, os, sys

HERE = os.path.dirname(os.path.realpath(__file__))


def prefs():
    sys.path.insert(0, HERE)  # under `python3 -I` the script folder is not on sys.path
    import guard, layers
    given = os.environ.get("AI_SETUP_POLICY")
    if given:
        with open(given) as f:
            policy = json.load(f)
    else:
        policy = guard.load()
    return layers.preferences(policy)


def main(argv):
    if argv != ["--prefs"]:
        print(__doc__.split("\n\n")[0], file=sys.stderr)
        return 2
    for key, value in prefs().items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
