# pricing — a small checkout pricing engine

A tiny Java 17 / Maven project used in live coding 02 of the workshop *Open Agents, Real ROI*.

An `Order` (a customer, line items, an optional coupon code) is priced by the `PricingEngine`:
it starts from the subtotal and lets every `PricingRule` in the `RuleRegistry` adjust the running
total. Rules are applied in the order they were registered in `Shop.defaultRules()`:

1. `gold-tier` — 10 % off for GOLD customers
2. `welcome-coupon` — a flat 5.00 off with the code `WELCOME5`
3. `vat` — 20 % on top

```bash
mvn -q test                                   # the tests
mvn -q compile exec:java 2>/dev/null || true  # (no exec plugin configured; run Shop.main from the IDE)
```
