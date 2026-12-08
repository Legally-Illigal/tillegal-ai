# Optional advanced Temporal verification

Advanced Temporal verification is retained for separate development, default off
in OrchestratorSettings and configs/app.yaml. Enable with
ORCHESTRATOR_CHECK_TEMPORAL=true for the server/full profile, or explicitly pass
--with-verify --check-temporal to the CLI. Environment variables override YAML;
an existing true override still enables the feature.

When disabled, runtime uses the existing non-temporal Verify agent. Final CLI/API
projection omits Temporal-specific warnings and reportedValidity metadata.
validityStatus remains unknown for API compatibility, never fabricated active.
Source, version, authority and substantive missing-evidence limitations remain.
Existing reports, bound Summary snapshots and internal validity dimensions are
unchanged; disabling presentation never upgrades a verdict to VERIFIED.

Search date filtering, as_of_date and exact-source guards are unchanged. Turning
off advanced Temporal does not authorize using postdated sources or claiming
verified legal applicability. Existing temporal reports remain readable.

No live resolver is enabled or implemented by this change. The existing live
resolver guard and Temporal tests remain in place for future development.
