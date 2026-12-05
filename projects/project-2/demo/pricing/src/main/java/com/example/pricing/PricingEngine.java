package com.example.pricing;

import java.util.ArrayList;
import java.util.List;

/** Prices an order by running every registered rule over the running total. */
public final class PricingEngine {

    private final RuleRegistry rules;

    public PricingEngine(RuleRegistry rules) {
        this.rules = rules;
    }

    public Receipt price(Order order) {
        Money subtotal = order.subtotal();
        Money running = subtotal;
        List<Receipt.Line> lines = new ArrayList<>();
        for (PricingRule rule : rules.inOrder()) {
            Money before = running;
            running = rule.apply(order, running);
            if (!running.equals(before)) {
                lines.add(new Receipt.Line(rule.name(), running.minus(before), running));
            }
        }
        return new Receipt(subtotal, List.copyOf(lines), running);
    }
}
