"""Offline keyword classifier for the simulator and demos. NOT used when ADAPTER/classifier is real."""
from __future__ import annotations

import re

from .classifier import Classification, Classifier

_DIET = ["vegetarian", "vegan", "jain", "halal", "gluten-free", "nut allergy", "lactose-free"]


class KeywordClassifier(Classifier):
    def classify(self, text: str) -> Classification:
        t = text.lower()
        if re.search(r"unsubscribe|stop (emailing|contacting)|remove me|leave me alone|do not contact", t):
            return Classification("opt_out", 0, [])
        if re.search(r"\bmaybe\b|not sure|let me check|might", t):
            return Classification("maybe", 0, [])
        if re.search(r"can't|cannot|unable|won't|decline|sorry|not coming|regret", t):
            return Classification("no", 0, [])
        if re.search(r"\byes\b|count me|will be there|coming|attend|confirm", t):
            plus = 0
            m = re.search(r"(\d+|one|two|three)\s+(kids|children|guests|people|friends)", t)
            words = {"one": 1, "two": 2, "three": 3}
            if m:
                plus = int(m.group(1)) if m.group(1).isdigit() else words[m.group(1)]
            elif re.search(r"wife|husband|partner|spouse|plus one|\+1|girlfriend|boyfriend", t):
                plus = 1
            diet = [(d, 1) for d in _DIET if d in t]
            return Classification("yes", plus, diet)
        return Classification("unclear", 0, [])
