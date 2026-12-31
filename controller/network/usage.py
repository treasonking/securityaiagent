"""Standard USD per million tokens, uncached estimate. See docs/ai_intelligence_v2.md."""
RATES={"gpt-4.1-mini":(0.4,1.6),"gpt-5.4-mini":(0.75,4.50)}
CHECKED="2026-12-31"


def metrics(name, usage, elapsed_ms, failed=False):
    inputs=usage["input_tokens"]
    outputs=usage["output_tokens"]
    rate=RATES.get(name)
    cost=None
    if rate and inputs and outputs and not failed:
        cost=round((inputs*rate[0]+outputs*rate[1])/1_000_000,9)
    return dict(model=name,total_tokens=inputs+outputs,elapsed_ms=round(elapsed_ms,1),
                price_date=CHECKED if rate else None,estimated_usd=cost)
