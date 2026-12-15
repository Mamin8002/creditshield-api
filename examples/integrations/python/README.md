# Python server-to-server example

This example uses only the Python standard library. It connects directly with
`http.client`, applies separate connect and socket read timeouts, does not use
environment proxies, and never follows redirects. HTTP failures are returned
as `ApiResult(status, body, request_id)` so the caller can handle status codes
without parsing log output. The service token is sent only in the Authorization
header and is never printed.

Run against a disposable local stack after issuing a local test credential with
the permissions required for `contexts:write`, `decisions:write`, and
`explanations:create`:

```bash
export CREDITSHIELD_BASE_URL="http://127.0.0.1:8000"
export CREDITSHIELD_SERVICE_TOKEN="<local-only-service-token>"
export CREDITSHIELD_SUBJECT_REF="synthetic-subject-001"
export CREDITSHIELD_SUBJECT_BINDING_REF="synthetic-subject-binding-001"
uv run --frozen python examples/integrations/python/client.py
```

The sample registers a synthetic `DECLINED` context, creates a decision with
the exact ten feature keys, then enqueues an explanation. The fixed feature
body is bound to the documented SHA-256 `b27f2aa44f77421d8152d35493d4f906f7da90704beb1b00cfc0ea737b12b383`.
If you change any feature value or key, recalculate `data_hash` using the
canonicalization rules in `docs/api-contract.md` before registering the context.
The client does not retry automatically. If a response is lost, repeat the
same operation with the same idempotency key and identical body; do not mint a
new key for that retry.

The example's pseudonymous subject references and bank-side decision reference
are synthetic placeholders. Do not substitute real borrower data or production
credentials while the acceptance and external approval gates remain open.

**Runtime limitations:** HTTP `202` means the explanation job was accepted for
storage. The worker currently remains in standby, so this sample does not run a
risk model or Qwen. Explanation reads are deliberately projected as neutral
`LIMITED`; there is no active trusted delivery-token issuer, commercial
metering is disabled, and no client-display delivery is claimed.
