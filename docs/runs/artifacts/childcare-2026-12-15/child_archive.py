"""Shared readers for the trusted archived education replay only."""

import os
from pathlib import Path

import pandas as pd
import yaml

old = Path(os.environ["OLD"])
cache = old.parent / "cache"
root = Path(os.environ["RUN"])
base = yaml.safe_load(Path("configs/base_bs.yml").read_text())
cfg = base["config"]
cfg.update(yaml.safe_load((old.parent / "run.yml").read_text())["config"])
cfg["data_path"] = str(old / cfg["data_path"])


def get(name):
    (f,) = cache.glob("*." + name + "__*.p")
    return pd.read_pickle(f)


class Context:
    def __init__(self):
        self.configured = False
        self.overrides = {}

    def config(self, key, *default, **kwargs):
        if default:
            cfg.setdefault(key, default[0])
        return cfg[key]

    def stage(self, key, *args, **kwargs):
        if self.configured:
            if key in self.overrides:
                return self.overrides[key]
            name = base["aliases"].get(key, key)
            (f,) = cache.glob(name + "__*.p")
            return pd.read_pickle(f)

    def path(self, key=None):
        if key:
            (path,) = cache.glob(key + "__*.cache")
            return str(path)
        return str(root)

    def progress(self, items, total):
        for i, item in enumerate(items):
            if i % 20 == 0:
                print(i, total, flush=True)
            yield item
