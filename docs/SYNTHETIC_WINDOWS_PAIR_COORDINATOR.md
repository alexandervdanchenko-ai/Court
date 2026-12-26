# Local same-key synthetic Windows pair (source-only)

The standalone synthetic builder generated an independent ephemeral test key for
every run. Two successful standalone artifacts therefore cannot be combined into
a signed update/rollback acceptance pair. The existing synthetic_pair_gate stays
the validator; this adds only an opt-in coordinator.

After approval of a disposable Windows environment and two unused version
numbers, export the exact reviewed source and use the existing offline builder
preflight. Explicit compile invocation adds --compile --package-only,
--build-number <base>, --pair-next-build <successor>, --expected-tree <verified>
and --inventory <verified inventory>. Do not reuse the existing b65212 or prior
b65211; neither retained a compatible private signing key. Select new, increasing
numbers. The root must be new and separate from the source.

The coordinator compiles exactly two independent directories under the new root,
with a single fresh in-memory Ed25519 update signer and an independent license
public key, fixed .invalid endpoints only. No private key serialization or
persisted key file, no supplied/production key. It checks each build report and
the existing same-key pair gate before writing pair-report.json. Failure retains
diagnostic outputs, not a successful pair report. The temporary in-memory key
is not a secure-memory/zeroization guarantee; process must be isolated and
discarded, no environment dump or memory inspection.

This does not install or launch the EXE and does not provide production
Authenticode or release publication. The actual CI/disposable-VM installation
harness still requires an independently approved environment; do not fabricate
its marker. Native installation/rollback is not accepted by a source-only test.
