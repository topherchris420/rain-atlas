"""Bundle only the shared, deterministic ATLAS scoring and proposal code.

The standalone distribution has no plugin loader, executor or scientific stack.
Source distributions and air-gapped builds contain these exact files.
"""

from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

INCLUDED = (
    "canonical.py",
    "review/contract.py",
    "review/actions.py",
    "guard/calls.py",
    "guard/policy.py",
    "guard/capture.py",
)


class ServiceBuild(BuildHookInterface):
    def initialize(self, version, build_data):
        root = Path(self.root)
        source = root.parent / "src" / "rain_atlas"
        for relative in INCLUDED:
            target = "atlas_audit/engine/" + relative
            if (root / target).is_file():
                if (source / relative).is_file():
                    raise ValueError("Remove the duplicate scoring engine before building")
                continue
            origin = source / relative
            if origin.is_symlink() or not origin.is_file():
                raise ValueError(f"Missing trusted build input {relative}")
            build_data["force_include"][str(origin)] = target
        if (root / "LICENSE").is_file():
            build_data["force_include"][str(root / "LICENSE")] = "atlas_audit/LICENSE"
        elif (root.parent / "LICENSE").is_file():
            build_data["force_include"][str(root.parent / "LICENSE")] = "atlas_audit/LICENSE"
        elif not (root / "atlas_audit/LICENSE").is_file():
            raise ValueError("Missing ATLAS license")
