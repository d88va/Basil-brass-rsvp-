from basil_brass.classifier import Classification, Classifier


class ScriptedClassifier(Classifier):
    """Maps a substring of the reply to a Classification. Default: unclear. Records every call."""

    def __init__(self, script=None, default=None):
        self.script = script or {}
        self.default = default or Classification("unclear", 0, [])
        self.calls = []
        self.raise_times = 0

    def classify(self, text: str) -> Classification:
        self.calls.append(text)
        if self.raise_times > 0:
            self.raise_times -= 1
            raise RuntimeError("api down")
        for key, val in self.script.items():
            if key in text:
                return val
        return self.default


def yes(plus=0, diet=()):
    return Classification("yes", plus, list(diet))


NO = Classification("no", 0, [])
MAYBE = Classification("maybe", 0, [])
OPT_OUT = Classification("opt_out", 0, [])
