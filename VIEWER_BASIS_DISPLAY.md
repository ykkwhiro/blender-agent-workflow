# Review viewer: current work basis and comparison candidate

This overlay replaces only the viewer and its regression tests. The current
work basis is the exact pointer (commit, branch and model SHA-256) in the queue.
A comparison receipt is shown as the current basis only when its candidate
pointer matches the queue basis and its recorded review state is reviewed.
Held, running and historical candidates are never labeled latest.
Review pass denotes independent review, not human approval.

When present, the queue's trusted `basis_updated_at` denotes advancement time
of that exact current basis. Otherwise use the matching reviewed receipt
timestamp, or show unknown; never reuse a held candidate timestamp. External
comparison images are supplemental and explicitly unverified against the
current basis. Candidate and comparison-base pointers are printed alongside
their images.

Set `--timezone Asia/Tokyo` in the private viewer command configuration or
use a project-configured `viewer_timezone` IANA name. Default UTC. The CLI
option is preferable for existing projects because changing project config
identity may require migration. Time conversion applies to generation,
comparison updates, current-basis update, and assigned job timestamps.

Integration: replace `launcher/review_viewer.py` and
`tests/doctor_viewer_test.py`, add this note. Run
`python tests/doctor_viewer_test.py`. Keep all real evidence private.
