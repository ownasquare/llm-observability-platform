# Cost Methodology

TraceLedger cost is an auditable attribution estimate, not a replacement for a provider invoice.
All monetary values use integer micro-USD:

```text
1 USD = 1,000,000 micro-USD
```

Binary floating-point is not used for request cost.

## Rate model

A pricing row is identified by provider, exact model identifier, and an effective interval:

```text
[effective_from, effective_to)
```

When more than one row could apply, TraceLedger chooses the newest effective `effective_from`. Model
matching is exact; provider matching is case-insensitive. A row contains micro-USD per one million
tokens for input and output, plus optional dedicated cached-input and reasoning rates.

The rate used by a request is retained as `pricing_rate_id`, so later catalog changes do not erase
attribution provenance.

## Token semantics

- `cached_input_tokens` is a subset of `input_tokens`.
- `reasoning_tokens` is a subset of `output_tokens`.
- `total_tokens` equals input plus output; subsets are not added again.

When a dedicated cached-input rate exists, cached tokens are removed from standard input and billed
at that rate. Otherwise they remain at the input rate. Reasoning tokens follow the same rule against
output.

For standard input `i`, cached input `c`, standard output `o`, reasoning output `r`, and corresponding
rates `Ri`, `Rc`, `Ro`, `Rr`, cost is:

```text
micro-USD = round_half_up((i*Ri + c*Rc + o*Ro + r*Rr) / 1,000,000)
```

Implementation uses integer arithmetic: add `500,000` to the numerator, then integer-divide by
`1,000,000`.

## Pricing states

| State | Meaning |
| --- | --- |
| `priced` | A catalog rate matched and no provider-reported value superseded it |
| `provider_reported` | The event included a provider cost; calculated cost may also be retained |
| `unpriced` | No matching rate and no provider-reported cost exist |

Effective cost selects `provider_cost_microusd` first and `calculated_cost_microusd` second. An
unpriced request keeps effective cost null. Analytics may sum known effective cost while reporting
`unpriced_requests` and `unpriced_tokens` separately; the known-cost subtotal must not be described
as a complete invoice total while unpriced usage exists.

## Starter catalog

`src/traceledger/data/pricing_catalog.yaml` is the packaged, versioned starter catalog for local
demonstration. Every row is labeled to require provider verification. Set
`TRACELEDGER_PRICING_CATALOG_PATH` to load a separately mounted, verified catalog without rebuilding
the package. Provider prices, tiers, discounts, regions, cache rules, batch rules, taxes, and
contractual rates change independently of this repository.

Before using cost for an operational or financial decision:

1. Verify each model and token class against the organization's current provider agreement.
2. Close the prior row with `effective_to` instead of rewriting its historical interval.
3. Add a new row with a new immutable UUID and source/version note.
4. Sync the catalog and ingest a synthetic event at the boundary timestamps.
5. Reconcile a sample against provider usage and invoices.

`POST /api/v1/pricing/sync` imports the local file; it does not call a provider pricing API.

## Forecasting

The month-end forecast uses a labeled `calendar_day_run_rate`:

```text
projected = spent_so_far / elapsed_fraction_of_calendar_month
```

Timestamps are normalized to UTC. The projection is never lower than spend already observed. This
is a straight-line operational estimate, not seasonality analysis, committed-spend accounting, or
an invoice forecast.

## Current currency and reconciliation boundaries

The first release uses USD only. It does not perform exchange conversion, tax calculation,
provider-credit allocation, contract-tier reconciliation, or invoice settlement. Provider-reported
values are accepted as caller assertions; TraceLedger does not independently authenticate them.
