"""The text-transform engine: codepoint ranges and exact strings, no regex and
no code from the unit."""
from bisect import bisect_right


class Transform:
    def __init__(self, spec: dict):
        self.mode = spec["mode"]
        merged = []
        for first, last in sorted(spec.get("strip_ranges", [])):
            if merged and first <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], last)
            else:
                merged.append([first, last])
        self._starts = [r[0] for r in merged]
        self._ends = [r[1] for r in merged]
        self._keys = {}
        if self.mode == "map":
            for key, value in sorted(spec.get("replace_map", {}).items(), key=lambda kv: -len(kv[0])):
                self._keys.setdefault(key[0], []).append((key, value))

    def _matches(self, char: str) -> bool:
        i = bisect_right(self._starts, ord(char)) - 1
        return i >= 0 and ord(char) <= self._ends[i]

    def _once(self, text: str) -> str:
        out, i, in_run = [], 0, False
        while i < len(text):
            for key, value in self._keys.get(text[i], ()):
                if text.startswith(key, i):
                    out.append(value)
                    i += len(key)
                    in_run = False
                    break
            else:
                if self._matches(text[i]):
                    if self.mode == "space" and not in_run:
                        out.append(" ")
                    in_run = True
                else:
                    out.append(text[i])
                    in_run = False
                i += 1
        return "".join(out)

    def apply(self, text: str) -> str:
        # Removing characters can join fragments into a new match, so run to a
        # fixed point to keep the result idempotent.
        for _ in range(8):
            result = self._once(text)
            if result == text:
                break
            text = result
        return text
