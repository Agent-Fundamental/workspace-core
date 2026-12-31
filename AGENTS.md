# Workspace Core

Read contracts/rules.yml, contracts/runtime.yml and contracts/ratchet.yml before edits.
Keep personal files, employer configuration, credentials and runtime data outside the tree.
Never connect a company profile to the hosted queue. Web uses a dedicated personal volume.
Prefer existing helpers and the standard library. Add a regression check for behavioral changes.
Run python -m pytest ci -q and python ci/check_contracts.py before review.
Record deliberate holds in the ratchet with the condition for reopening.
Version cross-repository contract changes. Change CI only as part of a verification task.
