package com.example.pricing;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * The pricing rules of the shop, applied in the order they were registered:
 * discounts first, then coupons, then taxes.
 */
public final class RuleRegistry {

    private final Map<String, PricingRule> byName = new HashMap<>();

    public RuleRegistry register(PricingRule rule) {
        PricingRule previous = byName.putIfAbsent(rule.name(), rule);
        if (previous != null) {
            throw new IllegalArgumentException("A rule named '" + rule.name() + "' is already registered");
        }
        return this;
    }

    public Optional<PricingRule> find(String name) {
        return Optional.ofNullable(byName.get(name));
    }

    /** The rules in application order. */
    public List<PricingRule> inOrder() {
        return List.copyOf(byName.values());
    }

    public int size() {
        return byName.size();
    }
}
