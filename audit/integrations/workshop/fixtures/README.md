# Pinned EAIV producer sample

`eaiv-export-e378223.json` was emitted by EAIV at commit e37822307c1a0a39c871c0f797c916024a9364f6 using its `tests/test_comparison.py` helper. The inputs are hypothetical: tinyml mean_ms 10.0 to 12.0, with simulated provenance.

With EAIV `src` and `tests` on PYTHONPATH and its dependencies available, the recipe was:

```python
from test_comparison import _report
from eaiv.core.comparison import compare_runs, to_json

baseline = _report({"mean_ms": 10.0}, provenance="simulated")
current = _report({"mean_ms": 12.0}, provenance="simulated")
print(to_json(compare_runs(baseline, current)), end="")
```

The output was written as UTF-8. `test_producer_export.py` feeds the pinned sample and an unrelated synthetic ATLAS fixture to the local preview and checks the rendered EAIV record. The suite does not run the EAIV producer.

This is one producer-format compatibility check, not evidence of real hardware, a shared build, verified provenance, customer use, or compatibility with every EAIV version.

## ATLAS demo smoke

`test_producer_export.py` also runs this checkout's `python -m rain_atlas.cli review pair --demo`, then feeds its generated `private/changes.csv` and the unrelated EAIV sample to the preview. It checks the synthetic HOLD result and four selected ATLAS records. This is a current-demo format check, not evidence of a shared build, real customer use, or compatibility with every ATLAS version.

## Multi-status EAIV sample

`eaiv-statuses-e378223.json` was emitted at the same EAIV commit with the same helper and imports above. Its inputs are hypothetical and simulated. The recipe substitutes:

```python
baseline = _report({"mean_ms": 10.0, "fps": 100.0, "attempts": 1, "gone_ms": 1.0}, provenance="simulated")
current = _report({"mean_ms": 5.0, "fps": 50.0, "attempts": 1, "new_ms": 1.0}, provenance="simulated")
print(to_json(compare_runs(baseline, current)), end="")
```

`test_producer_export.py` checks the source-label totals, the fps regression queue record and the missing-metric issue when previewing this sample with an unrelated ATLAS fixture. This is a pinned format check, not evidence of a shared build, hardware, customer use or compatibility with every EAIV version.
