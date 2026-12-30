"""Phase 5 — guarded service enablement (PHASE5_SPEC.md).

Read side: probes (detection), definitions (assessment metadata), assess
(severity from the graph). Write side (executor, plan builder) is the ONLY
place in ATLAS allowed to change a customer account, and nothing in this
package is ever registered as an agent tool (safety rule S3).
"""
