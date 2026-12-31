"""Полные имена параметров без молчаливой замены ранее выбранного входа."""
import argparse
import sys


class AuditParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def parse_args(self, args=None, namespace=None):
        values = list(sys.argv[1:] if args is None else args)
        seen = set()
        for arg in values:
            if arg == "--":
                break
            if arg.startswith("--"):
                key = arg.partition("=")[0]
                # assess-bdd принимает список контролей с отдельными каталогами free.
                if key in seen and key not in ("--control", "--control-free"):
                    self.error(f"duplicate option {key}")
                seen.add(key)
        return super().parse_args(values, namespace)
