"""Private positive and negative test cases. Never used for readings."""
from tarot.assets import load_json

CASES = {row["id"]: row["text"] for row in load_json("interpretation/validation-examples.json")["items"]}
