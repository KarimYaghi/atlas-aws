"""ATLAS | offline portfolio example by Karim Yaghi."""

import json
from pathlib import Path


def report(data):
    target = data["target"]
    services = data["services"]
    if target not in services:
        raise ValueError("Unknown service")
    consumers = {name: [] for name in services}
    for name, dependencies in services.items():
        for dependency in dependencies:
            consumers[dependency].append(name)
    paths = [[target]]
    seen = {target}
    for path in paths:
        for name in consumers[path[-1]]:
            if name not in seen:
                seen.add(name)
                paths.append(path + [name])
                yield " -> ".join(path + [name])
    yield f"Potentially affected services: {len(seen) - 1}"


if __name__ == "__main__":
    data = json.loads(Path(__file__).with_name("sample.json").read_text())
    for line in report(data):
        print(line)
