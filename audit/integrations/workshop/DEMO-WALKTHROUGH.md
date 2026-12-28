# Synthetic demo walkthrough

This is a coached orientation, not a usability test or evidence of customer value. The bundled ATLAS and EAIV examples are synthetic and unrelated: they do not describe a common build or hardware run. The preview is review-only and cannot approve a release.

## Generate locally

From the repository root in Windows cmd, with Python available:

```cmd
set PYTHONPATH=src
python audit\integrations\workshop\demo.py "%TEMP%\review-demo.html"
```

Open that local HTML file in a browser. The output must not already exist; choose a fresh name on subsequent runs. See README.md for other invocation details.

## Follow the evidence

1. Read the banners and digest notice. No expectations were supplied for this demo. Hashes identify bytes, not authenticity or a common build; the prompts are fixed questions, not agents.
2. In ATLAS, find ticket-05. The fixture reports expected and previous actions "escalate", candidate "send_update", and previous and candidate findings "correct" and "missed_escalations". Compare the selected fields with the full source. This is not a verdict; what context would support or challenge the labels?
3. In EAIV metrics, find tinyml / mean_ms. The fixture reports 10.0 ms baseline and 12.0 ms current, with a 2.0 ms / 20.0% change labeled regressed. Its provenance is reported as simulated. The values are not recomputed or verified; do not infer a hardware result or a link to ticket-05.
4. Make a copy of REVIEW-WORKSHEET.md outside the repository. Record observations separately for each input, uncertainties and next checks. Protect completed copies like the inputs. Neither the worksheet nor this preview is a release approval.
